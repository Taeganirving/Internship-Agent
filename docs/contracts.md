# Application contracts

See backend/app/main.py, auth.py and database.py.

- Import backend.app.main:app from the repository root. FastAPI lifespan(app) calls initialize_database() before serving and closes any active Apply session on shutdown.
- GET / serves the protected dashboard HTML. See [login and API access](api.md#access).
- GET /health takes no input and returns 200 JSON {"status":"healthy","database":"initialized"}. It performs no live query.
- Swagger, ReDoc and schema URLs are disabled. Inspect app.openapi() in process. Access middleware sets no-store, no-referrer, nosniff and a same-origin content security policy.
- DATABASE_PATH overrides DB_PATH (backend/internships.db). Missing parent directories are created. get_connection() returns a caller-owned SQLite connection with sqlite3.Row results and foreign_keys enabled. initialize_database() creates missing tables, commits, prints a success message and closes even on failure. Startup adds missing columns and backfills activity in a single write transaction.
- [Complete column and constraint inventory](data-model.md). Only a user-started Apply session runs in the background.

## Access and data routes

The [HTTP inventory](api.md) defines paths, payloads, errors and sorting. See [runtime settings](../README.md#private-deployment) for APP_ENV, APP_PASSWORD_HASH, APP_SESSION_SECRET, APP_COOKIE_SECURE, APP_LOGIN_MAX_ATTEMPTS, APP_LOGIN_LOCK_SECONDS, DATABASE_PATH and Docker PORT. All data routes including PUT /objective/fund, GET /internships/{id}/analysis and GET /internships/{id}/drafts share the dashboard access check. Only explicit development with both credential variables absent uses local_only. Allowed peers are 127.0.0.1 and ::1 with Host localhost, 127.0.0.1 or [::1] and optional numeric port. The in-process TestClient pair testclient/testserver also works. Other pairs receive 403. Use this exception only on loopback without proxy headers. Configured sessions allow remote peers.

Each request using database() owns a connection closed after commit or rollback. RuleScorer(profile=PROFILE).score(title, company, location, description) returns Match(match_score, explanation, missing_skills). Cohort scoring uses Profile.graduation. GET /objective counts down to Profile.target_date. The model summary includes both dates as month and year. Profile edits affect future inserts. Only score inputs are passed to this interface. See [weights and limitations](../README.md#how-ranking-works).

## Analysis and discovery

The same access middleware covers [provider status, analysis and drafts](api.md#stage-2-additions) and [discovery, status and paste import](api.md#stage-3-additions). The latter adds listing provenance, SQLite run history and optional CLI execution. See [provider environment and integrations](../README.md#stage-2--choose-a-provider) and [public ATS sources, DISCOVER_ALLOW_REMOTE_US, DISCOVER_MIN_SCORE, DISCOVER_TIMEOUT_SECONDS and DISCOVER_USER_AGENT](../README.md#stage-3--daily-discovery). Only explicit analysis and drafting can invoke models.

## Fill-only invariant

The [Stage 5 endpoints](api.md#stage-5-apply-assistant) use the existing middleware. One process owns one active session. Only Taegan submits. The browser worker may fill native controls and observe confirmation. It must never click, press keys or invoke submission. No model receives vault data. See [setup and privacy](../README.md#stage-5-apply-assistant).
