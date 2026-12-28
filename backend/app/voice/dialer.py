"""Campaign worker:  python -m app.dialer

Picks owners who may be called now and starts the calls. DIALER=simulate plays
made-up owners; DIALER=livekit sends the voice agent to ring a real phone.
Safe to run more than one: numbers are locked in the database.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import timedelta

from app.core.config import config
from app.db.db import Call, now, session
from app.services.personas import simulate
from app.services.service import apply_retention, claim_next, facts_for, finish_call, release_stuck_calls

log = logging.getLogger("dialer")
AGENT_NAME = "property-tax-agent"


async def dispatch_agent(call_id: str) -> None:
    """Ask LiveKit to put the voice agent in a fresh room; the agent then dials."""
    from livekit import api
    async with api.LiveKitAPI(config().livekit_url, config().livekit_api_key, config().livekit_api_secret) as lk:
        await lk.agent_dispatch.create_dispatch(api.CreateAgentDispatchRequest(agent_name=AGENT_NAME, room=f"call-{call_id}", metadata=json.dumps({"call_id": call_id})))


async def run_simulated(call_id: str) -> None:
    with session() as s:
        call = s.get(Call, call_id)
        assert call
        facts, seed = facts_for(s, call), f"{call.owner_key}:{call.phone_hash}:{call.attempt}:{call.kind}"
    result, turns, seconds = await simulate(facts, seed)
    with session() as s:
        call = s.get(Call, call_id)
        assert call
        if seconds:
            call.answered_at = call.started_at
        finish_call(s, call_id, result, turns, ended_at=call.started_at + timedelta(seconds=seconds))


async def tick() -> int:
    """Start every call that is allowed right now. Returns how many."""
    channel = "phone" if config().dialer == "livekit" else "simulated"
    started = 0
    while True:
        with session() as s:
            call = claim_next(s, channel)
            call_id = call.id if call else None
        if call_id is None:
            return started
        started += 1
        try:
            await (run_simulated if channel == "simulated" else dispatch_agent)(call_id)
        except Exception as exc:
            log.error("call %s could not start: %s", call_id, type(exc).__name__)
            from app.conversation.flow import Result
            with session() as s:
                finish_call(s, call_id, Result(call_status="failed", summary="The call could not be started. A technical fault, not the owner."), [])
        await asyncio.sleep(0.3 if channel == "phone" else 0)


async def main() -> None:
    if config().dialer == "livekit" and not config().phone_ready:
        raise SystemExit("DIALER=livekit needs LIVEKIT_*, SARVAM_API_KEY, SIP_TRUNK_ID and SIP_CALLER_ID in .env")
    log.info("dialer started (%s)", config().dialer)
    last_cleanup = now() - timedelta(days=1)
    while True:
        try:
            if now() - last_cleanup > timedelta(hours=1):
                with session() as s:
                    apply_retention(s)
                last_cleanup = now()
            with session() as s:
                release_stuck_calls(s)
            await tick()
        except Exception:
            log.exception("dialer round failed; trying again")
        await asyncio.sleep(3)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    asyncio.run(main())
