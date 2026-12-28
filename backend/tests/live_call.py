"""One whole call over real WebRTC: a LiveKit server, the real worker process and a scripted owner.

    livekit-server --dev                                  # in another terminal
    python -m tests.live_call browser                     # stand-in speech provider, no keys needed
    python -m tests.live_call phone                       # the phone settings, with loudspeaker echo on the line
    SARVAM_API_KEY=... python -m tests.live_call browser --sarvam     # the real provider; this costs a few rupees

The phone run covers our echo cancellation and settings, not a SIP trunk. It uses its own empty database.
"""
from __future__ import annotations

import array
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

REAL = "--sarvam" in sys.argv or os.environ.get("LIVE_SARVAM") == "1"
SCRIPT = [("yes", "ಹೌದು, ಹೇಳಿ"), ("long", "wait wait I have already paid this one last week"), ("pay", "yesterday"), ("no", "no thanks")]

if __name__ != "__mp_main__" and "worker" not in sys.argv:
    tmp = tempfile.mkdtemp()
    from cryptography.fernet import Fernet
    os.environ.update(DATABASE_URL=f"sqlite:///{tmp}/live.db", RECORDINGS_DIR=f"{tmp}/rec", DATA_KEY=Fernet.generate_key().decode(), DEMO_MODE="true",
                      LIVEKIT_URL=os.environ.get("LIVEKIT_URL", "ws://127.0.0.1:7880"), LIVEKIT_API_KEY=os.environ.get("LIVEKIT_API_KEY", "devkey"),
                      LIVEKIT_API_SECRET=os.environ.get("LIVEKIT_API_SECRET", "secret"), LIVE_SARVAM="1" if REAL else "0", AWS_S3_BUCKET="")
    if not REAL:
        os.environ.update(SARVAM_API_KEY="stand-in", LLM_PROVIDER="none")

import numpy as np  # noqa: E402
from livekit import api, rtc  # noqa: E402
from livekit.agents import cli, stt, tts  # noqa: E402

import app.voice.voice_agent as va  # noqa: E402
from tests.test_voice import Ears, Voice, VoiceStream, clip, loudness  # noqa: E402


# --- the worker, with stand-ins for Sarvam -------------------------------------------------
def recognise(sound: bytes) -> str:
    """Which of the script's recordings is this? Anything else, such as the agent's own echo, comes out as "???"."""
    x = np.frombuffer(sound, dtype=np.int16).astype(np.float64)
    scores = {}
    for name, words in SCRIPT:
        y = np.frombuffer(clip(name), dtype=np.int16).astype(np.float64)
        size = len(x) + len(y)
        match = np.abs(np.fft.irfft(np.fft.rfft(x, size) * np.fft.rfft(y, size).conj(), size)).max()
        scores[words] = match / (np.linalg.norm(x) * np.linalg.norm(y) + 1)
    best = max(scores, key=scores.get)
    return best if scores[best] > 0.3 else "???"


class LiveEars(Ears):
    def __init__(self):
        super().__init__(SimpleNamespace(words="???"))

    def stream(self, **kw):
        stream = super().stream(**kw)
        recent, push, send = bytearray(), stream.push_frame, stream._send

        def push_frame(frame):
            recent.extend(bytes(frame.data.cast("B")))
            del recent[:-6 * 32000]
            push(frame)

        def sent(kind, _words, number):
            if kind != stt.SpeechEventType.FINAL_TRANSCRIPT:
                return  # half a word cannot be told apart
            send(kind, recognise(bytes(recent)), number)
            recent.clear()
        stream.push_frame, stream._send = push_frame, sent
        return stream


class LiveVoice(Voice):
    """A recording played backwards: sounds like speech, but not like the owner, who uses the same recordings."""

    def stream(self, *, conn_options=tts.tts.DEFAULT_API_CONNECT_OPTIONS):
        return LiveVoiceStream(tts=self, conn_options=conn_options)


