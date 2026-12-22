import ast
import asyncio
import inspect
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from contextlib import closing
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch
from xml.etree import ElementTree

from backend.app import assistant, auth, database, filler, main, vault
from test_stage1 import IsolatedDatabase, JOB, client_for_test

PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n%%EOF\n"
HEADERS = {"Content-Type": "application/pdf", "Content-Disposition": 'attachment; filename="../../bad.pdf"'}
GREENHOUSE = """<form>
<label>First name *<input name="job_application[first_name]"/></label>
<input name="job_application[last_name]"/><input type="file" name="resume"/>
<label>Cover letter<textarea/></label><label>Why our company?<textarea name="email"/></label>
<input type="submit" name="email"/><button>Apply</button></form>"""
LEVER = """<form><input name="name"/><input name="urls[LinkedIn]"/>
<label>Are you legally authorized to work in the United States?
<select><option>Yes</option><option>No</option></select></label>
<label>Portfolio samples<input type="file"/></label><input type="image" name="resume"/></form>"""
ASHBY = """<form><input name="_systemfield_email" aria-label="Email"/>
<input type="radio" name="sponsorship_needed" value="Yes"/>
<input type="radio" name="sponsorship_needed" value="No"/>
<input type="checkbox" name="consent"/><input name="unknown"/></form>"""


class Control:
    def __init__(self, el, label):
        self.data = dict(type=el.get("type", {"select": "select-one", "textarea": "textarea"}.get(el.tag, "text")),
                         name=el.get("name", ""), label=el.get("aria-label", label),
                         option=el.get("value", ""), disabled=False, options=[o.text for o in el])
        self.value = None

    async def evaluate(self, script):
        if script == filler.META:
            return self.data
        assert self.data["type"] == "radio"
        self.value = True

    async def is_visible(self):
        return True

    async def fill(self, value):
        self.value = value

    async def select_option(self, index):
        self.value = self.data["options"][index]

    async def set_input_files(self, file):
        self.value = file["buffer"]


class Page:
    captcha = False
    message = "Apply"
    url = JOB["url"]

    def __init__(self, html):
        self.controls = []
        root = ElementTree.fromstring(html)
        parents = {el: parent for parent in root.iter() for el in parent}
        for el in root.iter():
            if el.tag in ("input", "select", "textarea"):
                parent = parents[el]
                self.controls.append(Control(el, parent.text.strip() if parent.tag == "label" else ""))

    async def evaluate_handle(self, script):
        assert "preventDefault" in script and "submit" in script
        self.release = AsyncMock()
        return self.release

    async def query_selector_all(self, selector):
        return self.controls

    async def query_selector(self, selector):
        return self.captcha

    async def screenshot(self, **kwargs):
        return b"picture"

    def locator(self, selector):
        return self

    async def inner_text(self, **kwargs):
        return self.message

    def is_closed(self):
        return False


