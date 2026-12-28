"""The voice on the line:  python -m app.voice_agent start

One job is one call, by phone (SIP) or from the browser. Speech recognition and
voice are Sarvam; every decision about what to say is made in brain.py/flow.py.
Everything needed for turn-taking runs on this machine, so no audio goes to
LiveKit Cloud.

The owner is heard all the time, also while the agent speaks. Speech over the
agent pauses it at once; words end the reply for good, a noise lets it go on.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from difflib import SequenceMatcher
from urllib.parse import urlparse

import numpy as np
from livekit import api, rtc
from livekit.agents import APIConnectionError, Agent, AgentServer, AgentSession, JobContext, JobProcess, StopResponse, cli, llm, room_io, stt as speech
from livekit.agents.voice import SpeechHandle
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
from app.conversation.understand import detect_language, is_nod, is_unfinished, is_voicemail, spoken_language, understand
from app.voice.echo import EchoCanceller
from app.voice.latency import CallCounts, TurnClock
from app.voice.smart_turn import LANGUAGES as SMART_TURN_LANGUAGES, RATE, SmartTurn

log = logging.getLogger("voice")
VOICE = {"kn": ("kn-IN", "voice_kn"), "hi": ("hi-IN", "voice_hi"), "en": ("en-IN", "voice_en")}
TURN_GAP_SECONDS = 4.0  # no turn has a silence this long: it is answered well before
SILENCE_SECONDS = 10.0  # time to think about a question before we ask "are you there?"
PREMATURE_SECONDS = 1.0  # the owner speaking over the first second of an answer was most likely not finished
LATE_ANSWER_SECONDS = 1.5  # a "yes" over the last words of our question still counts
SMART_TURN_TIMEOUT = 0.5
ACT_ANYWAY_SECONDS = 6.0  # in a place that is never quiet, a decision waits no longer than this
LANGUAGE_SURE = 0.6  # below this the recogniser is only guessing the language
ECHO_TAIL_SECONDS = 1.5  # how long after we stop our own words may still come back as a transcript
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
    """Both are true streams over one socket each: words arrive while the owner speaks, sound while the reply is written."""
    c = config()
    code, voice = VOICE[language]
    return {
        "stt": sarvam.STTRealtime(model=c.stt_model, language="auto", stream_type="fast", sample_rate=16000, api_key=c.sarvam_api_key, keyterms=names[:50],
                                  vad_min_silence_ms=c.stt_min_silence_ms, vad_min_speech_ms=c.stt_min_speech_ms),
        "tts": sarvam.TTS(model=c.tts_model, target_language_code=code, speaker=getattr(c, voice), pace=c.speech_pace, speech_sample_rate=24000,
                          output_audio_codec="linear16", min_buffer_size=30, api_key=c.sarvam_api_key),
    }


@dataclass
class Reply:
    """One thing the agent says. Late audio or text of an older reply is recognised by not being the current one."""
    clock: TurnClock
    owner_text: str = ""
    point: tuple | None = None  # the conversation as it was before this owner turn
    handle: SpeechHandle | None = None
    said: str = ""  # handed to speech synthesis so far; what was heard is saved separately
    audible: bool = False
    began: float = field(default_factory=time.monotonic)

    @property
    def active(self) -> bool:
        return self.handle is not None and not self.handle.done()


def words_of(text: str) -> list[str]:
    return re.sub(r"[^a-z0-9\u0900-\u097F\u0C80-\u0CFF]+", " ", text.lower()).split()


def sounds_like(heard: str, spoken: str) -> bool:
    """Is this transcript our own sentence coming back? Never true for one or two words: those are answers."""
    a, b = words_of(heard), words_of(spoken)
    if len(a) < 3 or not b:
        return False
    if len(a) == 3:
        return any(b[i:i + 3] == a for i in range(len(b)))
    same = sum(m.size for m in SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks() if m.size >= 2)
    return same / len(a) >= 0.75


class PhoneAgent(Agent):
    """Feeds owner turns to the brain and speaks its answers as they are written."""

    def __init__(self, brain: Brain, stt, tts, *, call_id: str = "", echo: EchoCanceller | None = None, tell=lambda interrupted: None) -> None:
        super().__init__(instructions="", stt=stt, tts=tts)
        self.brain = brain
        brain.before_acting = self._owner_is_quiet
        self.call_id = call_id
        self.turns: list[dict] = []
        self.done = asyncio.Event()
        self._echo = echo
        self._tell, self._told = tell, False  # lets the owner's screen say that the agent gave way
        self._count = 0
        self._next = self._clock()  # times of the owner turn being heard now
        self._reply: Reply | None = None
        self._reply_ended = 0.0
        self._owner_stopped = 0.0
        self._voice: tuple | None = None
        self._stt_language: str | None = None
        self._language_sure = False
        self.counts = CallCounts(call_id)
        self._nod: tuple[str, float] | None = None  # "haudu" said over the agent, and when
        self._overlap_at: float | None = None
        self._finals: set[tuple] = set()
        self._last_final = ("", 0.0)
        self._timer: asyncio.TimerHandle | None = None
        self._sound = OwnerSound()

    def _clock(self) -> TurnClock:
        self._count += 1
        return TurnClock(f"t{self._count}", self.call_id)

    async def on_enter(self) -> None:
        s = self.session
        if self._echo and s.output.audio:
            s.output.audio = self._echo.tap(s.output.audio)
        s.on("agent_state_changed", self._on_agent_state)
        s.on("user_state_changed", self._on_user_state)
        s.on("conversation_item_added", self._on_item)
        s.on("agent_false_interruption", self._on_false_interruption)
        self._speak(self.brain.flow.opening().text)

    @property
    def stt_language(self) -> str | None:
        return self._stt_language

    def tone_language(self, said: str) -> str | None:
        """The language of these words, or None when it is not sure enough to judge the tone by."""
        return spoken_language(said, self._stt_language if self._language_sure else None)

    def turn_sound(self) -> np.ndarray | None:
        return self._sound.turn()

    def turn_judged(self, how: str, ms: int | None = None) -> None:
        """What Smart Turn made of the turn being heard. The last judgement of a turn is the one that counts."""
        self._next.facts["smart_turn"] = how
        self._next.facts.pop("smart_turn_ms", None)
        if ms is not None:
            self._next.facts["smart_turn_ms"] = ms

    # --- hearing ----------------------------------------------------------------
    async def stt_node(self, audio, model_settings):
        """Every transcript passes here before it can stop the agent or become a turn."""
        line_open = True
        self._finals.clear()  # a new connection may number its transcripts from 0 again

        async def timed():
            nonlocal line_open
            async for frame in audio:
                self._next.mark("audio_input_started_at")
                self._sound.add(frame)
                yield frame
            line_open = False

        async for ev in Agent.default.stt_node(self, timed(), model_settings):
            if isinstance(ev, speech.SpeechEvent) and ev.alternatives and ev.alternatives[0].text.strip():
                if ev.type == speech.SpeechEventType.INTERIM_TRANSCRIPT:
                    self._next.mark("partial_transcript_at")
                elif ev.type == speech.SpeechEventType.FINAL_TRANSCRIPT:
                    if not self._is_new_speech(ev):
                        continue
                    self._next.at["final_transcript_at"] = time.time()
            yield ev
        if line_open:
            # The service closed the connection without an error. The session would take that for the
            # end of the call and never listen again; as an error, it connects anew.
            self.counts.add("stt_failures")
            raise APIConnectionError("speech recognition ended while the call goes on")

    def _is_new_speech(self, ev: speech.SpeechEvent) -> bool:
        heard, now_ = ev.alternatives[0], time.monotonic()
        text = heard.text.strip()
        number = (heard.metadata or {}).get("utterance_idx")
        key = (ev.request_id, number)
        last, last_at = self._last_final
        if number is not None and key in self._finals or text == last and len(text.split()) >= 3 and now_ - last_at < 1.0:
            log.info("dropped a repeated transcript (chars=%d)", len(text))
            return False
        self._finals.add(key)
        self._last_final = (text, now_)
        reply = self._reply
        talking = bool(reply and reply.audible and reply.active)
        if reply and (talking or now_ - self._reply_ended < ECHO_TAIL_SECONDS) and sounds_like(text, reply.said):
            # Echo cancellation is done on the audio (browser, or echo.py for phones). This only
            # catches words that still leak through it.
            log.info("dropped our own words heard back (chars=%d)", len(text))
            self._sound.forget()
            return False
        if heard.language:
            self._stt_language = str(heard.language)
            sure = (heard.metadata or {}).get("language_confidence")
            self._language_sure = sure is None or sure >= LANGUAGE_SURE
        if talking and is_nod(text):
            self._nod = (text, now_)
            self._sound.forget()
            return False
        if talking and self.session.agent_state == "speaking":
            self.counts.add("missed_interruptions")  # words came and we had not even paused
        return True

    async def on_user_turn_completed(self, turn_ctx: llm.ChatContext, new_message: llm.ChatMessage) -> None:
        # Never waits for the answer: a new owner turn must be able to replace it at any moment.
        if text := (new_message.text_content or "").strip():
            self._take_turn(text, new_message.metrics)
        raise StopResponse  # the brain answers; no other reply is generated

    def _take_turn(self, text: str, metrics: llm.MetricsReport | None = None) -> None:
        brain, flow, last = self.brain, self.brain.flow, self._reply
        if self.done.is_set():
            return
        self._cancel_timer()
        self._sound.end_turn()
        if last and last.point and not last.audible and last.handle and last.handle.interrupted:
            # The owner went on talking before a word of our answer was heard, so it was one
            # turn, not two. Take the half turn back, with anything it saved.
            brain.rollback(last.point)
            text = f"{last.owner_text} {text}"
            if self.turns and self.turns[-1]["who"] == "owner":
                self.turns.pop()
            self.counts.add("resumed_before_reply")
        elif flow.ended:
            wants = understand(text, "wrap_up", flow.facts.today)
            if wants and wants.action == "end_call" or not flow.reopen():
                self.turns.append({"who": "owner", "text": text, "at": now()})
                self.done.set()
                return
        clock, self._next = self._next, self._clock()
        for event, key in (("speech_started_at", "started_speaking_at"), ("speech_ended_at", "stopped_speaking_at")):
            if metrics and (at := metrics.get(key)):
                clock.at[event] = at
        clock.mark("turn_accepted_at")
        self.turns.append({"who": "owner", "text": text, "at": now()})
        if sum(t["who"] == "owner" for t in self.turns) <= 2 and is_voicemail(text):
            flow.voicemail()
            self.done.set()
            return
        point = brain.checkpoint()
        brain.mark = clock.mark
        answer = brain.begin(text, self._stt_language)
        clock.source = brain.last_source
        clock.facts["lang"] = flow.language
        self.counts.add("owner_turns")
        log.info("owner turn %s: answered by %s (stage=%s lang=%s stt_lang=%s chars=%d)", clock.turn_id, brain.last_source, flow.stage, flow.language, self._stt_language, len(text))
        self._speak(answer, clock=clock, owner_text=text, point=point)

    async def _owner_is_quiet(self) -> None:
        """The model decided something while the owner had gone on talking: it may be about to become outdated.

        Wait until they stop. Their words then replace this answer before it acts; a mere noise lets it act.
        """
        reply, until = self._reply, time.monotonic() + ACT_ANYWAY_SECONDS
        while reply and time.monotonic() < until and (
                self.session.user_state == "speaking"
                or self._owner_stopped > reply.began and time.monotonic() - self._owner_stopped < config().resume_after):
            await asyncio.sleep(0.05)

    # --- speaking ---------------------------------------------------------------
    def _speak(self, text: str | None, **turn) -> None:
        """Say a finished text, or with None whatever the model writes, sentence by sentence."""
        self._cancel_timer()
        self._nod = None
        reply = self._reply = Reply(**({"clock": self._clock()} | turn))
        reply.handle = self.session.say(self._sentences(reply, text), allow_interruptions=True)
        reply.handle.add_done_callback(lambda _h: self._on_reply_done(reply))

    async def _sentences(self, reply: Reply, text: str | None) -> AsyncIterator[str]:
        source = _split(text) if text is not None else self.brain.think()
        try:
            async for sentence in source:
                if self._reply is not reply or reply.handle and reply.handle.interrupted:
                    return
                if not reply.said:
                    self._use_voice_for(text or sentence)
                reply.said = f"{reply.said} {sentence}".strip()
                yield sentence + " "
        finally:
            await source.aclose()  # stops the model too

    async def tts_node(self, text, model_settings):
        clock = self._reply.clock if self._reply else self._next

        async def timed():
            async for piece in text:
                clock.mark("first_tts_request_at")
                yield piece

        async for frame in Agent.default.tts_node(self, timed(), model_settings):
            clock.mark("first_audio_chunk_at")
            yield frame

    def _use_voice_for(self, text: str) -> None:
        """One voice for a whole reply, so it never stalls between voices in a sentence."""
        kannada, hindi = re.search(r"[\u0C80-\u0CFF]", text), re.search(r"[\u0900-\u097F]", text)
        if kannada and hindi:
            language = self.brain.flow.language
        else:
            language = "kn" if kannada else "hi" if hindi else detect_language(text, "en")
        code, voice = VOICE[language]
        if self._voice != (code, voice):
            self._voice = (code, voice)
            self.tts.update_options(target_language_code=code, speaker=getattr(config(), voice))  # type: ignore[union-attr]

    def _on_reply_done(self, reply: Reply) -> None:
        assert reply.handle
        cut = reply.handle.interrupted
        self._reply_ended = time.monotonic()
        reply.clock.finish(interrupted=cut)
        if self._reply is not reply:
            return
        if self.brain.flow.ended:
            # Spoken over: leave a moment for what the owner has to say.
            self._after(3.0 if cut else 0.4, self._hang_up)
            return
        nod, self._nod = self._nod, None
        if nod and not cut and time.monotonic() - nod[1] < LATE_ANSWER_SECONDS:
            self._take_turn(nod[0])
            return
        self._arm_silence()

    def _hang_up(self) -> None:
        if self.session.user_state == "speaking":
            self._after(1.0, self._hang_up)
        elif self.brain.flow.ended:
            self.done.set()

    # --- events -------------------------------------------------------------------
    def _on_agent_state(self, ev) -> None:
        reply = self._reply
        if not reply:
            return
        if ev.new_state == "speaking":
            self._cancel_timer()
            reply.audible = True
            reply.clock.mark("first_audio_published_at")
            if self._told:
                self._told = False
                self._tell(False)
        elif ev.old_state == "speaking" and self._overlap_at:
            reply.clock.at.update(interruption_detected_at=self._overlap_at, audio_cancelled_at=time.time())
            self.counts.add("pauses")
            started = reply.clock.at.get("first_audio_published_at")
            if reply.point and started and self._overlap_at - started < PREMATURE_SECONDS:
                self.counts.add("premature_replies")
            self._overlap_at = None
            self._told = True
            self._tell(True)

    def _on_user_state(self, ev) -> None:
        if ev.new_state == "speaking":
            self._cancel_timer()
            self._next.mark("speech_started_at")
            self._sound.speech_started()
            self._overlap_at = time.time() if self.session.agent_state == "speaking" else None
        else:
            self._sound.speech_stopped()
            self._owner_stopped = time.monotonic()
            self._overlap_at = None
            if self.brain.flow.ended and not (self._reply and self._reply.active):
                self._after(1.0, self._hang_up)
            else:
                self._arm_silence()

    def _on_false_interruption(self, ev) -> None:
        self._next = self._clock()
        self._sound.forget()
        self.counts.add("false_interruptions")
        if self._nod:
            self._nod = (self._nod[0], time.monotonic())  # we were silent meanwhile, so count from here

    def _on_item(self, ev) -> None:
        item = ev.item
        if getattr(item, "role", None) == "assistant" and (text := (item.text_content or "").strip()):  # only what was actually spoken
            gap = self._reply.clock.spans().get("response_ms") if self._reply and self._reply.point else None
            self.turns.append({"who": "agent", "text": text, "at": datetime.fromtimestamp(item.created_at, UTC), "gap_ms": gap or None, "interrupted": bool(item.interrupted)})
            self.brain.delivered(text)

    # --- one timer: silence, or hanging up ------------------------------------------
    def _after(self, seconds: float, call) -> None:
        self._cancel_timer()
        self._timer = asyncio.get_running_loop().call_later(seconds, call)

    def _cancel_timer(self) -> None:
        if self._timer:
            self._timer.cancel()
            self._timer = None

    def _arm_silence(self) -> None:
        if not self.brain.flow.ended and not (self._reply and self._reply.active) and self.session.user_state != "speaking":
            self._after(SILENCE_SECONDS, lambda: self._speak(self.brain.flow.silence().text))


async def _split(text: str) -> AsyncIterator[str]:
    for sentence in re.split(r"(?<=[.!?।])\s+", text.strip()):
        if sentence:
            yield sentence


class OwnerSound:
    """The sound of the owner's turn so far, for judging by ear whether it is finished."""

    def __init__(self) -> None:
        self._frames: deque[np.ndarray] = deque()
        self._kept = self._turn = self._quiet = 0  # samples kept, since the turn began, and since the last speech
        self._speaking = self._wrong_format = False

    def add(self, frame: rtc.AudioFrame) -> None:
        if frame.sample_rate != RATE or frame.num_channels != 1:
            if not self._wrong_format:
                self._wrong_format = True
                log.warning("the line sounds in %d Hz with %d channels, not 16000 Hz mono: judging turns by words alone", frame.sample_rate, frame.num_channels)
            return
        self._frames.append(np.frombuffer(frame.data, dtype=np.int16).copy())
        self._kept += len(self._frames[-1])
        if self._speaking:
            self._turn += len(self._frames[-1])
        if self._quiet:
            self._quiet += len(self._frames[-1])
        while self._kept - len(self._frames[0]) >= 8 * RATE:
            self._kept -= len(self._frames.popleft())

    def speech_stopped(self) -> None:
        self._quiet = int(config().vad_min_silence * RATE)  # the detector takes this long to be sure

    def speech_started(self) -> None:
        if self._quiet > TURN_GAP_SECONDS * RATE:
            self.end_turn()  # a noise that never became words
        self._quiet = 0
        if not self._speaking:
            self._speaking, self._turn = True, int(0.7 * RATE)  # the detector notices speech a little late

    def end_turn(self) -> None:
        self._speaking, self._turn, self._quiet = False, 0, 0

    def forget(self) -> None:
        """What was heard so far is no turn (a nod, a noise, our echo). Somebody still speaking starts afresh."""
        if self._quiet:
            self.end_turn()
        else:
            self._turn = 0

    def turn(self) -> np.ndarray | None:
        """None when there is too little to judge by."""
        # Smart Turn was made for 0.2 s of silence at the end. With 0.8 s it misses a third of the unfinished sentences.
        extra = max(0, self._quiet - int(0.2 * RATE))
        if self._turn - extra < 1.7 * RATE:  # under a second of speech: "yes", "no"
            return None
        sound = np.concatenate(self._frames)
        return sound[max(0, len(sound) - self._turn):len(sound) - extra]


