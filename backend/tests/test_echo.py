"""Echo cancellation on audio, measured on recorded speech with a simulated phone line (delay, loss, room)."""
import array
import asyncio
import time

import pytest
from livekit import rtc
from livekit.agents.voice import io

from app.voice.echo import EchoCanceller

from .test_voice import clip, loudness

FRAME = 800  # 50 ms, as the room delivers


class Sink(io.AudioOutput):
    def __init__(self):
        super().__init__(label="sink", capabilities=io.AudioOutputCapabilities(pause=True), sample_rate=16000)

    async def capture_frame(self, frame):
        await super().capture_frame(frame)

    def flush(self):
        super().flush()

    def clear_buffer(self): ...


def samples(name, seconds):
    sound = array.array("h", clip(name))
    while len(sound) < seconds * 16000:
        sound += array.array("h", [0] * 4000) + array.array("h", clip(name))
    return sound[:int(seconds * 16000)]


def line_echo(played, delay_ms, gain=0.35):
    """What a loudspeaker phone sends back: late, quieter, with two reflections."""
    out = [0.0] * len(played)
    for extra, share in ((0, 1.0), (7, 0.4), (19, 0.2)):
        shift = int((delay_ms + extra) * 16)
        for i in range(shift, len(played)):
            out[i] += played[i - shift] * gain * share
    return out


async def run(played, near):
    canceller = EchoCanceller()
    tap = canceller.tap(Sink())
    await tap.capture_frame(rtc.AudioFrame(played.tobytes(), 16000, 1, len(played)))
    tap.next_in_chain.on_playback_started(created_at=time.time())
    out = array.array("h")
    began = time.perf_counter()
    for i in range(0, len(near) - FRAME + 1, FRAME):
        frame = rtc.AudioFrame(array.array("h", [max(-32768, min(32767, int(x))) for x in near[i:i + FRAME]]).tobytes(), 16000, 1, FRAME)
        out.frombytes(bytes(canceller._process(frame).data.cast("B")))
    return out, (time.perf_counter() - began) / (len(near) / 16000)


@pytest.mark.parametrize("delay", [60, 200, 400, 800, 1200])
def test_our_own_voice_is_removed(delay):
    played = samples("long", 12)
    echo = line_echo(played, delay)
    out, load = asyncio.run(run(played, echo))
    tail = slice(6 * 16000, None)  # after it has settled
    before, after = loudness(array.array("h", [int(x) for x in echo[tail]]).tobytes()), loudness(out[tail].tobytes())
    print(f"delay {delay} ms: echo {before:.0f} -> {after:.0f} rms, cpu {load:.2%} of one core")
    assert after < before / 5
    assert load < 0.2


@pytest.mark.parametrize("delay", [200, 900])
def test_the_owner_is_still_heard_over_it(delay):
    played, owner = samples("long", 12), array.array("h", clip("pay"))
    echo = line_echo(played, delay)
    start = 8 * 16000
    for i, x in enumerate(owner):
        echo[start + i] += x
    out, _ = asyncio.run(run(played, echo))
    kept = loudness(out[start:start + len(owner)].tobytes()) / loudness(owner.tobytes())
    print(f"owner's speech kept: {kept:.0%}")
    assert kept > 0.4


def test_nothing_is_changed_when_nothing_plays():
    owner = samples("pay", 3)
    canceller = EchoCanceller()
    out = array.array("h")
    for i in range(0, len(owner) - FRAME + 1, FRAME):
        out.frombytes(bytes(canceller._process(rtc.AudioFrame(owner[i:i + FRAME].tobytes(), 16000, 1, FRAME)).data.cast("B")))
    assert loudness(out.tobytes()) > 0.7 * loudness(owner.tobytes())


def test_nothing_leaks_when_the_delay_of_the_line_moves():
    """AEC3 needs a moment to adapt to it; a burst of echo then sounds like the owner speaking up."""
    played = samples("long", 14)
    before, after = line_echo(played, 400), line_echo(played, 380)
    moved = 9 * 16000
    out, _ = asyncio.run(run(played, before[:moved] + after[moved:]))
    slot = 1600
    loudest = max(loudness(out[i:i + slot].tobytes()) for i in range(6 * 16000, len(out) - slot, slot))
    assert loudest < 150  # the stand-in recogniser's idea of a voice
