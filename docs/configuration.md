# Environment reference

Set variables in the process environment. Examples are placeholders. Keep both credentials together and follow [credential setup](../README.md#keeping-it-private). Only explicit development permits omitting both on a trusted loopback machine. Keep the database private even though its location is configuration.

| Name | Requirement | Default | Example | Secret |
|---|---|---|---|---|
| APP_ENV | Optional | unset, production checks (Docker production) | production | No |
| APP_COOKIE_SECURE | Optional | true, false in development | true | No |
| APP_TRUSTED_HOSTS | Required for Serve | empty, loopback always included | device.example.ts.net | No |
| APP_PASSWORD_HASH | Required outside development | unset | `<generated-hash>` | Yes |
| APP_SESSION_SECRET | Required outside development | unset | `<random-secret>` | Yes |
| APP_LOGIN_MAX_ATTEMPTS | Optional | 5 | 4 | No |
| APP_LOGIN_LOCK_SECONDS | Optional | 300 | 600 | No |
| DATABASE_PATH | Optional | backend/internships.db (Docker /data/internships.db) | private/demo.db | No |
| APPLY_MANUAL_DOMAINS | Optional | empty | example.org,example.net | No |
| DISCOVER_ALLOW_REMOTE_US | Optional | false | true | No |
| DISCOVER_MIN_SCORE | Optional | 0 | 40 | No |
| DISCOVER_TIMEOUT_SECONDS | Optional | 20 | 15 | No |
| DISCOVER_USER_AGENT | Optional | ProjectSeattle/0.4 (personal job discovery) | DemoDiscovery/1 | No |
| LLM_PROVIDER | Optional | rules | ollama | No |
| LLM_ANALYZE_THRESHOLD | Optional | 50 | 65 | No |
| GEMINI_API_KEY | Required for Gemini | empty | `<provider-key>` | Yes |
| GEMINI_MODEL | Optional | gemini-3.5-flash-lite | gemini-3.5-flash-lite | No |
| OLLAMA_BASE_URL | Optional | http://localhost:11434 | http://localhost:11434 | No |
| OLLAMA_MODEL | Optional | llama3.1 | llama3.1 | No |
| UVICORN_HOST | Optional | 127.0.0.1 | 127.0.0.1 | No |
| FORWARDED_ALLOW_IPS | Optional | 127.0.0.1 | 127.0.0.1 | No |
| UVICORN_FORWARDED_ALLOW_IPS | Optional | 127.0.0.1 | 127.0.0.1 | No |
| PORT | Optional in Docker | 8000 | 8000 | No |

Use comma-separated exact Serve names for trusted hosts. Manual domains also cover subdomains. The three server variables show security.py guard defaults. Explicit command flags control the Docker listener. See [deployment](deployment.md) before enabling access and [provider privacy](../README.md#ai-options) before selecting Gemini.
