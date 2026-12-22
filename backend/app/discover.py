"""Run sequential public-board discovery with python -m backend.app.discover."""
import argparse
import io
import json
import os
import re
import sqlite3
import threading
import time
from concurrent.futures import Future
from pathlib import Path
from contextlib import closing, nullcontext, redirect_stdout
from datetime import datetime, timezone

import httpx

from . import database, sources
from .security import audit
from .profile import PROFILE
from .scoring import RuleScorer, graduate_only, mentions


def stamp():
    return datetime.now(timezone.utc).isoformat()


def decide(job, allow_remote=False):
    location = job["location"]
    title = job["title"]
    text = title + " " + job["description"]
    remote = (re.search(r"\bremote\b", location, re.I)
              and re.search(r"\b(?:U\.?S\.?A?|United States)\b", location, re.I)
              and not re.search(r"\b(?:hybrid|on[ -]?site)\b", location, re.I))
    if not mentions(location, PROFILE.locations) and not (allow_remote and remote):
        return False, "outside_area"
    if re.search(r"\b(senior|sr|staff|principal|lead|manager|director|head|iii|iv)\b", title, re.I):
        return False, "senior"
    if re.search(r"\b(?:[5-9]|\d{2,})\s*(?:\+|or more)?\s*(?:years?|yrs?)\b", text, re.I):
        return False, "experience"
    if re.search(r"\b(sales|recruit\w*|marketing|finance|accountant|mechanical|hardware|"
                 r"electrical|designer|customer success|legal|operations|business development|human resources|account executive)\b", title, re.I):
        return False, "unrelated"
    if graduate_only(title, job["description"]):
        return False, "graduate_degree"
    technical = re.search(r"\b(data|platform|systems|cloud|ML|AI|security|embedded|avionics|"
                          r"machine learning|full[ -]stack|front[ -]end|back[ -]end) engineer\w*\b", title, re.I)
    if not (mentions(title, PROFILE.targets) or technical or
            (re.search(r"\b(engineer\w*|intern(ship)?|co[ -]?op|associate|analyst)\b", title, re.I)
             and mentions(job["description"], PROFILE.targets))):
        return False, "unrelated"
    if re.search(r"\b(intern(ship)?|co[ -]?op|new[ -]grad(uate)?|entry[ -]level|early career|"
                 r"university|engineer i|associate|junior|jr)\b", title, re.I):
        return True, "early_career"
    return True, "relevant_non_senior"


def identity(job):
    if job["title"] == "Untitled listing" or job["company"] == "Unknown company":
        return None
    return tuple(" ".join(re.findall(r"[\w+#]+", (job[k] or "").casefold()))
                 for k in ("company", "title", "location"))


def score(job):
    return RuleScorer().score(*(job[k] for k in ("title", "company", "location", "description")))


class Listings:
    """One index per write transaction, or a transient index for dry runs."""
    def __init__(self, db):
        self.db = db
        self.urls = {}
        self.keys = {}
        self.saved = set()
        if db is not None:
            db.execute("BEGIN IMMEDIATE")
            for row in db.execute("SELECT id,url,title,company,location,source,board_key FROM internships ORDER BY id"):
                self.index(row)

    def index(self, row):
        self.urls[row["url"]] = row
        key = identity(row)
        if key:
            if key not in self.keys or self.keys[key]["id"] == row["id"]:
                self.keys[key] = row

    def save(self, job, source, seen, match=None, board_key=None):
        db = self.db
        old = self.urls.get(job["url"]) or self.keys.get(identity(job))
        if old and db is None:
            return old["id"], False
        if old:
            idx = old["id"]
            if old["source"] != source or (old["board_key"] and old["board_key"] != board_key):
                return idx, False
            if board_key and idx in self.saved:
                return idx, False
            self.saved.add(idx)
            if board_key and old["url"] != job["url"]:
                db.execute("UPDATE internships SET url=?, url_changed_at=? WHERE id=?",
                           (job["url"], seen, idx))
                self.urls.pop(old["url"], None)
                self.index(dict(old) | {"url": job["url"]})
            db.execute("UPDATE internships SET last_seen_at=?, board_key=?, misses=0 WHERE id=?",
                       (seen, board_key, idx))
            if not board_key and old["url"] != job["url"]:
                return idx, False
            # Only fill missing manual fields. Never replace user-provided content.
            previous = db.execute("SELECT * FROM internships WHERE id=?", (idx,)).fetchone()
            if source.startswith("manual"):
                for field in ("title", "company", "location", "description"):
                    if previous[field] not in ("Untitled listing", "Unknown company", "", None):
                        job[field] = previous[field]
            if all(job[k] == previous[k] for k in job):
                return idx, False
        if db is None:
            self.index(job | {"id": 0})
            return 0, True
        match = match or score(job)
        values = job | dict(source=source, board=board_key, seen=seen, score=match.match_score,
                            explanation=match.explanation, gaps=json.dumps(match.missing_skills))
        if old:
            db.execute("""UPDATE internships SET title=:title, company=:company, location=:location,
                description=:description, match_score=:score, explanation=:explanation, missing_skills=:gaps,
                analysis=NULL, analysis_provider=NULL, analysis_model=NULL, analyzed_at=NULL WHERE id=:id""",
                       values | {"id": idx})
        else:
            idx = db.execute("""INSERT INTO internships
                (title, company, location, description, url, source, board_key, discovered_at, last_seen_at,
                 match_score, explanation, missing_skills)
                VALUES (:title,:company,:location,:description,:url,:source,:board,:seen,:seen,
                        :score,:explanation,:gaps)""", values).lastrowid
        self.saved.add(idx)
        self.index(job | {"id": idx, "source": source, "board_key": board_key})
        return idx, not old


def configured():
    return [s for s in sources.SOURCES if s["verified"]]


