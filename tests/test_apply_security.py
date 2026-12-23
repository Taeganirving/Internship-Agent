"""Offline security pass B. Never start a browser or resolve a public host."""
import asyncio
import os
import shutil
import subprocess
import time
import unittest
from contextlib import closing
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
from fastapi import HTTPException

from backend.app import assistant, auth, database, filler, imports, main, vault
from test_stage1 import IsolatedDatabase, JOB, client_for_test
from test_stage5 import HEADERS, PDF, Page

ATS = JOB | {"url": "https://jobs.lever.co/team/id"}
BLOCKED = ["uk.linkedin.com", "lnkd.in", "x.lnkd.in", "ca.indeed.com", "indeed.co.uk",
           "indeedhi.re", "a.indeedjobs.com", "indeedjobs.co.uk", "bit.ly", "tinyurl.com",
           "safe.example.org/?next=https%3A%2F%2Fjobs.indeedjobs.net%2F",
           "safe.example.org/?url=https%253A%252F%252Flinkedin.com%252Fjobs"]
PATH = "/internships/1/apply"


class Consent(IsolatedDatabase):
    def setUp(self):
        super().setUp()
        self.c = self.enterContext(client_for_test(main.app))
        self.start = self.enterContext(patch.object(assistant, "start", return_value={}))

    def test_trust_scope_and_replay(self):
        job = JOB | {"url": "https://jobs.lever.co.careers.example.co.uk/apply"}
        self.c.post("/internships", json=job)
        self.c.post("/internships", json=JOB)
        options = dict(categories=["links"])
        self.assertEqual(self.c.post(PATH, json=options).status_code, 403)
        data = self.c.post(PATH + "/preview", json=options).json()
        self.assertFalse(data["known_ats"])
        self.assertEqual(data["registrable_domain"], "example.co.uk")
        self.assertEqual(data["host"], "jobs.lever.co.careers.example.co.uk")
        self.assertEqual((data["company"], data["scheme"], data["categories"]), ("Amazon", "https", ["links"]))
        options.update(trust_this_domain=data["challenge"])
        self.assertEqual(self.c.post(PATH, json=options | {"categories": ["resume"]}).status_code, 403)
        self.assertEqual(self.c.post("/internships/2/apply", json=options).status_code, 403)
        self.start.assert_not_called()
        self.assertEqual(self.c.post(PATH, json=options).status_code, 201)
        self.assertEqual(self.c.post(PATH, json=options).status_code, 403)
        self.start.assert_called_once()
        options["trust_this_domain"] = self.c.post(PATH + "/preview", json=options).json()["challenge"]
        main.app.state.trust = (options["trust_this_domain"], time.monotonic() - 1, *main.app.state.trust[2:])
        self.assertEqual(self.c.post(PATH, json=options).status_code, 403)

    def test_categories_and_masking(self):
        self.c.post("/internships", json=ATS)
        self.assertTrue(self.c.post(PATH + "/preview", json={}).json()["known_ats"])
        data = dict(first_name="PrivateName", phone="5550123456", city="PrivateCity",
                    github_url="https://example.org/private", school="FakeCollege",
                    gender="FakeAnswer", sponsorship_needed="Yes")
        self.assertEqual(self.c.put("/vault", json=data).status_code, 422)
        self.assertEqual(self.c.post("/vault/reveal/gender").json()["value"], vault.PRIVATE)
        saved = self.c.put("/vault", json=data | {"save_demographics": True})
        self.assertEqual(saved.status_code, 200)
        self.c.put("/vault", json={"last_name": "Example"})
        uploaded = self.c.put("/vault/resume", content=PDF, headers=HEADERS)
        for response in (saved, uploaded, self.c.get("/vault")):
            for value in data.values():
                self.assertNotIn(value, response.text)
        self.assertEqual(self.c.post("/vault/reveal/phone").json(), {"value": data["phone"], "expires_in": 30})
        self.assertEqual(self.c.post("/vault/reveal/all").status_code, 404)
        self.assertEqual(self.c.post(PATH).status_code, 201)
        self.assertEqual(self.start.call_args.args[2:5], ({}, None, ""))
        for category, keys in vault.GROUPS.items():
            self.assertEqual(self.c.post(PATH, json={"categories": [category]}).status_code, 201)
            values, resume, letter = self.start.call_args.args[2:5]
            self.assertEqual(set(values), set(keys))
            for key in data.keys() & values.keys():
                self.assertEqual(values[key], data[key])
            self.assertEqual((resume, letter), (None, ""))
        self.assertEqual(self.c.post(PATH, json={"categories": ["resume"]}).status_code, 201)
        self.assertEqual(self.start.call_args.args[2:5], ({}, PDF, ""))
        self.assertEqual(self.c.post(PATH, json={"categories": ["all"]}).status_code, 422)

    def test_draft_gate(self):
        self.c.post("/internships", json=ATS)
        draft = self.c.post("/internships/1/draft", json={"kind": "cover_letter"}).json()
        self.assertFalse(draft["blocked"])
        options = dict(categories=["cover_letter"])
        self.assertEqual(self.c.post(PATH, json=options).status_code, 409)
        options["reviewed_draft_id"] = draft["id"]
        self.assertEqual(self.c.post(PATH, json=options).status_code, 201)
        self.assertEqual(self.start.call_args.args[4], draft["text"])
        with closing(database.get_connection()) as db, db:
            db.execute("UPDATE drafts SET text=?", ("I led 50 engineers and increased revenue by 80%.",))
        row = self.c.get("/internships/1/drafts").json()[0]
        self.assertTrue(row["blocked"] and row["warnings"] and row["source_facts"])
        self.assertEqual(self.c.post(PATH, json=options).status_code, 409)
        self.start.assert_called_once()

    def test_recommendations_and_terms(self):
        with patch.object(imports, "read_page") as read, patch("asyncio.BaseEventLoop.getaddrinfo") as dns:
            for i, host in enumerate(BLOCKED):
                job = JOB | {"url": "https://" + host, "company": f"Fixture {i}"}
                row = self.c.post("/internships", json=job).json()
                self.assertTrue(row["recommendation_only"])
                self.assertEqual(self.c.post(f"/internships/{row['id']}/apply").status_code, 403)
                imported = self.c.post("/internships/import", json=job).json()
                self.assertEqual(imported["extraction_status"], "not_fetched_hands_off")
            dns.assert_not_called()
            read.assert_not_called()
        job = self.c.post("/internships", json=ATS | {"description": "Automated applications are prohibited."}).json()
        self.assertEqual(self.c.post(f"/internships/{job['id']}/apply").status_code, 403)
        with patch.dict(os.environ, APPLY_MANUAL_DOMAINS="lever.co"), self.assertRaises(HTTPException):
            assistant.destination(ATS["url"])
        self.start.assert_not_called()


