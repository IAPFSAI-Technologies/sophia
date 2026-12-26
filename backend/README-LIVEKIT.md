# Sophia LiveKit Voice Agent

This directory is the deployable LiveKit Agent project for Sophia.

## Project wiring

- LiveKit Cloud project: `iapfsai`
- Project subdomain: `iapfsai-luucr55k`
- Dispatch name: `property-tax-agent` (must match `AGENT_NAME` in `app/dialer.py`)
- Entrypoint: `python -m app.voice_agent start`
- Dockerfile: `backend/Dockerfile` (this directory is the build context)

The agent uses the same application code, database models, call flow, and Sarvam STT/TTS as the Sophia backend. It is a separate always-on LiveKit Cloud deployment; the Render web service does not run this worker.

## First deployment (one-time)

Install the current LiveKit CLI and authenticate to the existing `iapfsai` project:

```bash
lk cloud auth
lk project list
lk project set-default iapfsai
cd backend
lk agent create
```

The CLI registers the agent, builds this directory using this Dockerfile, deploys it, and writes the generated agent ID to `livekit.toml`. Keep that generated ID in the repository so later deploys target the same agent.

## Subsequent deployments

From the repository root:

```bash
lk agent deploy backend
lk agent status backend
lk agent logs backend
```

## Required runtime secrets

Configure these as LiveKit Agent secrets (never commit their values):

- `SARVAM_API_KEY` — Sarvam realtime STT/TTS.
- `DATABASE_URL` — same Neon PostgreSQL database used by the Render web service.
- `DATA_KEY` — same Fernet encryption key used by the web service, so encrypted phone/recording data remains compatible.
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
