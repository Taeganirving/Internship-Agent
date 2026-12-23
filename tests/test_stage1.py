import os
import asyncio
import selectors
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app import database, main
from backend.app.scoring import RuleScorer

NOW = datetime(2026, 12, 17, 12, tzinfo=timezone.utc)
JOB = dict(title="Software Engineering Intern", company="Amazon", location="Seattle",
           description="Graduating 2027. Python SQL C++ Git MySQL Java Docker",
           url="https://example.org/job")


class Scoring(unittest.TestCase):
    def test_graduation_cohort(self):
        scorer = RuleScorer()

        def points(description):
            return scorer.score("Software Intern", "Firm", "Seattle", description).match_score

        baseline = points("")
        self.assertEqual(points("Class of 2027"), baseline + 10)
        self.assertEqual(points("Class of 2028"), baseline - 10)

    def test_fit(self):
        score = RuleScorer().score
        args = {k: v for k, v in JOB.items() if k != "url"}
        match = score(**args)
        self.assertEqual(match, score(**args))
        self.assertEqual(match.match_score, 100)
        self.assertEqual(match.missing_skills, ["Java", "Docker"])
        for reason in ("Seattle", "Target role", "Early career", "senior", "Graduation",
                       "Matching skills", "C++", "Docker", "+25", "+10", "+20"):
            self.assertIn(reason, match.explanation)
        for delta in [dict(location="Boston"), dict(title="Senior Software Engineer"),
                      dict(description=args["description"] + " 5+ years required"),
                      dict(description=args["description"].replace("2027", "2026")),
                      dict(description="Graduating 2027")]:
            self.assertLess(score(**(args | delta)).match_score, 100)
        self.assertEqual(score("Senior Manager", "Firm", "NY", "").match_score, 0)


class IsolatedDatabase(unittest.TestCase):
    def setUp(self):
        env = {"APP_ENV": "development", "PATH": os.environ.get("PATH", os.defpath)}
        self.enterContext(patch.dict(os.environ, env, clear=True))
        folder = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.db"
        self.enterContext(patch.object(database, "DB_PATH", self.path))


class Storage(IsolatedDatabase):
    def test_upgrade(self):
        db = sqlite3.connect(self.path)
        db.executescript("""
            CREATE TABLE internships(id INTEGER PRIMARY KEY AUTOINCREMENT, company TEXT NOT NULL,
              title TEXT NOT NULL, location TEXT, url TEXT NOT NULL UNIQUE, description TEXT,
              match_score INTEGER, date_found TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE applications(id INTEGER PRIMARY KEY AUTOINCREMENT,
              internship_id INTEGER NOT NULL UNIQUE REFERENCES internships(id),
              status TEXT NOT NULL DEFAULT 'saved', date_applied TIMESTAMP, resume_path TEXT);
            INSERT INTO internships(company,title,url,match_score) VALUES ('A','B','https://a.org',42);
            INSERT INTO applications(internship_id,status,date_applied,resume_path)
              VALUES(1,'applied','2020-01-01','private');
        """)
        db.close()
        for _ in range(2):
            with client_for_test(main.app) as client:
                self.assertEqual(client.get("/internships/1").json()["match_score"], 42)
                duplicate = JOB | {"url": "https://a.org"}
                self.assertEqual(client.post("/internships", json=duplicate).status_code, 409)
                row = client.get("/reminders").json()[0]
                self.assertEqual(row["updated_at"], "2020-01-01")
                self.assertNotIn("resume_path", row)
        db = database.get_connection()
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT resume_path FROM applications").fetchone()[0], "private")
        with self.assertRaises(sqlite3.IntegrityError):
            db.execute("INSERT INTO applications(internship_id) VALUES(2)")
        with self.assertRaises(sqlite3.IntegrityError):
            db.execute("INSERT INTO internships(company,title,url) SELECT company,title,url FROM internships")


