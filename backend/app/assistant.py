"""One headed browser per single-worker dashboard. Review data lives in memory."""
import asyncio
import re
import secrets
import socket
from contextlib import closing, suppress
from datetime import datetime, timezone
from urllib.parse import urlsplit

from fastapi import HTTPException
from pydantic import HttpUrl, ValidationError

from . import filler, imports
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
    if ({"linkedin", "indeed"} & set(host.split(".")) or host in {"lnkd.in", "indeedjobs.com"}
            or host.endswith((".lnkd.in", ".indeedjobs.com"))):
        raise HTTPException(403, "LinkedIn and Indeed are recommendation-only")
    if parsed.username or parsed.password or host.endswith((".local", ".internal", "localhost")):
        raise HTTPException(422, "Use a public application URL")
    parts = urlsplit(str(parsed))
    path = parts.path.rstrip("/")
    if host in {"jobs.lever.co", "jobs.eu.lever.co", "jobs.ashbyhq.com"} and path.count("/") == 2:
        path += "/application" if host == "jobs.ashbyhq.com" else "/apply"
        parts = parts._replace(path=path)
    return parts.geturl()


async def guard_route(route):
    # Intercept each document redirect before Chromium follows it.
    request = route.request
    try:
        parsed = HttpUrl(request.url)
        destination(request.url)
        results = await asyncio.get_running_loop().getaddrinfo(
            parsed.host.strip("[]"), parsed.port, type=socket.SOCK_STREAM)
        if not results or not all(imports.public_address(r[4][0]) for r in results):
            raise ValueError
        if request.is_navigation_request() and request.method == "GET":
            response = await route.fetch(max_redirects=0, timeout=15000)
            await route.fulfill(response=response)
        else:
            await route.continue_()
    except Exception:
        with suppress(Exception):
            await route.abort()


def record(job_id):
    instant = datetime.now(timezone.utc)
    with closing(get_connection()) as db, db:
        db.execute("""INSERT INTO applications(internship_id,status,date_applied,updated_at)
            VALUES(?,'applied',?,?) ON CONFLICT(internship_id) DO UPDATE SET
            status='applied',date_applied=excluded.date_applied,updated_at=excluded.updated_at""",
            (job_id, instant.date().isoformat(), instant.isoformat()))


async def confirmed(page):
    text = await page.locator("body").inner_text(timeout=2000)
    path = urlsplit(page.url).path.rstrip("/").lower()
    return bool(CONFIRM.search(text) or re.search(r"/(thank-?you|application-(submitted|received))$", path))


class Session:
    def __init__(self, job):
        self.info = dict(id=secrets.token_hex(16), internship_id=job["id"],
                         title=job["title"], company=job["company"], status="filling")
        self.picture = None
        self.task = None
        self.stop = asyncio.Event()

    def finish(self, status):
        if status == "submitted_by_user":
            record(self.info["internship_id"])
        self.info["status"] = status
        self.stop.set()
        self.picture = None
        self.info.pop("entered", None)
        self.info.pop("unanswered", None)

    async def close(self):
        self.stop.set()
        if self.task and not self.task.done():
            if self.info["status"] == "filling":
                self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task

    async def review(self, page, answers, resume, letter):
        async with asyncio.timeout(90):
            result = await filler.fill(page, answers, resume, letter)
        self.picture = await page.screenshot(full_page=True, timeout=10000)
        previous = await confirmed(page)
        self.info.update(result, status="ready_for_review")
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
        message = SETUP
        try:
            async with factory() as driver:
                browser = await driver.chromium.launch(headless=False, timeout=20000)
                message = "Could not fill this page. Check the application URL and browser on the PC."
                try:
                    context = await browser.new_context(service_workers="block")
                    await context.route("**/*", guard_route)
                    page = await context.new_page()
                    page.set_default_timeout(2000)
                    response = await page.goto(url, wait_until="domcontentloaded", timeout=30000)
                    if not response or not response.ok:
                        raise ValueError
                    with suppress(Exception):
                        await page.wait_for_selector("input:not([type=hidden]),textarea,select",
                                                     state="attached", timeout=5000)
                    if urlsplit(page.url)[:2] != urlsplit(url)[:2]:
                        raise ValueError
                    await self.review(page, answers, resume, letter)
                finally:
                    await browser.close()
        except TimeoutError:
            if not self.stop.is_set():
                self.finish("timed_out")
        except Exception:
            if not self.stop.is_set():
                self.finish("failed")
                self.info["message"] = message


def start(app, job, answers, resume, letter):
    url = destination(job["url"])
    active = app.state.assistant
    if active and not active.task.done():
        raise HTTPException(409, "Finish or discard the current Apply session first")
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        raise HTTPException(503, SETUP) from None
    session = Session(job)
    app.state.assistant = session
    session.task = asyncio.create_task(session.run(async_playwright, url, answers, resume, letter))
    return session.info.copy()
