# Sophia — GBA Property Tax Voice Operations

A production-oriented multilingual property-tax outreach and officer workflow platform for GBA Problem Statement 7. It supports Kannada, Hindi, English and mixed-language conversations; records outcomes; and gives ward officers an auditable worklist. It never collects payments or asks for financial credentials.

**Deployment profiles:** local Docker Compose is the complete self-hosted stack (API, dialer, LiveKit, SIP, PostgreSQL and Redis). `render.yaml` is a constrained evaluation deployment for the Render Free web-service tier; it is not a substitute for always-on telephony, durable storage or background workers.

## Run it now, without any keys

First time only:

```bash
cd backend && python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt && .venv/bin/python -m app.seed
```

```bash
cd frontend && npm ci && npm run build
```

Every time:

```bash
cd backend && .venv/bin/python -m uvicorn app.api:app --port 8000
```

Open http://localhost:8000. Sign-in names and passwords are in `backend/data/demo-logins.txt`.
Under **Test call**, choose an owner and type what they would say. To run campaigns with made-up owners answering, start this in a second terminal (it obeys calling hours, 10:00 to 19:00, no Sundays):

```bash
cd backend && .venv/bin/python -m app.dialer
```

To start again with fresh sample data, stop the server, delete `backend/data/demo.db` and run `app.seed` again.

## Add the voice

You need a Sarvam account with realtime speech access, and a LiveKit server. For a trial on your own computer with Docker running:

```bash
docker run --rm -p 7880:7880 -p 7881:7881 -p 7882:7882/udp livekit/livekit-server:v1.14.1 --dev --bind 0.0.0.0 --node-ip 127.0.0.1
```

Copy `backend/.env.example` to `backend/.env`. Fill in `SARVAM_API_KEY`; the LiveKit development key is `devkey` and its secret is `secret`. Restart the API, then start the agent:

```bash
cd backend && .venv/bin/python -m app.voice_agent start
```

**Test call > Talk with the microphone** now works.

## Add the phone line

LiveKit SIP is the open-source telephony part: it dials, carries the audio and reports busy, no answer and so on. The connection to the Indian phone network has to be bought.

1. Buy a SIP trunk and number from a licensed Indian provider (Exotel is one). Ask for: outbound calling, the approved number series for government or service calls, the number of calls at the same time, and G.711 audio.
2. Put the server's public IP on the provider's allowed list.
3. On the server, register the trunk and copy the two lines it prints into `backend/.env`:

```bash
docker compose run --rm -it api python -m app.trunk SIP_ADDRESS +91XXXXXXXXXX
```

4. Put the phones that agreed to a demo in `CONSENTED_NUMBERS`, set `DIALER=livekit`, and restart.

While `DEMO_MODE=true`, no other phone can ring, whatever is uploaded.

## Put it on a server

One Linux server in India, with a public IP. Point `yourdomain` and `voice.yourdomain` at it. Open ports 80, 443 and 7881 (TCP), 50000-60000 and 10000-20000 (UDP). Open 5060 only to the provider's addresses. Keep all other ports closed.

1. Copy `.env.example` to `.env` and `backend/.env.example` to `backend/.env`, and fill both in. Set a `DATA_KEY` and keep a copy somewhere safe: without it, phone numbers, transcripts and recordings cannot be read.
2. Start everything:

```bash
docker compose up -d --build
```

3. With `DEMO_MODE=true`, load the sample with `docker compose run --rm api python -m app.seed`. Otherwise create the first administrator:

```bash
docker compose run --rm -it api python -m app.add_admin USERNAME "Full Name"
```

Back up the `database` and `recordings` volumes every day.

## How it is put together

| Part | Where | What it does |
|---|---|---|
| Conversation | `backend/app/flow.py`, `lines.py`, `understand.py`, `spoken.py` | The approved lines, the order of the call, dates and amounts in words |
| Brain | `brain.py`, `model.py` | Rules answer first. The language model only helps with sentences the rules do not understand; it picks an action, is never told the dues, and is skipped after 2.5 seconds |
| Voice | `voice_agent.py` | Listening, speaking, being interrupted, silence, recording, dialling |
| Campaigns | `service.py`, `dialer.py` | Upload, checks before each call, attempts, reminders, saving, deletion |
| Screens | `api.py`, `reports.py`, `frontend/` | Worklist, calls, dashboard, campaigns, reports, settings, audit log |

The screens are built into plain files that the Python server sends out, so there is no separate web server to pay for.

**Change the wording:** every spoken line is in `backend/app/lines.py`. Update `SCRIPT_VERSION` with each approved version. Add names that are said wrongly to `backend/data/pronunciations.json`.

**Change the language model:** set `LLM_PROVIDER`. `openai_compatible` works with a model on your own server (vLLM, Ollama). `bedrock` accepts only India inference profiles. `none` uses the rules alone.

## Tests

```bash
cd backend && .venv/bin/python -m pytest -q
```

They cover the conversation, live turn-taking with recorded speech, the calling rules, a 500-record dry run, roles and exports. Set `TEST_DATABASE_URL` and add `-n 0` to run them on PostgreSQL; **that database is emptied**.

## Before calling real owners

- GBA must approve the script, the payment website and the office contact. The agent now says only "the corporation's official website" and "ward revenue office".
- A native Kannada speaker must review `lines.py` and listen to test calls. The lines are drafts.
- Get written confirmation from Sarvam and the phone provider that audio and text stay in India and are not used for training.
- Check the calling and consent rules (TRAI, DPDP Act) with GBA's legal team.
- Set the real holiday list under Settings; the two dates there are placeholders.
- Measure the reply gap on real phone calls. The target is under 1.5 seconds, never over 3.


## Render Free deployment profile

The repository includes a Render Blueprint for a single Docker web service. It uses the platform-provided `PORT`, binds Uvicorn to `0.0.0.0`, and exposes `/api/health` for health checks. Configure `DATA_KEY`, `BOOTSTRAP_ADMIN_USERNAME`, `BOOTSTRAP_ADMIN_NAME` and a `BOOTSTRAP_ADMIN_PASSWORD` (at least 12 characters) as secrets before deploying. The app creates the first administrator only when the users table is empty; remove the three bootstrap secrets after first successful login. The Blueprint does not provision a Render database. Configure `DATABASE_URL` with the linked Neon PostgreSQL branch URL. Configure `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_ENDPOINT_URL_S3`, `AWS_REGION` and `NEON_STORAGE_BUCKET=sophia-recordings` from the Neon Object Storage credentials for the same production branch. The private `sophia-recordings` bucket is declared in the repository's `neon.ts`; run `npm install` and `neon deploy` from the repository root after linking the intended Neon project/branch. The health check now requires both PostgreSQL and the private bucket to be reachable. Keep the calling mode simulated and use synthetic records on this Render evaluation profile.

Render Free services sleep after 15 minutes without inbound traffic, have an ephemeral local filesystem, and do not support persistent disks, one-off jobs, or background workers. Free Postgres is limited to 1 GB and expires after 30 days. Therefore do not use Render Free for durable owner records, recordings, scheduled campaign execution, or unattended live calls. Use an external durable database/object store for evaluation data, and move the dialer/voice worker to supported always-on infrastructure before any real calling.

The web/API image intentionally excludes the Silero/Torch speech-worker dependency; the full self-hosted Compose stack builds the separate `Dockerfile.voice` image from `backend/requirements-voice.txt`. This keeps heavyweight speech inference out of the 512 MB web process. The app's Docker image is not a 500 MB RAM guarantee: Render Free provides 512 MB instance memory. Measure peak RSS under realistic concurrent API/voice load before enabling production traffic.
