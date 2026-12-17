# First run

Follow the [setup and backup instructions](../README.md#run-locally). From the root with dependencies available, run `python3 -m uvicorn backend.app.main:app --host 127.0.0.1 --no-proxy-headers`. Startup creates backend/internships.db if missing. Check GET /health on port 8000 against [contracts](contracts.md). Keep database files and secrets out of Git as specified by .gitignore.