def validate(boards):
    sources.settings()
    minimum = int(os.getenv("DISCOVER_MIN_SCORE") or 0)
    remote = os.getenv("DISCOVER_ALLOW_REMOTE_US", "false").lower()
    if not boards or not 0 <= minimum <= 100 or remote not in ("true", "false", "1", "0"):
        raise ValueError("Invalid discovery configuration or no matching boards")
    return minimum, remote


RUNTIME_SECONDS = 300


class DiscoveryBusy(ValueError):
    pass


def acquire_lock(db):
    # The OS releases this advisory lock on close or process exit. Never
    # unlink the file while another process could have it open.
    filename = db.execute("PRAGMA database_list").fetchone()[2] if db is not None else None
    path = Path(filename or os.getenv("DATABASE_PATH") or database.DB_PATH).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(str(path) + ".discovery.lock", "a+b")
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        raise DiscoveryBusy("Discovery already running") from exc
    return handle


class Budget:
    def __init__(self):
        self.deadline = time.monotonic() + RUNTIME_SECONDS
        self.pending = None

    def remaining(self):
        seconds = self.deadline - time.monotonic()
        if seconds <= 0:
            raise TimeoutError
        return seconds

    def fetch(self, board):
        # A socket timeout alone cannot bound a trickling response. Only
        # the coordinator touches SQLite or publishes progress.
        future = self.pending = Future()

        def read():
            try:
                future.set_result(sources.fetch(board, remaining=self.remaining))
            except Exception as exc:
                future.set_exception(exc)

        try:
            threading.Thread(target=read, daemon=True).start()
        except RuntimeError:
            self.pending = None
            raise
        return future.result(timeout=self.remaining())


def run(db, boards, *, progress=None, started=None):
    try:
        lock = acquire_lock(db)
    except DiscoveryBusy:
        audit("discovery_busy")
        raise
    budget = Budget()
    audit("discovery_start")
    status = "failed"
    try:
        with db if db is not None else nullcontext():
            summary = _run(db, boards, budget, progress, started)
        status = "completed"
        return summary
    except TimeoutError:
        status = "timeout"
        raise
    finally:
        if budget.pending:
            budget.pending.add_done_callback(lambda _: lock.close())
        else:
            lock.close()
        audit("discovery_finish", status=status)


def _run(db, boards, budget, progress, started):
    minimum, remote = validate(boards)
    started = started or stamp()
    totals = dict.fromkeys(("fetched", "accepted", "new", "duplicate", "rejected"), 0)
    reports = []
    preview = Listings(None) if db is None else None
    for board in boards:
        budget.remaining()
        if progress:
            progress(board["company"], reports, totals)
        counts = dict.fromkeys(totals, 0)
        error = None
        try:
            jobs = budget.fetch(board)
            counts["fetched"] = len(jobs)
            accepted = []
            for job in jobs:
                budget.remaining()
                if decide(job, remote in ("true", "1"))[0]:
                    match = score(job) if minimum else None
                    if not minimum or match.match_score >= minimum:
                        accepted.append((job, match))
            counts["accepted"] = len(accepted)
            counts["rejected"] = len(jobs) - len(accepted)
        except httpx.HTTPStatusError as exc:
            error = f"HTTP {exc.response.status_code}"
        except Exception as exc:
            # Untrusted board payloads may fail during decoding or normalization.
            error = type(exc).__name__
        audit("discovery_provider", provider=board["provider"], status="error" if error else "ok")
        budget.remaining()
        if not error:
            seen = stamp()
            listings = preview or Listings(db)
            key = board["provider"] + "/" + board.get("token", board["company"])
            if db is not None:
                # Count presence before filters, including jobs below the score threshold.
                db.execute("UPDATE internships SET misses=min(2,misses+1) WHERE board_key=?", (key,))
                for job in jobs:
                    budget.remaining()
                    prior = listings.urls.get(job["url"]) or listings.keys.get(identity(job))
                    if prior and prior["board_key"] == key:
                        db.execute("UPDATE internships SET misses=0,last_seen_at=? WHERE id=?",
                                   (seen, prior["id"]))
            for job, match in accepted:
                budget.remaining()
                _, created = listings.save(job, board["provider"], seen, match, key)
                counts["new" if created else "duplicate"] += 1
            if db is not None:
                db.commit()  # Never hold the SQLite writer lock during the next fetch.
        reports.append(dict(company=board["company"], provider=board["provider"], error=error, **counts))
        for key in totals:
            totals[key] += counts[key]
    budget.remaining()
    totals["errors"] = sum(r["error"] is not None for r in reports)
    if progress:
        progress(None, reports, totals)
    finished = stamp()
    if db is not None:
        db.execute("INSERT INTO discovery_runs(started_at,finished_at,sources,totals) VALUES(?,?,?,?)",
                   (started, finished, json.dumps(reports), json.dumps(totals)))
    return dict(started_at=started, finished_at=finished, sources=reports, totals=totals)


def cli(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--source")
    parser.add_argument("--company")
    args = parser.parse_args(argv)
    boards = [s for s in configured() if (not args.source or s["provider"] == args.source.lower())
              and (not args.company or args.company.lower() in (s["company"].lower(), s["token"]))]
    try:
        if args.dry_run:
            summary = run(None, boards)
        else:
            with redirect_stdout(io.StringIO()):
                database.initialize_database()
            with closing(database.get_connection()) as db, db:
                summary = run(db, boards)
    except (ValueError, sqlite3.Error, OSError) as exc:
        audit("discovery_error")
        print(json.dumps({"error": type(exc).__name__}))
        return 2
    print(json.dumps(summary))
    return int(summary["totals"]["errors"] == len(boards))


if __name__ == "__main__":
    raise SystemExit(cli())
