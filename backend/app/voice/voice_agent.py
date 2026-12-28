"""The voice on the line:  python -m app.voice_agent start

One job is one call, by phone (SIP) or from the browser. Speech recognition and
voice are Sarvam; every decision about what to say is made in brain.py/flow.py.
Everything needed for turn-taking runs on this machine, so no audio goes to
LiveKit Cloud.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import UTC, datetime
from urllib.parse import urlparse

from livekit import api, rtc
from livekit.agents import Agent, AgentServer, AgentSession, JobContext, JobProcess, StopResponse, cli, llm, room_io
from livekit.plugins import sarvam, silero

from app.conversation.brain import Brain
from app.core.config import config
from app.db.db import Call, now, session, settings
from app.voice.dialer import AGENT_NAME
from app.conversation.flow import CallFlow, Result
from app.conversation.model import language_model
from app.core.storage import configured as storage_configured, put_recording
from app.core.security import encrypt_bytes
from app.services.service import facts_for, finish_call
from app.conversation.understand import demands_floor, is_voicemail

log = logging.getLogger("voice")
VOICE = {"kn": ("kn-IN", "voice_kn"), "hi": ("hi-IN", "voice_hi"), "en": ("en-IN", "voice_en")}
SILENCE_SECONDS = 7.0
LATE_ANSWER_SECONDS = 1.5  # an answer that overlaps the last words of our question still counts
# SIP response -> call status. Providers differ: check these with yours on test calls.
SIP_STATUS = {486: "busy", 600: "busy", 603: "busy", 480: "switched_off", 404: "invalid_number", 484: "invalid_number", 604: "invalid_number", 408: "no_answer", 487: "no_answer"}


def script_changes(text: str, language: str) -> list[tuple[str, str]]:
    """Split a line so each piece is read by the right voice (the Kannada greeting before Hindi or English)."""
    parts = []
    for piece in re.split(r"(?<=[.!?।])\s+", text):
        piece = piece.strip()
        if not piece:
            continue
        if re.search(r"[\u0C80-\u0CFF]", piece):
            detected = "kn"
        elif re.search(r"[\u0900-\u097F]", piece):
            detected = "hi"
        elif re.search(r"[A-Za-z]", piece):
            latin_words = re.findall(r"[A-Za-z]+", piece.lower())
            detected = language if latin_words and all(word in {"demo", "test"} for word in latin_words) else "en"
        else:
            detected = language
        parts.append((detected, piece))
    merged: list[tuple[str, str]] = []
    for lang, piece in parts:
        if merged and merged[-1][0] == lang:
            merged[-1] = (lang, f"{merged[-1][1]} {piece}")
        else:
            merged.append((lang, piece))
    return merged


def ears_and_voice(language: str, names: list[str]) -> dict:
    c = config()
    code, voice = VOICE[language]
    return {
        "stt": sarvam.STTRealtime(model=c.stt_model, language="auto", stream_type="fast", sample_rate=16000, api_key=c.sarvam_api_key, keyterms=names[:50],
                                  vad_min_silence_ms=500, vad_min_speech_ms=200),
        "tts": sarvam.TTS(model=c.tts_model, target_language_code=code, speaker=getattr(c, voice), pace=c.speech_pace, speech_sample_rate=24000,
                          output_audio_codec="linear16", min_buffer_size=30, api_key=c.sarvam_api_key),
    }


class PhoneAgent(Agent):
    """Feeds owner turns to the brain and speaks its answers."""

    def __init__(self, brain: Brain, stt, tts) -> None:
        super().__init__(instructions="", stt=stt, tts=tts)
        self.brain = brain
        self.turns: list[dict] = []
        self.done = asyncio.Event()
        self._stt_language: str | None = None
        self._turn_ended: float | None = None
        self._overlap_at = 0.0
        self._last_agent_text = ""
        self._agent_spoke_at = 0.0
        self._silence: asyncio.TimerHandle | None = None

    async def on_enter(self) -> None:
        s = self.session
        s.on("user_input_transcribed", self._on_transcript)
        s.on("agent_state_changed", self._on_agent_state)
        s.on("user_state_changed", self._on_user_state)
        s.on("conversation_item_added", self._on_item)
        await self._speak(self.brain.opening())

    def _is_self_echo(self, text: str) -> bool:
        """Drop phone speakerphone echo of Sophia's own words."""
        if not self._last_agent_text:
            return False
        if self.session.agent_state != "speaking" and (time.monotonic() - self._agent_spoke_at) > 2.0:
            return False
        norm = lambda s: re.sub(r"[^a-z0-9\u0900-\u097F\u0C80-\u0CFF]+", " ", s.lower()).strip()
        heard = norm(text)
        spoken = norm(self._last_agent_text)
        return bool(heard) and len(heard) >= 4 and heard in spoken

    async def on_user_turn_completed(self, turn_ctx: llm.ChatContext, new_message: llm.ChatMessage) -> None:
        text = (new_message.text_content or "").strip()
        if text and not self.brain.flow.ended:
            if self._is_self_echo(text):
                log.info("ignored self-echo fragment (chars=%d)", len(text))
                raise StopResponse
            self._turn_ended = new_message.metrics.get("stopped_speaking_at") or time.time()
            self.turns.append({"who": "owner", "text": text, "at": now()})
            if len(self.turns) <= 3 and is_voicemail(text):
                self.brain.flow.voicemail()
                self.done.set()
                raise StopResponse
            answer = await self.brain.reply(text, self._stt_language)
            log.info("turn answered by %s (stage=%s lang=%s stt_lang=%s chars=%d)", self.brain.last_source, self.brain.flow.stage, self.brain.flow.language, self._stt_language, len(text))
            await self._speak(answer)
        raise StopResponse  # the brain has answered; no other reply is generated

    async def _speak(self, text: str) -> None:
        if not text:
            return
        # Speak the whole reply in one continuous voice session so it never cuts
        # or stalls switching between Kannada/English/Hindi voices mid-sentence.
        lang = self.brain.flow.language
        if re.search(r"[\u0C80-\u0CFF]", text) and not re.search(r"[\u0900-\u097F]", text):
            lang = "kn"
        elif re.search(r"[\u0900-\u097F]", text) and not re.search(r"[\u0C80-\u0CFF]", text):
            lang = "hi"
        elif not re.search(r"[\u0900-\u097F\u0C80-\u0CFF]", text):
            lang = "en"
        code, voice = VOICE[lang]
        self.tts.update_options(target_language_code=code, speaker=getattr(config(), voice))  # type: ignore[union-attr]
        # Let short scripted replies finish cleanly without speakerphone echo cutting them off mid-sentence.
        handle = self.session.say(text, allow_interruptions=False)
        if self.brain.flow.ended and handle:
            asyncio.ensure_future(self._finish_after(handle))

    async def _finish_after(self, handle) -> None:
        await handle.wait_for_playout()
        await asyncio.sleep(0.4)
        self.done.set()

    # --- events ---------------------------------------------------------------
    def _on_transcript(self, ev) -> None:
        if ev.language:
            self._stt_language = str(ev.language)
        if self.session.agent_state != "speaking" or not ev.transcript.strip():
            return
        if demands_floor(ev.transcript):
            self.session.interrupt()  # one word is enough when it is "stop" or "beda"
        elif ev.is_final:
            self._overlap_at = time.monotonic()

    def _on_agent_state(self, ev) -> None:
        if ev.new_state == "speaking":
            self._cancel_silence()
            if self._turn_ended:
                gap = int((time.time() - self._turn_ended) * 1000)
                self._turn_ended = None
                self._gap = gap if 0 < gap < 30_000 else None
        elif ev.new_state == "listening":
            if self._overlap_at:
                late = time.monotonic() - self._overlap_at < LATE_ANSWER_SECONDS
                self._overlap_at = 0.0
                if late:
                    self.session.commit_user_turn(transcript_timeout=0.5)
                    return
                self.session.clear_user_turn()  # "hmm", "haudu" while listening: not an answer
            self._arm_silence()

    def _on_user_state(self, ev) -> None:
        if ev.new_state == "speaking":
            self._cancel_silence()
        elif self.session.agent_state == "listening":
            self._arm_silence()

    def _on_item(self, ev) -> None:
        item = ev.item
        if getattr(item, "role", None) == "assistant" and (text := item.text_content):  # only what was actually spoken
            self._last_agent_text = text
            self._agent_spoke_at = time.monotonic()
            self.turns.append({"who": "agent", "text": text, "at": datetime.fromtimestamp(item.created_at, UTC), "gap_ms": self.__dict__.pop("_gap", None)})
            # Keep brain.history synced with what was actually played out (truncated on interruption).
            if self.brain.history and self.brain.history[-1][0] == "assistant":
                self.brain.history[-1] = ("assistant", text)

    def _arm_silence(self) -> None:
        self._cancel_silence()
        if not self.brain.flow.ended:
            self._silence = asyncio.get_running_loop().call_later(SILENCE_SECONDS, lambda: asyncio.ensure_future(self._on_silence()))

    def _cancel_silence(self) -> None:
        if self._silence:
            self._silence.cancel()
            self._silence = None

    async def _on_silence(self) -> None:
        if not self.brain.flow.ended:
            await self._speak(self.brain.flow.silence().text)