class TurnEnd:
    """Tells the session whether the owner has finished, by their words and, in Hindi and English, their tone.

    If either says "not yet", the answer waits for endpoint_max_delay instead of endpoint_min_delay.
    """
    model, provider = "words-and-smart-turn", "sophia"

    def __init__(self, agent: PhoneAgent | None = None, ear: SmartTurn | None = None) -> None:
        self._agent, self._ear = agent, ear

    async def supports_language(self, language) -> bool:
        return True

    async def unlikely_threshold(self, language) -> float:
        return 0.5

    async def predict_end_of_turn(self, chat_ctx: llm.ChatContext, *, timeout: float | None = None) -> float:
        said = next((m.text_content for m in reversed(chat_ctx.messages()) if m.role == "user"), "") or ""
        if is_unfinished(said):
            if self._agent:
                self._agent.turn_judged("words")
            return 0.1
        return 0.9 if await self._sounds_finished(said) else 0.1

    async def _sounds_finished(self, said: str) -> bool:
        agent = self._agent
        if not agent or not self._ear:
            return True
        # Of the whole turn, so Kannada anywhere in it is enough to leave the tone alone.
        if agent.tone_language(said) not in SMART_TURN_LANGUAGES or (sound := agent.turn_sound()) is None:
            agent.turn_judged("skipped")
            return True
        began = time.perf_counter()
        try:
            sure = await asyncio.wait_for(asyncio.to_thread(self._ear.finished, sound), SMART_TURN_TIMEOUT)
        except Exception as exc:  # the words alone still decide, so the call goes on
            agent.turn_judged("fallback", round((time.perf_counter() - began) * 1000))
            log.warning("smart turn did not answer: call=%s %s", agent.call_id, type(exc).__name__)
            return True
        finished, ms = sure >= config().smart_turn_threshold, round((time.perf_counter() - began) * 1000)
        agent.turn_judged("finished" if finished else "unfinished", ms)
        log.info("smart turn: call=%s finished=%.2f after %.1fs of speech, took %d ms", agent.call_id, sure, len(sound) / RATE, ms)
        return finished


