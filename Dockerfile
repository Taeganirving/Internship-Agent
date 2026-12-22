# Dashboard/discovery only. Playwright lacks Chromium and browser dependencies here.
# Production settings and secrets required. Internal wildcard listener must stay private.
# Publish only on loopback (-p 127.0.0.1:8000:8000). See docs/deployment.md.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8000 APP_ENV=production DATABASE_PATH=/data/internships.db
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --uid 10001 --create-home seattle \
    && mkdir /data && chown seattle:seattle /data
COPY backend/app/ backend/app/
USER seattle
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.environ['PORT']+'/health',timeout=3)"
CMD ["sh", "-c", "exec python -m uvicorn backend.app.main:app --host 0.0.0.0 --port \"$PORT\" --no-proxy-headers --no-access-log"]
