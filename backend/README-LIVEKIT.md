# Sophia LiveKit Voice Agent

This directory is the deployable LiveKit Agent project for Sophia.

## Project wiring

- LiveKit Cloud project: `iapfsai`
- Project subdomain: `iapfsai-luucr55k`
- Dispatch name: `property-tax-agent` (must match `AGENT_NAME` in `app/dialer.py`)
- Entrypoint: `python -m app.voice_agent start`
- Dockerfile: `backend/Dockerfile` (this directory is the build context)

The agent uses the same application code, database models, call flow, and Sarvam STT/TTS as the Sophia backend. It is a separate always-on LiveKit Cloud deployment; the Render web service does not run this worker.

## Automated first-time registration and deployment

The GitHub Actions workflow now handles both first registration and later code deployments:

- If `backend/livekit.toml` has no `[agent].id`, it runs the LiveKit create operation in `ap-south` (Mumbai), persists the generated config to `main`, and waits for the deployment to report Running.
- Once the ID exists, backend pushes deploy the existing agent and wait for it to become Running.
- The workflow requires these repository Actions secrets: `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`, and `LIVEKIT_AGENT_SECRET_LIST`. The last secret must contain the worker runtime values listed below, including `SARVAM_API_KEY`, `DATABASE_URL`, and `DATA_KEY`. They are never stored in source code.

The first deployment cannot start until those account credentials and runtime secrets have been added to GitHub Actions. The workflow will now perform the registration/deployment itself once those secrets exist; no local CLI setup or manual agent-ID editing is needed.

## First deployment (one-time)

Install the current LiveKit CLI and authenticate to the existing `iapfsai` project:

```bash
lk cloud auth
lk project list
lk project set-default iapfsai
cd backend
lk agent create
```

The CLI registers the agent, builds this directory using this Dockerfile, deploys it, and writes the generated agent ID to `livekit.toml`. Keep `backend/livekit.toml` in the repository (it contains the public project subdomain and agent ID, never credentials) so later deploys target the same agent. This initial registration is a one-time LiveKit account operation; it cannot be completed by a GitHub push alone.

## Automatic deployment from GitHub

After `backend/livekit.toml` has been created and committed, `.github/workflows/deploy-livekit-agent.yml` deploys the worker whenever backend files change on `main`. Add these GitHub Actions secrets under **Settings → Secrets and variables → Actions**:

- `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` — LiveKit Cloud project credentials used by the deploy action.
- `LIVEKIT_AGENT_SECRET_LIST` — comma-separated runtime secrets for the worker: `SARVAM_API_KEY=...`, `DATABASE_URL=...`, `DATA_KEY=...`, `DEMO_MODE=true`, `LLM_PROVIDER=sarvam`, `AWS_ACCESS_KEY_ID=...`, `AWS_SECRET_ACCESS_KEY=...`, `AWS_ENDPOINT_URL_S3=...`, `AWS_REGION=...`, and `NEON_STORAGE_BUCKET=sophia-recordings`.

The database URL, encryption key, and object-storage credentials must match the Render API service. The worker needs the same object-storage configuration to persist encrypted recordings where the API can retrieve them. Do not put the LiveKit connection credentials inside `LIVEKIT_AGENT_SECRET_LIST`; LiveKit injects its own runtime connection configuration.

The workflow intentionally skips deployment until `backend/livekit.toml` exists. It will start deploying automatically after the one-time agent registration file is committed.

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
