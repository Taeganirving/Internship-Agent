# SQLite storage

From backend/app/database.py, the original four tables have id INTEGER PRIMARY KEY AUTOINCREMENT. All other columns allow NULL unless marked required.

| Table | Columns |
|---|---|
| internships | company TEXT required, title TEXT required, location TEXT, url TEXT required UNIQUE, description TEXT, match_score INTEGER, date_found TIMESTAMP default CURRENT_TIMESTAMP, explanation TEXT, missing_skills TEXT (JSON array), analysis TEXT (JSON with fallback and reason), analysis_provider TEXT, analysis_model TEXT, analyzed_at TIMESTAMP, source TEXT required default 'manual', discovered_at TEXT, last_seen_at TEXT, board_key TEXT (provider/token), misses INTEGER required default 0, url_changed_at TEXT |
| applications | internship_id INTEGER required UNIQUE REFERENCES internships(id), status TEXT required default 'saved', date_applied TIMESTAMP, resume_path TEXT, updated_at TIMESTAMP |
| drafts | All required. internship_id INTEGER REFERENCES internships(id) indexed by drafts_listing, kind TEXT checked against resume_bullets and cover_letter, text TEXT, source_facts TEXT (JSON array), provider TEXT, model TEXT, created_at TIMESTAMP default CURRENT_TIMESTAMP. Optional listing_hash TEXT (SHA-256 of title, company, location and description), fallback INTEGER and reason TEXT |
| discovery_runs | All required TEXT. started_at and finished_at (UTC), sources (JSON array), totals (JSON object) |

One application per listing. No cascading deletion, stage checks or score bounds. SQLite enforces references on connections opened through get_connection(). Startup inspects PRAGMA table_info, adds missing explanation, missing_skills and updated_at columns plus analysis and provenance fields, and fills null activity from date_applied or current UTC. Legacy scores and status values remain untouched. The API maps status to stage and omits resume_path. Test schema changes on both empty and populated copies and repeat startup before release.

Stage 4 also creates two tables transactionally on startup. move_fund has id INTEGER PRIMARY KEY constrained to 1 and saved_usd INTEGER NOT NULL constrained nonnegative. An absent row reads as zero. sessions has digest TEXT PRIMARY KEY NOT NULL (SHA-256 of the signed token) and expires INTEGER NOT NULL (Unix seconds). Login prunes expired rows and inserts a digest. Logout deletes the current digest. Restoring a backup may restore session records, so rotate the signing secret on recovery.

Stage 5 creates answer_vault with id INTEGER PRIMARY KEY constrained to 1 and answers TEXT NOT NULL (private JSON). An absent row reads as defaults. The private PDF uses the SQLite filename plus .resume.pdf alongside the database. Protect and back up both together. Screenshots and review values stay in process memory. Manual marking and confirmation preserve later stages and existing valid application dates.

The singleton ai_policy row stores rules_only, the UTC day, requests and forced counts for Gemini.


Local SQLite uses WAL, foreign keys and a 1.5 second busy timeout. Discovery holds an operating system lock on the adjacent .discovery.lock file across the run and commits listing writes per board. Only board-owned rows accrue misses. Same-board normalized company, title and location matches can update the URL in place. URL-only changes retain analysis.
