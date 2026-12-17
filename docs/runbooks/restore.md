# Recovery

Stop web and scheduled processes. Before changing the schema, copy the file at DATABASE_PATH (default backend/internships.db outside Docker) and any matching journal, WAL and SHM files together into a private backup directory. To recover, move the current set aside, restore the complete backup set with original names, rotate APP_SESSION_SECRET to invalidate restored sessions and restart the matching code. Check SQLite integrity and expected rows separately from /health.
