import hashlib
import json
import os
import re
import sqlite3
import time
from contextlib import asynccontextmanager, closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path as FilePath
from urllib.parse import parse_qs
from typing import Annotated, Literal, get_args

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Path, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, PositiveInt, field_validator

from . import assistant, auth, discover, imports, llm, vault
from .database import get_connection, initialize_database
from .profile import PROFILE
from .scoring import RuleScorer, Scorer


@asynccontextmanager
async def lifespan(app: FastAPI):
    initialize_database()
    app.state.assistant = None
    try:
        yield
    finally:
        if app.state.assistant:
            await app.state.assistant.close()


app = FastAPI(title="Project Seattle", version="0.5.0", lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)
ASSETS = FilePath(__file__).with_name("static")
PUBLIC = {"/health", "/login", "/static/style.css", "/static/dashboard.js"}
CLOSED = "Authentication not configured"


def local_only(request):
    peer = request.client.host if request.client else ""
    host = request.headers.get("host", "").lower()
    if peer == "testclient" and host == "testserver":
        return True
    return peer in {"127.0.0.1", "::1"} and re.fullmatch(
        r"(localhost|127\.0\.0\.1|\[::1\])(:[0-9]+)?", host
    )


def session_digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def active_session(token):
    if not auth.verify_session(token):
        return False
    with closing(get_connection()) as db:
        return db.execute("SELECT 1 FROM sessions WHERE digest=?", (session_digest(token),)).fetchone()


def start_session():
    token = auth.sign_session()
    with closing(get_connection()) as db, db:
        db.execute("DELETE FROM sessions WHERE expires <= ?", (int(time.time()),))
        db.execute("INSERT INTO sessions VALUES(?, ?)", (session_digest(token), int(time.time()) + auth.TTL))
    return token


async def denial(request):
    path = request.scope["path"]
    if path in PUBLIC:
        return None
    mode = auth.mode()
    if mode == "closed":
        return JSONResponse({"detail": CLOSED}, 503)
    if mode == "local":
        if not local_only(request):
            return JSONResponse({"detail": "Local access only"}, 403)
    elif not await run_in_threadpool(active_session, request.cookies.get(auth.COOKIE, "")):
        if path == "/":
            return RedirectResponse("/login", 303)
        return JSONResponse({"detail": "Login required"}, 401)
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        if (mode == "session" or request.headers.get("origin")) and request.headers.get("x-requested-with") != "fetch":
            return JSONResponse({"detail": "Expected X-Requested-With: fetch"}, 403)


@app.middleware("http")
async def access(request: Request, call_next):
    response = await denial(request) or await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    )
    return response


@app.get("/")
def home():
    html = (ASSETS / "dashboard.html").read_text()
    if auth.mode() == "local":
        html = html.replace('<button id="logout">Sign out</button>', '<small>Local development</small>')
    return HTMLResponse(html)


@app.get("/static/{asset}")
def asset(asset: Literal["dashboard.js", "style.css"]):
    return FileResponse(ASSETS / asset)


@app.get("/health")
def health():
    return {"status": "healthy", "database": "initialized"}


def login_page(message="", status=200):
    content = (ASSETS / "login.html").read_text().replace("<!--status-->", message)
    return HTMLResponse(content, status)


@app.get("/login")
def login_form():
    if auth.mode() == "local":
        return RedirectResponse("/", 303)
    return login_page(CLOSED if auth.mode() == "closed" else "")


@app.post("/login")
async def login(request: Request):
    if auth.mode() != "session":
        return login_page(CLOSED, 503)
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "Open the login page first")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 16384:
            raise HTTPException(413, "Form too large")
    try:
        password = parse_qs(body.decode(), max_num_fields=4).get("password", [""])[0]
    except ValueError:
        password = ""
    ip = request.client.host if request.client else "unknown"
    status = await run_in_threadpool(auth.login, ip, password)
    if status != 200:
        return login_page("Try again later." if status == 429 else "Login failed. Try again.", status)
    response = RedirectResponse("/", 303)
    response.set_cookie(auth.COOKIE, await run_in_threadpool(start_session), max_age=auth.TTL,
                        secure=auth.secure_cookie(), httponly=True, samesite="lax", path="/")
    return response


