# How Sophia talks and listens

For whoever runs or changes the voice part. Settings are in [`backend/app/core/config.py`](../backend/app/core/config.py), with a template in [`backend/.env.example`](../backend/.env.example).

## One turn

```
owner's sound ─► LiveKit ─► echo removal ─► Silero VAD ───► "somebody is speaking" ─► pause Sophia
 (browser or SIP)          (phone only)  └► Sarvam STT ──► words, while they are spoken
                                                              │ end of turn: silence + "does it sound finished?"
                                                              ▼
                                            Brain: rules first, model only when rules do not know
                                                              │ checked sentence by sentence
                                                              ▼
owner's ear ◄─ LiveKit ◄─ Sarvam TTS (sound starts while later sentences are still being written)
```

- **Both directions are always open.** Sophia keeps hearing while she speaks. Speech, model output and sound are all streamed over sockets; nothing waits for a complete reply.
- **Interruption.** Voice over Sophia for `INTERRUPT_AFTER_*` pauses her at once. If words follow, the rest of her reply is thrown away and the new words are answered. If none follow (traffic, a cough), she carries on after `RESUME_AFTER`. "Haan", "hmm" and similar over her voice do not stop the conversation.
- **Patience.** Sophia answers after 1 second of silence, or 2.5 seconds when the owner does not sound finished: the words stop mid-thought ("lekin", "I will pay") or, in Hindi and English, the tone goes on. This is most of the reply time, on purpose: with 0.4 s she cut into people's pauses on the first real call. After asking a question she says nothing more, and only checks "are you there?" after 10 seconds.
- **Turns.** Each reply is its own `Reply` object. Anything arriving late for an older one is ignored. If the owner adds words before hearing the answer, the first turn is rolled back and both parts are answered together.
- **Transcript.** Only what was actually played is saved and shown to the model. A reply that was cut has `interrupted = true` and shows "Cut off here" on the call page.
- **Business actions.** Rules decide outcomes. A model may only call an action with complete, valid arguments, and never from partial speech. Disclosures, consent, do-not-call and approved lines are unchanged.

| File | Does |
|---|---|
| `voice/voice_agent.py` | The LiveKit worker: hearing, turns, speaking, hanging up |
| `voice/echo.py` | Echo removal for phone calls |
| `voice/smart_turn/` | Judging by tone whether a Hindi or English speaker has finished |
| `voice/latency.py` | Times per turn, and the report |
| `conversation/brain.py`, `flow.py` | What to say and what to record |
| `frontend/lib/voice.ts`, `components/voice.tsx` | The browser's side, shared by the join page and the simulator |

## Echo: browser and phone differ

| | Browser | Phone (SIP) |
|---|---|---|
| Who removes the echo | The browser, before sending | `echo.py` in the worker: WebRTC AEC3 with Sophia's own sound as reference |
| Voice needed to interrupt | 0.25 s | 0.35 s |
| Cannot be interrupted at the start | 1 s | 3 s, while the line's delay is learned |
| Measured stop after voice is detected | 199 ms | 300 ms |

AEC3 alone covers about 0.5 s of delay, so `echo.py` first finds the delay (up to 1.5 s). It also silences echo that slips through while AEC3 readjusts, by learning how loud the echo is on this line. The price: on a loudspeaker phone, an owner who talks over Sophia *more quietly than her echo* is not heard until she pauses.

## Has the owner finished?

Two judges, both inside the worker and free of charge. If either says "not yet", Sophia waits longer.

