# Sophia LiveKit Voice Agent

This directory is the deployable LiveKit Agent project for Sophia.

## Project wiring

- LiveKit Cloud project: `iapfsai`
- Project subdomain: `iapfsai-luucr55k`
- Dispatch name: `property-tax-agent` (must match `AGENT_NAME` in `app/dialer.py`)
- Entrypoint: `python -m app.voice_agent start`
- Dockerfile: `backend/Dockerfile` (this directory is the build context)

The agent uses the same application code, database models, call flow, and Sarvam STT/TTS as the Sophia backend. It is a separate always-on LiveKit Cloud deployment; the Render web service does not run this worker.

## Render deployment (recommended for this project)

The repository root contains `render.yaml`, which defines an always-on Render Background Worker named `sophia-voice-agent`. It runs `python -m app.voice_agent start` using `backend/Dockerfile` and registers the `property-tax-agent` worker with the existing LiveKit Cloud project. This is the process that receives browser-call dispatches and speaks first.

The worker uses the `sophia-shared-runtime` Render Environment Group. Add the existing values for `DATABASE_URL`, `DATA_KEY`, `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`, and `SARVAM_API_KEY` to that group in Render, then attach the same group to the existing Sophia Web Service. This keeps one shared source of truth in Render; no GitHub Actions secrets or LiveKit agent image deployment are needed for this worker architecture. `DEMO_MODE=true` is intentionally enabled for synthetic browser-call testing.

In Render, create/update the Blueprint from this repository and confirm the `sophia-voice-agent` Background Worker is Running. The worker and web service must use the same database and encryption key.

## Required runtime secrets

Configure these as LiveKit Agent secrets (never commit their values):

- `SARVAM_API_KEY` — Sarvam realtime STT/TTS.
- `DATABASE_URL` — same Neon PostgreSQL database used by the Render web service.
- `DATA_KEY` — same Fernet encryption key used by the web service, so encrypted phone/recording data remains compatible.
- `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_ENDPOINT_URL_S3`, `AWS_REGION`, `NEON_STORAGE_BUCKET` — same Neon Object Storage credentials and bucket used by the web service, so recordings persist outside the ephemeral worker container.
- `DEMO_MODE=true` — keep the current safety gate enabled for synthetic browser-call testing.
- `LLM_PROVIDER=sarvam` — use Sarvam for model responses when enabled.

LiveKit Cloud supplies the agent's LiveKit connection environment at runtime. Do not paste secrets into source files or commit a local `.env` file.

The browser call API dispatches the exact name `property-tax-agent`; the decorator in `app/voice_agent.py` and `AGENT_NAME` in `app/dialer.py` must remain identical.

## Validation

After deployment:

1. `lk agent status backend` must show a production deployment with a running replica.
2. `lk agent logs backend` must show the worker registered and accepted a job.
3. Start a browser call using synthetic data only. Confirm the agent joins the room, publishes audio, and responds in Kannada/Hindi/English.
4. Do not use real citizen records or real outbound phone calls for this smoke test.

The LiveKit project currently uses the United States data region. Do not treat this deployment as approved for real GBA citizen audio or India-only processing.
