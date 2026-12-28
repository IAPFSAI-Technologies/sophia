"""The live turn-taking, in real time. The voice detector, the session and the agent are real and hear real
recorded speech. Sarvam, the model and the phone line are stand-ins: this is NOT a test of the provider."""
import array
import asyncio
import json
import logging
import time
import wave
from datetime import date
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest
from livekit import rtc
from livekit.agents import llm, stt, tts
from livekit.agents.types import DEFAULT_API_CONNECT_OPTIONS
from livekit.agents.voice import io
from livekit.agents.voice.transcription import TranscriptSynchronizer
from livekit.plugins import silero

from app.conversation.brain import Brain
from app.conversation.flow import CallFacts, CallFlow, Dues
from app.conversation.understand import detect_language, is_unfinished
from app.voice.smart_turn import SmartTurn
from app.voice.voice_agent import OwnerSound, PhoneAgent, conversation, script_changes

FACTS = CallFacts(owner_name="Ramesh Kumar", dues=[Dues("A-12", Decimal(5400), "2026-27", "Rajajinagar")], today=date(2026, 12, 23), language="kn", corporation="Bengaluru West City Corporation", demo=True)
FRAME = 320  # 20 ms at 16 kHz
VOICES = Path(__file__).parent / "voice"


def clip(name: str) -> bytes:
    with wave.open(str(VOICES / f"{name}.wav")) as w:
        return w.readframes(w.getnframes()).rstrip(b"\0")


def loudness(data: bytes) -> float:
    samples = array.array("h", data)
    return (sum(s * s for s in samples) / max(len(samples), 1)) ** 0.5


class Line(io.AudioInput):
    """The owner's end: silence until somebody talks."""

    def __init__(self):
        super().__init__(label="line")
        self.sound, self.next_at, self.words = b"", None, None

    async def __anext__(self):
        self.next_at = (self.next_at or time.monotonic()) + 0.02
        await asyncio.sleep(max(0, self.next_at - time.monotonic()))
        chunk, self.sound = self.sound[:FRAME * 2], self.sound[FRAME * 2:]
        return rtc.AudioFrame(chunk.ljust(FRAME * 2, b"\0"), 16000, 1, FRAME)

    async def say(self, name: str, words: str | None) -> None:
        """Play a recording. words is what the recogniser makes of it, if it gets to hear it (None: a noise)."""
        self.words, self.sound = words, clip(name)
        while self.sound:
            await asyncio.sleep(0.02)


class Ears(stt.STT):
    """Recognises the line's words only when the sound really arrives, 350 ms after it stops, like Sarvam's endpointing."""

    def __init__(self, line):
        super().__init__(capabilities=stt.STTCapabilities(streaming=True, interim_results=True))
        self.line, self.twice, self.tag = line, False, None

    async def _recognize_impl(self, *a, **k):
        raise NotImplementedError

    def stream(self, *, language=None, conn_options=DEFAULT_API_CONNECT_OPTIONS):
        return EarStream(stt=self, conn_options=conn_options)


class EarStream(stt.RecognizeStream):
    async def _run(self):
        loud = quiet = 0.0
        count = 0
        async for frame in self._input_ch:
            if not isinstance(frame, rtc.AudioFrame):
                continue
            if loudness(bytes(frame.data.cast("B"))) > 150:
                loud, quiet = loud + frame.duration, 0.0
                if 0.2 < loud < 0.23 and self._stt.line.words:
                    self._send(stt.SpeechEventType.INTERIM_TRANSCRIPT, self._stt.line.words.split()[0], count)
            elif loud:
                quiet += frame.duration
                if quiet >= 0.4:
                    if loud > 0.15 and self._stt.line.words:
                        count += 1
                        for _ in range(2 if self._stt.twice else 1):
                            self._send(stt.SpeechEventType.FINAL_TRANSCRIPT, self._stt.line.words, count)
                    loud = quiet = 0.0

    def _send(self, kind, words, number):
        self._event_ch.send_nowait(stt.SpeechEvent(type=kind, request_id="r", alternatives=[stt.SpeechData(language=self._stt.tag or ("en-IN" if words.isascii() else "kn-IN"), text=words, metadata={"utterance_idx": number})]))


