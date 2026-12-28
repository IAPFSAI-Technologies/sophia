"""Per-turn timing. Logs one JSON line per turn, with times only: no words, names or numbers.

Report on a log:  docker compose logs agent | python -m app.voice.latency
"""
from __future__ import annotations

import json
import logging
import re
import sys
import time

log = logging.getLogger("voice.latency")
TAG = "turn_timing"

# name: (from, to)
SPANS = {
    "stt_partial_ms": ("speech_started_at", "partial_transcript_at"),
    "stt_final_ms": ("speech_ended_at", "final_transcript_at"),
    "endpointing_ms": ("speech_ended_at", "turn_accepted_at"),
    "llm_first_token_ms": ("llm_request_started_at", "first_llm_token_at"),
    "tts_first_audio_ms": ("first_tts_request_at", "first_audio_chunk_at"),
    "response_ms": ("speech_ended_at", "first_audio_published_at"),
    "barge_in_stop_ms": ("interruption_detected_at", "audio_cancelled_at"),
}


class TurnClock:
    """Marks for one owner turn and the reply to it. The first mark of a name wins."""

    def __init__(self, turn_id: str, call_id: str = "") -> None:
        self.turn_id, self.call_id, self.at, self.source = turn_id, call_id, {}, ""
        self._logged = False

    def mark(self, event: str, at: float | None = None) -> None:
        self.at.setdefault(event, at or time.time())

    def spans(self) -> dict[str, int]:
        at = self.at
        return {name: round((at[b] - at[a]) * 1000) for name, (a, b) in SPANS.items() if a in at and b in at and at[b] >= at[a]}

    def finish(self, *, interrupted: bool) -> None:
        if self._logged:
            return
        self._logged = True
        self.mark("turn_completed_at")
        log.info("%s %s", TAG, json.dumps({"call": self.call_id, "turn": self.turn_id, "source": self.source, "interrupted": interrupted, **self.spans(), "at": {k: round(v, 3) for k, v in self.at.items()}}))


def percentile(values: list[int], p: float) -> int:
    values = sorted(values)
    return values[min(len(values) - 1, round(p * (len(values) - 1)))]


def report(lines) -> str:
    found: dict[str, list[int]] = {name: [] for name in SPANS}
    turns = 0
    for line in lines:
        # The worker's own JSON logs escape the quotes inside a message.
        match = re.search(TAG + r" (\{.*\})", line.replace('\\"', '"'))
        if not match:
            continue
        try:
            data, _ = json.JSONDecoder().raw_decode(match[1])
        except json.JSONDecodeError:
            continue
        turns += 1
        for name in SPANS:
            if name in data:
                found[name].append(data[name])
    rows = [f"{turns} turns", f"{'':22}{'count':>6}{'p50':>8}{'p95':>8}{'max':>8}"]
    rows += [f"{name:22}{len(v):>6}{percentile(v, .5):>8}{percentile(v, .95):>8}{max(v):>8}" for name, v in found.items() if v]
    return "\n".join(rows)


if __name__ == "__main__":
    print(report(sys.stdin))
