import hashlib
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import uuid
from itertools import islice
from contextlib import asynccontextmanager, closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path as FilePath
from urllib.parse import parse_qs, urlsplit
from typing import Annotated, Literal, get_args

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Path, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, PositiveInt, field_validator

from . import assistant, auth, discover, imports, llm, policy, vault
from .database import get_connection, initialize_database
from . import security
from .security import audit
from .profile import PROFILE
from .scoring import RuleScorer, Scorer, graduate_only


@asynccontextmanager
async def lifespan(app: FastAPI):
    if security.unsafe_config() or auth.mode() == "closed":
        audit("configuration_error")
    app.state.model_limit = security.ModelLimit()
    initialize_database()
    app.state.discovery = DiscoveryJob()
    app.state.assistant = None
    app.state.pending_delete = None
    app.state.deleting = False
    app.state.trust = None
    try:
        yield
    finally:
        if app.state.discovery.worker:
            await run_in_threadpool(app.state.discovery.worker.join)
        session = app.state.pending_delete or app.state.assistant
        if session:
            await session.close()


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
    current = int(auth.time.time())
    with closing(get_connection()) as db, db:
        return db.execute("UPDATE sessions SET expires=? WHERE digest=? AND expires>?",
                          (current + auth.IDLE, session_digest(token), current)).rowcount == 1


def start_session(previous):
    token = auth.sign_session()
    with closing(get_connection()) as db, db:
        current = int(auth.time.time())
        db.execute("DELETE FROM sessions WHERE expires <= ?", (current,))
        rotated = db.execute("DELETE FROM sessions WHERE digest=?", (session_digest(previous),)).rowcount
        db.execute("INSERT INTO sessions VALUES(?, ?)", (session_digest(token), current + auth.IDLE))
    if rotated:
        audit("session_revoked", status="rotation")
    return token


async def denial(request):
    path = request.scope["path"]
    if security.unsafe_config(request.scope.get("server")):
        return JSONResponse({"detail": "Unsafe host, proxy or cookie configuration"}, 503)
    error = security.browser_error(request)
    if error:
        return JSONResponse({"detail": error}, 403)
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
    try:
        response = await denial(request)
        path = request.scope["path"]
        if response is None and request.method in ("POST", "PUT", "PATCH", "DELETE") and path not in ("/login", "/vault/resume"):
            body = bytearray()
            async for chunk in request.stream():
                if len(body) + len(chunk) > 131072:
                    response = JSONResponse({"detail": "Request exceeds 128 KiB"}, 413)
                    break
                body.extend(chunk)
            # Starlette's cached request replays the bounded bytes to FastAPI.
            request._body = bytes(body)
        if response is None:
            response = await call_next(request)
    except sqlite3.OperationalError as exc:
        if (getattr(exc, "sqlite_errorcode", 0) & 255) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise
        response = JSONResponse({"detail": "Database busy. Retry shortly.", "retryable": True},
                                status_code=503, headers={"Retry-After": "2"})
    if response.status_code in (401, 403, 413, 429, 503):
        audit("configuration_error" if response.status_code == 503 else "security_denial",
              status=response.status_code)
    if request.scope["scheme"] == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=(), usb=(), display-capture=()"
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    )
    return response


@app.get("/")
def home():
    html = (ASSETS / "dashboard.html").read_text(encoding="utf-8")
    if auth.mode() == "local":
        html = re.sub('<span id="session-actions">.*?</span>', "<small>Local development</small>", html)
    return HTMLResponse(html)


@app.get("/static/{asset}")
def asset(asset: Literal["dashboard.js", "style.css"]):
    return FileResponse(ASSETS / asset)


@app.get("/health")
def health():
    try:
        with closing(get_connection()) as db:
            db.execute("SELECT id FROM internships LIMIT 1").fetchone()
    except Exception:
        return JSONResponse({"status": "unhealthy", "database": "unavailable"}, 503)
    return {"status": "healthy", "database": "initialized"}