def conversation(vad) -> AgentSession:
    return AgentSession(
        vad=vad,
        turn_handling={
            "turn_detection": "vad",
            # Balanced turn-taking so phone speaker echo does not cut the agent off mid-sentence.
            "endpointing": {"mode": "dynamic", "min_delay": 0.45, "max_delay": 1.5},
            # Require a real spoken phrase (or "stop"/"beda") to barge in, avoiding speakerphone echo loops.
            "interruption": {"mode": "vad", "min_duration": 0.6, "min_words": 3, "resume_false_interruption": True, "false_interruption_timeout": 1.2},
            "preemptive_generation": {"enabled": False},  # a turn saves outcomes, so it must never run on a guess
        },
        user_away_timeout=None,
    )


server = AgentServer()


def prewarm(proc: JobProcess) -> None:
    import psycopg  # noqa: F401  # avoid blocking the event loop on first call
    proc.userdata["vad"] = silero.VAD.load(min_silence_duration=0.45, activation_threshold=0.65)


server.setup_fnc = prewarm


async def ring(ctx: JobContext, call_id: str, phone: str, ring_seconds: int, max_seconds: int) -> str | None:
    """Dial through the SIP trunk. Returns a call status when nobody answered."""
    from google.protobuf.duration_pb2 import Duration
    try:
        await ctx.api.sip.create_sip_participant(api.CreateSIPParticipantRequest(
            sip_trunk_id=config().sip_trunk_id, sip_number=config().sip_caller_id, sip_call_to=phone, room_name=ctx.room.name,
            participant_identity="owner", participant_name="owner", hide_phone_number=True, wait_until_answered=True,
            ringing_timeout=Duration(seconds=ring_seconds), max_call_duration=Duration(seconds=max_seconds)))
        return None
    except api.SipCallError as exc:
        log.info("call %s not connected: SIP %s", call_id, exc.sip_status_code)
        return SIP_STATUS.get(exc.sip_status_code or 0, "failed")
    except TimeoutError:
        return "no_answer"


