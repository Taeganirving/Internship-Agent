# First run

Follow the [setup and backup instructions](../README.md#run-it-on-my-computer). From the root with dependencies available, run `APP_ENV=development python3 -m uvicorn backend.app.main:app --host 127.0.0.1 --no-proxy-headers`. Only use this unauthenticated mode on a trusted computer without proxies. Open the dashboard at the server root. Startup creates backend/internships.db if missing. Check GET /health on port 8000 against [contracts](contracts.md). Keep database files and secrets out of Git as specified by .gitignore.

Use a fresh private DATABASE_PATH for experiments. Start with invented listings and the default rules provider. Save a listing and reload to check tracking. Leave Apply and external discovery off for this smoke check.

Run the [offline tests](testing.md) before changes. Review [configuration](configuration.md) and the [private deployment checklist](deployment.md) before transitioning away from local development.
