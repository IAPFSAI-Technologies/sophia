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
TAG, CALL_TAG = "turn_timing", "call_turns"
# Told by what followed, so premature and missed are estimates; a person must listen to be sure.
COUNTS = ("owner_turns", "pauses", "false_interruptions", "missed_interruptions", "premature_replies", "resumed_before_reply", "stt_failures")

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
        self.facts: dict[str, str | int] = {}  # language of the answer, and what Smart Turn did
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
        log.info("%s %s", TAG, json.dumps({"call": self.call_id, "turn": self.turn_id, "source": self.source, "interrupted": interrupted, **self.facts, **self.spans(), "at": {k: round(v, 3) for k, v in self.at.items()}}))


class CallCounts:
    """How the turn-taking went in one call, logged once at its end. Counts only."""

    def __init__(self, call_id: str = "") -> None:
        self.call_id, self.n = call_id, dict.fromkeys(COUNTS, 0)

    def add(self, name: str) -> None:
        self.n[name] += 1

    def finish(self) -> None:
        log.info("%s %s", CALL_TAG, json.dumps({"call": self.call_id, **self.n}))


def percentile(values: list[int], p: float) -> int:
    values = sorted(values)
    return values[min(len(values) - 1, round(p * (len(values) - 1)))]


def _table(turns: list[dict]) -> list[str]:
    rows = [f"{'':22}{'count':>6}{'p50':>8}{'p95':>8}{'max':>8}"]
    for name in [*SPANS, "smart_turn_ms"]:
        if v := [t[name] for t in turns if name in t]:
            rows.append(f"{name:22}{len(v):>6}{percentile(v, .5):>8}{percentile(v, .95):>8}{max(v):>8}")
    return rows


def _rate(name: str, part: int, whole: int, of: str) -> str:
    return f"{name:22}{f'{part / whole:.1%}' if whole else 'n/a':>8}  ({part} of {whole} {of})"


def report(lines) -> str:
    turns, calls = [], []
    for line in lines:
        # The worker's own JSON logs escape the quotes inside a message.
        match = re.search(rf"({TAG}|{CALL_TAG}) (\{{.*\}})", line.replace('\\"', '"'))
        if not match:
            continue
        try:
            data, _ = json.JSONDecoder().raw_decode(match[2])
        except json.JSONDecodeError:
            continue
        (turns if match[1] == TAG else calls).append(data)
    rows = [f"{len(turns)} turns", *_table(turns)]
    for lang in sorted({t["lang"] for t in turns if "lang" in t}):
        rows += ["", f"language {lang}", *_table([t for t in turns if t.get("lang") == lang])]
    asked = [t for t in turns if t.get("smart_turn") in ("finished", "unfinished", "fallback")]
    n = {name: sum(c.get(name, 0) for c in calls) for name in COUNTS}
    rows += ["", f"{len(calls)} calls",
             _rate("false interruptions", n["false_interruptions"], n["pauses"], "pauses"),
             _rate("missed interruptions", n["missed_interruptions"], n["pauses"] - n["false_interruptions"] + n["missed_interruptions"], "real interruptions"),
             _rate("premature replies", n["premature_replies"] + n["resumed_before_reply"], n["owner_turns"], "owner turns"),
             _rate("  of these heard", n["premature_replies"], n["owner_turns"], "owner turns"),
             _rate("speech service lost", n["stt_failures"], n["owner_turns"], "owner turns"),
             _rate("smart turn fallback", sum(t["smart_turn"] == "fallback" for t in asked), len(asked), "times asked")]
    return "\n".join(rows)


if __name__ == "__main__":
    print(report(sys.stdin))
