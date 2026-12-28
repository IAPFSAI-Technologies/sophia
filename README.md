<div align="center">

# Sophia
### Multilingual Voice Operations for Property Tax Outreach

**A clear, respectful bridge between citizens and revenue teams.**

Kannada · Hindi · English · Mixed-language conversations

[![Backend](https://img.shields.io/badge/Backend-FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Frontend](https://img.shields.io/badge/Frontend-Web%20Dashboard-2563EB)](#the-experience)
[![Voice](https://img.shields.io/badge/Voice-LiveKit-5B50E6)](https://livekit.io/)
[![Database](https://img.shields.io/badge/Database-Neon%20Postgres-00E599)](https://neon.tech/)
[![Storage](https://img.shields.io/badge/Storage-Neon%20Object%20Storage-00A36C)](https://neon.com/docs/storage)
[![License](https://img.shields.io/badge/License-Proprietary-lightgrey)](#copyright)

</div>

---

## What is Sophia?

Sophia is a voice-enabled outreach and case-management platform designed around **GBA Property Tax Problem Statement 7**.

It helps revenue teams contact property owners, understand their response in the language they are comfortable with, record the outcome, and give officers a clear list of cases that need attention.

Think of it as a coordinated digital calling desk:

- **For citizens:** a short, understandable conversation with a multilingual automated assistant.
- **For officers:** an organised worklist showing who was contacted, what they said, and what should happen next.
- **For supervisors:** campaign progress, follow-up status and an auditable activity trail.

Sophia is designed to assist people and officers — not replace official decisions or payment systems.

## See the experience

The demo is designed to be explored in a simple sequence:

| Step | What to explore | What you will understand |
|---|---|---|
| **1. Dashboard** | Overview and campaign summary | What is happening across the outreach programme |
| **2. Worklist** | Owner records and follow-up status | Which cases need an officer's attention |
| **3. Test a conversation** | Select a sample owner and enter a response | How Sophia understands intent and captures an outcome |
| **4. Call history** | Open a completed sample interaction | What was said, the result and the follow-up details |
| **5. Reports & audit** | Review reports and activity | How actions can be reviewed and traced |

> **Demo data only:** use the sample owners and synthetic dues supplied with the application. No real citizen or property-owner data is required to understand the workflow.

## How it works

<div align="center">

**OWNER RECORD** → **SAFE CALL CHECKS** → **MULTILINGUAL CONVERSATION** → **OUTCOME CAPTURE** → **OFFICER WORKLIST**

</div>

1. **A case enters the system.** An authorised user imports or selects a property record.
2. **The system checks whether a call is allowed.** Demo mode, consent, do-not-call status, calling hours and attempt limits are checked before dialling.
3. **Sophia speaks and listens.** The assistant greets the person, identifies itself as automated, and continues in Kannada, Hindi or English. It can handle mixed-language replies.
4. **The response becomes a structured outcome.** Examples include already paid, payment planned, needs help, wrong number, dispute, callback request or do-not-call.
5. **The officer sees the next step.** The worklist and call history make follow-up easier to manage and audit.

## What the platform includes

| Capability | In plain language |
|---|---|
| **Multilingual voice assistant** | Speaks and understands Kannada, Hindi, English and mixed-language replies. |
| **Conversation safeguards** | Uses approved prompts, confirms identity before discussing property details, and avoids guessing missing information. |
| **Campaign management** | Organises sample outreach, retry schedules and follow-up reminders. |
| **Officer worklist** | Brings callbacks, disputes, wrong numbers and other cases into one place. |
| **Call history** | Keeps the interaction outcome, transcript and recording reference where available. |
| **Reports & audit trail** | Helps authorised teams review activity and monitor campaign outcomes. |
| **Access control** | Separates access for operational users and administrators. |
| **Data protection** | Protects sensitive fields and encrypts stored call recordings before object-storage upload. |

## The experience

The web application brings the main operational tasks together:

- **Dashboard** — a quick view of outreach activity.
- **Campaigns** — organise and monitor calling activity.
- **Owner worklist** — find records that need attention.
- **Call details** — review outcomes, transcripts and available recordings.
- **Reports** — understand results and follow-up workload.
- **Settings & audit** — manage operational controls and review important actions.

The interface is intended for day-to-day use by non-technical staff. You do not need to understand the underlying services to use the dashboard.

## Technology behind Sophia

Sophia combines established web, voice and cloud components:

| Layer | Technology | Why it is used |
|---|---|---|
| Web application | React, TypeScript, Tailwind CSS | Responsive operational dashboard |
| Application API | Python, FastAPI | Business rules, authentication and application services |
| Database | Neon PostgreSQL | Persistent records, users, campaigns and call outcomes |
| Object storage | Neon Object Storage (S3-compatible) | Private storage for encrypted call recordings |
| Voice & telephony | LiveKit Agents and LiveKit SIP | Real-time audio, agent sessions and phone connectivity |
| Speech & language | Sarvam integration; configurable model providers | Indian-language speech and language support |
| Deployment | Docker, Docker Compose, Render web service | Repeatable local and hosted deployment |

How the live voice works, its settings, costs, deployment and rollback: [docs/voice.md](docs/voice.md).

### How the AI is controlled

Sophia is not an unrestricted chatbot. The application follows a controlled conversation flow:

- Approved conversation rules and scripts guide the interaction.
- Structured rules handle known intents and important safety decisions first.
- A configured language model can help interpret less predictable replies, within the application's action boundaries.
- The assistant is not allowed to invent dues, payment instructions, legal advice or official decisions.
- If a request needs an officer, Sophia records it for human follow-up.

## Run the demo locally

You can explore the application with synthetic data without connecting a phone line or adding paid voice credentials.

**Requirements:** Python 3.12+, Node.js and npm.

**1 — Install backend dependencies and create sample data**

```bash
cd backend
python3.12 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m app.cli.seed
```

**2 — Build the web interface**

```bash
cd frontend
npm install
npm run build
```

**3 — Start Sophia**

```bash
cd backend
.venv/bin/python -m uvicorn app.api:app --host 0.0.0.0 --port 8000
```

Open **http://localhost:8000** in your browser. When the connected database has no administrator, the first-admin setup screen appears. Use the one-time setup token printed by the backend process, then create the administrator username and password in the screen.

Choose **Test call**, select a sample owner, and enter a sample response to see how the application records the outcome.

To run the simulated campaign dialer in a second terminal:

```bash
cd backend
.venv/bin/python -m app.voice.dialer
```

The demo dialer uses synthetic records and its configured calling-window safeguards. Do not add real citizen data to a public demo.

## Data, deployment & operations

### Neon database and object storage

The hosted configuration is designed to use:

- **Neon PostgreSQL** for application data.
- **Neon Object Storage** for private call-recording objects.
- Application-level encryption for recordings before upload.
- Object keys in the database rather than public recording URLs.

Set the following values in the hosting provider's secret/environment settings. Never commit credentials to Git:

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | Neon PostgreSQL connection string (pooled URL recommended for web workloads) |
| `AWS_ACCESS_KEY_ID` | Neon Object Storage access key |
| `AWS_SECRET_ACCESS_KEY` | Neon Object Storage secret |
| `AWS_ENDPOINT_URL_S3` | Neon S3-compatible endpoint |
| `AWS_REGION` | Storage region |
| `NEON_STORAGE_BUCKET` | Bucket name; default `sophia-recordings` |
| `DATA_KEY` | Application encryption key — back it up securely |
| `INITIAL_ADMIN_SETUP_TOKEN` | Temporary first-admin enrollment authorization only; remove after setup |

Provision the bucket from the linked Neon project using the Neon CLI and the repository's `neon.ts` configuration. Confirm the bucket exists and that the credentials belong to the intended Neon project and branch before deploying.

### First administrator setup

No administrator username, display name or password is stored in Render environment variables. When the database has no administrator, Sophia exposes the first-run setup screen only if the operator has configured a temporary `INITIAL_ADMIN_SETUP_TOKEN` secret. Generate a high-entropy value with `openssl rand -hex 32`, set it as a temporary Render secret, enter it in the setup screen, and remove it from Render immediately after the first administrator is created. The database stores only its SHA-256 digest; the administrator password is stored as an Argon2 hash. The setup token is never printed to logs.

### Application logging

Sophia writes structured JSON logs to standard output for Render collection. Each request includes a generated/validated correlation ID, route template, HTTP method, status and duration. Authentication and initial-admin setup outcomes are recorded as security events. Request bodies, query strings, cookies, authorization headers, passwords, setup tokens, phone numbers, transcripts, recordings and exception messages are excluded. Logs use an allowlist of metadata fields and escape control characters.

The `X-Request-ID` response header is returned to clients for support correlation. Do not paste secrets or citizen data into support requests.

### Render deployment

The Render Blueprint describes the web/API service. Configure the Neon connection and storage variables above in Render before deployment. The service health endpoint checks database and object-storage availability.

A web service alone is **not** the complete always-on voice platform. Live phone calls also require a separately operated voice worker, LiveKit/SIP connectivity, an approved telephony provider and durable operational monitoring. Verify the deployed service and worker separately.

## Safety, privacy & responsible use

Sophia is designed with strict boundaries:

- It must identify itself as an automated assistant and follow the approved recording disclosure.
- It must confirm the person before sharing property-specific information.
- It must never ask for or collect OTPs, UPI PINs, card details, bank credentials or payment passwords.
- It does not collect payments, promise waivers, threaten people or provide legal advice.
- It must respect do-not-call requests and configured calling restrictions.
- It must direct payment questions to official, authority-approved channels.
- Real-world use requires the authority's written approval, approved scripts and numbers, consent/legal review, and verified data-processing arrangements.

**Important:** A successful software deployment does not itself establish regulatory approval, India-only data residency, telephony approval or readiness for public campaigns. Keep demo mode enabled and use synthetic data until the responsible authority has approved the complete operating environment.

## Quality checks

Run the automated backend test suite:

```bash
cd backend
.venv/bin/python -m pytest -q
```

Before a live pilot, the project still needs documented verification of native Kannada quality, real telephony audio and latency, provider data residency, security controls, backup restoration and the authority's acceptance scenarios.

## Project ownership

Sophia is developed and maintained by **IAPFSAI Technologies Private Limited**.

For project demonstrations, technical discussions, deployment planning or authorised pilot enquiries, contact the project owner through the official IAPFSAI website.

---

<div align="center">

**Sophia — Clear conversations. Better follow-ups. More accountable operations.**

© 2026 IAPFSAI Technologies Private Limited. All rights reserved.

</div>
