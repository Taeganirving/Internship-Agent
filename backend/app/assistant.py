"""One headed browser per single-worker dashboard. Review data lives in memory."""
import asyncio
import logging
import re
import secrets
import socket
from contextlib import AsyncExitStack, closing, suppress
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit

from fastapi import HTTPException
from pydantic import HttpUrl, ValidationError

from . import filler, imports, policy
from .security import audit
from .database import get_connection

SETUP = ("On the PC, run python -m pip install -r requirements.txt and "
         "playwright install chromium, then restart the dashboard in a desktop session.")
WATCH_SECONDS = 1800
CONFIRM = re.compile(r"\b(?:thank you for (?:your application|applying)|"
                     r"(?:your )?application (?:has been |was )?(?:successfully )?(?:submitted|received)|"
                     r"we(?:'ve| have) received your application)\b", re.I)


def destination(url):
    try:
        parsed = HttpUrl(url)
    except ValidationError:
        raise HTTPException(422, "Use a public application URL") from None
    host = parsed.host.strip("[]").rstrip(".").lower()
    if policy.service(url):
        raise HTTPException(403, "Recommendation only. LinkedIn, Indeed and short links require manual handling.")
    if (parsed.scheme != "https" or parsed.port != 443 or "@" in urlsplit(url).netloc
            or parsed.username or parsed.password or "\\" in url or "." not in host
            or parsed.host.endswith(".") or re.fullmatch(r"[0-9.]+", host)
            or host.endswith((".local", ".internal", ".localhost"))):
        raise HTTPException(422, "Use a public HTTPS application URL without credentials")
    if policy.manual_host(host):
        raise HTTPException(403, "Employer requires manual entry. Open the listing manually.")
    parts = urlsplit(str(parsed))
    path = parts.path.rstrip("/")
    if host in {"jobs.lever.co", "jobs.eu.lever.co", "jobs.ashbyhq.com"} and path.count("/") == 2:
        path += "/application" if host == "jobs.ashbyhq.com" else "/apply"
        parts = parts._replace(path=path)
    return parts.geturl()


LOG = logging.getLogger(__name__)
ATS = {"jobs.lever.co", "jobs.eu.lever.co", "jobs.ashbyhq.com",
       "boards.greenhouse.io", "job-boards.greenhouse.io"}
MESSAGES = {
    "manual_only": "Employer prohibits automation. Open the listing manually.",
    "setup_failed": "Chromium could not start. Check the desktop session and browser setup.",
    "navigation_failed": "Could not load the application. Check the listing link and connection.",
    "navigation_blocked": "Navigation blocked. Open the listing manually. LinkedIn, Indeed and short links are recommendation-only.",
    "untrusted_redirect": "Unexpected destination. Verify the listing and use a trusted direct form link.",
    "no_form_found": "No usable fields found. Try the direct application link. Embedded or custom forms may need manual entry.",
    "fill_failed": "Could not fill the application. Check the form manually.",
    "review_failed": "Could not monitor the browser for review. Check the application manually.",
    "navigation_timeout": "The application page took too long to load.",
    "fill_timeout": "Filling took too long. Check the form manually.",
    "review_timeout": "The 30-minute review period ended. Check your submission before retrying.",
    "captcha_detected": "CAPTCHA detected. Filling stopped. Complete the form manually.",
    "screenshot_failed": "Screenshot unavailable. Review the open Chromium window.",
}


def check_target(initial, target):
    destination(target)
    source, final = urlsplit(str(HttpUrl(initial))), urlsplit(str(HttpUrl(target)))
    if source[:2] != final[:2] and not (
            final.scheme == "https" and final.hostname in ATS and final.port in (None, 443)):
        raise UnexpectedDestination


class UnexpectedDestination(Exception):
    pass


def is_timeout(error):
    return isinstance(error, TimeoutError) or type(error).__name__ == "TimeoutError"


