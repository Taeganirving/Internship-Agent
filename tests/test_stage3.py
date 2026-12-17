import io
import json
import os
import sqlite3
import unittest
from contextlib import closing, redirect_stdout
from unittest.mock import patch

import httpx

from backend.app import database, discover, imports, llm, main, sources
from test_stage1 import IsolatedDatabase, JOB, client_for_test

GH = dict(title=JOB["title"], location={"name": "Seattle, WA"},
          content="&lt;p&gt;Python&lt;/p&gt;", absolute_url=JOB["url"])
LEVER = dict(text=JOB["title"], categories={"location": "Bellevue, Washington"},
             descriptionPlain="Python", lists=[dict(content="<li>SQL</li>")], hostedUrl=JOB["url"])
ASHBY = dict(title=JOB["title"], location="Hybrid in Seattle", descriptionPlain="Python",
             jobUrl=JOB["url"], isListed=True)
BOARDS = [sources.SOURCES[i] for i in (0, 10, 11)]
IMPORT = "/internships/import"


class Filters(unittest.TestCase):
    def test_graduate_only(self):
        for description in ("PhD required", "PhD required, Python preferred",
                            "Master’s degree required", "MS degree required",
                            "Currently pursuing a Ph.D./Master's", "Must be a graduate student",
                            "Minimum education: Masters in CS", "Open to doctoral candidates"):
            with self.subTest(description=description):
                self.assertEqual(discover.decide(JOB | dict(description=description)),
                                 (False, "graduate_degree"))
        for suffix in ("Ph.D.", "Masters", "Doctoral"):
            self.assertEqual(discover.decide(JOB | dict(title=JOB["title"] + " " + suffix)),
                             (False, "graduate_degree"))

    def test_undergraduate_eligible(self):
        for description in ("Master's preferred, Bachelor's required", "BS in CS required",
                            "Pursuing a Bachelor's or Master's degree", "B.S./M.S./Ph.D.",
                            "Bachelor's degree, master's degree or equivalent experience",
                            "Mastery of master data", "Work with a Scrum Master", "PhD preferred",
                            "Collaborate with PhD researchers"):
            with self.subTest(description=description):
                self.assertTrue(discover.decide(JOB | dict(description=description))[0])
        self.assertTrue(discover.decide(JOB | dict(title="Software Intern - Scrum Master"))[0])

    def test_manual_degree_penalty(self):
        base = discover.score(JOB)
        match = discover.score(JOB | dict(description=JOB["description"] + ". PhD required"))
        self.assertEqual(match.match_score, base.match_score - 10)
        self.assertIn("Graduate degree", match.explanation)

    def test_decisions(self):
        for change, expected in [
            ({}, True), (dict(title="Software Engineer I", location="Hybrid in Bellevue, Washington"), True),
            (dict(title="Senior Software Engineer"), False), (dict(title="Staff Developer"), False),
            (dict(description="5+ years required"), False), (dict(location="Boston onsite"), False),
            (dict(title="Sales Intern", description="Sell software"), False),
            (dict(title="Recruiting Coordinator"), False), (dict(location="Remote US"), False),
        ]:
            with self.subTest(change=change):
                result, reason = discover.decide(JOB | change)
                self.assertEqual(result, expected)
                self.assertTrue(reason)
        self.assertTrue(discover.decide(JOB | dict(location="Remote - United States"), True)[0])
        self.assertFalse(discover.decide(JOB | dict(location="Remote - Canada"), True)[0])