class Forms(unittest.IsolatedAsyncioTestCase):
    async def test_fixture_forms(self):
        answers = dict(first_name="Test", last_name="Person", linkedin_url="profile",
                       work_authorization="Yes", sponsorship_needed="No", email="test@example.org")
        for html, expected, missing in [
            (GREENHOUSE, ["Test", "Person", PDF, "latest", None, None], ["Why our company?"]),
            (LEVER, ["Test Person", "profile", "Yes", None, None], ["Portfolio samples"]),
            (ASHBY, ["test@example.org", None, True, None, None], ["consent", "unknown"]),
        ]:
            page = Page(html)
            result = await filler.fill(page, answers, PDF, "latest")
            self.assertEqual([el.value for el in page.controls], expected)
            self.assertEqual(result["unanswered"], missing)
            page.release.evaluate.assert_awaited_once()
            self.assertEqual(len(result["entered"]), sum(v is not None for v in expected))

    async def test_captcha(self):
        page = Page(GREENHOUSE)
        page.captcha = True
        result = await filler.fill(page, {"first_name": "Test"})
        self.assertTrue(result["captcha"])
        self.assertEqual(result["entered"], [])

    def test_direct_application_paths(self):
        self.assertEqual(assistant.destination("https://jobs.lever.co/org/id?src=board"),
                         "https://jobs.lever.co/org/id/apply?src=board")
        self.assertEqual(assistant.destination("https://jobs.ashbyhq.com/org/id/"),
                         "https://jobs.ashbyhq.com/org/id/application")
        self.assertEqual(assistant.destination(JOB["url"]), JOB["url"])

    async def test_no_guessing(self):
        page = Page("""<form><label>Work authorization<select><option>Yes, with restrictions</option>
                    </select></label><label>Why relocate?<textarea name="cover_letter"/></label>
                    <input type="button" name="email"/><input type="reset" name="email"/></form>""")
        result = await filler.fill(page, {"work_authorization": "Yes", "email": "sample"}, letter="draft")
        self.assertEqual(result["entered"], [])
        self.assertEqual(result["unanswered"], ["Work authorization", "Why relocate?"])

    @unittest.skipUnless(shutil.which("node"), "Node is optional for the event guard check")
    def test_native_guard_releases_for_human(self):
        script = "const window = new EventTarget(); const release = (" + filler.GUARD + ")();" + """
            const attempt = () => window.dispatchEvent(new Event('submit', {cancelable:true}));
            if (attempt()) throw Error('unguarded during filling');
            release();
            if (!attempt()) throw Error('manual review blocked');
        """
        subprocess.run(["node", "-e", script], check=True, timeout=10)

    def test_no_submission_actions(self):
        for module in (filler, assistant):
            source = inspect.getsource(module)
            tree = ast.parse(source)
            if module is filler:
                chooser = next(n for n in tree.body if getattr(n, "name", "") == "choose_option")
                clicks = [n for n in ast.walk(chooser) if isinstance(n, ast.Attribute) and n.attr == "click"]
                self.assertEqual([ast.unparse(n) for n in clicks], ["option.click"])
                clicks[0].attr = "allowed_option_selection"
            methods = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
            self.assertFalse(methods & {"click", "dblclick", "press", "keyboard", "mouse", "check",
                                        "tap", "submit", "requestSubmit", "dispatch_event", "set_checked"})
            self.assertNotRegex(ast.unparse(tree), r"\.(click|requestSubmit|submit)\s*\(")
        self.assertFalse(filler.SAFE & {"submit", "button", "reset", "image"})

    async def test_watch_timeout(self):
        session = assistant.Session(JOB | {"id": 1})
        page = Page(LEVER)
        page.message = "Thank you for applying"
        with patch.object(assistant, "WATCH_SECONDS", .01), self.assertRaises(TimeoutError):
            await session.review(page, {}, None, "")
        self.assertFalse(session.stop.is_set())


