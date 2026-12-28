"""Acoustic echo cancellation for phone calls.

A browser cancels its own echo before the audio leaves the machine. A phone on
loudspeaker does not: the agent's voice comes back down the line. This runs
WebRTC's AEC3 (part of the livekit SDK, on the CPU) with the audio we play as the
reference, so the recogniser and the voice detector hear only the owner.
"""
from __future__ import annotations

import logging
from collections import deque

import numpy as np
from livekit import rtc
from livekit.agents.voice import io

RATE = 16000
CHUNK = RATE // 100  # AEC3 takes exactly 10 ms at a time
CHUNK_BYTES = CHUNK * 2
LONGEST_DELAY = 150  # chunks: 1.5 s there and back
ROOM_QUEUE = 18  # a pause throws away what the room output had queued (200 ms at most), so it is never heard
WINDOW = 150  # chunks compared to find the delay

USUAL, LOUDER = 60, 5.0  # the echo's usual level (percentile), and how many dB above it somebody else must be talking

log = logging.getLogger("voice.echo")


class LineDelay:
    """Finds how late our voice comes back, by matching the loudness of what we played and what we hear.

    AEC3 only searches about half a second. A mobile call plus network buffers is often later than that.
    """

    def __init__(self) -> None:
        self.found: int | None = None  # the delay itself
        self.chunks = 0  # delay to apply before AEC3, a little short of the real one so AEC3 can do the rest
        self._played = np.zeros(WINDOW + LONGEST_DELAY)
        self._heard = np.zeros(WINDOW)
        self._since, self._last = 0, -99

    @staticmethod
    def _level(chunk: bytes) -> float:
        x = np.frombuffer(chunk, dtype=np.int16).astype(np.float64)
        return float(np.log10(np.sqrt(np.mean(x * x)) + 10))

    def update(self, played: bytes, heard: bytes) -> None:
        self._played[:-1], self._heard[:-1] = self._played[1:], self._heard[1:]
        self._played[-1], self._heard[-1] = self._level(played), self._level(heard)
        self._since += 1
        if self._since < 20:
            return
        self._since = 0
        heard_ = self._heard - self._heard.mean()
        if self._heard.std() < 0.1:
            return
        rows = np.lib.stride_tricks.sliding_window_view(self._played, WINDOW)[::-1]  # row n: played n chunks earlier
        rows = rows - rows.mean(axis=1, keepdims=True)
        match = rows @ heard_ / (np.linalg.norm(rows, axis=1) * np.linalg.norm(heard_) + 1e-9)
        best = int(match.argmax())
        if match[best] > 0.75 and abs(best - self._last) <= 2:
            self.found = best
            if abs(best - self.chunks - 10) > 15:
                self.chunks = max(0, best - 10)
                log.info("line echo comes back after about %d ms", best * 10)
        self._last = best if match[best] > 0.75 else -99


class Leftovers:
    """Silences what AEC3 lets through while it adapts, which it does for 0.2 s whenever the line's delay moves.

    It learns how loud our voice comes back on this line. Sound no louder than that, while our voice is
    due back, is echo. An owner who speaks over the agent is louder than the echo and passes untouched.
    """

    def __init__(self) -> None:
        self._heard: deque[float] = deque([0.0] * 8, maxlen=8)  # power of the last 80 ms
        self._ratios: deque[float] = deque(maxlen=400)  # heard / played in dB, over the last 4 s of our voice coming back

    @staticmethod
    def _power(chunk: bytes) -> float:
        x = np.frombuffer(chunk, dtype=np.int16).astype(np.float64)
        return float(np.mean(x * x))

    def is_echo(self, heard: bytes, played: list[bytes]) -> bool:
        """`played` is what we played around the time that is coming back now."""
        self._heard.append(self._power(heard))
        powers = np.array([self._power(p) for p in played])
        loudest = float(np.convolve(powers, np.ones(8) / 8, "valid").max())
        if loudest < 100**2:
            return False
        ratio = 10 * np.log10((np.mean(self._heard) + 1) / loudest)
        self._ratios.append(ratio)
        return len(self._ratios) >= 50 and ratio < np.percentile(self._ratios, USUAL) + LOUDER


class _Resampled:
    """Turns frames of any size and rate into 10 ms chunks at RATE."""

    def __init__(self) -> None:
        self._from, self._resampler, self._bytes = 0, None, bytearray()

    def push(self, frame: rtc.AudioFrame) -> None:
        if frame.sample_rate != self._from:
            self._from = frame.sample_rate
            self._resampler = rtc.AudioResampler(frame.sample_rate, RATE, num_channels=1) if frame.sample_rate != RATE else None
        for f in self._resampler.push(frame) if self._resampler else [frame]:
            self._bytes += bytes(f.data.cast("B"))

    def chunks(self):
        while len(self._bytes) >= CHUNK_BYTES:
            chunk = bytes(self._bytes[:CHUNK_BYTES])
            del self._bytes[:CHUNK_BYTES]
            yield chunk