class Discovery(IsolatedDatabase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"APP_ENV": "development"}, clear=True))
        self.enterContext(patch.object(sources, "SOURCES", BOARDS))
        self.responses = [{"jobs": [GH]}, [LEVER], {"jobs": [ASHBY]}]
        self.requests = []
        client = httpx.Client
        self.enterContext(patch.object(httpx, "Client", side_effect=lambda **kw: client(
            transport=httpx.MockTransport(self.reply), **kw)))

    def reply(self, request):
        self.requests.append(request)
        data = self.responses.pop(0)
        if isinstance(data, Exception):
            raise data
        return data if isinstance(data, httpx.Response) else httpx.Response(200, json=data)

    def api(self):
        return self.enterContext(client_for_test(main.app))

    def test_adapters(self):
        for board, location, desc in zip(BOARDS, ("Seattle, WA", "Bellevue, Washington", "Hybrid in Seattle"),
                                         ("Python", "Python SQL", "Python")):
            self.assertEqual(sources.fetch(board), [JOB | dict(company=board["company"], location=location,
                                                               description=desc)])
            request = self.requests[-1]
            self.assertEqual(str(request.url), sources.ENDPOINTS[board["provider"]].format(**board))
            self.assertIn("ProjectSeattle", request.headers["user-agent"])

    def test_discovery_and_repeat(self):
        c = self.api()
        self.assertEqual(c.get("/discover/status").json(), dict(last_run=None, configured_sources=3))
        self.responses[0]["jobs"].extend([
            GH | dict(absolute_url="https://example.org/other", title=" software  engineering intern "),
            GH | dict(title="Senior SWE")])
        again = list(self.responses)
        with patch.object(llm, "get_provider") as provider, patch.object(llm, "run") as model:
            summary = c.post("/discover").json()
            provider.assert_not_called()
            model.assert_not_called()
        self.assertEqual(summary["totals"], dict(fetched=5, accepted=4, new=1, duplicate=3, rejected=1, errors=0))
        self.assertEqual(c.get("/discover/status").json()["last_run"], summary)
        before, = c.get("/internships").json()
        self.assertEqual(before["source"], "greenhouse")
        self.responses = again
        self.assertEqual(c.post("/discover").json()["totals"]["new"], 0)
        after, = c.get("/internships").json()
        self.assertGreater(after["last_seen_at"], before["last_seen_at"])
        self.assertEqual(before["discovered_at"], after["discovered_at"])

    def test_changed_description(self):
        c = self.api()
        c.post("/discover")
        before, = c.get("/internships").json()
        with closing(database.get_connection()) as db, db:
            db.execute("UPDATE internships SET analysis='{}', analysis_provider='rules'")
        self.responses = [{"jobs": [GH | dict(content="SQL Python " + "x"*21000)]}, [], {"jobs": []}]
        c.post("/discover")
        after, = c.get("/internships").json()
        with closing(database.get_connection()) as db:
            self.assertEqual(tuple(db.execute("SELECT analysis, analysis_provider FROM internships").fetchone()),
                             (None, None))
        self.assertGreater(after["match_score"], before["match_score"])
        self.assertEqual(len(after["description"]), sources.MAX_DESCRIPTION)

    def test_preserve_manual(self):
        c = self.api()
        c.post("/internships", json=JOB)
        c.post("/discover")
        row, = c.get("/internships").json()
        for k in JOB:
            self.assertEqual(row[k], JOB[k])
        self.assertEqual(row["source"], "manual")

    def test_isolation(self):
        c = self.api()
        for failure in (httpx.ReadTimeout("timeout"), httpx.Response(404), httpx.Response(200, text="bad"),
                        {"jobs": [{}]}):
            self.responses = [failure, [LEVER], {"jobs": []}]
            summary = c.post("/discover").json()
            self.assertTrue(summary["sources"][0]["error"])
            self.assertEqual(summary["totals"]["errors"], 1)
            self.assertEqual(summary["totals"]["accepted"], 1)
        self.assertEqual(len(c.get("/internships").json()), 1)

    def test_cli(self):
        os.environ["DISCOVER_ALLOW_REMOTE_US"] = "true"
        self.responses = [{"jobs": [GH | dict(location={"name": "Remote US"})]}]
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(discover.cli(["--dry-run", "--company", "smartsheet"]), 0)
        self.assertEqual(json.loads(out.getvalue())["totals"]["accepted"], 1)
        self.assertFalse(self.path.exists())
        self.responses = [httpx.Response(404), [LEVER], {"jobs": []}, httpx.Response(404)]
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(discover.cli([]), 0)
            self.assertEqual(discover.cli(["--source", "lever"]), 1)
        self.assertEqual(len([json.loads(line) for line in out.getvalue().splitlines()]), 2)

    def test_threshold_and_invalid_settings(self):
        c = self.api()
        os.environ["DISCOVER_MIN_SCORE"] = "100"
        self.assertEqual(c.post("/discover").json()["totals"]["rejected"], 3)
        os.environ["DISCOVER_MIN_SCORE"] = "101"
        self.assertEqual(c.post("/discover").status_code, 503)

    def test_local_only(self):
        c = self.api()
        for method, path in [("POST", "/discover"), ("GET", "/discover/status"), ("POST", IMPORT)]:
            self.assertEqual(c.request(method, path, headers={"host": "evil.org"}, json=JOB).status_code, 403)
        self.assertFalse(self.requests)

    def test_legacy(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""CREATE TABLE internships(id INTEGER PRIMARY KEY, company TEXT, title TEXT,
                url TEXT UNIQUE, location TEXT, description TEXT, match_score INTEGER, date_found TIMESTAMP);
                INSERT INTO internships VALUES(1,'A','B','http://a.org',NULL,NULL,42,NULL);""")
        for _ in range(2):
            database.initialize_database()
            with closing(database.get_connection()) as db:
                self.assertEqual(tuple(db.execute("SELECT match_score,source,discovered_at,last_seen_at "
                                                  "FROM internships").fetchone()), (42, "manual", None, None))
                self.assertEqual(db.execute("SELECT count(*) FROM discovery_runs").fetchone()[0], 0)


class Imports(IsolatedDatabase):
    def setUp(self):
        super().setUp()
        self.c = self.enterContext(client_for_test(main.app))
        self.dns = self.enterContext(patch("asyncio.BaseEventLoop.getaddrinfo"))
        self.dns.return_value = [(2, 1, 6, "", ("93.184.216.34", 443))]
        self.requests = []
        self.html = b"""<meta property="og:title" content="Developer"><meta name="description" content="Python">
             <meta property="og:site_name" content="Air"><meta name="location" content="Seattle">"""
        self.status = 200
        client = httpx.AsyncClient
        self.enterContext(patch.object(httpx, "AsyncClient", side_effect=lambda **kw: client(
            transport=httpx.MockTransport(self.reply), **kw)))

    def reply(self, request):
        self.requests.append(request)
        return httpx.Response(self.status, stream=httpx.ByteStream(self.html),
                              headers={"location": "http://127.0.0.1/"})

    def test_extract(self):
        data = self.c.post(IMPORT, json=dict(url=JOB["url"], title="Override")).json()
        self.assertEqual(data["extraction_status"], "extracted")
        self.assertEqual([data["listing"][k] for k in ("title", "company", "location", "description")],
                         ["Override", "Air", "Seattle", "Python"])
        request, = self.requests
        self.assertEqual(request.url.host, "93.184.216.34")
        self.assertEqual(request.headers["host"], "example.org")
        self.assertEqual(request.extensions["sni_hostname"], "example.org")

    def test_visible(self):
        self.html = b"<h1>Developer</h1><script>bad()</script><p>Python required</p>"
        job = self.c.post(IMPORT, json=dict(url=JOB["url"])).json()["listing"]
        self.assertEqual(job["title"], "Developer")
        self.assertEqual(job["description"], "Developer Python required")

    def test_hands_off(self):
        for site in ("linkedin", "indeed"):
            url = f"https://WWW.{site}.COM./job"
            data = self.c.post(IMPORT, json=dict(url=url)).json()
            self.assertEqual(data["source"], "manual_" + site)
            self.assertEqual(data["extraction_status"], "not_fetched_hands_off")
            updated = self.c.post(IMPORT, json=dict(url=url, title="Developer")).json()
            self.assertTrue(updated["duplicate"])
            self.assertEqual(updated["listing"]["title"], "Developer")
        self.dns.assert_not_called()
        self.assertFalse(self.requests)

    def test_unsafe(self):
        for host in ("localhost", "metadata.google.internal", "127.0.0.1", "[::1]", "10.0.0.1",
                     "169.254.169.254", "private.example"):
            self.dns.return_value = [(2, 1, 6, "", ("10.0.0.1", 80))]
            self.assertEqual(self.c.post(IMPORT, json=dict(url="http://" + host)).status_code, 422)
        self.assertEqual(self.c.post(IMPORT, json=dict(url="file:///etc/passwd")).status_code, 422)
        self.assertFalse(self.requests)

    def test_dns_failure_and_mixed_answers(self):
        self.dns.return_value.append((2, 1, 6, "", ("127.0.0.1", 443)))
        self.assertEqual(self.c.post(IMPORT, json=JOB).status_code, 422)
        self.dns.side_effect = OSError
        data = self.c.post(IMPORT, json=JOB).json()
        self.assertEqual(data["extraction_status"], "failed")
        self.assertEqual(data["listing"]["title"], JOB["title"])
        self.assertFalse(self.requests)

    def test_redirect_and_size(self):
        for self.status, self.html in [(302, b""), (200, b"x" * (imports.PAGE_LIMIT + 1))]:
            data = self.c.post(IMPORT, json=JOB).json()
            self.assertEqual(data["extraction_status"], "failed")
            self.assertEqual(data["listing"]["description"], JOB["description"])
        self.assertEqual(len(self.requests), 2)
