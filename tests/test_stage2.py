import json
import os
import sqlite3
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from backend.app import database, llm, main
from backend.app.profile import PROFILE
from test_stage1 import JOB, IsolatedDatabase, client_for_test

FIT = dict(fit_score=81, verdict="strong", why_it_fits=["Python"],
           why_it_might_not=[], missing_skills=["Docker"], eligibility_flags=[])
ANALYZE = "/internships/1/analyze"
DRAFT = "/internships/1/draft"
FAKE = "obviously-fake-test-only"


class Providers(IsolatedDatabase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, {"APP_ENV": "development", "GEMINI_API_KEY": FAKE}, clear=True))
        self.requests = []
        self.reply = json.dumps(FIT)
        transport = httpx.MockTransport(self.respond)
        self.enterContext(patch.dict(main.app.dependency_overrides, {
            main.selection: lambda: llm.get_provider(transport)
        }))
        self.client = self.enterContext(client_for_test(main.app))
        self.job = self.client.post("/internships", json=JOB).json()

    def respond(self, request):
        self.requests.append(request)
        if isinstance(self.reply, httpx.Response):
            return self.reply
        if isinstance(self.reply, Exception):
            raise self.reply
        if request.url.path == "/api/chat":
            return httpx.Response(200, json={"message": {"content": self.reply}})
        return httpx.Response(200, json={"candidates": [
            {"content": {"parts": [{"text": self.reply}]}}]})

    def test_status_and_missing_key(self):
        response = self.client.get("/llm/status")
        self.assertNotIn(FAKE, response.text)
        self.assertEqual(response.json(), dict(provider="gemini", configured=True,
                         threshold=50, fallback=False, reason=None, model="gemini-3.5-flash-lite"))
        del os.environ["GEMINI_API_KEY"]
        for path in ("/llm/status", ANALYZE):
            data = (self.client.get(path) if path == "/llm/status" else self.client.post(path)).json()
            self.assertEqual(data["provider"], "rules")
            self.assertTrue(data["fallback"])
            self.assertEqual(data["reason"], "missing_key")
        self.assertFalse(self.client.get("/llm/status").json()["configured"])
        self.assertEqual(self.requests, [])

    def test_selection(self):
        for name, effective, fallback in [("invalid", "rules", True), ("rules", "rules", False),
                                          ("ollama", "ollama", False)]:
            os.environ["LLM_PROVIDER"] = name
            status = self.client.get("/llm/status").json()
            self.assertEqual((status["provider"], status["fallback"]), (effective, fallback))
        os.environ["OLLAMA_BASE_URL"] = "http://outside.example"
        self.assertEqual(self.client.get("/llm/status").json()["reason"], "invalid_config")
        self.assertEqual(self.requests, [])

    def test_ollama_and_failure(self):
        os.environ.update(LLM_PROVIDER="ollama", OLLAMA_MODEL="small")
        self.assertEqual(self.client.post(ANALYZE).json()["fit_score"], 81)
        req, = self.requests
        self.assertEqual(str(req.url), "http://localhost:11434/api/chat")
        self.assertNotIn("x-goog-api-key", req.headers)
        body = json.loads(req.content)
        self.assertEqual((body["format"], body["stream"], body["model"]), ("json", False, "small"))
        self.reply = httpx.ConnectError(FAKE)
        data = self.client.post(DRAFT, json={"kind": "cover_letter"}).json()
        self.assertEqual(data["provider"], "rules")
        self.assertTrue(data["fallback"])
        self.assertNotIn(FAKE, str(data))
        self.assertEqual(data["warnings"], [])

    def test_cache_and_privacy(self):
        first = self.client.post(ANALYZE).json()
        self.assertEqual(first["fit_score"], 81)
        self.assertFalse(first["cached"])
        self.assertEqual(self.client.post(ANALYZE).json(), first | {"cached": True})
        req, = self.requests
        self.assertEqual(str(req.url), "https://generativelanguage.googleapis.com/v1beta/models/"
                         "gemini-3.5-flash-lite:generateContent")
        self.assertEqual(req.headers["x-goog-api-key"], FAKE)
        body = json.loads(req.content)
        self.assertEqual(body["generationConfig"]["responseMimeType"], "application/json")
        message = body["contents"][0]["parts"][0]["text"]
        extra = dict(phone="private-phone", address="private-address", email="x@example.net",
                     resume="private-resume")
        summary = llm.profile_summary(SimpleNamespace(**vars(PROFILE), **extra))
        self.assertEqual(set(summary), {"skills", "degree", "experience_titles", "graduation",
                                        "target", "target_date"})
        self.assertEqual(summary["graduation"], "December 2027")
        self.assertEqual(summary["target"], "Seattle")
        self.assertEqual(summary["target_date"], "January 2028")
        self.assertEqual(json.loads(message.splitlines()[-1]),
                         {"profile": summary, "description": JOB["description"]})
        for value in [*extra.values(), PROFILE.name, JOB["url"], FAKE]:
            self.assertNotIn(value, message)
            self.assertNotIn(value, str(summary))
        self.assertEqual(self.client.get("/internships/1").json(), self.job)
        self.assertEqual(self.client.get("/internships").json(), [self.job])
        self.assertFalse(self.client.post(ANALYZE, json={"force": True}).json()["cached"])
        self.assertEqual(len(self.requests), 2)

    def test_rules_only(self):
        os.environ["LLM_PROVIDER"] = "rules"
        result = self.client.post(ANALYZE).json()
        self.assertFalse(result["fallback"])
        self.assertEqual(result["fit_score"], self.job["match_score"])
        for kind in ("cover_letter", "resume_bullets"):
            response = self.client.post(DRAFT, json={"kind": kind})
            self.assertEqual(response.status_code, 201)
            self.assertEqual(response.json()["warnings"], [])
            self.assertTrue(response.json()["source_facts"])
        self.assertEqual(self.requests, [])

    def test_cloud_model_denied(self):
        os.environ.update(LLM_PROVIDER="ollama", OLLAMA_MODEL="example:cloud")
        self.assertEqual(self.client.post(ANALYZE).json()["reason"], "invalid_config")
        self.assertEqual(self.requests, [])

    def test_rate_limit(self):
        self.reply = httpx.Response(429, text=FAKE)
        data = self.client.post(ANALYZE).json()
        self.assertEqual(data["reason"], "provider_error")
        self.assertNotIn(FAKE, str(data))
        self.assertEqual(data["fit_score"], self.job["match_score"])

    def test_threshold(self):
        self.client.post("/internships", json=dict(title="Clerk", company="A", url="http://a.org"))
        data = self.client.post("/internships/2/analyze").json()
        self.assertEqual((data["fit_score"], data["reason"]), (0, "below_threshold"))
        self.assertEqual(self.requests, [])
        os.environ["LLM_ANALYZE_THRESHOLD"] = "0"
        self.assertEqual(self.client.post("/internships/2/analyze", json={"force": True})
                         .json()["provider"], "gemini")

    def test_bad_outputs(self):
        for reply in ["oops", json.dumps(FIT | {"fit_score": 101}),
                      json.dumps(FIT | {"verdict": "yes"}), json.dumps(FIT | {"fit_score": True}),
                      httpx.ReadTimeout(FAKE)]:
            self.reply = reply
            data = self.client.post(ANALYZE, json={"force": True}).json()
            self.assertEqual(data["provider"], "rules")
            self.assertTrue(data["fallback"])
            self.assertEqual(data["fit_score"], self.job["match_score"])
            self.assertEqual(data["missing_skills"], self.job["missing_skills"])
            self.assertNotIn(FAKE, str(data))
            self.assertEqual(data["reason"], "timeout" if isinstance(reply, Exception) else "invalid_output")
            self.assertEqual(self.client.post(ANALYZE).json(), data | {"cached": True})

    def test_drafts(self):
        for kind, text, flags, warnings in [
            ("resume_bullets", "Python and C++", [], []),
            ("cover_letter", "Python: Kubernetes — experience", ["Kubernetes"],
             ["Unverified skills", "Remove em dash", "Remove colon"])]:
            self.reply = json.dumps(dict(text=text, source_facts=["Python"]))
            data = self.client.post(DRAFT, json={"kind": kind}).json()
            self.assertEqual(data["source_facts"], ["Python"])
            self.assertEqual(data["flagged_skills"], flags)
            self.assertEqual(data["warnings"], warnings)
            self.assertEqual(data["provider"], "gemini")
            with closing(database.get_connection()) as db:
                row = db.execute("SELECT * FROM drafts WHERE id=?", (data["id"],)).fetchone()
                self.assertEqual(row["text"], text)
                self.assertEqual(row["kind"], kind)
                self.assertEqual(json.loads(row["source_facts"]), ["Python"])
                self.assertEqual(row["created_at"], data["created_at"])
        self.assertEqual(self.client.get("/applications").json(), [])

    def test_invented_facts_rejected(self):
        self.reply = json.dumps(dict(text="Invented", source_facts=["Kubernetes"]))
        data = self.client.post(DRAFT, json={"kind": "resume_bullets"}).json()
        self.assertTrue(data["fallback"])
        self.assertIn("Python", data["source_facts"])
        self.assertNotIn("Invented", data["text"])

    def test_local_and_validation(self):
        for path, body in [(ANALYZE, {}), (DRAFT, {"kind": "cover_letter"})]:
            self.assertEqual(self.client.post(path.replace("1", "9"), json=body).status_code, 404)
            self.assertEqual(self.client.post(path, json=body, headers={"host": "evil.org"}).status_code, 403)
        self.assertEqual(self.client.get("/llm/status", headers={"host": "evil.org"}).status_code, 403)
        self.assertEqual(self.client.post(DRAFT, json={"kind": "send"}).status_code, 422)
        self.assertEqual(self.client.post(ANALYZE, json={"force": 1}).status_code, 422)
        self.assertEqual(self.requests, [])


class Migration(IsolatedDatabase):
    def test_stage_one_upgrade(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                CREATE TABLE internships(id INTEGER PRIMARY KEY, company TEXT, title TEXT,
                    location TEXT, url TEXT UNIQUE, description TEXT, match_score INTEGER,
                    date_found TIMESTAMP, explanation TEXT, missing_skills TEXT);
                INSERT INTO internships VALUES(1,'A','B',NULL,'http://a.org',NULL,42,NULL,'old','[]');
            """)
        for _ in range(2):
            database.initialize_database()
            with closing(database.get_connection()) as db:
                row = db.execute("SELECT * FROM internships").fetchone()
                self.assertEqual((row["match_score"], row["explanation"]), (42, "old"))
                for field in ("analysis", "analysis_provider", "analysis_model", "analyzed_at"):
                    self.assertIsNone(row[field])
                self.assertEqual(db.execute("PRAGMA foreign_key_list(drafts)").fetchone()["table"],
                                 "internships")
