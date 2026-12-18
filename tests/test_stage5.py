import ast
import asyncio
import inspect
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
            methods = {n.attr for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Attribute)}
            self.assertFalse(methods & {"click", "dblclick", "press", "keyboard", "mouse", "check",
                                        "tap", "submit", "requestSubmit", "dispatch_event", "set_checked"})
            self.assertNotRegex(source, r"\.(click|requestSubmit|submit)\s*\(")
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
        self.assertEqual(initial["answers"]["gender"], "Prefer not to say")
        for name in ("A", "B"):
            self.assertEqual(c.put("/vault", json={"first_name": name}).status_code, 200)
            self.assertEqual(c.get("/vault").json()["answers"]["first_name"], name)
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
            response = c.post(f"/internships/{job['id']}/apply")
        self.assertEqual(response.status_code, 503)
        self.assertIn("playwright install chromium", response.text)

    def launch(self):
        c = self.client()
        c.post("/internships", json=JOB)
        c.post("/applications", json={"internship_id": 1})
        c.put("/vault", json={"first_name": "Test"})
        with closing(database.get_connection()) as db, db:
            for kind, text in [("cover_letter", "old"), ("cover_letter", "latest"), ("resume_bullets", "other")]:
                db.execute("""INSERT INTO drafts(internship_id,kind,text,source_facts,provider,model)
                              VALUES(1,?,?,'[]','rules','rules')""", (kind, text))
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
        response = c.post("/internships/1/apply")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["status"], "filling")
        data = self.wait(c, "ready_for_review")
        self.assertEqual(data["entered"][0]["value"], "Test")
        self.assertEqual(data["entered"][-1]["value"], "latest")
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

    def test_discard(self):
        c, page, browser, path = self.launch()
        self.assertEqual(c.post("/internships/1/apply").status_code, 409)
        self.assertEqual(c.get(path + "/screenshot").content, b"picture")
        self.assertEqual(c.post(path + "/discard").json()["status"], "discarded")
        browser.close.assert_awaited_once()
        self.assertEqual(c.get(path + "/screenshot").status_code, 404)
        self.assertEqual(c.post(path + "/mark").status_code, 409)
        self.assertEqual(c.get("/applications").json()[0]["stage"], "saved")

    def test_session_timeout(self):
        with patch.object(assistant, "WATCH_SECONDS", .25):
            c, _, browser, path = self.launch()
            self.wait(c, "timed_out")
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