def login_page(message="", status=200):
    content = (ASSETS / "login.html").read_text(encoding="utf-8").replace("<!--status-->", message)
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
        audit("login_lockout" if status == 429 else "login_failure")
        return login_page("Try again later." if status == 429 else "Login failed. Try again.", status)
    response = RedirectResponse("/", 303)
    response.set_cookie(auth.COOKIE, await run_in_threadpool(start_session, request.cookies.get(auth.COOKIE, "")), max_age=auth.TTL,
                        secure=auth.secure_cookie(), httponly=True, samesite="lax", path="/")
    await revoke_review(request)
    audit("login_success")
    return response


async def revoke_review(request, everywhere=False):
    session = app.state.assistant
    if session and (everywhere or session.owner == owner(request)) and not session.stop.is_set():
        if session.info["status"] == "filling":
            session.task.cancel()
        session.finish("discarded")
        await session.close()


@app.post("/logout-all")
@app.post("/logout")
async def logout(request: Request):
    token = request.cookies.get(auth.COOKIE, "")
    with closing(get_connection()) as db, db:
        everywhere = request.scope["path"] == "/logout-all"
        if everywhere:
            db.execute("DELETE FROM sessions")
        else:
            db.execute("DELETE FROM sessions WHERE digest=?", (session_digest(token),))
    await revoke_review(request, everywhere)
    audit("session_revoked", status="all" if everywhere else "current")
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
    title: str = Field(max_length=500)
    company: str = Field(max_length=500)
    location: str = Field("", max_length=500)
    description: str = Field("", max_length=20000)
    url: str = Field(max_length=2083)

    @field_validator("url")
    @classmethod
    def absolute_url(cls, value):
        if not re.fullmatch(r"https?://[^/\s?#\\]+[^\s\\]*", value, re.I):
            raise ValueError("Expected an absolute HTTP(S) URL")
        parsed = HttpUrl(value)
        if "@" in urlsplit(value).netloc or parsed.username or parsed.password:
            raise ValueError("Remove URL credentials")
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
              date_found, explanation, missing_skills, source, discovered_at, last_seen_at,
              misses>=2 AS possibly_closed, url_changed_at FROM internships"""


def decoded(raw, default):
    try:
        value = json.loads(raw)
        json.dumps(value, allow_nan=False)  # Reject non-finite values before response encoding.
        if isinstance(value, type(default)):
            return value
    except (ValueError, TypeError, RecursionError):
        pass
    return default


def listing(row):
    if row is None:
        raise HTTPException(404, "Listing not found")
    eligible = not graduate_only(row["title"] or "", row["description"] or "")
    recommendation = (row["source"] in {"manual_linkedin", "manual_indeed", "manual_shortener"}
                      or bool(policy.service(row["url"])))
    skills = decoded(row["missing_skills"], [])
    return dict(row) | {"url_warnings": imports.url_warnings(row["url"]),
                        "recommendation_only": recommendation,
                        "missing_skills": [v for v in skills if isinstance(v, str)],
                        "source": row["source"] or "manual",
                        "possibly_closed": bool(row["possibly_closed"]),
                        "eligible": eligible,
                        "ineligibility_reason": None if eligible else "graduate_degree"}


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


Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=2**31 - 1)]


@router.get("/internships")
def listings(db: Database, sort: Literal["match_score", "newest"] = "match_score",
             include_ineligible: bool = False, limit: Limit = 100, offset: Offset = 0):
    order = " ORDER BY match_score DESC, id DESC" if sort == "match_score" else " ORDER BY id DESC"
    query = LISTINGS + order
    if include_ineligible:
        return [listing(row) for row in db.execute(query + " LIMIT ? OFFSET ?", (limit, offset))]
    jobs = (listing(row) for row in db.execute(query))
    eligible = (job for job in jobs if job["eligible"] and not job["possibly_closed"])
    return list(islice(eligible, offset, offset + limit))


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
def applications(db: Database, limit: Limit = 100, offset: Offset = 0):
    return [dict(row) for row in db.execute(APPLICATIONS + " ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset))]


@router.get("/reminders")
def reminders(db: Database, limit: Limit = 100, offset: Offset = 0):
    cutoff = (now() - timedelta(days=7)).isoformat()
    return [dict(row) for row in db.execute(
        APPLICATIONS + " WHERE status='applied' AND julianday(updated_at)<=julianday(?) ORDER BY updated_at, id LIMIT ? OFFSET ?",
        (cutoff, limit, offset))]


@router.get("/objective")
def objective(db: Database):
    counts = dict.fromkeys(get_args(Stage), 0)
    total = 0
    for stage, count in db.execute("SELECT status, COUNT(*) FROM applications GROUP BY status"):
        total += count
        if stage in counts:
            counts[stage] = count
    fund = db.execute("SELECT saved_usd FROM move_fund WHERE id=1").fetchone()
    return {
        "graduation": PROFILE.graduation,
        "move_fund_saved_usd": fund[0] if fund else 0,
        "move_fund_target_usd": PROFILE.move_fund_target_usd,
        "target_date": PROFILE.target_date,
        "days_remaining": max(0, (PROFILE.target_date - now().date()).days),
        "counts_by_stage": counts,
        "total_applications": total,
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


def effective_selection(db: Database, configured: Annotated[tuple, Depends(selection)]):
    if db.execute("SELECT rules_only FROM ai_policy").fetchone()[0]:
        return llm.RulesProvider(), None
    return configured


Selection = Annotated[tuple, Depends(effective_selection)]
DAILY_REQUESTS = 50
DAILY_FORCED = 10


def reserve_gemini(db, force):
    # Commit before network I/O so failures consume quota and release the writer.
    day = now().date().isoformat()
    with db:
        db.execute("UPDATE ai_policy SET day=?, requests=0, forced=0 WHERE day<>?", (day, day))
        changed = db.execute("""
            UPDATE ai_policy SET requests=requests+1, forced=forced+?
            WHERE rules_only=0 AND requests<? AND (?=0 OR forced<?)
        """, (force, DAILY_REQUESTS, force, DAILY_FORCED)).rowcount
    if not changed:
        raise HTTPException(429, "Gemini disabled or daily limit reached. Use local rules.")


@router.put("/llm/rules", status_code=204)
def rules_only(db: Database, enabled: bool = True):
    db.execute("UPDATE ai_policy SET rules_only=?", (enabled,))



def provenance(provider, reason):
    return {"provider": provider.name, "model": provider.model,
            "fallback": reason not in (None, "below_threshold"), "reason": reason}


@router.get("/llm/status")
async def llm_status(selected: Selection, db: Database):
    provider, reason = selected
    return provenance(provider, reason) | await llm.status(provider, reason) | {
        "threshold": llm.threshold(),
        "rules_only": bool(db.execute("SELECT rules_only FROM ai_policy").fetchone()[0]),
    }


def listing_hash(job):
    fields = [job[k] for k in ("title", "company", "location", "description")]
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def draft_view(row, job):
    version = listing_hash(job)
    data = dict(row)
    data.update(stale=row["listing_hash"] != version,
                fallback=None if row["fallback"] is None else bool(row["fallback"]))
    try:
        draft = llm.Draft(text=row["text"], source_facts=decoded(row["source_facts"], []))
    except ValueError:
        return data | dict(source_facts=[], warnings=["Incomplete draft data"], flagged_skills=[], blocked=True)
    return data | draft.model_dump() | llm.warnings_for(draft, row["kind"], job)


@router.get("/internships/{id}/drafts")
def drafts(id: Id, db: Database, limit: Limit = 100, offset: Offset = 0):
    job = detail(id, db)
    history = []
    for row in db.execute("SELECT * FROM drafts WHERE internship_id=? ORDER BY id DESC LIMIT ? OFFSET ?", (id, limit, offset)):
        history.append(draft_view(row, job))
    return history


@router.get("/internships/{id}/analysis")
def cached_analysis(id: Id, db: Database):
    cached = db.execute("""
        SELECT analysis, analysis_provider, analysis_model, analyzed_at
        FROM internships WHERE id=? AND analysis IS NOT NULL
    """, (id,)).fetchone()
    if cached:
        data = decoded(cached["analysis"], {})
        fallback = data.pop("fallback", False)
        reason = data.pop("reason", None)
        try:
            analysis = llm.Analysis.model_validate(data)
        except ValueError:
            return None
        return analysis.model_dump() | {
            "fallback": bool(fallback), "reason": reason if isinstance(reason, str) else None,
            "provider": cached["analysis_provider"], "model": cached["analysis_model"],
            "analyzed_at": cached["analyzed_at"], "cached": True}

    detail(id, db)
    return None


@router.post("/internships/{id}/analyze")
async def analyze(id: Id, db: Database, selected: Selection, item: AnalyzeRequest | None = None):
    job = detail(id, db)
    if not (item and item.force):
        cached = cached_analysis(id, db)
        if cached and not cached.get("fallback", False):
            return cached

    app.state.model_limit.reserve()
    result, provider, reason = await llm.run(selected, job, reserve=lambda: reserve_gemini(db, bool(item and item.force)))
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
    job = detail(id, db)
    app.state.model_limit.reserve()
    result, provider, reason = await llm.run(selected, job, item.kind, reserve=lambda: reserve_gemini(db, False))
    row = db.execute("""
        INSERT INTO drafts (internship_id, kind, text, source_facts, provider, model,
                            listing_hash, fallback, reason)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING *
    """, (id, item.kind, result.text, json.dumps(result.source_facts), provider.name, provider.model,
          listing_hash(job), provenance(provider, reason)["fallback"], reason)).fetchone()
    return draft_view(row, detail(id, db))


class ImportRequest(Listing):
    @field_validator("url")
    @classmethod
    def https_only(cls, value):
        if HttpUrl(value).scheme != "https":
            raise ValueError("Use HTTPS for imports")
        return value

    title: str = Field("", max_length=500)
    company: str = Field("", max_length=500)


@router.post("/internships/import")
async def import_listing(item: ImportRequest, db: Database):
    try:
        job, source, status = await imports.prepare(item.model_dump(exclude_unset=True))
    except imports.UnsafeURL as exc:
        raise HTTPException(422, "Only public HTTPS destinations are allowed") from exc
    except ValueError as exc:
        raise HTTPException(503, "Invalid discovery settings") from exc
    idx, created = discover.Listings(db).save(job, source, discover.stamp())
    return dict(listing=detail(idx, db), extraction_status=status, source=source, duplicate=not created)


class DiscoveryJob:
    """Single-process job. Published reports are never mutated by the worker."""
    def __init__(self):
        self.lock = threading.Lock()
        self.worker = None
        self.job = dict(state="idle")

    def snapshot(self):
        job = self.job.copy()
        if job["state"] == "running":
            job["elapsed_seconds"] = int(time.monotonic() - self.start_time)
        return job

    def start(self):
        with self.lock:
            if self.job["state"] == "running":
                return dict(started=False, job=self.snapshot())
            boards = discover.configured()
            try:
                discover.validate(boards)
            except ValueError as exc:
                raise HTTPException(503, "Invalid discovery settings") from exc
            started = discover.stamp()
            self.start_time = time.monotonic()
            self.job = dict(state="running", id=uuid.uuid4().hex, started_at=started,
                            finished_at=None, boards_completed=0, total_boards=len(boards),
                            current_board=boards[0]["company"], sources=[], totals=None, error=None)
            worker = threading.Thread(target=self.execute, args=(boards, started), name="discovery")
            try:
                worker.start()
            except RuntimeError as exc:
                self.job = dict(state="idle")
                raise HTTPException(503, "Could not start discovery") from exc
            self.worker = worker
            return dict(started=True, job=self.snapshot())

    def progress(self, current, reports, totals):
        counts = totals | dict(errors=sum(bool(r["error"]) for r in reports))
        with self.lock:
            self.job.update(current_board=current, boards_completed=len(reports),
                            sources=reports.copy(), totals=counts)

    def execute(self, boards, started):
        try:
            with closing(get_connection()) as db, db:
                summary = discover.run(db, boards, progress=self.progress, started=started)
            result = dict(state="completed", finished_at=summary["finished_at"], summary=summary)
        except Exception as exc:
            result = dict(state="failed", finished_at=discover.stamp(), error=type(exc).__name__)
        with self.lock:
            self.job.update(result, current_board=None, elapsed_seconds=int(time.monotonic() - self.start_time))


@router.post("/discover")
def discovery(request: Request):
    return request.app.state.discovery.start()


@router.get("/discover/status")
def discovery_status(request: Request, db: Database):
    discovery = request.app.state.discovery
    with discovery.lock:
        job = discovery.snapshot()
    row = db.execute("SELECT * FROM discovery_runs ORDER BY id DESC LIMIT 1").fetchone()
    last = None if row is None else dict(started_at=row["started_at"], finished_at=row["finished_at"],
                                         sources=decoded(row["sources"], []), totals=decoded(row["totals"], {}))
    metrics = ("fetched", "accepted", "new", "duplicate", "rejected", "errors")
    if last and (not all(isinstance(last["totals"].get(k), int) for k in metrics)
                 or not last["sources"] or not all(isinstance(v, dict) for v in last["sources"])):
        last.update(warning="Incomplete discovery report", sources=[], totals={})
    return dict(last_run=last, configured_sources=len(discover.configured()), job=job)


@router.get("/vault")
def get_vault(db: Database):
    return vault.summary(db)


@router.put("/vault")
def save_vault(item: vault.SaveAnswers, db: Database):
    vault.save(db, item)
    audit("vault_save")
    return vault.summary(db)


@router.delete("/vault")
async def clear_vault(db: Database):
    if app.state.deleting:
        raise HTTPException(409, "Vault deletion in progress")
    app.state.deleting = True
    try:
        app.state.trust = None
        session = app.state.pending_delete or app.state.assistant
        app.state.pending_delete = session
        app.state.assistant = None
        if session:
            try:
                await session.close()
                if session.pending_close:
                    raise RuntimeError
            except Exception:
                raise HTTPException(503, "Could not confirm browser closure. Vault retained. Close Chromium manually if open, then retry vault deletion.") from None
            finally:
                session.values.clear()
                session.picture = None
                session.info.clear()
                if session.task and session.task.done():
                    session.task = None
            app.state.pending_delete = None
        db.execute("DELETE FROM answer_vault")
        try:
            vault.resume_path(db).unlink(missing_ok=True)
        except OSError:
            raise HTTPException(503, "Resume deletion failed. Retry.") from None
        db.commit()
        audit("vault_delete")
        audit("resume_delete")
        return vault.summary(db)
    finally:
        app.state.deleting = False


@router.put("/vault/resume")
async def upload_resume(request: Request, db: Database):
    await vault.upload(request, db)
    audit("resume_upload")
    return vault.summary(db)


@router.post("/vault/reveal/{field}")
def reveal_vault(field: str, db: Database):
    if field not in vault.Answers.model_fields:
        raise HTTPException(404, "Unknown field")
    return dict(value=vault.read(db)[field], expires_in=30)


class ApplyOptions(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    categories: list[Literal["contact", "links", "education", "work_authorization",
                             "demographics", "resume", "cover_letter"]] = Field(default_factory=list, max_length=7)
    reviewed_draft_id: PositiveInt | None = None
    trust_this_domain: str | None = Field(None, max_length=100)


def apply_target(job):
    if job["recommendation_only"]:
        raise HTTPException(403, "Recommendation only. Open the listing manually.")
    url = assistant.destination(job["url"])
    if policy.PROHIBITION.search(job["description"] or ""):
        raise HTTPException(403, "Employer prohibits automation. Open the listing manually.")
    return url


def owner(request):
    return session_digest(request.cookies.get(auth.COOKIE, "")) if auth.mode() == "session" else "local"


@router.post("/internships/{id}/apply/preview")
async def preview_apply(id: Id, request: Request, db: Database, options: ApplyOptions):
    job = detail(id, db)
    url = apply_target(job)
    host = HttpUrl(url).host
    known = host in assistant.ATS
    domain = ".".join(host.split(".")[-2:]) if known else policy.registrable(host)
    challenge = None
    if not known:
        challenge = secrets.token_urlsafe()
        app.state.trust = (challenge, time.monotonic() + 120, owner(request), id, url,
                           job["company"], options.categories, options.reviewed_draft_id)
    return dict(scheme="https", host=host, registrable_domain=domain, company=job["company"],
                categories=options.categories, challenge=challenge, known_ats=known)


@router.post("/internships/{id}/apply", status_code=201)
async def begin_apply(id: Id, request: Request, db: Database, options: ApplyOptions = ApplyOptions()):
    if app.state.deleting:
        raise HTTPException(409, "Vault deletion in progress")
    if app.state.pending_delete:
        raise HTTPException(409, "Close Chromium manually if open, then retry vault deletion.")
    job = detail(id, db)
    url = apply_target(job)
    active = app.state.assistant
    if active and not active.task.done():
        raise HTTPException(409, "Finish or discard the current Apply session first")
    categories = options.categories
    if HttpUrl(url).host not in assistant.ATS:
        trust = app.state.trust
        if (not trust or trust[0] != options.trust_this_domain or time.monotonic() >= trust[1]
                or trust[2:] != (owner(request), id, url, job["company"], categories, options.reviewed_draft_id)):
            raise HTTPException(403, "Preview and trust this domain for this session first")
        app.state.trust = None
    letter = ""
    if "cover_letter" in categories:
        row = db.execute("""SELECT * FROM drafts WHERE internship_id=? AND kind='cover_letter'
                            ORDER BY id DESC LIMIT 1""", (id,)).fetchone()
        if (not row or row["id"] != options.reviewed_draft_id or row["listing_hash"] != listing_hash(job)
                or draft_view(row, job)["blocked"]):
            raise HTTPException(409, "Review a supported latest cover letter first")
        letter = row["text"]
    resume = None
    if "resume" in categories:
        path = vault.resume_path(db)
        if not path.is_file() or path.is_symlink():
            raise HTTPException(409, "Upload a resume first")
        resume = path.read_bytes()
    return assistant.start(app, job, vault.selected(db, categories), resume, letter, owner(request), categories)


@router.get("/apply")
async def current_apply(request: Request):
    session = app.state.assistant
    return session.info if session and session.owner == owner(request) else None


def get_apply(session_id, request):
    session = app.state.assistant
    if not session or session.info["id"] != session_id or session.owner != owner(request):
        raise HTTPException(404, "Session not found")
    return session


@router.post("/apply/{session_id}/reveal/{index}")
async def reveal_entry(session_id: str, index: int, request: Request):
    session = get_apply(session_id, request)
    if session.info["status"] != "ready_for_review" or not 0 <= index < len(session.values):
        raise HTTPException(404, "Entry unavailable")
    return dict(value=session.values[index], expires_in=30)


@router.get("/apply/{session_id}/screenshot")
async def screenshot(session_id: str, request: Request):
    session = get_apply(session_id, request)
    if auth.mode() != "session" or session.info["status"] != "ready_for_review" or not session.picture:
        raise HTTPException(404, "Screenshot unavailable")
    return Response(session.picture, media_type="image/png",
                    headers={"Cross-Origin-Resource-Policy": "same-origin"})


@router.post("/apply/{session_id}/{action}")
async def finish_apply(session_id: str, request: Request, action: Literal["mark", "discard"]):
    session = get_apply(session_id, request)
    status = session.info["status"]
    if status != "ready_for_review" and not (action == "discard" and status == "filling"):
        raise HTTPException(409, "Session is not active")
    if status == "filling":
        session.task.cancel()
    session.finish("submitted_by_user" if action == "mark" else "discarded")
    await session.close()
    return session.info


app.include_router(router)