class Voice(tts.TTS):
    """Speaks each sentence it is given 100 ms later, while the next is still being written."""

    def __init__(self):
        super().__init__(capabilities=tts.TTSCapabilities(streaming=True), sample_rate=16000, num_channels=1)
        self.languages, self.asked, self.cancelled = [], [], 0

    def update_options(self, *, target_language_code, speaker):
        self.languages.append(target_language_code)

    def synthesize(self, text, *, conn_options=DEFAULT_API_CONNECT_OPTIONS):
        raise NotImplementedError

    def stream(self, *, conn_options=DEFAULT_API_CONNECT_OPTIONS):
        return VoiceStream(tts=self, conn_options=conn_options)


class VoiceStream(tts.SynthesizeStream):
    async def _run(self, out):
        out.initialize(request_id="x", sample_rate=16000, num_channels=1, mime_type="audio/pcm", stream=True)
        out.start_segment(segment_id="s")
        try:
            async for text in self._input_ch:
                if isinstance(text, str):
                    self._mark_started()
                    self._tts.asked.append((time.monotonic(), text.strip()))
                    await asyncio.sleep(0.1)
                    out.push(b"\1\0" * int(16000 * len(text) / 45))
        except asyncio.CancelledError:
            self._tts.cancelled += 1
            raise
        out.end_segment()


class Speaker(io.AudioOutput):
    """Plays in real time and can be paused and cleared, like the output of a LiveKit room."""

    def __init__(self):
        super().__init__(label="speaker", capabilities=io.AudioOutputCapabilities(pause=True), sample_rate=16000)
        self.waiting = self.played = 0.0
        self.paused = self.ending = False
        self.log = []  # (time, sounding)
        self.task = asyncio.create_task(self._play())

    @property
    def sounding(self):
        return self.waiting > 0 and not self.paused

    async def _play(self):
        while True:
            before = time.monotonic()
            await asyncio.sleep(0.01)
            if self.sounding:
                if not self.played:
                    self.on_playback_started(created_at=time.time())
                step = min(time.monotonic() - before, self.waiting)
                self.waiting, self.played = self.waiting - step, self.played + step
            if not self.log or self.log[-1][1] != self.sounding:
                self.log.append((time.monotonic(), self.sounding))
            if self.ending and self.waiting <= 0:
                self._stop(False)

    def _stop(self, interrupted):
        position, self.waiting, self.played, self.ending = self.played, 0.0, 0.0, False
        self.on_playback_finished(playback_position=position, interrupted=interrupted)

    async def capture_frame(self, frame):
        await super().capture_frame(frame)
        self.waiting += frame.duration

    def flush(self):
        super().flush()
        self.ending = self.waiting + self.played > 0

    def clear_buffer(self):
        if self.waiting + self.played > 0:
            self._stop(True)

    def pause(self):
        self.paused = True

    def resume(self):
        self.paused = False


class Text(io.TextOutput):
    def __init__(self):
        super().__init__(label="text", next_in_chain=None)

    async def capture_text(self, text): ...
    def flush(self): ...


class Model:
    """A language model that writes slowly. Items: text, a number of seconds to wait, or (tool, arguments)."""

    def __init__(self, *answers):
        self.answers, self.started, self.stopped = list(answers), 0, 0

    def chat(self, **_):
        self.started += 1
        return ModelStream(self, self.answers.pop(0))


class ModelStream:
    def __init__(self, model, items):
        self.model, self.items = model, items

    async def __aenter__(self):
        return self

    async def __aexit__(self, kind, *_):
        self.model.stopped += kind is asyncio.CancelledError

    async def __aiter__(self):
        for item in self.items:
            if isinstance(item, (int, float)):
                await asyncio.sleep(item)
                continue
            calls = [llm.FunctionToolCall(name=item[0], arguments=item[1], call_id="1")] if isinstance(item, tuple) else []
            yield llm.ChatChunk(id="x", delta=llm.ChoiceDelta(role="assistant", content=item if isinstance(item, str) else None, tool_calls=calls))