class Boundaries(unittest.IsolatedAsyncioTestCase):
    async def test_unsafe_targets_and_embeds(self):
        for url in ["http://jobs.lever.co/o/j", "https://user:pass@example.org", "https://@example.org",
                    "https://jobs.lever.co:8443", "https://127.0.0.1", *["https://" + h for h in BLOCKED]]:
            with self.assertRaises(HTTPException):
                assistant.destination(url)
            route = AsyncMock()
            route.request = MagicMock(url=url, method="GET")
            route.request.frame.parent_frame = object()
            with patch.object(asyncio.get_running_loop(), "getaddrinfo") as dns:
                await assistant.guard_route(route, JOB["url"], assistant.Session(JOB | {"id": 1}))
                dns.assert_not_called()
                route.fetch.assert_not_called()
                route.continue_.assert_not_called()
                route.abort.assert_awaited_once()

    async def test_import_embeds_and_redirects(self):
        for response in (httpx.Response(302, headers={"location": "https://uk.indeed.com/a"}),
                         httpx.Response(200, stream=httpx.ByteStream(b'<iframe src="//jobs.indeedjobs.com/"></iframe>'))):
            requests = []
            def reply(request):
                requests.append(request.headers["host"])
                return response
            settings = dict(transport=httpx.MockTransport(reply), timeout=1, follow_redirects=False)
            with patch.object(asyncio.get_running_loop(), "getaddrinfo",
                              return_value=[(0, 0, 0, "", ("8.8.8.8", 443))]), patch.object(imports, "settings", return_value=settings):
                _, source, status = await imports.prepare(JOB.copy())
            self.assertEqual((source, status), ("manual_indeed", "not_fetched_hands_off"))
            self.assertEqual(requests, ["example.org"])

    async def test_spoofs_and_concealed_resume(self):
        page = Page("""<form><input name="email"/><input name="phone" aria-label="Email"/>
            <input name="honeypot" aria-label="Email"/><input type="hidden" name="email"/>
            <input type="file" name="other" aria-label="Resume"/><input type="file" name="resume"/>
            <input name="email" aria-label="Email"/></form>""")
        page.controls[0].data["concealed"] = True
        page.controls[-1].data["nativeLabel"] = "Password"
        for el in page.controls[4:6]:
            el.is_visible = AsyncMock(return_value=False)
        for resume in (None, PDF):
            await filler.fill(page, {"email": "private@example.org"}, resume)
            self.assertEqual([el.value for el in page.controls], [None]*5 + [resume, None])

    async def test_review_masks_reflected_labels(self):
        page = Page("""<form><input name="phone"/><input name="gender"/><input name="city"/>
            <input aria-label="StoredAddress 5550123456 PrivateAnswer"/></form>""")
        session = assistant.Session(JOB | {"id": 1})
        session.stop.set()
        await session.review(page, dict(phone="5550123456", city="StoredAddress", gender="PrivateAnswer"), None, "")
        self.assertEqual(len(session.values), 3)
        for value in session.values:
            self.assertNotIn(value, str(session.info))
        session.finish("discarded")
        self.assertEqual(session.values, [])
        self.assertIsNone(session.picture)


