# Architecture and trust

![Private dashboard through Serve to one FastAPI worker, SQLite, public boards, optional models and headed Apply](images/architecture.svg)

FastAPI lifespan initializes SQLite. The protected router validates listing fields and stores RuleScorer output on insertion. The dashboard in backend/app/static joins applications and reminders to listings by ID. It builds DOM text nodes and allows only HTTP(S) external links with opener and referrer isolation. It loads no external assets. No scheduler runs inside the app.

## Trust boundary

See [contracts](contracts.md) and [HTTP access](api.md#access). Middleware runs before validation. Only health, login and two fixed assets are public. Password verification uses PBKDF2-HMAC-SHA256 with constant-time comparison. The generator uses 600,000 iterations and a random 16-byte salt. The parser requires at least 200,000 iterations in `pbkdf2_sha256$iterations$salt_b64$hash_b64`. A thread-safe per-IP attempt limit counts concurrent requests and resets after successful login or the lock interval.

The HttpOnly, SameSite=Lax cookie at / carries issued and expiry timestamps, a random nonce and HMAC-SHA256. Verify the signature, time window and active SQLite digest before granting access. Sign-out removes that digest. Rotate the signing secret to end every session. Secure defaults on outside development. A custom write header and no cross-origin permissions protect session changes. Never enable unauthenticated development behind a proxy. Restrict database and backup permissions. See [deployment](deployment.md).

## Stage 2 trust boundary

See [provider settings and privacy](../README.md#ai-options) and [API additions](api.md#stage-2-additions). The protected router now permits explicit requests to Gemini over HTTPS or a loopback Ollama service. Use a trusted local model and service. HTTPX ignores environment proxies and does not follow redirects. The Gemini key goes in x-goog-api-key only. Credentials and raw failures stay out of responses.

app/llm/prompts.py includes bounded listing title, company, location and description as untrusted data, alongside allowlisted summary fields. A malicious listing could influence model text. Models have no tools or submission path. Validate strict JSON and draft citations, flag known skill gaps and punctuation, and require human review. Analysis and drafts are private SQLite data. Cache reads precede threshold checks. Normal analysis retries cached transient fallbacks; force or Re-analyze refreshes any cache, including on failure. Concurrent requests can both incur inference before either caches a result.

## Discovery

The CLI and protected router share discover.run. Only verified tokens reach fixed ATS endpoints. Listing links in board JSON are data. Explicit paste requests use imports.py to check the hostname before DNS, validate all resolved addresses and pin the connection to a public IP with the original Host and TLS name. Proxies and redirects are disabled. See [import behavior](../README.md#what-it-does). Board transactions serialize duplicate checks and writes. A process interruption can leave committed listings without a completed run record.

## Apply Assistant

The single FastAPI worker owns an asynchronous Playwright session on the PC desktop. The vault is separate from listing and model queries. Apply reads one snapshot and the latest cover letter. The browser checks destinations, rejects hands-off hosts, checks public address resolution and requires the initial form to stay on the requested origin. Browser traffic is not DNS-pinned like the import client. Use trusted links only. A site can process input events and file uploads before submission. The native submission listener covers the filling interval. During review a bounded watcher checks for a new confirmation every two seconds. See [session routes](api.md#stage-5-apply-assistant).