class LiveVoiceStream(VoiceStream):
    async def _run(self, out):
        push, speech = out.push, array.array("h", reversed(array.array("h", clip("long")))).tobytes()
        out.push = lambda silent: push((speech * (len(silent) // len(speech) + 1))[:len(silent)])
        await super()._run(out)


if os.environ.get("LIVE_SARVAM") != "1":
    va.ears_and_voice = lambda language, names: {"stt": LiveEars(), "tts": LiveVoice()}


async def answered(*_a):
    return None  # no trunk here: the scripted owner has "picked up"


va.ring = answered


# --- the owner --------------------------------------------------------------------------------
async def call(channel: str) -> None:
    from app.core.config import config
    from app.db.db import Call, Dues, session
    from app.services import service
    from app.voice.dialer import AGENT_NAME, dispatch_agent
    c = config()
    with session() as s:
        service.import_dues(s, b"property_id,owner_name,phone,amount_due,period,ward,preferred_language,last_payment_date\nA-12,Ramesh Kumar,9000000001,5400,2026-27,Rajajinagar,kn,\n", "live")
        call_id = service.new_call(s, [s.query(Dues).one()], channel, who="live").id
    token = api.AccessToken(c.livekit_api_key, c.livekit_api_secret).with_identity("owner").with_grants(api.VideoGrants(room_join=True, room=f"call-{call_id}"))
    await dispatch_agent(call_id)
    room, source = rtc.Room(), rtc.AudioSource(16000, 1, queue_size_ms=100)
    sound, heard, tasks = bytearray(), [], []
    echo: dict[int, bytes] = {}  # 20 ms slot on the line's clock: what the loudspeaker sends back then
    slots = {"now": 0, "next": 0}

    async def listen(track):
        async for ev in rtc.AudioStream(track, sample_rate=16000, num_channels=1, frame_size_ms=20):
            data = bytes(ev.frame.data.cast("B"))
            heard.append((time.monotonic(), loudness(data)))
            if channel == "phone":
                if slots["next"] < slots["now"] + 10:  # after a silence: the line's delay stays 300 ms
                    slots["next"] = slots["now"] + 15
                echo[slots["next"]] = array.array("h", [int(x * 0.3) for x in array.array("h", data)]).tobytes()
                slots["next"] += 1

    async def talk():
        while True:
            mine = bytes(sound[:640]).ljust(640, b"\0")
            del sound[:640]
            back = echo.pop(slots["now"], bytes(640))
            slots["now"] += 1
            mixed = array.array("h", [max(-32768, min(32767, a + b)) for a, b in zip(array.array("h", mine), array.array("h", back))])
            await source.capture_frame(rtc.AudioFrame(mixed.tobytes(), 16000, 1, 320))

    room.on("track_subscribed", lambda track, *_: tasks.append(asyncio.create_task(listen(track))))
    ended = asyncio.Event()
    room.on("disconnected", lambda *_: ended.set())
    await room.connect(c.livekit_url, token.to_jwt())
    await room.local_participant.publish_track(rtc.LocalAudioTrack.create_audio_track("mic", source), rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE))
    tasks.append(asyncio.create_task(talk()))

    def sounding(since: float, now: float) -> bool:
        return any(level > 60 for at, level in heard if since <= at <= now)

    async def wait_for(on: bool, hold: float, limit=40.0):
        end = time.monotonic() + limit
        while not ended.is_set():
            now = time.monotonic()
            if now > end:
                raise SystemExit(f"FAILED: no {'speech' if on else 'silence'} from the agent in {limit:.0f} s")
            if sounding(now - hold, now) == on:
                return
            await asyncio.sleep(0.01)

    def talk_now(name) -> tuple[float, float]:
        data = clip(name)
        sound.extend(data)
        return time.monotonic(), len(data) / 32000

    async def reply_after(began, length):
        await asyncio.sleep(max(0, began + length - time.monotonic()))
        silent_from = time.monotonic()
        await wait_for(True, 0.05)
        return round((time.monotonic() - silent_from) * 1000)

    await wait_for(True, 0.05)
    await wait_for(False, 1.2)
    print("greeting heard to its end")
    print("reply to 'yes' after", await reply_after(*talk_now("yes")), "ms")
    await asyncio.sleep(1.5)
    began, length = talk_now("long")
    # Half a second of nothing: longer than any gap inside the recorded speech.
    while not (time.monotonic() - began > 0.5 and not sounding(time.monotonic() - 0.5, time.monotonic())):
        if time.monotonic() - began > length:
            raise SystemExit("FAILED: the agent did not stop when spoken over")
        await asyncio.sleep(0.005)
    stop = max(at for at, level in heard if level > 60) - began
    print("spoken over: the owner's earpiece went quiet after", round(stop * 1000), "ms")
    print("reply to the interruption after", await reply_after(began, length), "ms")
    for name, _ in SCRIPT[2:]:
        await wait_for(False, 1.5)
        if not ended.is_set():
            print(f"reply to '{name}' after", await reply_after(*talk_now(name)), "ms")
    await asyncio.wait_for(ended.wait(), 40)
    for t in tasks:
        t.cancel()
    await asyncio.sleep(1)
    with session() as s:
        saved = s.get(Call, call_id)
        print(json.dumps({"status": saved.call_status, "outcome": saved.main_outcome, "paid_date": str(saved.paid_date), "recording": bool(saved.recording), "median_gap_ms": saved.reply_gap_ms}))
        for t in saved.turns:
            print(f"  {t.who:6}{'(cut) ' if t.interrupted else ''}{t.text}")
        if not REAL:
            assert (saved.call_status, saved.main_outcome) == ("completed", "already_paid"), "wrong outcome"
            assert [t.text for t in saved.turns if t.who == "owner"] == [w for _, w in SCRIPT], "the owner was not heard correctly"
    assert AGENT_NAME


def main() -> None:
    channel = "phone" if "phone" in sys.argv else "browser"
    log = Path(tempfile.mkdtemp()) / "worker.log"
    with log.open("w") as out:
        worker = subprocess.Popen([sys.executable, "-m", "tests.live_call", "worker", "start"], stdout=out, stderr=subprocess.STDOUT)
    print("worker log:", log)
    try:
        for _ in range(300):
            if "registered worker" in log.read_text():
                break
            time.sleep(0.1)
        else:
            raise SystemExit(f"FAILED: the worker did not register, see {log}")
        asyncio.run(call(channel))
        from app.voice.latency import report
        print(report(log.read_text().splitlines()))
    finally:
        worker.terminate()
        worker.wait(20)


if __name__ == "__main__":
    if "worker" in sys.argv:
        sys.argv = [sys.argv[0], "start"]
        cli.run_app(va.server)
    else:
        main()