def conversation(vad, channel: str = "browser", agent: PhoneAgent | None = None, ear: SmartTurn | None = None) -> AgentSession:
    c, phone = config(), channel == "phone"
    vad.update_options(activation_threshold=c.vad_threshold_phone if phone else c.vad_threshold_browser)
    return AgentSession(
        vad=vad,
        turn_handling={
            "turn_detection": TurnEnd(agent, ear),
            "endpointing": {"mode": "fixed", "min_delay": c.endpoint_min_delay, "max_delay": c.endpoint_max_delay},
            # Judged on sound, not words: waiting for words would let the agent talk on for a second.
            # The pause is undone when no words follow, so traffic or a cough costs only a short stop.
            "interruption": {"mode": "vad", "min_duration": c.interrupt_after_phone if phone else c.interrupt_after_browser, "min_words": 0,
                             "resume_false_interruption": True, "false_interruption_timeout": c.resume_after},
            "preemptive_generation": {"enabled": False},  # a turn saves outcomes, so it must never run on a guess
        },
        aec_warmup_duration=c.aec_warmup_phone if phone else c.aec_warmup_browser,
        user_away_timeout=None,
    )


server = AgentServer(num_idle_processes=1)  # one warm process: the host is sized for one call at a time


def prewarm(proc: JobProcess) -> None:
    import psycopg  # noqa: F401  # avoid blocking the event loop on first call
    proc.userdata["vad"] = silero.VAD.load(min_speech_duration=config().vad_min_speech, min_silence_duration=config().vad_min_silence)
    proc.userdata["ear"] = SmartTurn() if config().smart_turn else None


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