@app.post("/logout")
def logout(request: Request):
    token = request.cookies.get(auth.COOKIE, "")
    with closing(get_connection()) as db, db:
        db.execute("DELETE FROM sessions WHERE digest=?", (session_digest(token),))
    response = Response(status_code=204)
    response.delete_cookie(auth.COOKIE, secure=auth.secure_cookie(), httponly=True)
    return response


router = APIRouter()
scorer: Scorer = RuleScorer()
Stage = Literal["saved", "applied", "interviewing", "offer", "rejected"]
Id = Annotated[int, Path(gt=0, le=2**63 - 1)]


def now():
    return datetime.now(timezone.utc)


def database():
    with closing(get_connection()) as db, db:
        yield db


Database = Annotated[sqlite3.Connection, Depends(database, scope="function")]


class Listing(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, str_min_length=1)
    title: str
    company: str
    location: str = ""
    description: str = ""
    url: str

    @field_validator("url")
    @classmethod
    def absolute_url(cls, value):
        if not re.fullmatch(r"https?://[^/\s?#\\]+[^\s\\]*", value, re.I):
            raise ValueError("Expected an absolute HTTP(S) URL")
        HttpUrl(value)
        return value


class Update(BaseModel):
    model_config = ConfigDict(extra="forbid")
    stage: Stage | None = None
    date_applied: date | None = None

    @field_validator("date_applied", mode="before")
    @classmethod
    def calendar_date(cls, value):
        if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError("Use YYYY-MM-DD")
        if date.fromisoformat(value) > now().date():
            raise ValueError("The application date cannot be in the future")
        return value


class Application(Update):
    internship_id: Annotated[PositiveInt, Field(strict=True, le=2**63 - 1)]
    stage: Stage = "saved"


LISTINGS = """SELECT id, company, title, location, url, description, match_score,
              date_found, explanation, missing_skills, source, discovered_at, last_seen_at FROM internships"""


def listing(row):
    if row is None:
        raise HTTPException(404, "Listing not found")
    return dict(row) | {"missing_skills": json.loads(row["missing_skills"] or "[]")}


@router.get("/internships/{id}")
def detail(id: Id, db: Database):
    return listing(db.execute(LISTINGS + " WHERE id=?", (id,)).fetchone())


