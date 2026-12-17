# Stack

backend/app/main.py uses FastAPI and contextlib. database.py uses pathlib and Python sqlite3. Uvicorn can serve the ASGI app. Root requirements.txt pins the four direct packages including Pydantic for validation and HTTPX for TestClient. No build step.
