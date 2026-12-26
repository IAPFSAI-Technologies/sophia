"""The live turn-taking, in real time: real voice detection on recorded speech, with stand-ins for Sarvam and the phone line."""
import asyncio
import time
import wave
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from livekit import rtc
from livekit.agents import stt, tts
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS
from livekit.agents.voice import io
from livekit.plugins import silero

from app.brain import Brain
from app.flow import CallFacts, CallFlow, Dues
from app.voice_agent import PhoneAgent, conversation, script_changes
from app.understand import detect_language

FACTS = CallFacts(owner_name="Ramesh Kumar", dues=[Dues("A-12", Decimal(5400), "2026-27", "Rajajinagar")], today=date(2026, 12, 23), language="kn", corporation="Bengaluru West City Corporation", demo=True)
FRAME = 320  # 20 ms at 16 kHz


class Line(io.AudioInput):
    """The owner's end: silence until somebody talks."""

    def __init__(self):
        super().__init__(label="line")
        self.clip, self.words, self.next_at, self.heard = b"", None, None, asyncio.Queue()

    async def __anext__(self):
        self.next_at = (self.next_at or time.monotonic()) + 0.02
        await asyncio.sleep(max(0, self.next_at - time.monotonic()))
        chunk, self.clip = self.clip[:FRAME * 2], self.clip[FRAME * 2:]
        if self.words and not self.clip:
            asyncio.get_running_loop().call_later(0.2, self.heard.put_nowait, self.words)  # recognition delay
            self.words = None
        return rtc.AudioFrame(chunk.ljust(FRAME * 2, b"\0"), 16000, 1, FRAME)

    async def say(self, name: str, words: str) -> None:
        with wave.open(str(Path(__file__).parent / "voice" / f"{name}.wav")) as w:
            self.clip = w.readframes(w.getnframes()).rstrip(b"\0")
        self.words = words
        while self.clip:
            await asyncio.sleep(0.02)


class Ears(stt.STT):
    def __init__(self, line):
        super().__init__(capabilities=stt.STTCapabilities(streaming=True, interim_results=False))
        self.line = line

    async def _recognize_impl(self, *a, **k):
        raise NotImplementedError

    def stream(self, *, language=None, conn_options=DEFAULT_API_CONNECT_OPTIONS):
        return EarStream(stt=self, conn_options=conn_options)


class EarStream(stt.RecognizeStream):
    async def _run(self):
        async def drain():
            async for _ in self._input_ch:
                pass
        task = asyncio.create_task(drain())
        try:
            while True:
                words = await self._stt.line.heard.get()
                self._event_ch.send_nowait(stt.SpeechEvent(type=stt.SpeechEventType.FINAL_TRANSCRIPT, alternatives=[stt.SpeechData(language="kn-IN", text=words)]))
        finally:
            task.cancel()


class Voice(tts.TTS):
    def __init__(self):
        super().__init__(capabilities=tts.TTSCapabilities(streaming=False), sample_rate=16000, num_channels=1)
        self.languages = []

    def update_options(self, *, target_language_code, speaker):
        self.languages.append(target_language_code)

    def synthesize(self, text, *, conn_options=DEFAULT_API_CONNECT_OPTIONS):
        return VoiceStream(tts=self, input_text=text, conn_options=conn_options)


class VoiceStream(tts.ChunkedStream):
    async def _run(self, out):
        out.initialize(request_id="x", sample_rate=16000, num_channels=1, mime_type="audio/pcm")
        await asyncio.sleep(0.1)
        out.push(b"\1\0" * int(16000 * len(self._input_text) / 45))
        out.flush()


class Speaker(io.AudioOutput):
    """Plays in real time and stops when interrupted."""

    def __init__(self):
        super().__init__(label="speaker", capabilities=io.AudioOutputCapabilities(pause=False), sample_rate=16000)
        self.length, self.started, self.task = 0.0, 0.0, None

    async def capture_frame(self, frame):
        await super().capture_frame(frame)
        if not self.length:
            self.started = time.time()
            self.on_playback_started(created_at=self.started)
        self.length += frame.duration

    def flush(self):
        super().flush()
        if self.length:
            self.task = asyncio.create_task(self._play(self.length))

    async def _play(self, length):
        await asyncio.sleep(max(0, self.started + length - time.time()))
        self._stop(length, False)

    def _stop(self, position, interrupted):
        self.length, self.task = 0.0, None
        self.on_playback_finished(playback_position=position, interrupted=interrupted)

    def clear_buffer(self):
        if self.length:
            if self.task:
                self.task.cancel()
            self._stop(min(time.time() - self.started, self.length), True)


