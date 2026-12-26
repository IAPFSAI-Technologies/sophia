# Build the browser UI once, then ship only static assets with the Python API.
FROM node:24-slim AS frontend-build
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm install --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8000
WORKDIR /srv/backend
COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.txt \
    && useradd --system --create-home --uid 10001 app \
    && mkdir -p /srv/backend/data/recordings /srv/frontend/out \
    && chown -R app:app /srv/backend/data
COPY --chown=app:app backend/app ./app
COPY --chown=app:app backend/data/pronunciations.json ./data/pronunciations.json
COPY --chown=app:app backend/data/sample_dues.csv ./data/sample_dues.csv
COPY --from=frontend-build --chown=app:app /build/frontend/out /srv/frontend/out
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.getenv('PORT','8000')+'/api/health',timeout=3)"
CMD ["sh", "-c", "exec uvicorn app.api:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers"]