class Rig:
    def __init__(self, model=None, channel="browser", ear=None, stt=None):
        self.model, self.channel, self.ear, self.stt = model, channel, ear, stt

    async def __aenter__(self):
        self.line, self.voice, self.speaker = Line(), Voice(), Speaker()
        self.agent = PhoneAgent(Brain(CallFlow(FACTS), self.model), self.stt or Ears(self.line), self.voice)
        self.session = conversation(silero.VAD.load(min_silence_duration=0.35), self.channel, self.agent, self.ear)
        sync = TranscriptSynchronizer(next_in_chain_audio=self.speaker, next_in_chain_text=Text())
        self.session.input.audio, self.session.output.audio, self.session.output.transcription = self.line, sync.audio_output, sync.text_output
        await self.session.start(self.agent, record=False)
        return self

    async def __aexit__(self, *_):
        await self.session.aclose()
        self.speaker.task.cancel()

    async def until(self, check, limit=20.0):
        end = time.monotonic() + limit
        while not check():
            assert time.monotonic() < end, f"stuck: {self.agent.turns}"
            await asyncio.sleep(0.01)

    async def talking(self, seconds=0.6):
        await self.until(lambda: self.speaker.sounding)
        await asyncio.sleep(seconds)

    async def finished(self):
        reply = self.agent._reply
        await self.until(lambda: not reply.active)

    async def answered(self, name, words):
        """Say something and wait for the whole reply."""
        reply = self.agent._reply
        await self.line.say(name, words)
        await self.until(lambda: self.agent._reply is not reply or self.agent.done.is_set())
        await self.finished()

    def said(self, who):
        return [t["text"] for t in self.agent.turns if t["who"] == who]

    @property
    def flow(self):
        return self.agent.brain.flow


async def test_a_whole_call():
    async with Rig() as r:
        await r.finished()
        await r.answered("yes", "ಹೌದು, ಹೇಳಿ")
        await r.answered("pay", "ಜನವರಿ 5 ಒಳಗೆ ಕಟ್ತೀನಿ")
        await r.line.say("no", "ಇಲ್ಲ, ಅಷ್ಟೇ")
        await r.until(r.agent.done.is_set)
        result = r.flow.finish()
        assert (result.main_outcome, result.promised_date) == ("will_pay", date(2027, 1, 5))
        gaps = [t["gap_ms"] for t in r.agent.turns if t.get("gap_ms")]
        print("gaps", gaps)
        assert len(gaps) == 3 and max(gaps) < 1500


async def test_owner_is_heard_while_the_agent_speaks():
    """Test B. The reported fault: speech over the agent reached the recogniser as silence."""
    async with Rig() as r:
        await r.finished()
        await r.line.say("yes", "ಹೌದು, ಹೇಳಿ")
        await r.talking(1.0)
        began, asked = time.monotonic(), len(r.voice.asked)
        await r.line.say("long", "wait wait I have already paid this one last week")
        stopped = next(at for at, on in r.speaker.log if at > began and not on)
        print("stopped after", round((stopped - began) * 1000), "ms of speech")
        assert stopped - began < 0.7
        await r.until(lambda: len(r.said("owner")) == 2)
        await r.finished()
        assert " ".join(text for _, text in r.voice.asked[asked:]) .strip() == r.agent._reply.said  # nothing of the old reply was made after the cut
        cut, answer = r.said("agent")[-2:]
        turn = next(t for t in r.agent.turns if t["text"] == cut)
        assert turn["interrupted"] and "rupees" not in cut and "ರೂಪಾಯಿ" not in cut  # only what was heard is saved
        assert r.agent.brain.history[-3] == ("assistant", cut) and r.agent.brain.history[-1] == ("assistant", answer)
        assert r.flow.finish().main_outcome == "already_paid"


async def test_one_word_is_enough_to_stop_the_agent():
    async with Rig() as r:
        await r.finished()
        await r.line.say("yes", "ಹೌದು, ಹೇಳಿ")
        await r.talking()
        await r.line.say("no", "stop")
        await r.until(lambda: r.said("owner")[-1] == "stop")
        await r.finished()
        assert "listening" in r.said("agent")[-1] or "ಹೇಳಿ" in r.said("agent")[-1]
        assert r.flow.stage == "intent" and r.flow.result.main_outcome is None


@pytest.mark.parametrize("name,words", [("hmm", "ಹೌದು"), ("long", None)])
async def test_nods_and_noise_do_not_end_the_reply(name, words):
    """Test C. "hmm" and sounds without words: at most a pause, then the same reply goes on to its end."""
    async with Rig() as r:
        await r.finished()
        await r.line.say("yes", "ಹೌದು, ಹೇಳಿ")
        await r.talking()
        reply = r.agent._reply
        await r.line.say(name, words)
        await r.until(lambda: not reply.active)
        await asyncio.sleep(1.0)
        assert r.said("owner") == ["ಹೌದು, ಹೇಳಿ"]
        assert r.said("agent")[-1].endswith("?") and not reply.handle.interrupted