class Rig:
    async def __aenter__(self):
        self.line, self.voice = Line(), Voice()
        self.agent = PhoneAgent(Brain(CallFlow(FACTS)), Ears(self.line), self.voice)
        self.session = conversation(silero.VAD.load(min_silence_duration=0.35))
        self.session.input.audio, self.session.output.audio = self.line, Speaker()
        await self.session.start(self.agent, record=False)
        return self

    async def __aexit__(self, *_):
        await self.session.aclose()

    async def until(self, check, limit=15.0):
        end = time.monotonic() + limit
        while not check():
            assert time.monotonic() < end, f"stuck: {self.agent.turns}"
            await asyncio.sleep(0.02)

    async def agent_done(self):
        await self.until(lambda: self.session.agent_state == "speaking")
        await self.until(lambda: self.session.agent_state == "listening")

    @property
    def owner(self):
        return [t["text"] for t in self.agent.turns if t["who"] == "owner"]


async def test_a_whole_call():
    async with Rig() as r:
        await r.agent_done()
        for clip, words in (("yes", "ಹೌದು, ಹೇಳಿ"), ("pay", "ಜನವರಿ 5 ಒಳಗೆ ಕಟ್ತೀನಿ"), ("no", "ಇಲ್ಲ, ಅಷ್ಟೇ")):
            await r.line.say(clip, words)
            await r.agent_done() if clip != "no" else await r.until(r.agent.done.is_set)
        assert r.agent.brain.flow.finish().main_outcome == "will_pay"
        gaps = [t["gap_ms"] for t in r.agent.turns if t.get("gap_ms")]
        print("gaps", gaps)
        assert len(gaps) == 3 and max(gaps) < 1500


async def test_hmm_does_not_stop_the_agent():
    async with Rig() as r:
        await r.agent_done()
        await r.line.say("yes", "ಹೌದು, ಹೇಳಿ")
        await r.until(lambda: r.session.agent_state == "speaking")
        await asyncio.sleep(0.6)
        await r.line.say("hmm", "ಹೌದು")
        await r.until(lambda: r.session.agent_state == "listening")
        await asyncio.sleep(1.5)
        assert r.owner == ["ಹೌದು, ಹೇಳಿ"]  # the "haudu" was not taken as an answer
        last = [t["text"] for t in r.agent.turns if t["who"] == "agent"][-1]
        assert last.rstrip().endswith("?")  # and the agent finished its sentence


async def test_owner_can_cut_in():
    async with Rig() as r:
        await r.agent_done()
        await r.line.say("yes", "ಹೌದು, ಹೇಳಿ")
        await r.until(lambda: r.session.agent_state == "speaking")
        await asyncio.sleep(0.5)
        began = time.monotonic()
        await r.line.say("long", "wait wait I have already paid this one last week")
        await r.until(lambda: len(r.owner) == 2)
        assert time.monotonic() - began < 6
        await r.agent_done()
        assert r.agent.brain.flow.finish().main_outcome == "already_paid"


async def test_silence_is_noticed(monkeypatch):
    monkeypatch.setattr("app.voice_agent.SILENCE_SECONDS", 1.0)
    async with Rig() as r:
        await r.until(r.agent.done.is_set, 40)
        assert len([t for t in r.agent.turns if t["who"] == "agent"]) >= 2


def test_kannada_greeting_is_read_by_the_kannada_voice():
    parts = script_changes("ನಮಸ್ಕಾರ. This is a demo call. Am I speaking with Priya?", "en")
    assert parts == [("kn", "ನಮಸ್ಕಾರ."), ("en", "This is a demo call. Am I speaking with Priya?")]
    assert script_changes("ನಮಸ್ಕಾರ. Demo.", "kn") == [("kn", "ನಮಸ್ಕಾರ. Demo.")]

def test_script_changes_selects_each_detected_language():
    parts = script_changes("ನಮಸ್ಕಾರ. नमस्ते. Hello. ನಿಮ್ಮ ತೆರಿಗೆ ಬಗ್ಗೆ. आपकी बात. Your property tax.", "kn")
    assert parts == [
        ("kn", "ನಮಸ್ಕಾರ."),
        ("hi", "नमस्ते."),
        ("en", "Hello."),
        ("kn", "ನಿಮ್ಮ ತೆರಿಗೆ ಬಗ್ಗೆ."),
        ("hi", "आपकी बात."),
        ("en", "Your property tax."),
    ]

def test_language_detection_prefers_recognizer_for_transliterated_speech():
    assert detect_language("main kal payment karunga", "kn", "hi-IN") == "hi"
    assert detect_language("I will pay tomorrow", "kn", "en-IN") == "en"
    assert detect_language("haudu naale kattini", "hi", "kn-IN") == "kn"

def test_language_detection_uses_native_scripts_before_recognizer():
    assert detect_language("मैं कल भुगतान करूँगा", "kn", "en-IN") == "hi"
    assert detect_language("ನಾನು ನಾಳೆ ಪಾವತಿಸುತ್ತೇನೆ", "hi", "en-IN") == "kn"
