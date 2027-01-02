# Sophia Backend Structure (`backend/app`)

`backend/app` is organized into clear category packages so each module's responsibility is obvious at a glance.

```text
backend/app/
├── core/                  # Configuration, security, logging & object storage
│   ├── config.py          # Environment settings & DEFAULT_SETTINGS
│   ├── security.py        # Fernet encryption, Argon2 passwords, signed cookies/links
│   ├── logging_config.py  # Privacy-safe structured JSON logging
│   └── storage.py         # AWS S3 (instance role) & legacy S3-compatible recordings storage
│
├── db/                    # Database layer
│   └── db.py              # SQLAlchemy models, immutable audit trail, engine & sessions
│
├── api/                   # HTTP API server
│   ├── __init__.py        # Exports `app` so `uvicorn app.api:app` works directly
│   └── api.py             # FastAPI routes, auth middleware, health check & static frontend
│
├── services/              # Core business logic & reports
│   ├── service.py         # Dues import, campaigns, pre-dial checks, call saving, retention
│   ├── reports.py         # Dashboard stats, outcome CSV & weekly Excel/PDF reports
│   └── personas.py        # Synthetic demo owners for simulator dry runs
│
├── conversation/          # Multilingual AI conversation engine (KN / HI / EN)
│   ├── brain.py           # Orchestrator: one turn in → spoken sentences out
│   ├── flow.py            # Call state machine (owns facts & outcomes)
│   ├── understand.py      # Fast local intent, language & date NLU
│   ├── lines.py           # Approved spoken scripts in Kannada, Hindi & English
│   ├── spoken.py          # Amounts, dates, IDs & names → spoken words
│   └── model.py           # Optional LLM adapters (Sarvam, Bedrock, OpenAI-compatible)
│
├── voice/                 # Real-time voice & telephony
│   ├── voice_agent.py     # LiveKit Agents worker (STT / TTS / VAD / turn handling)
│   ├── stt_provider.py    # Dual multilingual STT: Sarvam Realtime + local TinyASR + hybrid failover
│   ├── echo.py            # Echo removal for phone calls
│   ├── smart_turn/        # Judges by tone whether the speaker has finished
│   ├── latency.py         # Per-turn times and the p50/p95 report
│   ├── dialer.py          # Campaign worker (DIALER=simulate | livekit)
│   └── trunk.py           # One-time LiveKit SIP trunk registration CLI
│
└── cli/                   # Operator & admin CLI tools
    ├── seed.py            # Load synthetic demo data
    └── add_admin.py       # Create the first administrator account
```

## Common Commands (run from `backend/`)

```bash
# HTTP API server
uvicorn app.api:app --host 0.0.0.0 --port 8000

# LiveKit voice worker
python -m app.voice.voice_agent start

# Outbound campaign dialer
python -m app.voice.dialer

# Register SIP trunk (once)
python -m app.voice.trunk sip.provider.example +9180XXXXXXXX

# Load synthetic demo data
python -m app.cli.seed

# Create first administrator
python -m app.cli.add_admin admin "Admin Name"
```