async def test_own_words_coming_back_are_not_an_owner_turn():
    """Test D, second line of defence. The first, echo cancellation on the audio, is in test_echo.py."""
    async with Rig() as r:
        await r.until(lambda: r.speaker.sounding)
        await r.talking(1.5)
        reply = r.agent._reply
        await r.line.say("long", "an automated assistant for a property-tax demo this is a demo conversation")
        await r.until(lambda: not reply.active)
        assert r.said("owner") == [] and not reply.handle.interrupted


async def test_answer_that_repeats_words_of_the_question_counts():
    async with Rig() as r:
        await r.finished()
        await r.answered("yes", "Ramesh Kumar speaking")
        assert r.said("owner") == ["Ramesh Kumar speaking"]


async def test_half_a_sentence_saves_nothing_when_the_owner_goes_on():
    """Test E. "I will pay..." waits; if the rest comes before our answer is heard, both parts are one turn."""
    async with Rig(Model([0.8, ("will_pay", "{}")], [("cannot_pay_now", '{"reason": "money"}')])) as r:
        await r.finished()
        await r.answered("yes", "yes speaking")
        await r.line.say("pay", "well my brother handles these papers")
        await r.until(lambda: r.agent.brain.model.started == 1)
        await r.line.say("long", "and he lost his salary you see")
        await r.until(lambda: r.agent.brain.model.started == 2)
        await r.finished()
        assert r.said("owner")[-1] == "well my brother handles these papers and he lost his salary you see"
        assert r.flow.result.main_outcome == "unclear" and r.flow.result.reason == "money"


async def test_a_pause_in_the_middle_is_not_the_end():
    """Reported on a real call: the agent answered while the owner was only taking a breath."""
    async with Rig() as r:
        await r.finished()
        await r.answered("yes", "yes speaking")
        quiet_from = time.monotonic()
        await r.line.say("long", "my brother used to handle this")
        await asyncio.sleep(0.8)  # 0.8 s without a sound
        await r.line.say("pay", "I have already paid this one")
        assert not any(on for at, on in r.speaker.log if at > quiet_from)
        await r.until(lambda: len(r.said("owner")) == 2)
        assert r.said("owner")[-1] == "my brother used to handle this I have already paid this one"


class Ear:
    """Stands in for Smart Turn: always as sure as it is told."""

    def __init__(self, sure):
        self.sure, self.heard = sure, []

    def finished(self, sound):
        self.heard.append(len(sound) / 16000)
        return self.sure


def test_smart_turn_model_runs():
    """That the real model is wired up right. How good it is was measured on its public test set, see docs/voice.md."""
    ear = SmartTurn()
    assert ear.finished(np.frombuffer(clip("pay"), dtype=np.int16)) < 0.2
    assert ear.finished(np.concatenate([np.frombuffer(clip("yes"), dtype=np.int16), np.zeros(9600, np.int16)])) > 0.8


def test_smart_turn_gets_the_turn_without_the_long_silence_after_it():
    sound = OwnerSound()

    def hear(seconds, level):
        for _ in range(int(seconds * 50)):
            sound.add(rtc.AudioFrame(np.full(320, level, np.int16).tobytes(), 16000, 1, 320))
    hear(5, 1)
    hear(0.1, 9)
    sound.speech_started()
    hear(2.9, 9)
    hear(0.35, 0)
    sound.speech_stopped()
    hear(0.6, 0)
    heard = sound.turn()
    assert (heard == 9).sum() == 3 * 16000 and abs((heard == 0).sum() - 3200) <= 320 and (heard == 1).sum() < 16000
    sound.end_turn()
    assert sound.turn() is None


@pytest.mark.parametrize("sure,low,high", [(0.9, 0.8, 1.8), (0.1, 2.3, 3.3)])
async def test_the_same_words_wait_longer_when_the_voice_goes_on(sure, low, high):
    async with Rig(ear=Ear(sure)) as r:
        await r.finished()
        await r.answered("yes", "yes speaking")
        await r.line.say("long", "I have already paid")
        ended = time.monotonic()
        await r.until(lambda: len(r.said("owner")) == 2)
        assert low < time.monotonic() - ended < high
        assert 3 < r.ear.heard[-1] < 4.6  # this turn only, not the one before