def interrupted_sign(room: rtc.Room):
    """Shows in the room whether the agent has just been interrupted. The browser would only guess, and late."""
    running: set[asyncio.Task] = set()

    def show(interrupted: bool) -> None:
        async def send() -> None:
            if room.isconnected():
                await room.local_participant.set_attributes({"sophia.interrupted": "1" if interrupted else ""})

        def finished(task: asyncio.Task) -> None:
            running.discard(task)
            if not task.cancelled() and task.exception():
                log.warning("interruption sign not sent: %s", type(task.exception()).__name__)
        task = asyncio.create_task(send())
        running.add(task)
        task.add_done_callback(finished)
    return show


def watch_line(room: rtc.Room, agent: PhoneAgent, grace: float) -> None:
    """End the call when the owner leaves. A browser that only lost the network gets a moment to come back."""
    waiting: list[asyncio.TimerHandle] = []

    def left(p: rtc.RemoteParticipant) -> None:
        if p.identity != "owner":
            return
        hung_up = p.disconnect_reason in (rtc.DisconnectReason.CLIENT_INITIATED, rtc.DisconnectReason.ROOM_DELETED, rtc.DisconnectReason.USER_REJECTED)
        if hung_up or not grace:
            agent.done.set()
        else:
            log.info("owner lost the connection; waiting %.0fs", grace)
            waiting.append(asyncio.get_running_loop().call_later(grace, agent.done.set))

    def back(p: rtc.RemoteParticipant) -> None:
        while p.identity == "owner" and waiting:
            waiting.pop().cancel()

    room.on("participant_disconnected", left)
    room.on("participant_connected", back)


