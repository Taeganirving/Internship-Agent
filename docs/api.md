# HTTP API

[Baseline responses and access checks](contracts.md) and [examples](../README.md#try-a-listing). All bodies are JSON objects. Unknown body keys and invalid values yield 422. IDs are positive signed 64-bit integers. Missing records yield 404, duplicate URL or internship_id yields 409. POST returns 201 except analyze, discover and import (200), GET and PATCH return 200.

- POST /internships accepts trimmed nonblank strings title, company, url (absolute HTTP or HTTPS), location and description. The last two default to empty when omitted. URL equality uses the trimmed string. Returns those fields plus id, date_found (SQLite UTC timestamp), match_score (integer 0–100), explanation (string) and missing_skills (string array). Legacy nullable fields can remain null, absent gaps read as [].
- GET /internships/{id} returns that object. GET /internships returns an array by sort=match_score (descending then descending id) or sort=newest (descending id).
- POST /applications requires integer internship_id and accepts stage (default saved) and date_applied. PATCH /applications/{id} accepts one or both of stage and date_applied. Neither accepts explicit null. Returns id, internship_id, stage, date_applied (nullable), updated_at (UTC timestamp). GET /applications returns an array by descending id.
- GET /reminders returns the same array shape for applied rows with updated_at at least 168 hours old, ordered by stored updated_at ascending. See [date and activity rules](../README.md#api-reference).
- GET /objective returns the Seattle job target_date (2028-01-01), days_remaining (UTC, floor zero), counts_by_stage (saved, applied, interviewing, offer, rejected including zeros), total_applications (all rows) and applications_sent (all except saved). Counts reflect current status.

Check app.openapi() against this inventory and exercise HTTP responses when changing contracts.

## Stage 2 additions

OpenAPI version 0.3.0 retains the Stage 1 root response. All three routes use local_only. Each returns provider, model, fallback (boolean) and reason (null, missing_key, invalid_provider, invalid_config, timeout, invalid_output, provider_error or below_threshold). A threshold skip is separate from a failure.

- GET /llm/status returns configured (boolean) and threshold (integer) without probing the service.
- POST /internships/{id}/analyze accepts an optional object with boolean force default false. Returns fit_score (integer 0–100), verdict (strong, plausible, stretch or skip), string arrays why_it_fits, why_it_might_not, missing_skills and eligibility_flags, cached (boolean) and analyzed_at (UTC). Force bypasses cache only.
- POST /internships/{id}/draft requires kind (resume_bullets or cover_letter). Returns id, kind, text, created_at (SQLite UTC) and string arrays source_facts, flagged_skills and warnings. Every request creates a new draft.

## Stage 3 additions

OpenAPI version 0.4.0 preserves the root response. All three additions use local_only. Listing objects add source (manual by default), discovered_at and last_seen_at (nullable UTC ISO strings).

- POST /discover takes no body. Returns started_at, finished_at, sources and totals. Each source has company, provider, fetched, accepted, new, duplicate, rejected and error (null or a failure category). Totals sum the five counts and include errors, the number of failed boards. Check errors even on HTTP 200.
- GET /discover/status returns configured_sources and last_run (the latest completed summary or null).
- POST /internships/import requires url and accepts optional nonblank title, company, location and description. Returns listing, duplicate (boolean), source (manual_url, manual_linkedin or manual_indeed for this request) and extraction_status (extracted, failed or not_fetched_hands_off). On a duplicate the stored listing retains its provenance. Unsafe destinations yield 422. Invalid discovery settings can yield 503 for either POST.
