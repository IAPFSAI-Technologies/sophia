"""The real Sarvam plugin, session and agent against a local server that speaks Sarvam's documented protocol.
What goes over the wire is real; the recogniser is a stand-in. This is NOT a test of Sarvam's service."""
import asyncio
import json

import aiohttp
import pytest
from aiohttp import web
from livekit.agents.utils import http_context

from app.core.config import config
from app.voice.voice_agent import ears_and_voice
from tests.test_voice import Ear, Rig, loudness


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setattr(config(), "sarvam_api_key", "not-a-real-key")


class Sarvam:
    """Endpoints by the silence_duration_ms it was asked for, like the service. ids: whether it sends request ids."""

    def __init__(self, ids=True):
        self.ids, self.asked, self.sockets, self.rig = ids, [], [], None
        self.language, self.confidence = "en-IN", 0.95

    async def __aenter__(self):
        app = web.Application()
        app.router.add_get("/ws", self._serve)
        self._runner = web.AppRunner(app, shutdown_timeout=0.1)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        self._http = http_context.open()
        await self._http.__aenter__()
        self.stt = ears_and_voice("en", ["Ramesh", "A-12"])["stt"]
        self.stt._opts.base_url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}/ws"
        return self

    async def __aexit__(self, *exc):
        await self._http.__aexit__(*exc)
        await self._runner.cleanup()

    async def _serve(self, request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.asked.append(dict(request.query))
        self.sockets.append(ws)
        await ws.send_json({"event": "session.begin", **({"request_id": f"r{len(self.sockets)}"} if self.ids else {})})
        silence, number, loud, quiet, partial = int(request.query["silence_duration_ms"]) / 1000, 0, 0.0, 0.0, False
        async for msg in ws:
            if msg.type != aiohttp.WSMsgType.BINARY:
                continue
            seconds = len(msg.data) / 32000
            if loudness(msg.data) > 150:
                if not loud:
                    await ws.send_json({"event": "vad.speech_start", "utterance_idx": number})
                loud, quiet = loud + seconds, 0.0
                if loud > 0.3 and not partial and self.rig.line.words:
                    partial = True
                    await ws.send_json({"event": "transcript.partial", "utterance_idx": number, "text": self.rig.line.words.split()[0], "language": self.language})
            elif loud:
                quiet += seconds
                if quiet >= silence:
                    await ws.send_json({"event": "vad.speech_end", "utterance_idx": number})
                    if self.rig.line.words:
                        await ws.send_json({"event": "transcript.final", "utterance_idx": number, "text": self.rig.line.words, "language": self.language, "language_confidence": self.confidence})
                    number, loud, quiet, partial = number + 1, 0.0, 0.0, False
        return ws


async def test_the_settings_really_go_over_the_wire():
    async with Sarvam() as service:
        async with Rig(stt=service.stt) as r:
            service.rig = r
            await r.finished()
        sent = service.asked[0]
    assert len(service.asked) == 1
    assert {k: sent[k] for k in ("model", "language_code", "stream_type", "endpointing", "sample_rate", "silence_duration_ms", "min_speech_duration_ms")} == {
        "model": config().stt_model, "language_code": "auto", "stream_type": "fast", "endpointing": "vad", "sample_rate": "16000", "silence_duration_ms": "600", "min_speech_duration_ms": "120"}
    assert "threshold" not in sent  # Sarvam's own default stays
    assert json.loads(sent["keyterms"]) == ["Ramesh", "A-12"]


async def test_the_call_goes_on_when_the_recogniser_hangs_up_politely():
    """A normal close is no error to the plugin: the session stopped listening for the rest of the call."""
    async with Sarvam(ids=False) as service:
        async with Rig(stt=service.stt) as r:
            service.rig = r
            await r.finished()
            await r.answered("yes", "yes speaking")
            await service.sockets[0].close(code=1000)
            await asyncio.sleep(1.2)
            await r.line.say("long", "I have already paid this one")
            await r.until(lambda: len(r.said("owner")) == 2, 6)
            assert len(service.sockets) == 2 and r.flow.finish().main_outcome == "already_paid"


async def test_the_call_goes_on_when_the_recogniser_breaks():
    async with Sarvam() as service:
        async with Rig(stt=service.stt) as r:
            service.rig = r
            await r.finished()
            await r.answered("yes", "yes speaking")
            await service.sockets[0].close(code=1011)
            await asyncio.sleep(1.2)
            await r.line.say("long", "I have already paid this one")
            await r.until(lambda: len(r.said("owner")) == 2, 6)


async def test_an_unsure_language_is_not_judged_by_tone():
    async with Sarvam() as service:
        service.confidence = 0.3
        async with Rig(stt=service.stt, ear=Ear(0.0)) as r:
            service.rig = r
            await r.finished()
            await r.answered("yes", "yes speaking")
            await r.line.say("long", "I have already paid this one")
            await r.until(lambda: len(r.said("owner")) == 2)
            assert not r.ear.heard
