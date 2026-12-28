FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /srv/backend
COPY requirements.txt requirements-voice.txt ./
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements-voice.txt \
    && useradd --system --create-home --uid 10001 app \
    && mkdir -p /srv/backend/data/recordings \
    && chown -R app:app /srv/backend/data
COPY --chown=app:app app ./app
COPY --chown=app:app data/pronunciations.json ./data/pronunciations.json
USER app
CMD ["python", "-m", "app.voice.voice_agent", "start"]
