import io
import os
import runpy
import sys
from contextlib import redirect_stdout
from unittest.mock import patch

from backend.app import auth, main
from test_stage1 import IsolatedDatabase, JOB, client_for_test

PASSWORD = "fake test password + & %"
SECRET = "fake-test-session-secret-only-0123456789"
HEADER = {"X-Requested-With": "fetch"}


class Stage4(IsolatedDatabase):
    @classmethod
    def setUpClass(cls):
        cls.encoded = auth.hash_password(PASSWORD)

    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(auth, "_attempts", {}))

    def hosted(self):
        os.environ.update(APP_ENV="production", APP_PASSWORD_HASH=self.encoded,
                          APP_SESSION_SECRET=SECRET, APP_TRUSTED_HOSTS="private.example.ts.net", LLM_PROVIDER="rules")
        return self.enterContext(client_for_test(main.app, base_url="https://private.example.ts.net",
                                                 client=("192.0.2.8", 9999)))

    def test_closed(self):
        with client_for_test(main.app) as c:
            for config in [{}, {"APP_ENV": "production"}, {"APP_ENV": "invalid"},
                           {"APP_ENV": "development", "APP_SESSION_SECRET": SECRET},
                           {"APP_ENV": "development", "APP_PASSWORD_HASH": self.encoded},
                           {"APP_PASSWORD_HASH": "bad", "APP_SESSION_SECRET": SECRET}]:
                with self.subTest(config=list(config)), patch.dict(os.environ, config, clear=True):
                    for path in ("/", "/applications", "/internships", "/objective", "/docs"):
                        self.assertEqual(c.get(path).status_code, 503)
                    self.assertEqual(c.post("/discover").status_code, 503)
                    self.assertIn("Authentication not configured", c.get("/login").text)
                    self.assertEqual(c.get("/health").status_code, 200)

    def test_session_flow(self):
        c = self.hosted()
        self.assertEqual(c.get("/", follow_redirects=False).headers["location"], "/login")
        for path in ("/internships", "/llm/status", "/docs", "/openapi.json", "/redoc",
                     "/static/dashboard.html", "/internships/1/drafts", "/discover/status"):
            self.assertEqual(c.get(path).status_code, 401)
        self.assertEqual(c.post("/applications", content=b"{").status_code, 401)
        bad = c.post("/login", data={"password": "fake-wrong"})
        self.assertEqual(bad.status_code, 401)
        self.assertIn("Login failed", bad.text)
        self.assertNotIn("fake-wrong", bad.text)
        result = c.post("/login", data={"password": PASSWORD}, follow_redirects=False)
        self.assertEqual(result.status_code, 303)
        for flag in ("HttpOnly", "Secure", "SameSite=lax", "Path=/", "Max-Age=604800"):
            self.assertIn(flag, result.headers["set-cookie"])
        self.assertIn("Objective tracker", c.get("/").text)
        self.assertEqual(c.get("/docs").status_code, 404)
        self.assertEqual(c.get("/internships").json(), [])
        self.assertEqual(c.post("/internships", json=JOB).status_code, 403)
        self.assertEqual(c.post("/internships", json=JOB, headers=HEADER).status_code, 201)
        token = c.cookies[auth.COOKIE]
        self.assertEqual(c.get("/objective", headers={"Cookie": auth.COOKIE+"="+token+"x"}).status_code, 401)
        self.assertEqual(c.post("/logout").status_code, 403)
        self.assertEqual(c.post("/logout", headers=HEADER).status_code, 204)
        self.assertNotIn(auth.COOKIE, c.cookies)
        replay = c.get("/objective", headers={"Cookie": auth.COOKIE + "=" + token})
        self.assertEqual(replay.status_code, 401)
        self.assertEqual(c.get("/objective").status_code, 401)

    def test_throttle(self):
        c = self.hosted()
        os.environ.update(APP_LOGIN_MAX_ATTEMPTS="2", APP_LOGIN_LOCK_SECONDS="10")
        for expected in (401, 401, 429):
            self.assertEqual(c.post("/login", data={"password": "fake-wrong"}).status_code, expected)
        self.assertEqual(c.post("/login", data={"password": PASSWORD}).status_code, 429)

    def test_password_command(self):
        output = io.StringIO()
        with (patch.object(sys, "argv", ["auth", "hash-password"]),
              patch("getpass.getpass", side_effect=[PASSWORD, PASSWORD]) as prompt,
              redirect_stdout(output)):
            runpy.run_path(auth.__file__, run_name="__main__")
        self.assertEqual(prompt.call_count, 2)
        self.assertEqual(len(output.getvalue().splitlines()), 1)
        self.assertTrue(auth.verify_password(PASSWORD, output.getvalue().strip()))

    def test_lock_expiry_and_override(self):
        c = self.hosted()
        os.environ.update(APP_ENV="development", APP_LOGIN_MAX_ATTEMPTS="1",
                          APP_COOKIE_SECURE="true", APP_LOGIN_LOCK_SECONDS="10")
        with patch.object(auth, "time") as clock:
            clock.monotonic.return_value = 1
            clock.time.return_value = 100
            self.assertEqual(c.post("/login", data={"password": "fake-wrong"}).status_code, 401)
            self.assertEqual(c.post("/login", data={"password": PASSWORD}).status_code, 429)
            clock.monotonic.return_value = 12
            response = c.post("/login", data={"password": PASSWORD}, follow_redirects=False)
            self.assertEqual(response.status_code, 303)
            self.assertIn("Secure", response.headers["set-cookie"])
            self.assertEqual(c.get("/objective").status_code, 200)

    def test_crypto(self):
        self.assertTrue(auth.verify_password(PASSWORD, self.encoded))
        self.assertFalse(auth.verify_password("fake-wrong", self.encoded))
        self.assertFalse(auth.verify_password(PASSWORD, self.encoded.replace("$600000$", "$1$")))
        os.environ["APP_SESSION_SECRET"] = SECRET
        with patch.object(auth.time, "time", return_value=100):
            token = auth.sign_session()
            self.assertTrue(auth.verify_session(token))
            self.assertFalse(auth.verify_session(token+"0"))
        with patch.object(auth.time, "time", return_value=100+auth.TTL):
            self.assertFalse(auth.verify_session(token))

    def test_development(self):
        c = self.hosted()
        os.environ["APP_ENV"] = "development"
        self.assertEqual(c.get("/objective").status_code, 401)
        del os.environ["APP_PASSWORD_HASH"], os.environ["APP_SESSION_SECRET"]
        self.assertEqual(c.get("/").status_code, 403)
        with client_for_test(main.app) as local:
            self.assertEqual(local.get("/", headers={"Host": "bad.example"}).status_code, 403)
            for path in ("/", "/login", "/static/dashboard.js", "/static/style.css"):
                page = local.get(path)
                self.assertEqual(page.status_code, 200)
                self.assertNotRegex(page.text, r"https?://|innerHTML|[·—…↗◈•]")
            script = local.get("/static/dashboard.js").text
            for marker in ("api('/discover/status')", "setTimeout(checkDiscovery", "checkDiscovery();",
                           "job.boards_completed", "job.current_board", "job.elapsed_seconds",
                           "job.sources.filter", "button.disabled = running", "event.persisted"):
                self.assertIn(marker, script)
            completion = script.split("job.state === 'completed'")[1].split("catch (error)")[0]
            self.assertIn("await refresh()", completion)
            self.assertIn("$('sort').value = 'new'", completion)
            self.assertNotIn("location.hash", completion)
            html = local.get("/").text
            listings = html.split('<section id="listings">')[1].split('</section>')[0]
            self.assertIn('id="run" class="primary">Discover jobs', listings)
            self.assertIn('id="report" role="status"', listings)
            self.assertIn('id="listing-title" tabindex="-1"', listings)
            for marker in ("Objective tracker", "Listings", "Pipeline", "Reminders", "Discover",
                           "recommendation-only"):
                self.assertIn(marker, html)

    def test_fund_and_path(self):
        path = self.path.parent / "volume" / "nested" / "data.db"
        os.environ["DATABASE_PATH"] = str(path)
        with client_for_test(main.app) as c:
            self.assertTrue(path.is_file())
            self.assertFalse(self.path.exists())
            data = c.get("/objective").json()
            self.assertEqual(data["graduation"], "2027-12-01")
            self.assertEqual(data["target_date"], "2028-01-01")
            self.assertEqual(data["move_fund_saved_usd"], 0)
            self.assertEqual(data["applications_sent"], 0)
            self.assertEqual(data["counts_by_stage"]["interviewing"], 0)
            self.assertIsInstance(data["days_remaining"], int)
            for value in (-1, True, 1.5):
                self.assertEqual(c.put("/objective/fund", json={"saved_usd": value}).status_code, 422)
            self.assertEqual(c.put("/objective/fund", json={"saved_usd": 123}).status_code, 200)
        with client_for_test(main.app) as c:
            self.assertEqual(c.get("/objective").json()["move_fund_saved_usd"], 123)

    def test_history(self):
        os.environ["LLM_PROVIDER"] = "rules"
        with client_for_test(main.app) as c:
            path = "/internships/1/"
            self.assertEqual(c.get(path+"drafts").status_code, 404)
            c.post("/internships", json=JOB)
            self.assertIsNone(c.get(path+"analysis").json())
            self.assertEqual(c.get(path+"drafts").json(),[])
            result = c.post(path+"analyze").json()
            for kind in ("cover_letter", "resume_bullets"):
                c.post(path+"draft", json={"kind": kind}).raise_for_status()
            with patch.object(main.llm, "run", side_effect=AssertionError):
                self.assertEqual(c.get(path+"analysis").json(), result | {"cached": True})
                history = c.get(path+"drafts").json()
                self.assertEqual([d["id"] for d in history],[2, 1])
                self.assertTrue(history[0]["source_facts"])
                self.assertIn("warnings", history[0])

    def test_regional_recommendations(self):
        with client_for_test(main.app) as c, patch.object(main.imports, "read_page") as read:
            for host in ("jobs.indeed.ca", "linkedin.co.uk", "lnkd.in"):
                response = c.post("/internships/import", json={"url": "https://"+host+"/job"})
                self.assertEqual(response.json()["extraction_status"], "not_fetched_hands_off")
            read.assert_not_called()
