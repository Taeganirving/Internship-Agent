import json
import os
from unittest.mock import patch

import httpx

from backend.app import imports, llm, main
from test_stage1 import IsolatedDatabase, JOB, client_for_test


class Wave2(IsolatedDatabase):
    def setUp(self):
        super().setUp()
        self.requests = []
        self.reply = httpx.Response(200, json={"models": [{"name": "llama3.1:latest"}]})
        transport = httpx.MockTransport(self.respond)
        self.enterContext(patch.dict(main.app.dependency_overrides, {
            main.selection: lambda: llm.get_provider(transport)
        }))
        self.client = self.enterContext(client_for_test(main.app))

    def respond(self, request):
        self.requests.append(request)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    def test_health_and_objective(self):
        self.assertEqual(self.client.get("/objective").json()["move_fund_target_usd"], 10000)
        self.assertEqual(self.client.get("/health").status_code, 200)
        with patch.dict(os.environ, {"DATABASE_PATH": str(self.path.parent)}):
            response = self.client.get("/health")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"status": "unhealthy", "database": "unavailable"})
        self.assertNotIn(str(self.path.parent), response.text)
        script = self.client.get("/static/dashboard.js").text
        self.assertIn("target = data.move_fund_target_usd", script)
        self.assertIn("$('progress').max = target", script)
        self.assertIn("{force:true}", script)

    def test_fallback_then_success_and_force(self):
        self.client.post("/internships", json=JOB)
        os.environ["LLM_PROVIDER"] = "gemini"
        fallback = self.client.post("/internships/1/analyze").json()
        self.assertTrue(fallback["fallback"])
        cached = self.client.get("/internships/1/analysis").json()
        self.assertEqual(cached, fallback | {"cached": True})
        os.environ["GEMINI_API_KEY"] = "fake-key"
        fit = dict(fit_score=81, verdict="strong", why_it_fits=["Python"],
                   why_it_might_not=[], missing_skills=[], eligibility_flags=[])
        self.reply = httpx.Response(200, json={"candidates": [
            {"content": {"parts": [{"text": json.dumps(fit)}]}}]})
        fresh = self.client.post("/internships/1/analyze").json()
        self.assertFalse(fresh["fallback"])
        self.assertFalse(fresh["cached"])
        self.assertEqual(self.client.post("/internships/1/analyze").json(), fresh | {"cached": True})
        self.assertEqual(len(self.requests), 1)
        self.assertFalse(self.client.post("/internships/1/analyze", json={"force": True}).json()["cached"])
        self.assertEqual(len(self.requests), 2)

    def test_ollama_status(self):
        os.environ["LLM_PROVIDER"] = "ollama"
        status = self.client.get("/llm/status").json()
        self.assertEqual((status["state"], status["ready"], status["fallback"]), ("ready", True, False))
        self.reply = httpx.Response(200, json={"models": []})
        status = self.client.get("/llm/status").json()
        self.assertEqual((status["state"], status["configured"], status["model_available"]),
                         ("model_missing", True, False))
        self.reply = httpx.ReadTimeout("private timeout")
        response = self.client.get("/llm/status")
        self.assertEqual(response.json()["state"], "unreachable")
        self.assertNotIn("private timeout", response.text)
        os.environ["OLLAMA_BASE_URL"] = "http://outside.example"
        status = self.client.get("/llm/status").json()
        self.assertEqual((status["state"], status["configured"], status["ready"]),
                         ("not_configured", False, False))

    def test_hands_off_and_lookalikes(self):
        with patch.object(imports, "read_page") as read, patch("asyncio.BaseEventLoop.getaddrinfo") as dns:
            for host in ("indeedjobs.com", "www.indeedjobs.com", "a.b.indeedjobs.com"):
                response = self.client.post("/internships/import", json={"url": "https://" + host})
                self.assertEqual(response.json()["source"], "manual_indeed")
                self.assertEqual(response.json()["extraction_status"], "not_fetched_hands_off")
            read.assert_not_called()
            dns.assert_not_called()
        with patch.object(imports, "read_page", side_effect=OSError) as read:
            for host in ("notindeedjobs.com", "indeedjobs.example.com"):
                response = self.client.post("/internships/import", json={"url": "https://" + host})
                self.assertEqual(response.json()["source"], "manual_url")
            self.assertEqual(read.call_count, 2)

    def test_prompt_context_and_rules_draft(self):
        self.client.post("/internships", json=JOB)
        os.environ.update(LLM_PROVIDER="gemini", GEMINI_API_KEY="fake-key")
        fit = dict(fit_score=81, verdict="strong", why_it_fits=["Python"],
                   why_it_might_not=[], missing_skills=[], eligibility_flags=[])
        for path, body, result in [
            ("/internships/1/analyze", {}, fit),
            ("/internships/1/draft", {"kind": "cover_letter"},
             {"text": "Python", "source_facts": ["Python"]}),
        ]:
            self.reply = httpx.Response(200, json={"candidates": [
                {"content": {"parts": [{"text": json.dumps(result)}]}}]})
            self.client.post(path, json=body)
            message = json.loads(self.requests[-1].content)["contents"][0]["parts"][0]["text"]
            context = json.loads(message.splitlines()[-1])["listing"]
            self.assertEqual(context, {k: JOB[k] for k in ("title", "company", "location", "description")})
            self.assertNotIn(JOB["url"], message)
        os.environ["LLM_PROVIDER"] = "rules"
        draft = self.client.post("/internships/1/draft", json={"kind": "cover_letter"}).json()
        self.assertIn(JOB["title"], draft["text"])
        self.assertIn(JOB["company"], draft["text"])