async def test_kannada_is_judged_by_words_only():
    async with Rig(ear=Ear(0.0)) as r:
        await r.finished()
        await r.answered("yes", "ಹೌದು, ಹೇಳಿ")
        await r.line.say("pay", "ನಾನು ಈಗಾಗಲೇ ಕಟ್ಟಿದ್ದೀನಿ")
        ended = time.monotonic()
        await r.until(lambda: len(r.said("owner")) == 2)
        assert time.monotonic() - ended < 1.8 and not r.ear.heard


async def test_nothing_is_said_after_a_question():
    model = Model(["I understand you. Would a day this month suit you? You can pay on any day. "])
    async with Rig(model) as r:
        await r.finished()
        await r.answered("yes", "yes speaking")
        await r.answered("pay", "well my brother handles these papers")
        assert r.said("agent")[-1] == "I understand you. Would a day this month suit you?"


@pytest.mark.parametrize("words,unfinished", [("lekin.", True), ("मैं कल दूंगा लेकिन।", True), ("ನಾನು", True), ("hmm", True), ("because.", True), ("I have paid.", False), ("मैंने भर दिया है।", False), ("ಹೌದು", False), ("no thanks", False), ("ಸೋಮವಾರ", False), ("ನಾಳೆ", False), ("सोमवार को", False), ("कल", False), ("on Monday", False)])
def test_words_that_stop_in_the_middle(words, unfinished):
    assert is_unfinished(words) is unfinished


async def test_unfinished_words_wait_longer():
    async with Rig() as r:
        await r.finished()
        await r.answered("yes", "yes speaking")
        await r.line.say("pay", "I will pay...")
        ended = time.monotonic()
        await asyncio.sleep(1.8)
        assert r.flow.result.main_outcome is None
        await r.until(lambda: r.flow.result.main_outcome == "will_pay")
        assert 2.2 < time.monotonic() - ended < 3.2


async def test_speech_starts_before_the_model_has_finished():
    """Test F."""
    model = Model(["Of course, I understand you well. ", 2.0, "Please tell me when you are ready."])
    async with Rig(model) as r:
        await r.finished()
        await r.answered("yes", "yes speaking")
        reply = r.agent._reply
        await r.line.say("pay", "well my brother handles these papers")
        await r.until(lambda: r.agent._reply is not reply)
        await r.until(lambda: r.speaker.sounding)
        assert r.agent._reply.said == "Of course, I understand you well."
        await r.finished()
        assert r.said("agent")[-1] == "Of course, I understand you well. Please tell me when you are ready."


async def test_changing_the_subject_drops_the_old_answer():
    """Test G. The model is still writing when the owner cuts in: it is stopped and its tool call never runs."""
    model = Model(["Of course, I understand you well. ", 6.0, ("do_not_call", "{}")])
    async with Rig(model) as r:
        r.agent.brain.timeout = 10
        await r.finished()
        await r.answered("yes", "yes speaking")
        before = r.agent._reply
        await r.line.say("pay", "well my brother handles these papers")
        await r.until(lambda: r.agent._reply is not before)
        await r.talking(0.4)
        await r.line.say("long", "how do I pay this online")
        await r.until(lambda: len(r.said("owner")) == 3)
        await r.finished()
        assert model.stopped == 1 and r.flow.result.requests == [] and not r.flow.ended
        assert "website" in r.said("agent")[-1]


async def test_a_repeated_final_transcript_is_one_turn():
    async with Rig() as r:
        r.agent.stt.twice = True
        await r.finished()
        await r.answered("yes", "ಹೌದು, ಹೇಳಿ")
        assert r.said("owner") == ["ಹೌದು, ಹೇಳಿ"]


async def test_speaking_over_the_goodbye_reopens_the_call():
    async with Rig() as r:
        await r.finished()
        await r.answered("yes", "yes speaking")
        await r.line.say("no", "I will not pay")
        await r.talking(0.8)
        assert r.flow.ended
        await r.line.say("long", "wait I can pay on Monday")
        await r.until(lambda: len(r.said("owner")) == 3)
        await r.finished()
        assert not r.agent.done.is_set() and r.flow.result.promised_date == date(2026, 12, 28)


async def test_silence_is_noticed(monkeypatch):
    monkeypatch.setattr("app.voice.voice_agent.SILENCE_SECONDS", 1.0)
    async with Rig() as r:
        await r.until(r.agent.done.is_set, 40)
        assert len(r.said("agent")) == 4


