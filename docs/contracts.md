# Application contracts

Source of truth for the current app is backend/app/main.py and backend/app/database.py.

- Import backend.app.main:app from the repository root. FastAPI lifespan(app) calls initialize_database() before serving and performs no shutdown work.
- GET / takes no input and returns 200 JSON {"message":"Internship AI Agent is running!","version":"0.2.0"}.
- GET /health takes no input and returns 200 JSON {"status":"healthy","database":"initialized"}. It performs no live query.
- FastAPI defaults expose GET /openapi.json, /docs, /docs/oauth2-redirect and /redoc. Inspect app.openapi() for generated schemas. No application authentication, custom error handling or middleware.
- DB_PATH resolves to backend/internships.db. get_connection() returns a caller-owned SQLite connection with sqlite3.Row results and foreign_keys enabled. initialize_database() creates missing tables, commits, prints a success message and closes even on failure. Startup adds missing columns and backfills activity in a single write transaction.
- [Complete column and constraint inventory](data-model.md). No built-in background jobs. Framework documentation pages may load external assets in a browser.

## Local data routes

The [HTTP inventory](api.md) defines payloads, errors and sorting. GET and POST /internships, GET /internships/{id}, GET and POST /applications, PATCH /applications/{id}, GET /reminders and GET /objective share local_only. Allowed peers are 127.0.0.1 and ::1 with Host localhost, 127.0.0.1 or [::1] and optional numeric port. The in-process TestClient pair testclient/testserver also works. Other pairs receive 403. No user identity check. Use loopback without proxy headers.

Each request using database() owns a connection closed after commit or rollback. RuleScorer(profile=PROFILE).score(title, company, location, description) returns Match(match_score, explanation, missing_skills). Cohort scoring uses Profile.graduation. GET /objective counts down to Profile.target_date. The model summary includes both dates as month and year. Profile edits affect future inserts. Only score inputs are passed to this interface. See [weights and limitations](../README.md#how-ranking-works).

## Analysis and discovery

The same local guard covers [provider status, analysis and drafts](api.md#stage-2-additions) and [discovery, status and paste import](api.md#stage-3-additions). The latter adds listing provenance, SQLite run history and optional CLI execution. See [provider environment and integrations](../README.md#stage-2--choose-a-provider) and [public ATS sources, DISCOVER_ALLOW_REMOTE_US, DISCOVER_MIN_SCORE, DISCOVER_TIMEOUT_SECONDS and DISCOVER_USER_AGENT](../README.md#stage-3--daily-discovery). Only explicit analysis and drafting can invoke models.