1. **Words** (`is_unfinished`): Kannada, Hindi and English.
2. **Tone**: [Smart Turn v3.2](https://github.com/pipecat-ai/smart-turn), about 40 ms on one core. Hindi and English only. It calls every Kannada sentence unfinished, so for Kannada only the words count. Neither does LiveKit's own detector know Kannada.

Measured on 200 Hindi and 200 English samples of Smart Turn's public test set, with our threshold of 0.7. The Hindi samples are computer voices, the English ones are people:

| | Finished, recognised as finished | Unfinished, recognised as unfinished |
|---|---|---|
| Hindi | 93% | 88% |
| English | 94% | 92% |

A finished sentence taken for unfinished costs 1.5 seconds more waiting. Silence at the end is cut to 0.2 seconds before the model hears it: with 0.8 seconds it caught only 70% of unfinished Hindi sentences.

LiveKit's `v1-mini` was tried too. On 12 finished and 12 unfinished sentences from computer voices it caught 0 of 6 unfinished Hindi ones, against 4 of 6 for Smart Turn. LiveKit's full `v1` model is a paid cloud service for self-hosted agents, so it is not used.

## Settings worth changing

| Problem on real calls | Change |
|---|---|
| Noise keeps stopping her | Raise `VAD_THRESHOLD_*` by 0.05, or `INTERRUPT_AFTER_*` by 0.1 |
| She is slow to give way | Lower `INTERRUPT_AFTER_*` |
| She answers before people finish | Raise `SMART_TURN_THRESHOLD` (Hindi, English), `ENDPOINT_MIN_DELAY` (finished sentences) or `ENDPOINT_MAX_DELAY` (unfinished ones) |
| She feels slow | Lower `ENDPOINT_MIN_DELAY` in steps of 0.1; below about 0.8 she starts cutting into pauses |
| Echo removal is suspected of harm | `PHONE_ECHO_CANCELLATION=false`, then compare |

## Measuring

Each turn logs one `turn_timing` line with times only, never words, names or numbers.

```bash
docker compose --env-file .env -f infra/docker-compose.aws.yml logs --no-log-prefix agent | docker run --rm -i sophia-voice:latest python -m app.voice.latency
```

Measured on 28 December 2026, on an Apple M5, over real WebRTC with the real worker. **Sarvam was replaced by stand-ins** (words 350 ms after speech ends, sound after 100 ms) and the model was off, so real calls will be slower.

| | Browser | Phone settings, simulated loudspeaker echo |
|---|---|---|
| End of speech to first sound sent (p50) | 1.11 s | 1.11 s |
| The same, as the owner hears it | 1.4–1.6 s | 1.5–1.6 s |
| The same, when the owner did not sound finished | 2.9–3.1 s | 3.0–3.1 s |
| Owner starts talking until her voice is gone from the earpiece | 0.53–0.55 s | 0.71–0.79 s |

## Tests

```bash
cd backend
python -m pytest -q                      # no network or keys
livekit-server --dev                     # another terminal, for the two below
python -m tests.live_call browser        # a whole call with stand-ins
python -m tests.live_call phone
SARVAM_API_KEY=... python -m tests.live_call browser --sarvam   # the real provider: charged
```

Not tested yet: real Sarvam speech, a real SIP trunk and handset, a person with a real microphone and loudspeaker, and more than one call at a time.

## Running it

**Size.** One call used about 1 GB of memory for the worker and all its processes, and a quarter of one M5 core on average. The worker container is limited to 1.8 GB. The current `t3.medium` (2 vCPU, 4 GB) is meant for one call at a time. Load-test before raising "calls at once". No GPU is needed.

**Cost.** Not free: Sarvam charges per use. At the rates in `DEFAULT_SETTINGS` (list prices of 23 December 2026, before GST; the phone rate is an assumption), a two-minute call with about 900 characters spoken by Sophia is roughly:

| | Rupees |
|---|---|
| Speech to text, 2 min × 0.49 | 0.98 |
| Text to speech, 900 characters × 2.00 per 1,000 | 1.80 |
| Model, a few short questions | about 0.10 |
| **Browser call** | **about 2.90** |
| Phone line, 2 min × 1.00 | 2.00 |
| **Phone call** | **about 4.90** |

The server, storage and database are extra and are paid whether or not anyone calls. Each call page shows its own estimate.

**Deploy.** A push to `main` runs the tests and then deploys to AWS. By hand on the server: `docker compose --env-file .env -f infra/docker-compose.aws.yml up -d --build`. The CI machine needs Python 3.12 and Node. The first start adds one empty column, `turns.interrupted`, to the database.

**Health.** `docker compose ps` shows the worker unhealthy when it loses LiveKit. A browser caller is told if no worker joins within 20 seconds.

**Roll back.** Revert the commit on `main`. The extra column can stay: older code ignores it. A running call has up to 6 minutes to finish before its worker is replaced.

**Real phone calls** need `SIP_TRUNK_ID` and `SIP_CALLER_ID` (`python -m app.voice.trunk`). In demo mode only `CONSENTED_NUMBERS` can be rung. Campaigns also need `DIALER=livekit`. A campaign marked as a test runs at any hour and only ever rings `CONSENTED_NUMBERS`; others keep the hours set when they were created (10:00 to 19:00 unless changed).