async def guard_route(route, initial=None, session=None):
    # Intercept each document redirect before Chromium follows it.
    request = route.request
    main = False
    blocked_embed = False
    code = "navigation_blocked"
    try:
        navigation = request.is_navigation_request()
        main = navigation and initial is not None
        if main:
            main = request.frame.parent_frame is None
        blocked_embed = navigation and bool(policy.service(request.url))
        if navigation and initial:
            check_target(initial, request.url)
        parsed = HttpUrl(request.url)
        destination(request.url)
        if session and session.info["status"] == "filling" and request.method not in ("GET", "HEAD"):
            raise ValueError
        results = await asyncio.get_running_loop().getaddrinfo(
            parsed.host.strip("[]"), parsed.port, type=socket.SOCK_STREAM)
        if not results or not all(imports.public_address(r[4][0]) for r in results):
            raise ValueError
        code = "navigation_failed"
        # Never delegate redirects to Chromium. A routed request can otherwise
        # continue through later hops without another interception.
        response = await route.fetch(max_redirects=0, timeout=15000)
        if 300 <= response.status < 400 and response.headers.get("location"):
            code = "navigation_blocked"
            target = urljoin(request.url, response.headers["location"])
            blocked_embed = navigation and bool(policy.service(target))
            if not main or not session or session.stage != "navigation":
                raise ValueError
            check_target(initial, target)
            session.redirect = destination(target)
            await route.fulfill(status=200, body="", content_type="text/html")
            return
        await route.fulfill(response=response)
    except Exception as error:
        if (main or blocked_embed) and session and session.info["status"] == "filling":
            if isinstance(error, UnexpectedDestination):
                code = "untrusted_redirect"
            elif is_timeout(error):
                code = "navigation_timeout"
            session.blocked = code
        with suppress(Exception):
            await route.abort()


def record(job_id):
    instant = datetime.now(timezone.utc)
    with closing(get_connection()) as db, db:
        # Reapplication uses the same record and never resets later stages.
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT status,date_applied FROM applications WHERE internship_id=?",
                         (job_id,)).fetchone()
        today = instant.date()
        if row:
            if row["status"] not in ("saved", "applied"):
                return
            if row["status"] == "applied":
                with suppress(ValueError, TypeError):
                    if datetime.fromisoformat(row["date_applied"]).date() <= today:
                        return
        db.execute("""INSERT INTO applications(internship_id,status,date_applied,updated_at)
            VALUES(?,'applied',?,?) ON CONFLICT(internship_id) DO UPDATE SET
            status='applied',date_applied=excluded.date_applied,updated_at=excluded.updated_at""",
            (job_id, today.isoformat(), instant.isoformat()))


async def confirmed(page):
    text = await page.locator("body").inner_text(timeout=2000)
    path = urlsplit(page.url).path.rstrip("/").lower()
    return bool(CONFIRM.search(text) or re.search(r"/(thank-?you|application-(submitted|received))$", path))


