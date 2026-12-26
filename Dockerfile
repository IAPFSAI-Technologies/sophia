FROM node:24-slim AS screens
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /srv/backend
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY backend/app ./app
COPY backend/data/pronunciations.json ./data/
COPY --from=screens /src/out /srv/frontend/out
RUN useradd -m tax && mkdir -p data/recordings && chown -R tax data
USER tax
CMD ["uvicorn", "app.api:app", "--host", "127.0.0.1", "--port", "8000"]
