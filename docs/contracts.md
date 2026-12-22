# Application contracts

See backend/app/main.py, auth.py and database.py.

- Import backend.app.main:app from the repository root. FastAPI lifespan(app) calls initialize_database() before serving and closes any active Apply session on shutdown.
- GET / serves the protected dashboard HTML. See [login and API access](api.md#access).
- GET /health queries internships and returns 200 JSON {"status":"healthy","database":"initialized"}, or 503 JSON {"status":"unhealthy","database":"unavailable"} if the query fails.
- Swagger, ReDoc and schema URLs are disabled. Inspect app.openapi() in process. Access middleware sets no-store, Referrer-Policy: same-origin, nosniff and a same-origin content security policy.
- DATABASE_PATH overrides DB_PATH (backend/internships.db). Missing parent directories are created. get_connection() returns a caller-owned SQLite connection with sqlite3.Row results and foreign_keys enabled. initialize_database() creates missing tables, commits, prints a success message and closes even on failure. Startup adds missing columns and backfills activity in a single write transaction.
- [Complete column and constraint inventory](data-model.md). User-started Apply sessions and API discovery jobs run in the background.

Dashboard renderers use text nodes for untrusted strings. SQLite statements bind data as parameters. Only the two internal schema migration statements interpolate identifiers and types from fixed definitions. See [offline checks](testing.md).

## Access and data routes

The [HTTP inventory](api.md) defines paths, payloads, errors and sorting. See [runtime settings](../README.md#keeping-it-private) for APP_ENV, APP_PASSWORD_HASH, APP_SESSION_SECRET, APP_COOKIE_SECURE, APP_LOGIN_MAX_ATTEMPTS, APP_LOGIN_LOCK_SECONDS, DATABASE_PATH and APP_TRUSTED_HOSTS. All data routes including PUT /objective/fund, GET /internships/{id}/analysis and GET /internships/{id}/drafts share the dashboard access check. Only explicit development with both credential variables absent uses local_only. Allowed peers are 127.0.0.1 and ::1 with Host localhost, 127.0.0.1 or [::1] and optional numeric port. The in-process TestClient pair testclient/testserver also works. Other pairs receive 403. Use this exception only on loopback without proxy headers. For hosted access use [Tailscale Serve on the loopback PC](deployment.md). Production requires Secure cookies, a valid hash and an independently generated secret with at least 32 trimmed characters and 12 distinct characters. The cookie authenticates the absolute seven-day deadline. The sessions.expires column stores a sliding 24-hour idle deadline. A protected session check renews only an unexpired digest. Login replaces the presented digest transactionally. Existing 14-day tokens fail verification.

The single worker shares a rolling analysis and drafting limit. A filesystem lock coordinates CLI and API discovery. Local JSON audit events on stderr record authentication, revocation, vault and PDF changes, discovery, AI use, Apply and configuration or security errors. Apply categories record the opt-ins for that start. Audit excludes credentials, cookies, prompts, field values, files, screenshots, URL paths and query strings.

Each request using database() owns a connection closed after commit or rollback. RuleScorer(profile=PROFILE).score(title, company, location, description) returns Match(match_score, explanation, missing_skills). Cohort scoring uses Profile.graduation. GET /objective counts down to Profile.target_date and uses Profile.move_fund_target_usd. The model summary includes both dates as month and year. Profile edits affect future inserts. Only score inputs are passed to this interface. See [weights and limitations](../README.md#what-it-does).

Listing eligibility is derived at read time from the current title and description using graduate_only(). Default listing reads omit graduate-only records; detail and include_ineligible=true expose them with an ineligibility reason. No records are deleted, and application, reminder and objective history includes tracked ineligible listings.

## Analysis and discovery

The same access middleware covers [provider status, analysis and drafts](api.md#stage-2-additions) and [discovery, status and paste import](api.md#stage-3-additions). The latter adds listing provenance, SQLite run history and optional CLI execution. See [provider environment and integrations](../README.md#ai-options) and [public ATS sources, DISCOVER_ALLOW_REMOTE_US, DISCOVER_MIN_SCORE, DISCOVER_TIMEOUT_SECONDS and DISCOVER_USER_AGENT](../README.md#daily-use). Only explicit analysis and drafting can invoke models.

Rules are the default even with a Gemini key. Explicit `LLM_PROVIDER=gemini` remains an opt-in. The singleton SQLite ai_policy row stores a rules-only override and atomic daily counters for Gemini requests and forced analyses. Reservations commit before network I/O. The limits are 50 attempts and 10 forced analyses within that total per UTC day. AI audit events include provider and model. Cached results retain provenance across provider changes.

Provider JSON reads stop at 256 KiB and require identity encoding. Analysis accepts strict scores from 0 through 100, enumerated verdicts and up to 32 allowed entries per array from rule results or profile facts. Drafts must match the grounded template or list verified facts with matching citations. Suspicious listing patterns bypass providers. These heuristics and common hidden HTML filters cannot establish that a listing is honest. Review every result.

Each fixed ATS host allows one outstanding request and a 250 ms gap. Process-local cooldowns honor Retry-After seconds and HTTP dates on 429 or 503, defaulting to 60 seconds. Skip cooling hosts without retrying. Limit each board to 16 MiB of uncompressed JSON and preserve per-board errors.

Manual saves never fetch. Both manual and import reject credentials and warn on possible token parameters. HTTP is manual-only with a warning. For import, validate every DNS answer and pin one public IP with the original HTTPS hostname for Host and TLS. Never follow redirects. Reject encoded responses and stop at 1,000,000 bytes or the configured timeout.

## Fill-only invariant

The [Stage 5 endpoints](api.md#stage-5-apply-assistant) use the existing middleware. One process owns one active session. Only Taegan submits. The browser worker may fill native controls and observe confirmation. Its only permitted click is a unique visible option in a recognized input’s linked ARIA listbox matching the approved answer after case and whitespace normalization. It must never click buttons, press keys or invoke submission. Missing or ambiguous matches stay unanswered and the worker attempts to clear its own search text when safe. No model receives vault data. See [setup and privacy](../README.md#apply-help).

Apply uses only an explicitly selected cover letter. Vault deletion discards active review. Submission recording preserves later stages. See [API](api.md) for draft versioning, board closure and retry behavior and [storage](data-model.md) for additive columns and discovery locking.

## Stage 5 Apply Assistant

Apply accepts HTTPS on port 443. The exact ATS hosts are `jobs.lever.co`, `jobs.eu.lever.co`, `jobs.ashbyhq.com`, `boards.greenhouse.io` and `job-boards.greenhouse.io`. All other permitted hosts require a fresh confirmation bound to the initiating login, listing, company, full destination, categories and draft version. Trust never extends to sibling hosts. Only the same origin or an exact ATS can be a new document destination. Recognized short links, credentials, hands-off services and configured manual domains stop automation. Browser routing checks each HTTP redirect before proceeding, blocks service workers and WebSockets, and rejects non-GET/HEAD requests during automatic filling. Some dynamic forms will require manual entry. Never use Apply to bypass site rules or CAPTCHA.

The vault summary exposes presence only. A separate explicit choice permits custom demographics to be stored. Per-start sharing is independent. Only selected fields reach the filler. Hidden controls are skipped apart from clearly identified resume file inputs with resume consent. The latest cover letter must be current, match a reviewed ID and pass the same source check as Copy. No automatic submission or bulk operation is provided.

Review entries and PNG stay in memory and are accessible only to the initiating dashboard session during review. Logout or login rotation for that session, logout everywhere, discard, timeout, closure or marking ends access. Development loopback without credentials retains its single local identity and disables screenshot capture and access. Reveals expire on screen after 30 seconds. Data already seen, copied or collected by a site cannot be revoked.

### Apply field matching

Exact question aliases can use selected vault facts, including graduation year and month derived from the saved date. Apply does not read the profile for missing answers. Major, salary, legal attestations and unmatched prompts stay manual. Native selects and radios compare displayed options ignoring case and whitespace. Native checkboxes support a recognized single Yes/No question or an exact labeled option for an approved choice, degree or demographic answer. The worker sets checked state without clicking. A site may ignore a synthetic change, so verify the form before submitting.

Review uses fixed category names and a short list of recognizable question prompts. Other labels fall back to a numbered browser check to avoid reflecting personal information from the page.

Unknown-employer preview uses the bundled publicsuffixlist snapshot dated 2026-12-20, including private suffixes. Invalid hosts, bare suffixes and unavailable lookup return 403 for manual handling. Update by deliberately bumping the requirements pin and testing domain boundaries. Never fetch suffix data at runtime. See [configuration](configuration.md).
