# Project Seattle · Internship Agent

Taegan will graduate in December 2027 and aims to sign a Seattle software job offer by January 2028. This single-user FastAPI app ranks internships and entry-level full-time roles, including aviation software and Amazon openings. It keeps a short list, tracks applications and shows which ones need follow-up.

**Discover listings daily or enter them manually.** See [Stage 3](#stage-3--daily-discovery) to run a search. Enter the fields you have, inspect the reasons and skill gaps, then save a listing. After applying yourself, change its stage to `applied`. Check reminders when you return. Recording a stage only writes to SQLite.

## Boundaries

- LinkedIn is hands-off. A recommendation can include a link. No login, scraping, automation or applying through LinkedIn.
- Taegan reviews and clicks submit. Drafts are stored in SQLite. Apply can fill the latest cover letter on a trusted site.
- Host only behind [private login and HTTPS](#private-deployment). SQLite is unencrypted. Protect the disk and backups.
- **Development only** — without credentials, explicit `APP_ENV=development` allows local processes with a loopback peer and Host to read and change all data. Never expose this mode through a proxy, public interface or tunnel.

## Run locally

Use Python 3.12 from the repository root. Before upgrading an existing database, stop the app and [back up the complete SQLite file set](docs/runbooks/restore.md). Startup adds columns in a transaction and fills missing activity times. To roll back, restore that backup and its matching code together.

```sh
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements.txt
python3 -m unittest discover -s tests -v
APP_ENV=development python3 -m uvicorn backend.app.main:app --host 127.0.0.1 --no-proxy-headers
```

Installation needs a package source or cache. With the supplied sandbox packages, skip installation and set `export PYTHONPATH="$HOME/.local/lib/python3.12/site-packages"` before tests or startup. Tests use temporary databases. The service uses private, Git-ignored `backend/internships.db`. No API key is needed. Open `http://127.0.0.1:8000/` for the dashboard. Use Listings for job discovery, ranking, analysis and saved drafts, Pipeline to record stages and dates, Reminders for follow-up and Add listing for link imports or manual entry. The objective shows current counts and an editable move fund starting at zero. Offline use supports manual entry and rules. Discovery, public page extraction and hosted inference need connectivity.

## Try a listing

These curl examples assume loopback development without credentials. For hosted requests see [private deployment](#private-deployment).

```sh
base=http://127.0.0.1:8000
curl "$base/health"
curl -H 'Content-Type: application/json' "$base/internships" -d '{
  "title":"Software Engineering Intern", "company":"Example Air",
  "location":"Seattle", "url":"https://example.org/jobs/42",
  "description":"Class of 2027. Python, SQL and Docker."
}'
curl "$base/internships?sort=match_score"
curl "$base/internships/1"
curl -H 'Content-Type: application/json' "$base/applications" -d '{"internship_id":1}'
curl -X PATCH -H 'Content-Type: application/json' "$base/applications/1" -d '{"stage":"applied"}'
curl "$base/reminders"
curl "$base/objective"
```

Use the returned listing and application IDs in place of each `1` on a populated database. This example scores 85 and flags Docker. The URL is stored without fetching it.

## API reference

| Method and path | Input and result |
|---|---|
| GET / · GET /health | Private dashboard HTML and public startup status. Health does not query the database. |
| GET /login · POST /login · POST /logout | Password form, session creation and sign-out. |
| PUT /objective/fund | Save whole dollars with `{"saved_usd":0}`. Returns the objective. |
| GET /internships/{id}/analysis · GET /internships/{id}/drafts | Cached analysis or null and draft history newest first. |
| POST /internships | Required nonblank title, company and absolute HTTP(S) url. Optional location and description. Returns the scored listing. |
| GET /internships | Array by descending match_score, newest ID first on ties. Use `?sort=newest` for descending ID only. |
| GET /internships/{id} | One listing with score, explanation and missing_skills. |
| GET /llm/status | Effective provider, model, configuration, threshold and fallback reason. No connectivity check. |
| POST /internships/{id}/analyze | Optional `{"force":true}` refreshes analysis. Returns 200 with fit, concerns, eligibility, provenance and cache status. |
| POST /internships/{id}/draft | `{"kind":"cover_letter"}` or `{"kind":"resume_bullets"}`. Returns 201 with saved text, facts, provenance and warnings. |
| POST /applications | One per internship_id. Optional stage defaults to saved. Optional date_applied. |
| PATCH /applications/{id} | Provide stage, date_applied or both. Returns the updated record. |
| GET /applications | Tracking records including saved, newest ID first. |
| GET /reminders | Applied records inactive for at least seven full days. No notifications are sent. |
| GET /objective | UTC days remaining until the January 1, 2028 job target (minimum zero), counts by current stage, total records and sent count. |

Creates return 201. Reads and updates return 200. Errors include 403 for denied access, 404 for missing records, 409 for duplicate URLs or tracking records and 422 for invalid input. See [wire contracts](docs/api.md).

Stages are `saved`, `applied`, `interviewing`, `offer` and `rejected`. Sent counts all current non-saved records. Saved clears the application date. Other stages default to today in UTC if no date exists. Use YYYY-MM-DD through today. An earlier date on creation or first leaving saved starts the reminder clock at midnight UTC that day. Subsequent updates reset it to now, including a same-stage check-in.

## How ranking works

[Profile settings](backend/app/profile.py) hold Taegan’s education, experience, skills, target terms and cities. [RuleScorer](backend/app/scoring.py) matches words without regard to case. A recognized Seattle-area city adds 25, target terms 20, early-career wording 20 and each matching skill 5 up to 25. A graduation year match adds 10, a different stated cohort subtracts 10 and no cohort scores zero. A senior title or experience signal such as “5+ years” subtracts 40 once. A graduate-degree requirement or graduate-only audience subtracts 10 points on manually added listings. The total is limited to 0–100.

The score ranks listings for review. It cannot establish eligibility or distinguish every preferred skill from a requirement. Gaps come from a finite vocabulary and carry no separate penalty. Experience and degree inform drafts. Existing scores stay as recorded when settings change.

[FastAPI](backend/app/main.py) validates requests, calls the scorer on insert and manages tracking. [SQLite](backend/app/database.py) preserves unique URLs and one application per listing. Ordinary code handles validation, ranking, deduplication, dates, storage and counts. The [provider layer](backend/app/llm/) adds a second opinion on fit and eligibility and writes drafts on request. Its score never changes the ranking.

## Stage 2 · Choose a provider

Set `LLM_PROVIDER` in the shell that starts Uvicorn. Restart after changing the environment. With no setup, Gemini is selected but the app runs on rules until a key is present.

- **gemini** is the default for hosted analysis. Create a key in Google AI Studio. Set it privately on your computer. Never paste it into chat, code or Git. The app reads only the environment. Git ignores `.env` and the app does not load it.
- **ollama** keeps inference local with a local model. Install Ollama, start it on this computer, run `ollama pull llama3.1`, then `export LLM_PROVIDER=ollama`. Change `OLLAMA_MODEL` to another installed local model as needed. `OLLAMA_BASE_URL` defaults to `http://localhost:11434` and accepts loopback only. No key needed.
- **rules** uses the original scorer and deterministic templates without network calls. Choose `export LLM_PROVIDER=rules` for offline use. An invalid provider, missing key, timeout, service failure or invalid output also produces a rules result with a fallback reason.

Gemini shell example with a placeholder. To keep the actual value out of Bash history, use `read -rs GEMINI_API_KEY` followed by `export GEMINI_API_KEY` instead of typing a secret in the command.

```sh
export LLM_PROVIDER=gemini
export GEMINI_MODEL=gemini-3.5-flash-lite
export GEMINI_API_KEY='<placeholder>'
```

Gemini receives only the public description and an explicit summary of skills, experience titles, degree, December 2027 graduation and January 2028 Seattle job target. Keep private notes and contact details out of the description. The app excludes profile name, phone, address, email, full resume and listing URL. Google may review or reuse free-tier inputs. Use local rules or a local Ollama model for private work.

### Review a match

```sh
curl "$base/llm/status"
curl -X POST "$base/internships/1/analyze"
curl -H 'Content-Type: application/json' "$base/internships/1/draft" -d '{"kind":"cover_letter"}'
```

Adding or reading listings costs no model calls. Analysis below `LLM_ANALYZE_THRESHOLD` (default 50 out of 100) returns rules with `below_threshold`. Each listing caches its last analysis, including skips and failures. Send `{"force":true}` to retry after a configuration change or outage. Force still respects the threshold. This limits free-tier usage to requested, qualifying analyses and individual draft requests. Each draft request stores a new version.

Check the text against `source_facts` before using it. The app rejects citations outside the verified profile and flags unfamiliar skills in its vocabulary. Cover letters also flag em dashes and colons. Warnings leave the original visible for editing. These checks cannot prove every claim or detect every invention. Taegan reviews, edits and submits personally. Drafting alone never contacts the employer.

## Stage 3 · Daily discovery

Run from the repository root with the virtual environment active. Discovery reads public Greenhouse, Lever and Ashby job-board JSON. These employer-published feeds avoid login and scraping and need no keys. The 16 enabled boards are the ones Cerebro verified on December 17, 2026. Coverage depends on those employers and their current postings.

```sh
python -m backend.app.discover --dry-run --company smartsheet
python -m backend.app.discover --source lever
python -m backend.app.discover
curl -X POST "$base/discover"
curl "$base/discover/status"
curl "$base/internships?sort=newest"
```

Choose the CLI or POST for a run. Both fetch one board at a time with no parallel requests, redirects or automatic retries. A failed board appears in the JSON summary and the rest continue. CLI exit 0 includes partial success, 1 means all boards failed, and 2 indicates a configuration, selection or storage error. Dry runs count duplicates within the preview only and never open SQLite. Normal runs record history and commit each successful board independently.

For a daily run at 7 AM in the computer’s local time, adapt this optional crontab example to your checkout. No schedule is installed by the app. Keep the computer awake and set any environment overrides in cron too.

```cron
0 7 * * * cd "$HOME/workspace/internship-agent/repo" && .venv/bin/python -m backend.app.discover
```

Edit [SOURCES and ENDPOINTS](backend/app/sources.py) to add a company. Find the board token on the employer’s public ATS page. Substitute it into the matching endpoint and verify a successful JSON response, the correct employer and recognizable current jobs. For example, inspect `curl -fsS 'https://api.lever.co/v0/postings/pivotal?mode=json'`. Copy a row and enable `verified=True` only after checking it. Restart the API after edits.

| Environment variable | Default | Effect |
|---|---|---|
| DISCOVER_ALLOW_REMOTE_US | false | Set true to include explicitly US remote locations. |
| DISCOVER_MIN_SCORE | 0 | Minimum rule score from 0 to 100 after filtering. |
| DISCOVER_TIMEOUT_SECONDS | 20 | HTTP timeout in seconds, greater than zero through 300. Also bounds page retrieval overall. |
| DISCOVER_USER_AGENT | ProjectSeattle/0.4 (personal job discovery) | Printable ASCII request identifier. |

Discovery checks profile cities, software and CS terms, and engineering titles. It keeps internships, early-career and other relevant roles without senior signals. It excludes senior titles, five or more years of experience and unrelated roles. It also excludes roles requiring or targeting master’s or doctoral students and graduates, while allowing explicit bachelor’s alternatives and optional graduate degrees. These heuristics can miss matches or include a poor fit. Inspect requirements before applying. Only the rule scorer runs. Analysis and drafts remain on demand.

Listings match by exact URL or case and punctuation normalized company, title and location. Separate requisitions with identical details can collapse. A repeat updates last_seen_at. Changed content from the same board URL refreshes ranking and clears cached analysis. Discovery preserves manual fields, tracking and saved drafts. New discovery and URL imports store up to 20,000 description characters.

### Paste a link

```sh
curl -H 'Content-Type: application/json' "$base/internships/import" -d '{
  "url":"https://example.org/jobs/123", "company":"Example Air", "location":"Seattle"
}'
```

Supply any of title, company, location and description to override extraction. Use public links without credentials or private query parameters. A single HTTP(S) GET reads up to 1 MB of uncompressed HTML, using metadata and visible text without running scripts. Private destinations are rejected. Redirects, timeouts and extraction failures retain supplied fields with an extraction status. Missing title or company gets a placeholder. Paste the same imported URL again with missing details to fill them in.

LinkedIn and Indeed are recommendation-only for account safety and to respect platform restrictions. Their domain labels, including regional hosts, skip lookup and fetching entirely. Open those links yourself. The original POST /internships still stores fields without fetching any page. Nothing applies or sends a message.

## Private deployment

Host only with login configured and HTTPS enforced. The app serves its own assets. No deployment or schedule is installed. Use one Uvicorn worker and one instance with local persistent storage.

| Variable | Deployment value or default |
|---|---|
| APP_ENV | Set `production`. Unset or invalid values behave like production. Only literal `development` allows the loopback exception. |
| APP_PASSWORD_HASH | Required PBKDF2-SHA256 hash. Preserve literal dollar signs when configuring the host. |
| APP_SESSION_SECRET | Required independent random signing secret. Rotate to invalidate all sessions. |
| APP_COOKIE_SECURE | Defaults true outside development. Only `false` or `0` turns it off. Use that override solely for isolated local HTTP testing. |
| APP_LOGIN_MAX_ATTEMPTS | 5 attempts per client IP before lockout. |
| APP_LOGIN_LOCK_SECONDS | 300 seconds since the last counted attempt. Restart clears process-local limits. |
| DATABASE_PATH | Use `/data/internships.db` on a persistent writable volume (Docker default). Outside Docker the default is `backend/internships.db`. Missing parent directories are created. |
| PORT | Docker listens on 8000 by default. For direct Uvicorn pass `--port` explicitly. |
| LLM_PROVIDER | Optional `rules`, `ollama` or `gemini` (default). |
| GEMINI_API_KEY | Optional server-only secret. Missing key falls back to rules. |

Generate credentials privately in an interactive Bash terminal. The first command prompts twice without echo and emits only the hash. Command substitution keeps both generated values off screen. Use the host's secret settings for runtime injection. Never save credentials in source, build arguments, images or logs.

```sh
APP_PASSWORD_HASH="$(python3 -m backend.app.auth hash-password)" &&
APP_SESSION_SECRET="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')" &&
export APP_PASSWORD_HASH APP_SESSION_SECRET APP_ENV=production
```

With a valid hash and signing secret in any mode, anonymous home requests redirect to /login and APIs return 401. A missing pair outside explicit development, incomplete credentials or malformed hash yields 503. Health stays public and doesn't verify login readiness. Swagger, ReDoc and the OpenAPI URL are disabled. A session lasts 14 days. Sign out to revoke it.

For authenticated curl in Bash, use a private temporary cookie jar and send the custom header on every API write, including logout. Substitute the actual HTTPS origin. The password is passed through stdin.

```sh
base=https://your-private-host.example
jar=$(mktemp)
trap 'rm -f "$jar"' EXIT
read -rs -p 'Password: ' password
printf '%s' "$password" | curl -fsS -c "$jar" --data-urlencode password@- "$base/login"
unset password
curl -fsS -b "$jar" "$base/objective"
curl -fsS -b "$jar" -c "$jar" -H 'X-Requested-With: fetch' -X POST "$base/logout"
rm -f "$jar"
trap - EXIT
```

### Host selection and operations

Check current pricing and free-tier terms, including storage, sleep, backups and scheduled execution. For Fly.io evaluate machine and volume placement. For Render evaluate web service disk attachment. For Railway evaluate service volume persistence. A small VPS gives direct filesystem and cron control and leaves patching, TLS and backups to you. Confirm the chosen plan can mount the same disk for the app and job.

- Build with `docker build -t project-seattle .` on a Docker host. Mount the volume at `/data`, writable by UID 10001. An ephemeral disk loses SQLite data on replacement. The image binds all interfaces. Keep the port private behind platform TLS or an HTTPS reverse proxy.
- For daily discovery, use host cron, a platform scheduler or an in-instance scheduled command running `python -m backend.app.discover` with the **same mounted DATABASE_PATH** and discovery settings. Avoid overlapping runs. A separate job with its own filesystem cannot update the live database.
- Stop web and scheduled writers for a file backup. Copy the database and matching journal/WAL/SHM files together to private encrypted storage. To restore, move the current set aside, replace the complete set with matching code and permissions, rotate the session secret, check SQLite integrity and inspect counts after login. See [recovery](docs/runbooks/restore.md).

### Before exposing a host

Use a strong unique password and fresh random signing secret. Rotate both after suspected exposure. Keep Gemini credentials server-side. Enforce HTTPS only and Secure cookies. Disable request body, cookie and secret logging at the proxy too. Docker ignores forwarded headers, so a proxy may share one lockout across clients. Rate-limit at the edge and trust forwarded addresses only from explicitly trusted proxies. Verify anonymous denial, authenticated reads, header-protected writes, logout and a backup restore before use.

## Stage 5 Apply Assistant

**Only Taegan submits.** Apply opens a visible Chromium window on the computer running FastAPI. The filler has no click, keyboard or submit action. It skips buttons and blocks native form submission during filling. Mark applied only updates the tracker. LinkedIn and Indeed remain recommendation-only.

### Set up the PC

1. Stop the server and back up the database. Use the existing Python 3.12 environment in the repository root on the signed-in desktop. Keep the same local `DATABASE_PATH` outside version control. Use one Uvicorn worker. A remote server or headless Docker container cannot open a window on your PC.
2. Activate the environment with `. .venv/bin/activate` in Bash or `.\.venv\Scripts\Activate.ps1` in Windows PowerShell. Run the following once, repeating the Chromium install after Playwright upgrades.

   ```sh
   python -m pip install -r requirements.txt
   playwright install chromium
   ```

3. Keep the existing dashboard password hash and session secret or generate them using [private deployment](#private-deployment). For local HTTP only, set `APP_ENV=development` with both credentials configured and Secure cookies off. Start from the desktop with `python -m uvicorn backend.app.main:app --host 127.0.0.1 --no-proxy-headers --workers 1`. Open `http://127.0.0.1:8000/` and sign in. For remote dashboard access use the authenticated HTTPS setup above. Playwright is optional for everything except Apply.
4. In Settings, enter contact details, profile URLs, education, graduation date, work authorization, sponsorship, relocation and earliest start date. Edit the four free-text demographic answers or keep "Prefer not to say". Select Save answers. The count includes those defaults. Choose a PDF up to 5 MiB and select Upload resume. Upload again to replace it.

### Review and submit

Check the listing address and latest cover letter first. Choose Apply and confirm the destination. **The site can collect answers and files as soon as they are filled, before submission.** Use only trusted application links. Lever and Ashby posting URLs open their application paths. Other links should point directly to the form. Cross-origin redirects, embedded forms, custom widgets and changing site layouts can prevent filling.

Open Apply review to inspect the screenshot, unmasked entries and unanswered questions. A CAPTCHA stops filling. Complete remaining fields and check everything in Chromium on the PC or via Remote Desktop. Press Submit yourself. A new confirmation message or thank-you path can mark the listing applied automatically with today's UTC date. Detection is heuristic. If missed, choose Mark applied after submitting. If the browser already closed, update Pipeline manually. Discard session closes Chromium without changing tracking. The window also closes on confirmation, manual marking, server shutdown or after 30 minutes of review. Only one session runs at a time.

The vault is private, unencrypted SQLite data on the dashboard PC. Its contents are excluded from model inputs and application logs. The resume is stored beside the database as `<database filename>.resume.pdf`. The server keeps the review screenshot and field list in memory until the session ends. Protect the PC and backups, keep request-body logging and Playwright debugging off, and never commit the data directory. Delete answers and resume clears the saved vault and PDF. Discard an open session separately. Deleting local data cannot recall information already shared with a site.

## Next stages

Private hosting is ready for operator verification with authentication configured. Deployment, deadline alerts and scheduled reminder delivery remain future work.
