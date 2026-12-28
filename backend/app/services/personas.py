"""Made-up owners for the simulator: a dry run exercises the real script, rules and saving, without a phone."""
from __future__ import annotations

import random
from datetime import timedelta

from app.conversation.brain import Brain
from app.db.db import now
from app.conversation.flow import CallFacts, CallFlow, Result

SCRIPTS: dict[str, list[list[str]]] = {
    "kn": [
        ["ಹೌದು, ಹೇಳಿ", "ಜನವರಿ 10 ಒಳಗೆ ಕಟ್ತೀನಿ", "ಇಲ್ಲ, ಅಷ್ಟೇ"],
        ["ಹೌದು ನಾನೇ", "ಈಗ ದುಡ್ಡು ಇಲ್ಲ", "20ನೇ ತಾರೀಖು", "ಸರಿ, ಧನ್ಯವಾದ"],
        ["ಹೌದು", "ಈಗಾಗಲೇ ಕಟ್ಟಿದ್ದೀನಿ", "ನಿನ್ನೆ", "ಇಲ್ಲ"],
        ["ಹೌದು", "ಮೊತ್ತ ತಪ್ಪಾಗಿದೆ, ನಮ್ಮದು ಒಂದೇ ಮಹಡಿ", "ಇಲ್ಲ"],
        ["ರಾಂಗ್ ನಂಬರ್"],
        ["ಹೌದು", "ವೆಬ್‌ಸೈಟ್ ಆಗ್ತಿಲ್ಲ", "ಇಲ್ಲ, ಸಾಕು"],
        ["ಹೌದು", "ಆ ಮನೆ ಮಾರಿದ್ದೇವೆ"],
        ["ಮತ್ತೆ ಕರೆ ಮಾಡಬೇಡಿ"],
        ["ಹೌದು", "next week ಕಟ್ತೀನಿ", "ಗೊತ್ತಿಲ್ಲ", "ಸರಿ"],
    ],
    "hi": [
        ["जी हाँ, बोलिए", "5 जनवरी तक भर दूँगा", "नहीं, बस"],
        ["हाँ", "अभी पैसे नहीं हैं", "पता नहीं", "ठीक है"],
        ["हाँ जी", "मैंने भर दिया है", "10 दिसंबर", "नहीं"],
        ["जी", "बिल नहीं मिला", "नहीं, धन्यवाद"],
        ["अभी मीटिंग में हूँ, कल शाम 5 बजे फ़ोन कीजिए"],
    ],
    "en": [
        ["Yes, speaking", "I will pay by January 8", "No, that's all"],
        ["Yes", "How do I pay?", "I'll pay on Monday", "No thanks"],
        ["Is this a scam?", "Yes, I am the owner", "I will check and pay tomorrow", "No, bye"],
        ["Yes", "The amount is wrong, please check", "No"],
        ["Yes", "I want to talk to an officer"],
    ],
}
NOT_CONNECTED = ("no_answer", "no_answer", "busy", "switched_off")


async def simulate(facts: CallFacts, seed: str) -> tuple[Result, list[dict], int]:
    """Returns result, turns and length in seconds. Same seed, same call."""
    rng = random.Random(seed)
    if rng.random() < 0.3:
        return Result(call_status=rng.choice(NOT_CONNECTED), summary="Simulated: the call did not connect."), [], 0
    brain = Brain(CallFlow(facts))
    clock, start = now(), now()
    turns = []

    def add(who: str, text: str) -> None:
        nonlocal clock
        turns.append({"who": who, "text": text, "at": clock})
        clock += timedelta(seconds=1 + len(text) / 14)

    add("agent", brain.opening())
    for line in rng.choice(SCRIPTS[facts.language]):
        if brain.flow.ended:
            break
        add("owner", line)
        add("agent", await brain.reply(line))
    return brain.flow.finish(), turns, int((clock - start).total_seconds())