@router.post("/internships", status_code=201)
def add_listing(item: Listing, db: Database):
    match = scorer.score(item.title, item.company, item.location, item.description)
    try:
        result = db.execute("""
            INSERT INTO internships
            (title, company, location, description, url, match_score, explanation, missing_skills)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (item.title, item.company, item.location, item.description, item.url,
              match.match_score, match.explanation, json.dumps(match.missing_skills)))
    except sqlite3.IntegrityError as error:
        raise HTTPException(409, "URL already tracked") from error
    return detail(result.lastrowid, db)


@router.get("/internships")
def listings(db: Database, sort: Literal["match_score", "newest"] = "match_score"):
    order = "match_score DESC, id DESC" if sort == "match_score" else "id DESC"
    return [listing(row) for row in db.execute(LISTINGS + f" ORDER BY {order}")]


APPLICATIONS = "SELECT id, internship_id, status AS stage, date_applied, updated_at FROM applications"


def application(db, id):
    row = db.execute(APPLICATIONS + " WHERE id=?", (id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Application not found")
    return dict(row)


def activity(stage, applied, previous=None):
    instant = now()
    if stage == "saved":
        if applied:
            raise HTTPException(422, "Saved listings have no application date")
        return None, instant.isoformat()
    if applied:
        stamp = datetime.combine(applied, datetime.min.time(), timezone.utc)
        historical = previous is None or previous["stage"] == "saved"
        if historical and applied < instant.date():
            return applied.isoformat(), stamp.isoformat()
    prior_date = previous and previous["date_applied"]
    applied_date = applied.isoformat() if applied else prior_date or instant.date().isoformat()
    return applied_date, instant.isoformat()


@router.post("/applications", status_code=201)
def track(item: Application, db: Database):
    applied, updated = activity(item.stage, item.date_applied)
    try:
        result = db.execute("""
            INSERT INTO applications (internship_id, status, date_applied, updated_at)
            VALUES (?, ?, ?, ?)
        """, (item.internship_id, item.stage, applied, updated))
    except sqlite3.IntegrityError as error:
        if error.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_FOREIGNKEY:
            raise HTTPException(404, "Listing not found") from error
        raise HTTPException(409, "You are already tracking this listing") from error
    return application(db, result.lastrowid)


@router.patch("/applications/{id}")
def update(id: Id, item: Update, db: Database):
    if not item.model_fields_set or ("stage" in item.model_fields_set and item.stage is None):
        raise HTTPException(422, "Enter a stage or application date")
    db.execute("BEGIN IMMEDIATE")
    previous = application(db, id)
    stage = item.stage or previous["stage"]
    applied, updated = activity(stage, item.date_applied, previous)
    db.execute("UPDATE applications SET status=?, date_applied=?, updated_at=? WHERE id=?",
               (stage, applied, updated, id))
    return application(db, id)


@router.get("/applications")
def applications(db: Database):
    return [dict(row) for row in db.execute(APPLICATIONS + " ORDER BY id DESC")]


@router.get("/reminders")
def reminders(db: Database):
    cutoff = (now() - timedelta(days=7)).isoformat()
    return [dict(row) for row in db.execute(
        APPLICATIONS + " WHERE status='applied' AND julianday(updated_at)<=julianday(?) ORDER BY updated_at",
        (cutoff,))]


@router.get("/objective")
def objective(db: Database):
    counts = dict.fromkeys(get_args(Stage), 0)
    counts.update(db.execute("SELECT status, COUNT(*) FROM applications GROUP BY status"))
    fund = db.execute("SELECT saved_usd FROM move_fund WHERE id=1").fetchone()
    return {
        "graduation": PROFILE.graduation,
        "move_fund_saved_usd": fund[0] if fund else 0,
        "move_fund_target_usd": 6000,
        "target_date": PROFILE.target_date,
        "days_remaining": max(0, (PROFILE.target_date - now().date()).days),
        "counts_by_stage": counts,
        "total_applications": sum(counts.values()),
        "applications_sent": sum(counts.values()) - counts["saved"],
    }



class Fund(BaseModel):
    model_config = ConfigDict(extra="forbid")
    saved_usd: Annotated[int, Field(strict=True, ge=0, le=2**53 - 1)]


@router.put("/objective/fund")
def set_fund(item: Fund, db: Database):
    db.execute("""INSERT INTO move_fund VALUES(1, ?)
                  ON CONFLICT(id) DO UPDATE SET saved_usd=excluded.saved_usd""", (item.saved_usd,))
    return objective(db)


class AnalyzeRequest(llm.Structured):
    force: bool = False


class DraftRequest(llm.Structured):
    kind: llm.Kind


def selection():
    return llm.get_provider()


Selection = Annotated[tuple, Depends(selection)]


def provenance(provider, reason):
    return {"provider": provider.name, "model": provider.model,
            "fallback": reason not in (None, "below_threshold"), "reason": reason}


@router.get("/llm/status")
def llm_status(selected: Selection):
    provider, reason = selected
    return provenance(provider, reason) | {"configured": reason is None, "threshold": llm.threshold()}


@router.get("/internships/{id}/drafts")
def drafts(id: Id, db: Database):
    detail(id, db)
    history = []
    for row in db.execute("SELECT * FROM drafts WHERE internship_id=? ORDER BY id DESC", (id,)):
        draft = llm.Draft(text=row["text"], source_facts=json.loads(row["source_facts"]))
        history.append(dict(row) | draft.model_dump() | llm.warnings_for(draft, row["kind"]))
    return history


@router.get("/internships/{id}/analysis")
def cached_analysis(id: Id, db: Database):
    cached = db.execute("""
        SELECT analysis, analysis_provider, analysis_model, analyzed_at
        FROM internships WHERE id=? AND analysis IS NOT NULL
    """, (id,)).fetchone()
    if cached:
        return json.loads(cached["analysis"]) | {
            "provider": cached["analysis_provider"], "model": cached["analysis_model"],
            "analyzed_at": cached["analyzed_at"], "cached": True}

    detail(id, db)
    return None


@router.post("/internships/{id}/analyze")
async def analyze(id: Id, db: Database, selected: Selection, item: AnalyzeRequest | None = None):
    job = detail(id, db)
    if not (item and item.force):
        cached = cached_analysis(id, db)
        if cached:
            return cached

    result, provider, reason = await llm.run(selected, job)
    stamp = now().isoformat()
    meta = provenance(provider, reason)
    payload = result.model_dump() | {"fallback": meta["fallback"], "reason": reason}
    db.execute("""
        UPDATE internships SET analysis=?, analysis_provider=?, analysis_model=?, analyzed_at=?
        WHERE id=?
    """, (json.dumps(payload), provider.name, provider.model, stamp, id))
    return payload | meta | {"cached": False, "analyzed_at": stamp}


@router.post("/internships/{id}/draft", status_code=201)
async def draft(id: Id, item: DraftRequest, db: Database, selected: Selection):
    result, provider, reason = await llm.run(selected, detail(id, db), item.kind)
    row = db.execute("""
        INSERT INTO drafts (internship_id, kind, text, source_facts, provider, model)
        VALUES (?, ?, ?, ?, ?, ?) RETURNING id, kind, created_at
    """, (id, item.kind, result.text, json.dumps(result.source_facts),
          provider.name, provider.model)).fetchone()
    return (dict(row) | result.model_dump() | provenance(provider, reason)
            | llm.warnings_for(result, item.kind))


class ImportRequest(Listing):
    title: str = ""
    company: str = ""


@router.post("/internships/import")
async def import_listing(item: ImportRequest, db: Database):
    try:
        job, source, status = await imports.prepare(item.model_dump(exclude_unset=True))
    except imports.UnsafeURL as exc:
        raise HTTPException(422, "Only public HTTP(S) destinations are allowed") from exc
    except ValueError as exc:
        raise HTTPException(503, "Invalid discovery settings") from exc
    idx, created = discover.Listings(db).save(job, source, discover.stamp())
    return dict(listing=detail(idx, db), extraction_status=status, source=source, duplicate=not created)


@router.post("/discover")
def discovery(db: Database):
    try:
        return discover.run(db, discover.configured())
    except ValueError as exc:
        raise HTTPException(503, "Invalid discovery settings") from exc


@router.get("/discover/status")
def discovery_status(db: Database):
    row = db.execute("SELECT * FROM discovery_runs ORDER BY id DESC LIMIT 1").fetchone()
    last = None if row is None else dict(started_at=row["started_at"], finished_at=row["finished_at"],
                                         sources=json.loads(row["sources"]), totals=json.loads(row["totals"]))
    return dict(last_run=last, configured_sources=len(discover.configured()))


@router.get("/vault")
def get_vault(db: Database):
    return vault.summary(db)


@router.put("/vault")
def save_vault(item: vault.Answers, db: Database):
    db.execute("INSERT OR REPLACE INTO answer_vault VALUES(1, ?)", (item.model_dump_json(),))
    return vault.summary(db)


@router.delete("/vault")
def clear_vault(db: Database):
    db.execute("DELETE FROM answer_vault")
    vault.resume_path(db).unlink(missing_ok=True)
    return vault.summary(db)


@router.put("/vault/resume")
async def upload_resume(request: Request, db: Database):
    await vault.upload(request, db)
    return vault.summary(db)


@router.post("/internships/{id}/apply", status_code=201)
async def begin_apply(id: Id, db: Database):
    job = detail(id, db)
    if job["source"] in {"manual_linkedin", "manual_indeed"}:
        raise HTTPException(403, "LinkedIn and Indeed are recommendation-only")
    letter = db.execute("""SELECT text FROM drafts WHERE internship_id=? AND kind='cover_letter'
                          ORDER BY id DESC LIMIT 1""", (id,)).fetchone()
    resume = vault.resume_path(db)
    return assistant.start(app, job, vault.read(db),
                           resume.read_bytes() if resume.is_file() and not resume.is_symlink() else None,
                           letter[0] if letter else "")


@router.get("/apply")
async def current_apply():
    session = app.state.assistant
    return session.info if session else None


def get_apply(session_id):
    session = app.state.assistant
    if not session or session.info["id"] != session_id:
        raise HTTPException(404, "Session not found")
    return session


@router.get("/apply/{session_id}/screenshot")
async def screenshot(session_id: str):
    picture = get_apply(session_id).picture
    if not picture:
        raise HTTPException(404, "Screenshot unavailable")
    return Response(picture, media_type="image/png")


@router.post("/apply/{session_id}/{action}")
async def finish_apply(session_id: str, action: Literal["mark", "discard"]):
    session = get_apply(session_id)
    status = session.info["status"]
    if status != "ready_for_review" and not (action == "discard" and status == "filling"):
        raise HTTPException(409, "Session is not active")
    if status == "filling":
        session.task.cancel()
    session.finish("submitted_by_user" if action == "mark" else "discarded")
    await session.close()
    return session.info


app.include_router(router)
