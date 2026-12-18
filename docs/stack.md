# Stack

backend/app/main.py uses FastAPI and contextlib. database.py uses pathlib and Python sqlite3. Uvicorn can serve the ASGI app. Root requirements.txt lists optional Playwright for headed Chromium and pins the four core packages including Pydantic for validation and HTTPX for TestClient. No build step.
