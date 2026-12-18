import os

import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "internships.db"


def get_connection():
    # FastAPI may run dependency setup and teardown on different workers.
    path = Path(os.getenv("DATABASE_PATH") or DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize_database():
    connection = get_connection()

    try:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("""
            CREATE TABLE IF NOT EXISTS internships (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company TEXT NOT NULL,
                title TEXT NOT NULL,
                location TEXT,
                url TEXT NOT NULL UNIQUE,
                description TEXT,
                match_score INTEGER,
                date_found TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS applications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                internship_id INTEGER NOT NULL UNIQUE,
                status TEXT NOT NULL DEFAULT 'saved',
                date_applied TIMESTAMP,
                resume_path TEXT,
                FOREIGN KEY (internship_id)
                    REFERENCES internships(id)
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS drafts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                internship_id INTEGER NOT NULL REFERENCES internships(id),
                kind TEXT NOT NULL CHECK(kind IN ('resume_bullets','cover_letter')),
                text TEXT NOT NULL,
                source_facts TEXT NOT NULL,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        connection.execute("CREATE INDEX IF NOT EXISTS drafts_listing ON drafts(internship_id)")
        connection.execute("""
            CREATE TABLE IF NOT EXISTS discovery_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT NOT NULL, finished_at TEXT NOT NULL,
                sources TEXT NOT NULL, totals TEXT NOT NULL
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS move_fund (
                id INTEGER PRIMARY KEY CHECK(id = 1),
                saved_usd INTEGER NOT NULL CHECK(saved_usd >= 0)
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                digest TEXT PRIMARY KEY NOT NULL,
                expires INTEGER NOT NULL
            )
        """)
        connection.execute("""CREATE TABLE IF NOT EXISTS answer_vault (
            id INTEGER PRIMARY KEY CHECK(id=1), answers TEXT NOT NULL
        )""")
        additions = {
            "internships": {"source": "TEXT NOT NULL DEFAULT 'manual'",
                            "discovered_at": "TEXT", "last_seen_at": "TEXT",
                            "explanation": "TEXT", "missing_skills": "TEXT",
                            "analysis": "TEXT", "analysis_provider": "TEXT",
                            "analysis_model": "TEXT", "analyzed_at": "TIMESTAMP"},
            "applications": {"updated_at": "TIMESTAMP"},
        }
        for table, fields in additions.items():
            existing = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
            for field, kind in fields.items():
                if field not in existing:
                    connection.execute(f"ALTER TABLE {table} ADD COLUMN {field} {kind}")
        connection.execute("""
            UPDATE applications SET updated_at = COALESCE(date_applied, CURRENT_TIMESTAMP)
            WHERE updated_at IS NULL
        """)
        connection.commit()
        print("Database initialized successfully!")

    finally:
        connection.close()
