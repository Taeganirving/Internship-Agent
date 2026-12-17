# Recovery

Stop all app processes. Before changing the schema, copy backend/internships.db and any matching journal, WAL and SHM files together into a private backup directory. To recover, move the current set aside, restore the complete backup set with original names and restart the matching code. Check SQLite integrity and expected rows separately from /health.
