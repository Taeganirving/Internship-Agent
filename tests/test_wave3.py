from contextlib import closing
from datetime import date
from threading import Timer
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from backend.app import assistant, database, discover, llm, main, sources
from test_stage1 import JOB, IsolatedDatabase, client_for_test


class Wave3(IsolatedDatabase):
    def setUp(self):
        super().setUp()
        self.c = self.enterContext(client_for_test(main.app))
        self.db = self.enterContext(closing(database.get_connection()))

    def test_record(self):
        for i, stage in enumerate([None, "saved", "applied", "interviewing", "offer", "rejected"], 1):
            self.c.post("/internships", json=JOB | dict(url=JOB["url"] + str(i)))
            if stage:
                with self.db:
                    self.db.execute("INSERT INTO applications(internship_id,status,date_applied) VALUES(?,?,?)",
                                    (i, stage, None if stage == "saved" else "2020-01-01"))
            assistant.record(i)
            assistant.record(i)
            row = self.c.get("/applications").json()[0]
            self.assertEqual(row["stage"], "applied" if not stage or stage == "saved" else stage)
            applied = date.fromisoformat(row["date_applied"])
            self.assertEqual(applied, date(2020, 1, 1) if stage and stage != "saved" else main.now().date())
        self.assertEqual(len(self.c.get("/applications").json()), 6)

    def test_draft_choice(self):
        self.c.post("/internships", json=JOB)
        path = "/internships/1"
        provider = SimpleNamespace(name="rules", model="fake")
        for text, reason in [("Python", None), ("Python: Kubernetes", "timeout")]:
            result = llm.Draft(text=text, source_facts=["Python"])
            with patch.object(llm, "run", return_value=(result, provider, reason)):
                data = self.c.post(path + "/draft", json={"kind": "cover_letter"}).json()
            self.assertFalse(data["stale"])
            self.assertTrue(data["listing_hash"])
        for field in ("company", "title", "description", "location"):
            with self.db:
                self.db.execute(f"UPDATE internships SET {field}='changed'")
            warning, clean = self.c.get(path + "/drafts").json()
            self.assertTrue(clean["stale"] and warning["stale"])
            self.assertTrue(warning["fallback"] and warning["warnings"])
            with self.db:
                self.db.execute(f"UPDATE internships SET {field}=?", (JOB[field],))
        with self.db:
            self.db.execute("UPDATE drafts SET listing_hash=NULL WHERE id=1")
        self.assertTrue(self.c.get(path + "/drafts").json()[1]["stale"])
        with patch.object(assistant, "start", return_value={}) as start:
            def apply(version=None):
                options = {} if version is None else dict(categories=["cover_letter"], reviewed_draft_id=version)
                preview = self.c.post(path + "/apply/preview", json=options).json()
                options["trust_this_domain"] = preview["challenge"]
                return self.c.post(path + "/apply", json=options)

            self.assertEqual(apply().status_code, 201)
            self.assertEqual(start.call_args.args[4], "")
            for version in (1, 2, 3):
                self.assertEqual(apply(version).status_code, 409)
            start.assert_called_once()
            result = llm.Draft(text="Python", source_facts=["Python"])
            with patch.object(llm, "run", return_value=(result, provider, "timeout")):
                latest = self.c.post(path + "/draft", json={"kind": "cover_letter"}).json()
            self.assertTrue(latest["fallback"])
            self.assertEqual(apply(latest["id"]).status_code, 201)
            self.assertEqual(start.call_args.args[4], "Python")
            with self.db:
                self.db.execute("UPDATE internships SET title='changed'")
            self.assertEqual(apply(latest["id"]).status_code, 409)
            self.assertEqual(start.call_count, 2)

    def test_snapshots(self):
        board = dict(provider="lever", company="Amazon", token="fake")
        moved = JOB | dict(url="https://example.org/moved")
        with patch.object(sources, "fetch", side_effect=[[JOB], [moved], [], ValueError(), [], [moved]]):
            def snapshot():
                discover.run(self.db, [board])
                return self.c.get("/internships").json()

            snapshot()
            self.c.post("/applications", json={"internship_id": 1, "stage": "offer"})
            job, = snapshot()
            self.assertEqual(job["url"], moved["url"])
            self.assertTrue(job["url_changed_at"])
            self.assertTrue(snapshot())
            self.assertTrue(snapshot())
            self.assertFalse(snapshot())
            self.assertTrue(self.c.get("/internships/1").json()["possibly_closed"])
            self.assertEqual(snapshot()[0]["id"], 1)
            self.assertEqual(self.c.get("/applications").json()[0]["stage"], "offer")

    def test_failed_snapshots_never_advance_closure(self):
        board = dict(provider="greenhouse", token="fake", company=JOB["company"])
        with patch.object(sources, "fetch", side_effect=[[JOB], []]):
            discover.run(self.db, [board])
            discover.run(self.db, [board])
        gates = {host: sources.HostGate() for host in sources.GATES}
        request = httpx.Request("GET", JOB["url"])
        with patch.object(sources, "GATES", gates), patch.object(httpx.Client, "stream") as stream:
            for code, headers, error in [
                (200, {"Link": '<https://example.org/page2>; rel="next"'}, "ValueError"),
                (206, {}, "ValueError"),
                (429, {"Retry-After": "60"}, "HTTP 429"),
                (200, {}, "HostBackoff"),
            ]:
                stream.return_value.__enter__.return_value = httpx.Response(
                    code, request=request, headers=headers, json={"jobs": []})
                report = discover.run(self.db, [board])
                self.assertEqual(report["sources"][0]["error"], error)
                self.assertEqual(self.db.execute("SELECT misses FROM internships").fetchone()[0], 1)
            self.assertEqual(stream.call_count, 3)
        with patch.object(sources, "fetch", return_value=[]):
            discover.run(self.db, [board])
        self.assertTrue(self.c.get("/internships/1").json()["possibly_closed"])

    def test_unreadable_vault(self):
        with self.db:
            self.db.execute("INSERT INTO answer_vault VALUES(1, 'private-invalid')")
        for response in (self.c.get("/vault"), self.c.put("/vault", json={"city": "Seattle"})):
            self.assertEqual(response.status_code, 503)
            self.assertNotIn("private-invalid", response.text)
        self.assertEqual(self.c.delete("/vault").status_code, 200)

    def test_partial_board(self):
        board = dict(provider="greenhouse", company="Amazon", token="fake")
        for code, payload in [(206, {"jobs": []}), (200, {"jobs": [], "meta": {"total": 2}})]:
            response = httpx.Response(code, json=payload, request=httpx.Request("GET", JOB["url"]))
            with patch.object(httpx.Client, "stream") as stream:
                stream.return_value.__enter__.return_value = response
                with self.assertRaisesRegex(ValueError, "Partial board"):
                    sources.fetch(board)

    def test_overlap(self):
        boards = [dict(provider="lever", token="fake", company="Amazon")]

        def fetch(board, *, remaining):
            with closing(database.get_connection()) as other:
                with self.assertRaisesRegex(ValueError, "already running"):
                    discover.run(other, boards)
                other.execute("BEGIN IMMEDIATE")
            return []

        with patch.object(sources, "fetch", side_effect=fetch) as mock:
            self.assertEqual(discover.run(self.db, boards)["totals"]["errors"], 0)
            mock.assert_called_once()

    def test_busy(self):
        self.db.execute("BEGIN IMMEDIATE")
        release = Timer(.15, self.db.commit)
        release.start()
        self.assertEqual(self.c.post("/internships", json=JOB).status_code, 201)
        release.join()
        self.db.execute("BEGIN IMMEDIATE")
        response = self.c.post("/applications", json={"internship_id": 1})
        self.assertEqual(response.status_code, 503)
        self.assertTrue(response.json()["retryable"])

    def test_bad_rows(self):
        self.c.post("/internships", json=JOB)
        self.db.executescript("""
            PRAGMA foreign_keys=OFF;
            UPDATE internships SET analysis='bad',missing_skills='{}',location=NULL,description=NULL;
            INSERT INTO applications(internship_id,status) VALUES(1,'unexpected'),(2,'saved');
            INSERT INTO discovery_runs(started_at,finished_at,sources,totals) VALUES('a','b','bad','bad');
            INSERT INTO drafts(internship_id,kind,text,source_facts,provider,model)
            VALUES(1,'cover_letter','test','bad','fake','fake'),(2,'cover_letter','test','[]','fake','fake');
        """)
        self.assertEqual(self.c.get("/internships").json()[0]["missing_skills"], [])
        self.assertIsNone(self.c.get("/internships/1/analysis").json())
        self.assertTrue(self.c.get("/internships/1/drafts").json()[0]["warnings"])
        self.assertEqual(self.c.get("/objective").json()["applications_sent"], 0)
        self.assertEqual(len(self.c.get("/applications").json()), 2)
        self.assertEqual(self.c.get("/reminders").json(), [])
        self.assertTrue(self.c.get("/discover/status").json()["last_run"]["warning"])


class Upgrade(IsolatedDatabase):
    def test_populated_drafts(self):
        with closing(database.get_connection()) as db:
            db.executescript("""
                CREATE TABLE drafts(id INTEGER PRIMARY KEY, internship_id INTEGER, kind TEXT,
                    text TEXT, source_facts TEXT, provider TEXT, model TEXT, created_at TEXT);
                INSERT INTO drafts VALUES(1,1,'cover_letter','old','["Python"]','rules','fake',NULL);
            """)
        for _ in range(2):
            database.initialize_database()
        with client_for_test(main.app) as client:
            client.post("/internships", json=JOB)
            row, = client.get("/internships/1/drafts").json()
            self.assertTrue(row["stale"])
            self.assertIsNone(row["fallback"])
            self.assertEqual(row["text"], "old")
