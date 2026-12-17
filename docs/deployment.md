# Local and private operation

Use [local startup](onboarding.md) for development. See the [deployment environment table, credential generator, curl session and checklist](../README.md#private-deployment) before hosting. No deployment is configured here.

The root Dockerfile installs pinned requirements on Python 3.12 slim, copies backend/app, runs as UID 10001 and serves one Uvicorn process on 0.0.0.0 at PORT (8000 by default). Health checks use /health. Access logs and forwarded headers are disabled. Terminate TLS upstream, restrict the backend port, preserve Host and apply edge throttling. Verify a missing session gets 401 on /objective even if health succeeds. Never expose development mode.

Mount a writable persistent directory at /data for DATABASE_PATH=/data/internships.db. Keep one instance. Run daily discovery with the same volume and environment, for example through cron in the app directory with the installed interpreter running `python -m backend.app.discover`. A separate ephemeral job has a separate database. Monitor errors in the summary. Stop both writers for [backup and recovery](runbooks/restore.md).