@server.rtc_session(agent_name=AGENT_NAME)
async def entrypoint(ctx: JobContext) -> None:
    call_id = json.loads(ctx.job.metadata)["call_id"]
    log.info("agent job accepted: call_id=%s room=%s", call_id, ctx.room.name)
    with session() as s:
        call = s.get(Call, call_id)
        if call is None or call.state == "ended":
            return
        facts, rules = facts_for(s, call), settings(s)
        channel = call.channel
        phone = call.items[0].dues.phone if channel == "phone" else None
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
    echo = EchoCanceller() if channel == "phone" and config().phone_echo_cancellation else None
    agent = PhoneAgent(brain, **ears_and_voice(facts.language, names), call_id=call_id, echo=echo, tell=interrupted_sign(ctx.room))
    voice = conversation(ctx.proc.userdata["vad"], channel, agent, ctx.proc.userdata["ear"])
    watch_line(ctx.room, agent, 0 if phone else config().reconnect_grace)
    voice.on("close", lambda _ev: agent.done.set())

    def failed(ev) -> None:
        kind = getattr(ev.error, "type", "")
        if kind == "stt_error":
            agent.counts.add("stt_failures")
        log.error("speech service error: call=%s %s %s", call_id, kind, type(getattr(ev.error, "error", ev.error)).__name__)
    voice.on("error", failed)
    c = config()
    log.info("listening: call=%s model=%s language=auto stream=fast silence_ms=%d min_speech_ms=%d endpoint=%.1f-%.1fs smart_turn=%s", call_id, c.stt_model,
             c.stt_min_silence_ms, c.stt_min_speech_ms, c.endpoint_min_delay, c.endpoint_max_delay, ctx.proc.userdata["ear"] is not None)
    broke = False
    try:
        await voice.start(agent, room=ctx.room, room_options=room_io.RoomOptions(
            participant_identity="owner", close_on_disconnect=False,  # watch_line decides
            audio_input=room_io.AudioInputOptions(sample_rate=16000, noise_cancellation=echo)),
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
        agent.counts.finish()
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
