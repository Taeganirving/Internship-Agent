# HTTP API

[Baseline responses and access checks](contracts.md) and [examples](../README.md#try-a-listing). Data API request bodies are JSON objects. Unknown body keys and invalid values yield 422. IDs are positive signed 64-bit integers. Missing records yield 404, duplicate URL or internship_id yields 409. POST returns 201 except analyze, discover and import (200), GET and PATCH return 200.

- POST /internships accepts trimmed nonblank strings title, company, url (absolute HTTP or HTTPS), location and description. The last two default to empty when omitted. URL equality uses the trimmed string. Returns those fields plus id, date_found (SQLite UTC timestamp), match_score (integer 0–100), explanation (string) and missing_skills (string array). Legacy nullable fields can remain null, absent gaps read as [].
- GET /internships/{id} returns that object. GET /internships returns an array by sort=match_score (descending then descending id) or sort=newest (descending id).
- POST /applications requires integer internship_id and accepts stage (default saved) and date_applied. PATCH /applications/{id} accepts one or both of stage and date_applied. Neither accepts explicit null. Returns id, internship_id, stage, date_applied (nullable), updated_at (UTC timestamp). GET /applications returns an array by descending id.
- GET /reminders returns the same array shape for applied rows with updated_at at least 168 hours old, ordered by stored updated_at ascending. See [date and activity rules](../README.md#api-reference).
- GET /objective returns the Seattle job target_date (2028-01-01), days_remaining (UTC, floor zero), counts_by_stage (saved, applied, interviewing, offer, rejected including zeros), total_applications (all rows) and applications_sent (all except saved). Counts reflect current status.

Check app.openapi() against this inventory and exercise HTTP responses when changing contracts.

## Access

- GET / returns dashboard HTML. GET /health returns public startup status. GET /static/style.css and /static/dashboard.js are public assets. Swagger, ReDoc and /openapi.json are disabled.
- GET /login shows a password form, explains missing setup or redirects local development to /. POST /login accepts a URL-encoded password field (16 KiB total maximum, larger forms return 413). Cross-site fetch metadata yields 403. Success sets seattle_session and redirects with 303 to /. Invalid credentials yield 401 HTML, lockout 429 and missing credentials 503. POST /logout deletes the session and cookie and returns 204.
- Configured credentials require a valid cookie in all environments. Anonymous GET / redirects with 303 to /login. Other protected requests get JSON 401. Every session-authenticated write including logout requires `X-Requested-With: fetch` or returns 403. No CORS access is granted.
- Without either variable in explicit development, [loopback checks](contracts.md#access-and-data-routes) apply. Writes with an Origin header still require the custom header. Partial or malformed configuration in any mode and missing configuration elsewhere return JSON 503 on protected paths before body validation.

## Stage 4 data additions

- GET /objective also returns graduation (2027-12-01, month precision), move_fund_saved_usd (initially 0) and move_fund_target_usd (6000). PUT /objective/fund accepts only saved_usd, an integer from 0 to 9007199254740991. Returns the updated objective with 200.
- GET /internships/{id}/analysis returns the cached analyze response with cached true or null. GET /internships/{id}/drafts returns newest ID first, empty if none, with internship_id, id, kind, text, source_facts, created_at, provider, model and recomputed flagged_skills and warnings. Historical fallback metadata was never stored. Both reads return 404 for an unknown listing and never call a model.

## Stage 2 additions

Each returns provider, model, fallback (boolean) and reason (null, missing_key, invalid_provider, invalid_config, timeout, invalid_output, provider_error or below_threshold). A threshold skip is separate from a failure.

- GET /llm/status returns configured (boolean) and threshold (integer) without probing the service.
- POST /internships/{id}/analyze accepts an optional object with boolean force default false. Returns fit_score (integer 0–100), verdict (strong, plausible, stretch or skip), string arrays why_it_fits, why_it_might_not, missing_skills and eligibility_flags, cached (boolean) and analyzed_at (UTC). Force bypasses cache only.
- POST /internships/{id}/draft requires kind (resume_bullets or cover_letter). Returns id, kind, text, created_at (SQLite UTC) and string arrays source_facts, flagged_skills and warnings. Every request creates a new draft.

## Stage 3 additions

Listing objects add source (manual by default), discovered_at and last_seen_at (nullable UTC ISO strings).

- POST /discover takes no body. Returns started_at, finished_at, sources and totals. Each source has company, provider, fetched, accepted, new, duplicate, rejected and error (null or a failure category). Totals sum the five counts and include errors, the number of failed boards. Check errors even on HTTP 200.
- GET /discover/status returns configured_sources and last_run (the latest completed summary or null).
- POST /internships/import requires url and accepts optional nonblank title, company, location and description. Returns listing, duplicate (boolean), source (manual_url, manual_linkedin or manual_indeed for this request) and extraction_status (extracted, failed or not_fetched_hands_off). On a duplicate the stored listing retains its provenance. Unsafe destinations yield 422. Invalid discovery settings can yield 503 for either POST.

## Stage 5 Apply Assistant

All paths use the existing dashboard access and write-header checks. Responses are private and no-store.

- GET /vault returns answers, completed, total and resume (boolean). PUT /vault replaces the answers using the string fields in backend/app/vault.py Answers. Dates are ISO calendar dates, choices are Yes, No or empty and demographic text defaults to Prefer not to say. DELETE /vault clears answers and the PDF. Both return the updated summary.
- PUT /vault/resume accepts a raw application/pdf body up to 5 MiB. MIME mismatch returns 415, excess size 413 and a missing PDF header or EOF marker 422. Returns the vault summary.
- POST /internships/{id}/apply returns 201 with id, internship_id, title, company and filling status. Recommendation-only links return 403, concurrent sessions 409 and missing Playwright 503. Browser setup and navigation failures appear in session status.
- GET /apply returns null or the latest in-memory session. Status is filling, ready_for_review, submitted_by_user, discarded, closed, timed_out or failed. Review includes entered (label/value objects), unanswered (strings) and captcha (boolean). Failures include a safe message.
- GET /apply/{session_id}/screenshot returns PNG during review. Missing sessions or images return 404. POST /apply/{session_id}/mark records submission during review. POST /apply/{session_id}/discard stops filling or review. Both return updated session data. Invalid transitions return 409.