class EchoCanceller(rtc.FrameProcessor[rtc.AudioFrame]):
    """Give it to the room as the input's frame processor, and wrap the audio output with tap()."""

    def __init__(self) -> None:
        self._apm = rtc.AudioProcessingModule(echo_cancellation=True, high_pass_filter=True)
        self._heard, self._played = _Resampled(), _Resampled()
        self._reference: deque[bytes] = deque()  # audio on its way to the owner's ear
        self._line, self._leftovers = LineDelay(), Leftovers()
        self._past: deque[bytes] = deque([bytes(CHUNK_BYTES)] * (LONGEST_DELAY + 1), maxlen=LONGEST_DELAY + 1)
        self._playing = False
        self._on = True

    @property
    def enabled(self) -> bool:
        return self._on

    @enabled.setter
    def enabled(self, value: bool) -> None:
        self._on = value

    def _process(self, frame: rtc.AudioFrame) -> rtc.AudioFrame:
        # The line itself is the clock: every 10 ms heard goes with the 10 ms played meanwhile.
        self._heard.push(frame)
        out = bytearray()
        for chunk in self._heard.chunks():
            played = self._reference.popleft() if self._playing and self._reference else bytes(CHUNK_BYTES)
            self._past.append(played)
            self._line.update(played, chunk)
            self._apm.process_reverse_stream(rtc.AudioFrame(bytearray(self._past[-1 - self._line.chunks]), RATE, 1, CHUNK))
            near = rtc.AudioFrame(bytearray(chunk), RATE, 1, CHUNK)
            self._apm.process_stream(near)
            out += bytes(CHUNK_BYTES) if self._is_leftover(chunk) else bytes(near.data.cast("B"))
        return rtc.AudioFrame(bytes(out), RATE, 1, len(out) // 2)

    def _is_leftover(self, chunk: bytes) -> bool:
        delay = self._line.found
        if delay is None:
            return False
        newest, oldest = max(0, delay - 8), min(LONGEST_DELAY, delay + 16)
        return self._leftovers.is_echo(chunk, [self._past[-1 - n] for n in range(newest, oldest + 1)])

    def _close(self) -> None:
        self._reference.clear()

    def tap(self, output: io.AudioOutput) -> io.AudioOutput:
        return _Tap(self, output)

    # --- called by the tap ---
    def queue(self, frame: rtc.AudioFrame) -> None:
        self._played.push(frame)
        self._reference.extend(self._played.chunks())

    def play(self, on: bool) -> None:
        self._playing = on

    def skip(self, chunks: int) -> None:
        for _ in range(min(chunks, len(self._reference))):
            self._reference.popleft()

    def drop(self) -> None:
        self._reference.clear()


class _Tap(io.AudioOutput):
    """Passes audio through and keeps the canceller's reference in step with what is really playing."""

    def __init__(self, canceller: EchoCanceller, output: io.AudioOutput) -> None:
        super().__init__(label="EchoReference", next_in_chain=output, sample_rate=output.sample_rate, capabilities=io.AudioOutputCapabilities(pause=True))
        self._canceller = canceller
        self._new, self._paused = True, False

    async def capture_frame(self, frame: rtc.AudioFrame) -> None:
        await super().capture_frame(frame)
        if self._new:  # anything left of the last reply would push this one out of step
            self._new = False
            self._canceller.play(False)
            self._canceller.drop()
        self._canceller.queue(frame)
        assert self.next_in_chain
        await self.next_in_chain.capture_frame(frame)

    def flush(self) -> None:
        super().flush()
        assert self.next_in_chain
        self.next_in_chain.flush()

    def clear_buffer(self) -> None:
        self._canceller.drop()
        assert self.next_in_chain
        self.next_in_chain.clear_buffer()

    def pause(self) -> None:
        super().pause()
        self._canceller.play(False)
        self._paused = True

    def resume(self) -> None:
        super().resume()
        if self._paused and not self._new:
            self._canceller.skip(ROOM_QUEUE)
            self._canceller.play(True)
        self._paused = False

    def on_playback_started(self, *, created_at: float) -> None:
        self._canceller.play(True)
        super().on_playback_started(created_at=created_at)

    def on_playback_finished(self, *, playback_position: float, interrupted: bool, synchronized_transcript: str | None = None) -> None:
        self._new = True
        if interrupted:  # otherwise the last moment is still on its way out
            self._canceller.drop()
        super().on_playback_finished(playback_position=playback_position, interrupted=interrupted, synchronized_transcript=synchronized_transcript)