class ReviewOwner(IsolatedDatabase):
    def test_login_scope_and_revocation(self):
        os.environ.update(APP_PASSWORD_HASH=auth.hash_password("fake password"), APP_SESSION_SECRET="test")
        c = self.enterContext(client_for_test(main.app))
        headers = {"X-Requested-With": "fetch"}
        self.assertEqual(c.post("/vault/reveal/email").status_code, 401)
        c.post("/login", data={"password": "fake password"})
        original = c.cookies.get(auth.COOKIE)
        session = assistant.Session(JOB | {"id": 1})
        session.owner = main.session_digest(original)
        session.info.update(status="ready_for_review")
        session.picture = b"private fake picture"
        session.values = ["private fake entry"]
        main.app.state.assistant = session
        path = "/apply/" + session.info["id"]
        screenshot = c.get(path + "/screenshot")
        self.assertEqual(screenshot.content, session.picture)
        self.assertEqual(screenshot.headers["cache-control"], "no-store")
        c.cookies.clear()
        c.post("/login", data={"password": "fake password"})
        self.assertIsNone(c.get("/apply").json())
        self.assertEqual(c.get(path + "/screenshot").status_code, 404)
        self.assertEqual(c.post(path + "/reveal/0", headers=headers).status_code, 404)
        self.assertEqual(c.post("/logout-all", headers=headers).status_code, 204)
        self.assertIsNone(session.picture)
        self.assertEqual(session.values, [])


@unittest.skipUnless(shutil.which("node"), "Node required for offline dashboard fixture")
class DashboardPrivacy(unittest.TestCase):
    def test_reveal_expiry_and_copy(self):
        script = (main.ASSETS / "dashboard.js").read_text(encoding="utf-8")
        functions = script[script.index("function draft("):script.index("function listing(")]
        fixture = r"""
        const assert = require('node:assert/strict');
        const document = new EventTarget(), window = new EventTarget();
        const pretty = String, provenance = String;
        function node(tag, text = '') {
          return {tag, textContent:text, children:[], isConnected:true,
            append(...args) { this.children.push(...args); },
            replaceChildren() { this.children = []; this.textContent = ''; }};
        }
        let expire, requests = 0, copies = 0, verified = false;
        function setTimeout(fn, ms) { assert.equal(ms,30000); expire = fn; }
        function clearTimeout() {}
        async function api() { requests++; return {value:'private'}; }
        const navigator = {clipboard:{writeText:async () => { copies++; }}};
        const confirm = () => verified;
        (async () => {
          for (const image of [false,true]) {
            const [button, output] = revealButton('/fake',image).children;
            assert.equal(output.children.length,0);
            assert.equal(requests,Number(image));
            button.onclick();
            await Promise.resolve();
            if (image) assert.equal(output.children[0].src,'/fake');
            else assert.equal(output.textContent,'private');
            expire();
            assert.equal(output.textContent,'');
            assert.equal(output.children.length,0);
          }
          const data = {text:'sample',source_facts:[],warnings:[],flagged_skills:[]};
          const copy = blocked => draft({...data,blocked}).children[3];
          assert.equal(copy(true).disabled,true);
          await copy(false).onclick();
          assert.equal(copies,0);
          verified = true;
          await copy(true).onclick();
          assert.equal(copies,0);
          await copy(false).onclick();
          assert.equal(copies,1);
        })().catch(error => { console.error(error); process.exitCode = 1; });
        """
        subprocess.run(["node", "-e", functions + fixture], check=True, timeout=10)