async def test_phone_and_browser_use_their_own_settings():
    async with Rig(channel="browser") as b:
        browser = b.session.options.interruption["min_duration"]
    async with Rig(channel="phone") as p:
        assert p.session.options.interruption["min_duration"] > browser


async def test_every_turn_logs_its_times_without_its_words(caplog):
    with caplog.at_level(logging.INFO, "voice.latency"):
        async with Rig() as r:
            await r.finished()
            await r.answered("yes", "ಹೌದು, ಹೇಳಿ")
    lines = [m.getMessage() for m in caplog.records if m.name == "voice.latency"]
    data = json.loads(lines[-1].split(" ", 1)[1])
    print(data)
    assert {"stt_partial_ms", "stt_final_ms", "endpointing_ms", "tts_first_audio_ms", "response_ms"} <= data.keys()
    assert "ಹೇಳಿ" not in "".join(lines)
    from app.voice.latency import report
    assert "response_ms" in report(lines)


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


@pytest.mark.parametrize("words", ["मैं अगले", "मैं अगले।", "ನಾನು ಮುಂದಿನ", "ನಾನು ಮುಂದಿನ.", "naanu mundina", "main agle", "I will pay next", "ನಾಳೆ ಅಥವಾ", "ಮತ್ತು", "मेरे भाई के", "one of"])
def test_a_day_that_is_still_missing_is_unfinished(words):
    assert is_unfinished(words)


async def test_sound_of_a_nod_does_not_leak_into_the_next_turn():
    async with Rig(ear=Ear(0.9)) as r:
        await r.finished()
        await r.line.say("yes", "yes speaking")
        await r.talking()
        reply = r.agent._reply
        await r.line.say("hmm", "ಹೌದು")
        await r.until(lambda: not reply.active)
        await r.line.say("long", "I have already paid")
        await r.until(lambda: len(r.said("owner")) == 2)
        assert 3 < r.ear.heard[-1] < 4.6


async def test_kannada_words_with_a_wrong_language_tag_are_not_judged_by_tone():
    async with Rig(ear=Ear(0.0)) as r:
        await r.finished()
        await r.answered("yes", "yes speaking")
        r.agent.stt.tag, asked = "hi-IN", len(r.ear.heard)
        await r.line.say("pay", "ನಾನು payment ಈಗಾಗಲೇ ಕಟ್ಟಿದ್ದೀನಿ")
        await r.until(lambda: len(r.said("owner")) == 2)
        assert len(r.ear.heard) == asked


class BrokenEar(Ear):
    def finished(self, sound):
        super().finished(sound)
        raise RuntimeError("model broke")


class SlowEar(Ear):
    def finished(self, sound):
        time.sleep(1.5)
        return super().finished(sound)


@pytest.mark.parametrize("ear", [BrokenEar(0.0), SlowEar(0.0)])
async def test_the_call_goes_on_by_words_when_smart_turn_fails_or_hangs(ear, caplog):
    lags = []

    async def watch():
        while True:
            before = time.monotonic()
            await asyncio.sleep(0.01)
            lags.append(time.monotonic() - before)
    with caplog.at_level(logging.INFO, "voice.latency"):
        async with Rig(ear=ear) as r:
            await r.finished()
            await r.answered("yes", "yes speaking")
            watcher = asyncio.create_task(watch())
            await r.line.say("long", "I have already paid")
            ended = time.monotonic()
            await r.until(lambda: len(r.said("owner")) == 2)
            assert time.monotonic() - ended < 2.2 and r.flow.result.main_outcome == "already_paid"
            watcher.cancel()
            await r.finished()
    assert max(lags) < 0.3  # a hanging model holds up its own thread, never the call
    turn = [json.loads(m.getMessage().split(" ", 1)[1]) for m in caplog.records if m.name == "voice.latency"][-1]
    assert turn["smart_turn"] == "fallback" and turn["smart_turn_ms"] < 900


