# SQLite storage

From backend/app/database.py, all four tables have id INTEGER PRIMARY KEY AUTOINCREMENT. All other columns allow NULL unless marked required.

| Table | Columns |
|---|---|
| internships | company TEXT required, title TEXT required, location TEXT, url TEXT required UNIQUE, description TEXT, match_score INTEGER, date_found TIMESTAMP default CURRENT_TIMESTAMP, explanation TEXT, missing_skills TEXT (JSON array), analysis TEXT (JSON with fallback and reason), analysis_provider TEXT, analysis_model TEXT, analyzed_at TIMESTAMP, source TEXT required default 'manual', discovered_at TEXT, last_seen_at TEXT |
| applications | internship_id INTEGER required UNIQUE REFERENCES internships(id), status TEXT required default 'saved', date_applied TIMESTAMP, resume_path TEXT, updated_at TIMESTAMP |
| drafts | All required. internship_id INTEGER REFERENCES internships(id) indexed by drafts_listing, kind TEXT checked against resume_bullets and cover_letter, text TEXT, source_facts TEXT (JSON array), provider TEXT, model TEXT, created_at TIMESTAMP default CURRENT_TIMESTAMP |
| discovery_runs | All required TEXT. started_at and finished_at (UTC), sources (JSON array), totals (JSON object) |

One application per listing. No cascading deletion, stage checks or score bounds. SQLite enforces references on connections opened through get_connection(). Startup inspects PRAGMA table_info, adds missing explanation, missing_skills and updated_at columns plus analysis and provenance fields, and fills null activity from date_applied or current UTC. Legacy scores and status values remain untouched. The API maps status to stage and omits resume_path. Test schema changes on both empty and populated copies and repeat startup before release.