class Session:
    def __init__(self, job):
        self.info = dict(id=secrets.token_hex(16), internship_id=job["id"],
                         title=job["title"], company=job["company"], status="filling")
        self.pending_close = None
        self.values = []
        self.picture = None
        self.info["screenshot_available"] = False
        self.owner = None
        self.redirect = None
        self.blocked = None
        self.stage = "setup"
        self.task = None
        self.stop = asyncio.Event()

    def diagnose(self, code, error=None, status=None):
        message = MESSAGES.get(code)
        if status is not None:
            self.info["http_status"] = status
            message = f"Application returned HTTP {status}. " + (
                "Access may be restricted by bot protection or rate limits. Try manually later."
                if status in (403, 429) else "Check the listing link.")
        self.info.update(code=code, message=message)
        LOG.warning("Apply stage=%s code=%s http=%s exception=%s",
                    self.stage, code, status, type(error).__name__ if error else None)

    def finish(self, status):
        if status == "submitted_by_user":
            record(self.info["internship_id"])
            audit("apply_marked")
        elif status == "discarded":
            audit("apply_discarded")
        self.info.update(status=status, screenshot_available=False)
        for key in ("message", "code"):
            self.info.pop(key, None)
        self.stop.set()
        self.values = []
        self.picture = None
        self.info.pop("entered", None)
        self.info.pop("unanswered", None)

    async def close(self):
        self.stop.set()
        if self.pending_close:
            browser, driver_stack = self.pending_close
            try:
                await browser.close()
                await driver_stack.aclose()
            except Exception:
                return
            self.pending_close = None
        if self.task and not self.task.done():
            if self.info["status"] == "filling":
                self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task

    async def review(self, page, answers, resume, letter):
        self.stage = "fill"
        async with asyncio.timeout(90):
            result = await filler.fill(page, answers, resume, letter, blocked=lambda: self.blocked)
        usable = result.pop("usable", bool(result["entered"] or result["unanswered"]))
        if self.blocked or not (result["captcha"] or usable):
            self.finish("failed")
            self.diagnose(self.blocked or "no_form_found")
            return
        self.stage = "review"
        if result["captcha"]:
            self.diagnose("captcha_detected")
        try:
            if self.owner != "local":
                self.picture = await page.screenshot(full_page=True, timeout=10000)
        except Exception as error:
            self.diagnose("screenshot_failed", error)
            if result["captcha"]:
                self.info.update(code="captcha_detected", message=MESSAGES["captcha_detected"] +
                                 " " + MESSAGES["screenshot_failed"])
        self.info["screenshot_available"] = bool(self.picture)
        previous = await confirmed(page)
        self.values = [entry.pop("value") for entry in result["entered"]]
        # Arbitrary page labels can echo values just entered by the browser.
        result["unanswered"] = [filler.review_label(label, i) for i, label in enumerate(result["unanswered"], 1)]
        self.info.update(result, status="ready_for_review")
        self.stage = "watch"
        async with asyncio.timeout(WATCH_SECONDS):
            while not self.stop.is_set():
                try:
                    await asyncio.wait_for(self.stop.wait(), 2)
                    return
                except TimeoutError:
                    pass
                if page.is_closed():
                    self.finish("closed")
                    return
                try:
                    current = await confirmed(page)
                except Exception:
                    continue  # Navigation in progress.
                if self.stop.is_set():
                    return
                if current and not previous:
                    self.finish("submitted_by_user")
                    return
                previous = current

    async def run(self, factory, url, answers, resume, letter):
        try:
            async with AsyncExitStack() as stack:
                driver = await stack.enter_async_context(factory())
                browser = await driver.chromium.launch(headless=False, timeout=20000)
                try:
                    context = await browser.new_context(service_workers="block")

                    async def intercept(route):
                        await guard_route(route, url, self)

                    await context.route("**/*", intercept)

                    async def block_socket(ws):
                        await ws.close()

                    await context.route_web_socket("**/*", block_socket)
                    page = await context.new_page()
                    page.set_default_timeout(2000)
                    self.stage = "navigation"
                    next_url = url
                    async with asyncio.timeout(35):
                        for _ in range(6):
                            self.redirect = None
                            response = await page.goto(next_url, wait_until="domcontentloaded", timeout=30000)
                            if not self.redirect:
                                break
                            next_url = self.redirect
                        else:
                            raise UnexpectedDestination
                    if self.blocked or not response:
                        raise ValueError
                    if not response.ok:
                        self.finish("failed")
                        self.diagnose("http_error", status=response.status)
                        return
                    with suppress(Exception):
                        await page.wait_for_selector("input:not([type=hidden]),textarea,select",
                                                     state="attached", timeout=5000)
                    check_target(url, page.url)
                    if self.blocked:
                        raise ValueError
                    if policy.PROHIBITION.search(await page.locator("body").inner_text(timeout=2000)):
                        self.blocked = "manual_only"
                        raise ValueError
                    await self.review(page, answers, resume, letter)
                finally:
                    try:
                        await browser.close()
                    except Exception:
                        # Keep the driver connected for another close attempt.
                        self.pending_close = (browser, stack.pop_all())
                        raise
        except Exception as error:
            if not self.stop.is_set():
                code = "review_failed" if self.stage == "watch" else self.stage + "_failed"
                if isinstance(error, UnexpectedDestination):
                    code = "untrusted_redirect"
                elif isinstance(error, HTTPException) and self.stage == "navigation":
                    code = "navigation_blocked"
                elif is_timeout(error):
                    code = {"navigation": "navigation_timeout", "fill": "fill_timeout",
                            "watch": "review_timeout"}.get(self.stage, code)
                code = self.blocked or code
                self.finish("timed_out" if code.endswith("_timeout") else "failed")
                self.diagnose(code, error)


def start(app, job, answers, resume, letter, owner, categories):
    url = destination(job["url"])
    active = app.state.assistant
    if active and (active.pending_close or not active.task.done()):
        raise HTTPException(409, "Finish or discard the current Apply session first")
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        raise HTTPException(503, SETUP) from None
    audit("apply_start", domain=urlsplit(url).hostname, categories=categories)
    session = Session(job)
    session.owner = owner
    app.state.assistant = session
    session.task = asyncio.create_task(session.run(async_playwright, url, answers, resume, letter))
    return session.info.copy()
