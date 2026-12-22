# Stack

FastAPI serves the API and static dashboard through one Uvicorn worker. Pydantic validates inputs. Python sqlite3 stores records locally. The dashboard uses plain JavaScript without a build step.

[Requirements](../requirements.txt) pin the Python web stack, HTTPX and the offline publicsuffixlist snapshot. Playwright is unpinned and headed Apply additionally requires Chromium. Node runs dashboard fixtures. See [testing](testing.md).