@server.rtc_session(agent_name=AGENT_NAME)
async def entrypoint(ctx: JobContext) -> None:
    call_id = json.loads(ctx.job.metadata)["call_id"]
    log.info("agent job accepted: call_id=%s room=%s", call_id, ctx.room.name)
    with session() as s:
        call = s.get(Call, call_id)
        if call is None or call.state == "ended":
            return
        facts, rules = facts_for(s, call), settings(s)
        phone = call.items[0].dues.phone if call.channel == "phone" else None
        names = [*facts.owner_name.split(), *{d.ward for d in facts.dues if d.ward}, facts.corporation, "property tax", "ಆಸ್ತಿ ತೆರಿಗೆ"]

    await ctx.connect()
    log.info("agent connected to room: call_id=%s room=%s", call_id, ctx.room.name)
    if phone:
        if status := await ring(ctx, call_id, phone, rules["ring_seconds"], rules["max_call_seconds"]):
            with session() as s:
                finish_call(s, call_id, Result(call_status=status, summary="The call did not connect."), [])
            await ctx.delete_room()
            return
    try:
        await asyncio.wait_for(ctx.wait_for_participant(), 60)
    except TimeoutError:
        with session() as s:
            finish_call(s, call_id, Result(call_status="no_answer", summary="Nobody joined the call."), [])
        return
    with session() as s:
        call = s.get(Call, call_id)
        assert call
        call.state, call.answered_at = "talking", now()

    brain = Brain(CallFlow(facts), language_model())
    agent = PhoneAgent(brain, **ears_and_voice(facts.language, names))
    voice = conversation(ctx.proc.userdata["vad"])
    ctx.room.on("participant_disconnected", lambda _p: agent.done.set())
    voice.on("close", lambda _ev: agent.done.set())
    voice.on("error", lambda ev: log.error("speech service error: %s", type(getattr(ev.error, "error", ev.error)).__name__))
    broke = False
    try:
        await voice.start(agent, room=ctx.room, room_options=room_io.RoomOptions(participant_identity="owner"),
                          record={"audio": True, "traces": False, "logs": False, "transcript": False})
        log.info("voice session started; audio pipeline ready: call_id=%s", call_id)
        await asyncio.wait_for(agent.done.wait(), rules["max_call_seconds"])
    except TimeoutError:
        log.info("call %s reached the length limit", call_id)
    except Exception as exc:
        broke = True
        log.error("call %s failed: %s", call_id, type(exc).__name__)
    finally:
        ended = now()
        await voice.aclose()
        recording = _store_recording(ctx, call_id)
        result = brain.flow.finish()
        if broke and not brain.flow.owner_spoke:
            result = Result(call_status="failed", summary="The call broke before the owner spoke. A technical fault.")
        with session() as s:
            finish_call(s, call_id, result, agent.turns, tokens=(brain.tokens_in, brain.tokens_out), recording=recording, ended_at=ended)
        await ctx.delete_room()  # hangs up the phone


def _store_recording(ctx: JobContext, call_id: str) -> str | None:
    source = ctx.session_directory / "audio.ogg"
    if not source.exists() or not source.stat().st_size:
        return None
    name = f"{call_id}.ogg.enc"
    encrypted = encrypt_bytes(source.read_bytes())
    if storage_configured():
        put_recording(name, encrypted)
    else:
        config().recordings_dir.mkdir(parents=True, exist_ok=True)
        (config().recordings_dir / name).write_bytes(encrypted)
    source.unlink()
    return name


if __name__ == "__main__":
    import os
    c = config()
    if not c.voice_ready:
        raise SystemExit("Set LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET and SARVAM_API_KEY in backend/.env first")
    if (urlparse(c.livekit_url).hostname or "").endswith("livekit.cloud") and not c.demo_mode:
        raise SystemExit("LiveKit Cloud may process audio outside India. Self-host LiveKit for real owners.")
    os.environ.update(LIVEKIT_URL=c.livekit_url, LIVEKIT_API_KEY=c.livekit_api_key, LIVEKIT_API_SECRET=c.livekit_api_secret)
    cli.run_app(server)