class API(IsolatedDatabase):

    def client(self):
        self.clock = self.enterContext(patch.object(main, "now", return_value=NOW))
        return self.enterContext(client_for_test(main.app))

    def test_boot_and_listings(self):
        c = self.client()
        self.assertIn("Project Seattle", c.get("/").text)
        self.assertEqual(c.get("/health").json(), {"status": "healthy", "database": "initialized"})
        objective = c.get("/objective").json()
        self.assertEqual(objective["target_date"], "2028-01-01")
        self.assertEqual(objective["move_fund_target_usd"], 10000)
        self.assertEqual(objective["days_remaining"], 380)
        response = c.post("/internships", json=JOB)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(c.get("/internships/1").json(), response.json())
        self.assertEqual(c.post("/internships", json=JOB).status_code, 409)
        self.assertEqual(c.post("/internships", json=dict(title="Clerk", company="A",
                                                           url="http://example.org/2")).status_code, 201)
        self.assertEqual(c.get("/internships?sort=match_score").json()[0], response.json())
        self.assertEqual(c.get("/internships?sort=newest").json()[0]["id"], 2)
        self.assertEqual(c.get("/internships/3").status_code, 404)

    def test_tracking(self):
        c = self.client()
        c.post("/internships", json=JOB)
        body = {"internship_id": 1}
        self.assertEqual(c.post("/applications", json=body).status_code, 201)
        self.assertEqual(c.post("/applications", json=body).status_code, 409)
        for stage in ("saved", "applied", "interviewing", "offer", "rejected"):
            row = c.patch("/applications/1", json={"stage": stage}).json()
            self.assertEqual(row["stage"], stage)
            self.assertEqual(c.get("/applications").json(), [row])
            obj = c.get("/objective").json()
            self.assertEqual(obj["total_applications"], 1)
            self.assertEqual(obj["applications_sent"], int(stage != "saved"))
            self.assertEqual(obj["counts_by_stage"][stage], 1)
            self.assertEqual(len(obj["counts_by_stage"]), 5)
        self.assertEqual(c.patch("/applications/1", json={"date_applied": "2026-12-10"}).json()["date_applied"], "2026-12-10")

    def test_reminders(self):
        c = self.client()
        c.post("/internships", json=JOB)
        c.post("/applications", json=dict(internship_id=1, stage="applied", date_applied="2026-11-01"))
        self.assertEqual(len(c.get("/reminders").json()), 1)
        c.patch("/applications/1", json={"stage": "applied"})
        self.clock.return_value = NOW + timedelta(days=7, seconds=-1)
        self.assertEqual(c.get("/reminders").json(), [])
        self.clock.return_value += timedelta(seconds=1)
        self.assertEqual(len(c.get("/reminders").json()), 1)
        c.patch("/applications/1", json={"stage": "interviewing"})
        self.clock.return_value += timedelta(days=8)
        self.assertEqual(c.get("/reminders").json(), [])

    def test_validation(self):
        c = self.client()
        for change in (dict(title=" "), dict(company=""), dict(url="javascript:alert(1)"),
                       dict(url="https:///bad"), dict(match_score=99)):
            self.assertEqual(c.post("/internships", json=JOB | change).status_code, 422)
        self.assertEqual(c.post("/applications", json={"internship_id": 1}).status_code, 404)
        self.assertEqual(c.patch("/applications/2", json={"stage": "offer"}).status_code, 404)
        for body in ({}, {"stage": None}, {"stage": "sent"}, {"date_applied": "2026-02-30"},
                     {"date_applied": "2027-01-01"}, {"date_applied": 123}):
            self.assertEqual(c.patch("/applications/1", json=body).status_code, 422)
        self.assertEqual(c.post("/applications", json=dict(internship_id=1, date_applied="2020-01-01")).status_code, 422)

    def test_access(self):
        for peer, host, status in [("192.0.2.1", "localhost", 403), ("127.0.0.1", "evil.org", 403),
                                   ("127.0.0.1", "localhost", 200)]:
            with client_for_test(main.app, client=(peer, 123), base_url="http://" + host) as c:
                for path in ("internships", "applications", "reminders", "objective"):
                    self.assertEqual(c.get("/" + path).status_code, status)
                if status == 403:
                    self.assertEqual(c.post("/internships", json=JOB).status_code, 403)


class OfflineSelector(selectors.DefaultSelector):
    """Bound waits when sandbox socket restrictions suppress asyncio wakeups."""
    def select(self, timeout=None):
        return super().select(0.002 if timeout is None else min(timeout, 0.002))


def client_for_test(app, **kwargs):
    return TestClient(app, backend_options={
        "loop_factory": lambda: asyncio.SelectorEventLoop(OfflineSelector())
    }, **kwargs)
