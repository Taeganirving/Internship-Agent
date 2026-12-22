import json
import os
import threading
from unittest.mock import patch

from backend.app import auth, discover, main, security, sources
from test_stage1 import IsolatedDatabase, JOB, client_for_test
from test_stage4 import HEADER, PASSWORD, SECRET
from test_stage5 import PDF, HEADERS

HOST = "desktop.fixture.ts.net"
BASE = "https://" + HOST


class Security(IsolatedDatabase):
    @classmethod
    def setUpClass(cls):
        cls.encoded = auth.hash_password(PASSWORD)

    def hosted(self):
        os.environ.update(APP_ENV="production", APP_SESSION_SECRET=SECRET,
                          APP_PASSWORD_HASH=self.encoded, APP_TRUSTED_HOSTS=HOST)
        self.enterContext(patch.object(auth, "_attempts", {}))
        return self.enterContext(client_for_test(main.app, base_url=BASE))

    def login(self, c):
        res = c.post("/login", data={"password": PASSWORD}, follow_redirects=False)
        self.assertEqual(res.status_code, 303)
        return c.cookies[auth.COOKIE]

    def test_config(self):
        c = self.hosted()
        self.assertEqual(c.get("/objective").status_code, 401)
        self.assertTrue(security.unsafe_config(("192.0.2.2", 8000)))
        self.assertFalse(security.unsafe_config(("127.0.0.1", 8000)))
        for key, value in [("APP_SESSION_SECRET", "short"), ("APP_SESSION_SECRET", "ab"*32),
                           ("APP_COOKIE_SECURE", "false"), ("APP_TRUSTED_HOSTS", "*"),
                           ("APP_TRUSTED_HOSTS", "public.example"), ("UVICORN_HOST", "0.0.0.0"),
                           ("FORWARDED_ALLOW_IPS", "127.0.0.1,*")]:
            with self.subTest(key=key), patch.dict(os.environ, {key: value}):
                self.assertEqual(c.get("/objective").status_code, 503)
                self.assertEqual(c.post("/login").status_code, 503)

    def test_null_origin_login(self):
        c = self.hosted()
        headers = {"Origin": "null", "Sec-Fetch-Site": "same-origin"}
        data = {"password": "wrong-password"}
        for extra in ({}, {"Referer": BASE + ":443/login"}):
            with self.subTest(extra=extra):
                response = c.post("/login", headers=headers | extra, data=data)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.headers["Referrer-Policy"], "same-origin")

        for override in ({"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"},
                         {"Origin": "https://other.fixture.ts.net"}, {"Host": "other.fixture.ts.net"},
                         {"Referer": BASE + ":444/login"}, {"Referer": "https://user@" + HOST},
                         {"Referer": BASE + r"/a\b"}):
            with self.subTest(override=override):
                self.assertEqual(c.post("/login", headers=headers | override, data=data).status_code, 403)
        self.assertEqual(c.post("http://localhost/login", headers=headers, data=data).status_code, 403)

    def test_browser_boundary(self):
        c = self.hosted()
        self.assertEqual(c.post("/login", headers={"Origin": "null"}).status_code, 403)
        self.login(c)
        self.assertEqual(c.get("/health", headers={"Host": "other.fixture.ts.net"}).status_code, 403)
        for header in [{"Origin": "https://other.fixture.ts.net"}, {"Referer": BASE + ".evil/path"},
                       {"Origin": BASE, "Referer": BASE + ":444/"}, {"Origin": "http://" + HOST}]:
            self.assertEqual(c.post("/logout", headers=HEADER | header).status_code, 403)
        r = c.post("/internships", headers=HEADER | {"Origin": BASE, "Referer": BASE + "/a"}, json=JOB)
        self.assertEqual(r.status_code, 201)
        self.assertIn("strict-transport-security", r.headers)
        self.assertIn("camera=()", r.headers["permissions-policy"])
        preflight = c.options("/internships", headers={"Origin": "https://evil.example",
                              "Access-Control-Request-Method": "POST"})
        self.assertFalse(any(k.startswith("access-control-") for k in preflight.headers))
        http = c.get("http://" + HOST + "/health", headers={"X-Forwarded-Proto": "https"})
        self.assertEqual(http.status_code, 403)
        self.assertNotIn("strict-transport-security", http.headers)

    def test_rotation_and_revoke(self):
        c = self.hosted()
        first = self.login(c)
        second = self.login(c)

        def replay(token):
            return c.get("/objective", headers={"Cookie": auth.COOKIE + "=" + token}).status_code

        self.assertEqual(replay(first), 401)
        c.cookies.clear()
        self.login(c)
        self.assertEqual(replay(second), 200)
        self.assertEqual(c.post("/logout-all").status_code, 403)
        self.assertEqual(c.post("/logout-all", headers=HEADER).status_code, 204)
        self.assertEqual(replay(second), 401)
        self.assertEqual(c.get("/objective").status_code, 401)

    def test_session_deadlines(self):
        c = self.hosted()
        with patch.object(auth, "time") as clock:
            clock.monotonic.return_value = 1
            clock.time.return_value = 100
            self.login(c)
            clock.time.return_value += auth.IDLE
            self.assertEqual(c.get("/objective").status_code, 401)
            self.login(c)
            for _ in range(13):
                clock.time.return_value += 43200
                self.assertEqual(c.get("/objective").status_code, 200)
            clock.time.return_value += 43200
            self.assertEqual(c.get("/objective").status_code, 401)

    def test_limits(self):
        os.environ["LLM_PROVIDER"] = "rules"
        c = self.enterContext(client_for_test(main.app))
        self.assertEqual(c.post("/internships", content=iter([b"x"*65536]*3)).status_code, 413)
        for key, size in (("company", 501), ("description", 20001)):
            for path in ("/internships", "/internships/import"):
                self.assertEqual(c.post(path, json=JOB | {key: "x"*size}).status_code, 422)
        for i in range(2):
            self.assertEqual(c.post("/internships", json=JOB | {"url": JOB["url"]+str(i)}).status_code, 201)
        self.assertEqual([j["id"] for j in c.get("/internships?limit=1&offset=1").json()], [1])
        for path in ("/internships", "/applications", "/reminders", "/internships/1/drafts"):
            self.assertEqual(c.get(path+"?limit=101").status_code, 422)
            self.assertEqual(c.get(path+"?offset=-1").status_code, 422)
        with patch.object(security, "time") as clock:
            clock.monotonic.return_value = 1
            for i in range(21):
                r = c.post("/internships/1/draft", json={"kind": "cover_letter"})
                self.assertEqual(r.status_code, 201 if i < 20 else 429)
            self.assertEqual(r.headers["retry-after"], "60")
            self.assertEqual(c.post("/internships/1/analyze", json={"force": True}).status_code, 429)
            clock.monotonic.return_value += 60
            self.assertEqual(c.post("/internships/1/analyze").status_code, 200)

    def test_stream_checks_discovery_deadline(self):
        with patch.object(sources.httpx, "Client") as client:
            response = client.return_value.__enter__.return_value.stream.return_value.__enter__.return_value
            response.headers = {}
            response.iter_bytes.return_value = iter([b"{", b"}"])
            with patch.object(discover.Budget, "remaining", side_effect=[3, 1, TimeoutError]) as clock:
                with self.assertRaises(TimeoutError):
                    sources.fetch(discover.configured()[0], remaining=clock)
            self.assertEqual(client.call_args.kwargs["timeout"], 3)

    def test_deadline_and_shared_lock(self):
        gate = threading.Event()
        boards = discover.configured()[:2]
        with patch.object(discover, "RUNTIME_SECONDS", .1), patch.object(
                sources, "fetch", side_effect=lambda board, **kwargs: gate.wait(3)) as fetch:
            try:
                with self.assertRaises(TimeoutError):
                    discover.run(None, boards)
                with self.assertRaises(discover.DiscoveryBusy):
                    discover.run(None, boards)
                self.assertEqual(fetch.call_count, 1)
            finally:
                gate.set()

    def test_audit(self):
        c = self.hosted()
        os.environ.update(APP_LOGIN_MAX_ATTEMPTS="1", LLM_PROVIDER="rules")
        with self.assertLogs(security.LOG, "INFO") as logs:
            token = self.login(c)
            c.put("/vault", json={"first_name": "private-answer"}, headers=HEADER)
            c.put("/vault/resume", content=PDF, headers=HEADER | HEADERS)
            c.delete("/vault", headers=HEADER)
            c.post("/internships", json=JOB | {"url": JOB["url"]+"?private-query"}, headers=HEADER)
            c.post("/internships/1/analyze", headers=HEADER)
            with patch.object(sources, "fetch", return_value=[]):
                discover.run(None, discover.configured()[:1])
            c.post("/logout-all", headers=HEADER)
            for _ in range(2):
                c.post("/login", data={"password": "fake-wrong"})
        names = {json.loads(r.getMessage())["event"] for r in logs.records}
        self.assertTrue({"login_success", "login_failure", "login_lockout", "session_revoked",
                         "vault_save", "vault_delete", "resume_upload", "resume_delete",
                         "ai_use", "discovery_start", "discovery_finish", "discovery_provider"} <= names)
        for needle in (token, PASSWORD, SECRET, "fake-wrong", "private-answer", "private-query",
                       JOB["url"], "%PDF", auth.COOKIE, JOB["description"]):
            self.assertNotIn(needle, str(logs.output))