class Apply(IsolatedDatabase):
    def client(self):
        return self.enterContext(client_for_test(main.app))

    def test_auth(self):
        os.environ.update(APP_PASSWORD_HASH=auth.hash_password("test password"), APP_SESSION_SECRET="test")
        c = self.client()
        for method, path in [("GET", "/vault"), ("PUT", "/vault"), ("DELETE", "/vault"),
                             ("PUT", "/vault/resume"), ("POST", "/internships/1/apply"),
                             ("GET", "/apply"), ("GET", "/apply/x/screenshot"),
                             ("POST", "/apply/x/mark"), ("POST", "/apply/x/discard")]:
            self.assertEqual(c.request(method, path).status_code, 401)
        c.post("/login", data={"password": "test password"})
        self.assertEqual(c.put("/vault", json={}).status_code, 403)
        self.assertEqual(c.get("/vault").status_code, 200)

    def test_vault_and_pdf(self):
        c = self.client()
        initial = c.get("/vault").json()
        self.assertIs(initial["answers"]["gender"], True)
        self.assertEqual(c.post("/vault/reveal/gender").json()["value"], "Prefer not to say")
        for name in ("A", "B"):
            self.assertEqual(c.put("/vault", json={"first_name": name}).status_code, 200)
            self.assertIs(c.get("/vault").json()["answers"]["first_name"], True)
            self.assertEqual(c.post("/vault/reveal/first_name").json()["value"], name)
        self.assertEqual(c.put("/vault", json={"sponsorship_needed": "Maybe"}).status_code, 422)
        path = "/vault/resume"
        self.assertEqual(c.put(path, content=PDF).status_code, 415)
        self.assertEqual(c.put(path, content=b"not pdf", headers=HEADERS).status_code, 422)
        self.assertEqual(c.put(path, content=b"x" * (vault.LIMIT+1), headers=HEADERS).status_code, 413)
        self.assertTrue(c.put(path, content=PDF, headers=HEADERS).json()["resume"])
        target = self.path.with_name("test.db.resume.pdf")
        self.assertEqual(target.read_bytes(), PDF)
        self.assertEqual(c.delete("/vault").json(), initial)
        self.assertFalse(target.exists())

    def test_block_and_setup(self):
        c = self.client()
        for host in ("www.linkedin.com", "uk.indeed.com", "lnkd.in", "indeed.co.uk"):
            job = c.post("/internships", json=JOB | {"url": "https://" + host}).json()
            self.assertEqual(c.post(f"/internships/{job['id']}/apply").status_code, 403)
        job = c.post("/internships", json=JOB).json()
        with patch.dict(sys.modules, {"playwright.async_api": None}):
            path = f"/internships/{job['id']}/apply"
            challenge = c.post(path + "/preview", json={}).json()["challenge"]
            response = c.post(path, json={"trust_this_domain": challenge})
        self.assertEqual(response.status_code, 503)
        self.assertIn("playwright install chromium", response.text)

    def launch(self):
        c = self.client()
        if auth.mode() == "session":
            c.post("/login", data={"password": "test password"})
            c.headers.update({"X-Requested-With": "fetch"})
        c.post("/internships", json=JOB)
        c.post("/applications", json={"internship_id": 1})
        c.put("/vault", json={"first_name": "Test"})
        with closing(database.get_connection()) as db, db:
            for kind, text in [("cover_letter", "old"), ("cover_letter", "latest"), ("resume_bullets", "other")]:
                db.execute("""INSERT INTO drafts(internship_id,kind,text,source_facts,provider,model)
                              VALUES(1,?,?,'[]','rules','rules')""", (kind, text))
        latest = c.post("/internships/1/draft", json={"kind": "cover_letter"}).json()
        page = Page(GREENHOUSE)
        page.set_default_timeout = MagicMock()
        page.goto = AsyncMock(return_value=MagicMock(ok=True))
        page.wait_for_selector = AsyncMock()
        module = MagicMock()
        driver = module.async_playwright.return_value.__aenter__.return_value
        browser = AsyncMock()
        driver.chromium.launch = AsyncMock(return_value=browser)
        browser.new_context.return_value.new_page.return_value = page
        self.enterContext(patch.dict(sys.modules, {"playwright.async_api": module}))
        options = dict(categories=["contact", "cover_letter"], reviewed_draft_id=latest["id"])
        options["trust_this_domain"] = c.post("/internships/1/apply/preview", json=options).json()["challenge"]
        response = c.post("/internships/1/apply", json=options)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["status"], "filling")
        data = self.wait(c, "ready_for_review")
        self.assertNotIn("Test", str(data))
        self.assertNotIn(latest["text"], str(data))
        self.assertTrue(all("value" not in entry for entry in data["entered"]))
        path = "/apply/" + data["id"]
        self.assertEqual(c.post(path + "/reveal/0").json(), {"value": "Test", "expires_in": 30})
        self.assertEqual(c.post(path + "/reveal/1").json()["value"], latest["text"])
        driver.chromium.launch.assert_awaited_once_with(headless=False, timeout=20000)
        return c, page, browser, "/apply/" + data["id"]

    def wait(self, c, status):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            data = c.get("/apply").json()
            if data["status"] == status:
                return data
            time.sleep(.03)
        self.fail(data["status"])

    def private_review(self):
        os.environ.update(APP_PASSWORD_HASH=auth.hash_password("test password"), APP_SESSION_SECRET="test")
        c, _, browser, path = self.launch()
        session = main.app.state.assistant
        session.info.update(unanswered=["fake question"], warnings=["fake warning"])
        review = c.get("/apply").json()
        self.assertNotIn("value", review["entered"][0])
        self.assertEqual(c.post(path + "/reveal/0").json()["value"], "Test")
        self.assertEqual(review["unanswered"], ["fake question"])
        self.assertEqual(review["warnings"], ["fake warning"])
        self.assertEqual(c.get(path + "/screenshot").content, b"picture")
        self.assertTrue(c.put("/vault/resume", content=PDF, headers=HEADERS).json()["resume"])
        return c, browser, path, session

    def assert_review_gone(self, c, path, session):
        self.assertIsNone(c.get("/apply").json())
        screenshot = c.get(path + "/screenshot")
        self.assertEqual(screenshot.status_code, 404)
        self.assertNotIn(b"picture", screenshot.content)
        self.assertEqual(c.post(path + "/mark").status_code, 404)
        self.assertEqual(session.info, {})
        self.assertEqual(session.values, [])
        self.assertIsNone(session.picture)
        self.assertIsNone(session.task)

    def test_delete_review(self):
        c, browser, path, session = self.private_review()
        response = c.delete("/vault")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["resume"])
        self.assertFalse(response.json()["answers"]["first_name"])
        browser.close.assert_awaited_once()
        self.assert_review_gone(c, path, session)
        self.assertIsNone(main.app.state.pending_delete)

    def test_delete_close_failure(self):
        c, browser, path, session = self.private_review()
        browser.close.side_effect = RuntimeError("private")
        for attempt in (1, 2):
            response = c.delete("/vault")
            self.assertEqual(response.status_code, 503)
            self.assertNotIn("private", response.text)
            self.assertIn("retry vault deletion", response.text)
            self.assertEqual(browser.close.await_count, attempt)
            self.assert_review_gone(c, path, session)
            self.assertEqual(c.post("/internships/1/apply").status_code, 409)
            retained = c.get("/vault").json()
            self.assertIs(retained["answers"]["first_name"], True)
            self.assertEqual(c.post("/vault/reveal/first_name").json()["value"], "Test")
            self.assertTrue(retained["resume"])

        browser.close.side_effect = None
        self.assertEqual(c.delete("/vault").status_code, 200)
        self.assertEqual(browser.close.await_count, 3)
        self.assertIsNone(session.pending_close)
        self.assertIsNone(main.app.state.pending_delete)
        self.assert_review_gone(c, path, session)
        cleared = c.get("/vault").json()
        self.assertFalse(cleared["answers"]["first_name"])
        self.assertFalse(cleared["resume"])

    def test_apply_audit(self):
        with self.assertLogs("seattle.audit", "INFO") as logs:
            c, _, _, path = self.launch()
            self.assertEqual(c.post(path + "/discard").status_code, 200)
        events = [json.loads(r.getMessage()) for r in logs.records]
        start, = [e for e in events if e["event"] == "apply_start"]
        self.assertEqual(start["domain"], "example.org")
        self.assertIn("contact", start["categories"])
        self.assertIn("cover_letter", start["categories"])
        self.assertEqual(events[-1]["event"], "apply_discarded")
        for private in ("Test", "latest", "picture", JOB["url"], path.split("/")[-1]):
            self.assertNotIn(private, str(events))

    def test_discard(self):
        c, page, browser, path = self.launch()
        self.assertEqual(c.post("/internships/1/apply").status_code, 409)
        # Explicit development without login must never capture or serve a PNG.
        self.assertFalse(c.get("/apply").json()["screenshot_available"])
        self.assertEqual(c.get(path + "/screenshot").status_code, 404)
        self.assertEqual(c.post(path + "/discard").json()["status"], "discarded")
        browser.close.assert_awaited_once()
        self.assertEqual(c.get(path + "/screenshot").status_code, 404)
        self.assertEqual(c.post(path + "/reveal/0").status_code, 404)
        self.assertEqual(c.post(path + "/mark").status_code, 409)
        self.assertEqual(c.get("/applications").json()[0]["stage"], "saved")

    def test_session_timeout(self):
        with patch.object(assistant, "WATCH_SECONDS", .25):
            c, _, browser, path = self.launch()
            self.assertEqual(self.wait(c, "timed_out")["code"], "review_timeout")
            browser.close.assert_awaited_once()
            self.assertEqual(c.get("/applications").json()[0]["stage"], "saved")

    def test_manual_mark(self):
        c, _, browser, path = self.launch()
        self.assertEqual(c.post(path + "/mark").json()["status"], "submitted_by_user")
        browser.close.assert_awaited_once()
        self.assertEqual(c.get("/applications").json()[0]["stage"], "applied")

    def test_confirmation(self):
        c, page, browser, path = self.launch()
        page.message = "Thank you for applying!"
        self.wait(c, "submitted_by_user")
        record, = c.get("/applications").json()
        self.assertEqual(record["date_applied"], datetime.now(timezone.utc).date().isoformat())
        self.assertEqual(record["stage"], "applied")