async def test_speaking_while_the_model_still_thinks_drops_its_answer():
    """Barge-in before a word of the answer: no late tool call, no old voice."""
    model = Model([3.0, ("do_not_call", "{}")], [("cannot_pay_now", '{"reason": "money"}')])
    async with Rig(model) as r:
        await r.finished()
        await r.answered("yes", "yes speaking")
        await r.line.say("pay", "well my brother handles these papers")
        await r.until(lambda: model.started == 1)
        await r.line.say("long", "he lost his salary you see")  # longer than the model takes
        assert r.flow.result.requests == [] and not r.flow.ended
        await r.until(lambda: model.started == 2)
        await r.finished()
        await asyncio.sleep(1.5)
        assert r.flow.result.requests == [] and r.flow.result.reason == "money"


SAID = [("मैं सोमवार को payment कर दूँगा।", None, "hi-IN", "hi"), ("I will make the payment...", "after speaking with my brother.", "en-IN", "en"),
        ("मैं अगले", "सोमवार को payment करूँगा।", "hi-IN", "hi"), ("ನಾನು ಮುಂದಿನ", "ಸೋಮವಾರ ಹಣ ಕೊಡುತ್ತೇನೆ.", "kn-IN", "kn"), ("ನಾನು Monday payment ಮಾಡ್ತೀನಿ", None, "en-IN", "kn")]


@pytest.mark.parametrize("first,rest,tag,language", SAID)
async def test_a_promise_with_a_pause_in_it_is_one_turn(first, rest, tag, language):
    """Tests A to D of the voice checklist, with 1.5 s of silence in the middle. The words are given, the timing is real."""
    async with Rig(ear=Ear(0.9)) as r:
        await r.finished()
        await r.answered("yes", "yes speaking")
        r.agent.stt.tag, quiet_from = tag, time.monotonic()
        await r.line.say("pay", first)
        if rest:
            await asyncio.sleep(1.5)
            assert not any(on for at, on in r.speaker.log if at > quiet_from)
            await r.line.say("long", rest)
        await r.until(lambda: len(r.said("owner")) == 2)
        assert r.said("owner")[-1] == f"{first} {rest or ''}".strip()
        assert r.flow.result.main_outcome == "will_pay" and r.flow.language == language


async def test_wait_stop_i_already_paid():
    """Test E of the checklist."""
    async with Rig() as r:
        await r.finished()
        await r.line.say("yes", "yes speaking")
        await r.talking(1.0)
        old, began = r.agent._reply, time.monotonic()
        await r.line.say("long", "Wait, stop. I already paid.")
        await r.until(lambda: len(r.said("owner")) == 2)
        assert next(at for at, on in r.speaker.log if at > began and not on) - began < 0.7
        assert old.handle.interrupted and r.flow.result.main_outcome == "already_paid"
        await r.finished()
        assert r.agent.counts.n["pauses"] == 1 and r.agent.counts.n["false_interruptions"] == r.agent.counts.n["missed_interruptions"] == 0


async def test_a_noise_is_counted_as_a_false_interruption(caplog):
    with caplog.at_level(logging.INFO, "voice.latency"):
        async with Rig() as r:
            await r.finished()
            await r.line.say("yes", "yes speaking")
            await r.talking()
            await r.line.say("long", None)
            await r.finished()
            r.agent.counts.finish()
    assert r.agent.counts.n["false_interruptions"] == 1 and r.agent.counts.n["owner_turns"] == 1
    from app.voice.latency import report
    text = report([m.getMessage() for m in caplog.records if m.name == "voice.latency"])
    assert "false interruptions     100.0%  (1 of 1 pauses)" in text and "language en" in text


def test_sound_of_a_turn_is_bounded_and_a_lone_noise_is_forgotten():
    sound = OwnerSound()

    def hear(seconds, level):
        for _ in range(int(seconds * 50)):
            sound.add(rtc.AudioFrame(np.full(320, level, np.int16).tobytes(), 16000, 1, 320))
    sound.speech_started()
    hear(60, 5)
    assert sound._kept <= 8 * 16000 + 320 and len(sound.turn()) <= 8 * 16000 + 320
    sound.speech_stopped()
    hear(5, 0)
    sound.speech_started()
    hear(3, 9)
    assert not (sound.turn() == 5).any()


async def test_a_noise_does_not_stop_the_model_from_acting():
    async with Rig(Model([1.0, ("do_not_call", "{}")])) as r:
        await r.finished()
        await r.answered("yes", "yes speaking")
        await r.line.say("pay", "well my brother handles these papers")
        await r.until(lambda: r.agent.brain.model.started == 1)
        await r.line.say("hmm", None)
        await r.until(lambda: r.flow.ended, 6)
