import sqlite3
from unittest.mock import patch

from backend.app import main
from test_stage1 import IsolatedDatabase, NOW, client_for_test


class GraduateHistory(IsolatedDatabase):
    def test_old_database_listings_and_history(self):
        db = sqlite3.connect(self.path)
        db.executescript("""
            CREATE TABLE internships(id INTEGER PRIMARY KEY AUTOINCREMENT, company TEXT NOT NULL,
              title TEXT, location TEXT, url TEXT NOT NULL UNIQUE, description TEXT,
              match_score INTEGER, date_found TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE applications(id INTEGER PRIMARY KEY AUTOINCREMENT,
              internship_id INTEGER NOT NULL UNIQUE REFERENCES internships(id),
              status TEXT NOT NULL DEFAULT 'saved', date_applied TIMESTAMP, resume_path TEXT);
        """)
        cases = [
            ("Intern", "PhD required.", False),
            ("Intern", "Currently pursuing a Ph.D./Master's.", False),
            ("Intern", "Must be a graduate student.", False),
            ("Software Intern Ph.D.", "", False),
            ("Intern", "Bachelor's degree, master's degree or equivalent experience.", True),
            ("Intern", "Master's optional.", True),
            ("Intern", "Master's not required.", True),
            ("Software Intern - Scrum Master", "", True),
            ("Intern", "Mastery of master data.", True),
            ("Intern", "PhD preferred.", True),
            ("Intern", "Collaborate with PhD researchers.", True),
            (None, None, True),
        ]
        for i, (title, description, _) in enumerate(cases, 1):
            db.execute("""INSERT INTO internships(company,title,url,description,match_score)
                          VALUES(?,?,?,?,?)""",
                       ("Example", title, f"https://example.org/{i}", description, i))
        db.execute("""INSERT INTO applications(internship_id,status,date_applied)
                      VALUES(1,'applied','2020-01-01')""")
        db.commit()
        db.close()

        with patch.object(main, "now", return_value=NOW), client_for_test(main.app) as client:
            expected = {i for i, (_, _, eligible) in enumerate(cases, 1) if eligible}
            for sort in ("match_score", "newest"):
                jobs = client.get("/internships", params={"sort": sort}).json()
                self.assertEqual({job["id"] for job in jobs}, expected)
                self.assertTrue(all(job["eligible"] and job["ineligibility_reason"] is None
                                    for job in jobs))
                self.assertEqual([job["id"] for job in jobs], sorted(expected, reverse=True))
            jobs = client.get("/internships?include_ineligible=true").json()
            self.assertEqual(len(jobs), len(cases))
            for job in jobs:
                eligible = cases[job["id"] - 1][2]
                self.assertEqual(job["eligible"], eligible)
                self.assertEqual(job["ineligibility_reason"],
                                 None if eligible else "graduate_degree")
                self.assertEqual(client.get(f"/internships/{job['id']}").json(), job)
            self.assertEqual(client.get("/applications").json()[0]["internship_id"], 1)
            self.assertEqual(client.get("/reminders").json()[0]["internship_id"], 1)
            self.assertEqual(client.get("/objective").json()["total_applications"], 1)
            self.assertEqual(client.patch("/applications/1", json={"stage": "interviewing"})
                             .json()["internship_id"], 1)

        db = sqlite3.connect(self.path)
        try:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM internships").fetchone()[0],
                             len(cases))
            self.assertEqual(db.execute("SELECT internship_id FROM applications").fetchone()[0],
                             1)
        finally:
            db.close()