class Diagnostics(unittest.IsolatedAsyncioTestCase):
    async def exercise(self, code, *, html=GREENHOUSE, target=JOB["url"], status=200,
                       failure=None, captcha=False, timeout=False, message="Apply"):
        page = Page(html)
        page.message = message
        page.url = target
        page.captcha = captcha
        page.set_default_timeout = MagicMock()
        page.wait_for_selector = AsyncMock()
        page.goto = AsyncMock(return_value=MagicMock(ok=status == 200, status=status))
        factory = MagicMock()
        driver = factory.return_value.__aenter__.return_value
        browser = AsyncMock()
        driver.chromium.launch = AsyncMock(return_value=browser)
        browser.new_context.return_value.new_page.return_value = page
        url = JOB["url"] + "/private-path?private-query"
        secrets = [url, "private-path", "private-query", "vault-secret", "resume-secret",
                   "letter-secret", "First name", "Why our company?"]
        if failure:
            error = (TimeoutError if timeout else RuntimeError)(" ".join(secrets))
            if failure == "setup":
                driver.chromium.launch.side_effect = error
            elif failure == "navigation":
                page.goto.side_effect = error
            else:
                setattr(page, failure, AsyncMock(side_effect=error))
        session = assistant.Session(JOB | {"id": 1})

        async def stop_after_review():
            while session.info["status"] == "filling":
                await asyncio.sleep(.001)
            session.stop.set()

        with self.assertLogs(assistant.LOG, level="WARNING") as logs:
            await asyncio.wait_for(asyncio.gather(stop_after_review(), session.run(
                factory, url, {"first_name": "vault-secret"}, b"resume-secret", "letter-secret")), 2)
        diagnostics = {k: v for k, v in session.info.items() if k not in ("entered", "unanswered")}
        self.assertNotIn(session.info["id"], str(logs.output))
        for secret in secrets:
            self.assertNotIn(secret, str(logs.output) + str(diagnostics))
        self.assertEqual(session.info["code"], code)
        self.assertTrue(session.info["message"])
        self.assertEqual(session.info["status"], "ready_for_review" if captcha or failure == "screenshot"
                         else "timed_out" if timeout else "failed")
        return session.info, page

    async def test_employer_terms_before_fill(self):
        _, page = await self.exercise("manual_only", message="We do not allow automated applications.")
        self.assertFalse(hasattr(page, "release"))
        self.assertTrue(all(el.value is None for el in page.controls))

    async def test_failures(self):
        await self.exercise("setup_failed", failure="setup")
        await self.exercise("navigation_failed", failure="navigation")
        for status in (403, 429, 500):
            info, _ = await self.exercise("http_error", status=status)
            self.assertEqual(info["http_status"], status)
            self.assertIn(str(status), info["message"])
        for html in ('<form/>', '<form><input type="submit"/></form>', '<iframe/>'):
            await self.exercise("no_form_found", html=html)
        await self.exercise("fill_failed", failure="evaluate_handle")
        await self.exercise("navigation_failed", failure="inner_text")
        await self.exercise("navigation_timeout", failure="navigation", timeout=True)
        await self.exercise("fill_timeout", failure="evaluate_handle", timeout=True)

    async def test_redirect_and_screenshot(self):
        for host in ("other.example.org", "jobs.lever.co.example.org"):
            _, page = await self.exercise("untrusted_redirect", target="https://" + host)
            self.assertFalse(hasattr(page, "release"))
        info, page = await self.exercise("screenshot_failed", target="https://jobs.lever.co/a/b/apply",
                                         failure="screenshot")
        self.assertFalse(info["screenshot_available"])
        self.assertEqual(page.controls[0].value, "vault-secret")
        info, page = await self.exercise("captcha_detected", captcha=True)
        self.assertTrue(info["captcha"])
        self.assertEqual(info["entered"], [])

    async def test_guard_blocks_private_dns(self):
        route = MagicMock()
        route.request.url = "https://jobs.lever.co/a/b/apply"
        route.request.frame.parent_frame = None
        route.request.method = "GET"
        route.abort = AsyncMock()
        session = assistant.Session(JOB | {"id": 1})
        with patch.object(asyncio.get_running_loop(), "getaddrinfo",
                          AsyncMock(return_value=[(0, 0, 0, "", ("127.0.0.1", 443))])):
            await assistant.guard_route(route, JOB["url"], session)
        route.abort.assert_awaited_once()
        route.fetch.assert_not_called()
        self.assertEqual(session.blocked, "navigation_blocked")

    async def test_redirect_location_guard(self):
        for host, expected in (("linkedin.com", "navigation_blocked"),
                               ("uk.indeed.com", "navigation_blocked"),
                               ("other.example.org", "untrusted_redirect"),
                               ("jobs.ashbyhq.com", None)):
            route = MagicMock()
            route.request.url = JOB["url"]
            route.request.frame.parent_frame = None
            route.request.method = "GET"
            route.fetch = AsyncMock(return_value=MagicMock(
                status=302, headers={"location": f"https://{host}/form"}))
            route.abort = AsyncMock()
            route.fulfill = AsyncMock()
            session = assistant.Session(JOB | {"id": 1})
            session.stage = "navigation"
            with patch.object(asyncio.get_running_loop(), "getaddrinfo",
                              AsyncMock(return_value=[(0, 0, 0, "", ("8.8.8.8", 443))])):
                await assistant.guard_route(route, JOB["url"], session)
            self.assertEqual(session.blocked, expected)
            route.fetch.assert_awaited_once_with(max_redirects=0, timeout=15000)
            if expected:
                route.abort.assert_awaited_once()
                route.fulfill.assert_not_called()
            else:
                route.fulfill.assert_awaited_once()
