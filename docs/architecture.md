# Architecture and trust

FastAPI lifespan initializes SQLite. The local router validates listing fields and stores RuleScorer output at insertion. Tracking and objective queries use the same file. See [contracts](contracts.md). No frontend or built-in scheduler.

Career data is private. Use restrictive file permissions and loopback only. Host and peer checks cannot isolate users sharing a computer. Require login before hosting. Treat all stored text and links as untrusted in future clients.

## Stage 2 trust boundary

See [provider settings and privacy](../README.md#stage-2--choose-a-provider) and [API additions](api.md#stage-2-additions). The local router now permits explicit requests to Gemini over HTTPS or a loopback Ollama service. Use a trusted local model and service. HTTPX ignores environment proxies and does not follow redirects. The Gemini key goes in x-goog-api-key only. Credentials and raw failures stay out of responses.

app/llm/prompts.py selects public description and allowlisted summary fields. A malicious listing could influence model text. Models have no tools or submission path. Validate strict JSON and draft citations, flag known skill gaps and punctuation, and require human review. Analysis and drafts are private SQLite data. Cache reads precede threshold checks. A forced request replaces the cache, including on failure. No automatic retries. Concurrent requests can both incur inference before either caches a result.

## Discovery

The CLI and local router share discover.run. Only verified tokens reach fixed ATS endpoints. Listing links in board JSON are data. Explicit paste requests use imports.py to check the hostname before DNS, validate all resolved addresses and pin the connection to a public IP with the original Host and TLS name. Proxies and redirects are disabled. See [import behavior](../README.md#paste-a-link). Board transactions serialize duplicate checks and writes. A process interruption can leave committed listings without a completed run record.
