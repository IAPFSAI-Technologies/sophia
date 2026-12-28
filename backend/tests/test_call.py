import asyncio
from datetime import date
from decimal import Decimal

import pytest

from app.conversation import spoken
from app.conversation.brain import TOOLS, Brain, allowed_free_text, instructions
from app.conversation.flow import CallFacts, CallFlow, Dues
from app.conversation.lines import LINES
from app.conversation.understand import detect_language, parse_date, parse_time

TODAY = date(2026, 12, 23)  # a Wednesday


def brain(lang="kn", dues=None, **kw):
    facts = CallFacts("Ramesh Kumar", dues or [Dues("BW-104-2231", Decimal("12450"), "2026-27", "Rajajinagar")], TODAY, lang, **kw)
    b = Brain(CallFlow(facts))
    b.opening()
    return b


def talk(b, *turns):
    return [asyncio.run(b.reply(t)) for t in turns]


# --- numbers ---------------------------------------------------------------
def test_amounts_in_words():
    assert spoken.rupees(12450, "kn") == "ಹನ್ನೆರಡು ಸಾವಿರದ ನಾನೂರ ಐವತ್ತು ರೂಪಾಯಿ"
    assert spoken.rupees(12450, "hi") == "बारह हज़ार चार सौ पचास रुपये"
    assert spoken.rupees(12450, "en") == "twelve thousand four hundred and fifty rupees"
    assert spoken.rupees("125000.50", "en") == "one lakh twenty-five thousand rupees and fifty paise"
    assert spoken.number(21, "kn") == "ಇಪ್ಪತ್ತೊಂದು"
    assert spoken.number(238, "kn") == "ಇನ್ನೂರ ಮೂವತ್ತೆಂಟು"


def test_word_tables_complete_and_unique():
    assert len(spoken.HI) == 100 and len(set(spoken.HI)) == 100
    for lang in ("kn", "hi", "en"):
        words = [spoken.number(n, lang) for n in range(2000)]
        assert len(set(words)) == 2000
        assert not any(c.isdigit() for w in words for c in w)


def test_dates_and_ids_in_words():
    assert spoken.spoken_date(date(2027, 1, 15), "kn") == "ಜನವರಿ ಹದಿನೈದನೇ ತಾರೀಖು"
    assert spoken.spoken_date(date(2027, 1, 23), "en") == "the twenty-third of January"
    assert spoken.property_id("BW-104", "en") == "B W, one zero four"
    assert spoken.period("2026-27", "en") == "twenty twenty-six twenty-seven"


# --- understanding ---------------------------------------------------------
@pytest.mark.parametrize("text,want", [
    ("January 15", date(2027, 1, 15)), ("15 ಜನವರಿ ಒಳಗೆ ಕಟ್ತೀನಿ", date(2027, 1, 15)), ("naale kattini", date(2026, 12, 24)),
    ("कल भर दूँगा", date(2026, 12, 24)), ("next week kodtini", None), ("ಮುಂದಿನ ವಾರ", None), ("on Monday", date(2026, 12, 28)),
    ("5th ge", date(2027, 1, 5)), ("in 10 days", date(2027, 1, 2)), ("दस जनवरी तक", date(2027, 1, 10)), ("ಜನವರಿ ಹದಿನೈದಕ್ಕೆ", date(2027, 1, 15)),
    ("28/12", date(2026, 12, 28)), ("I may pay", None), ("ನಾಡಿದ್ದು", date(2026, 12, 25)),
])
def test_dates(text, want):
    assert parse_date(text, TODAY) == want


def test_time():
    assert parse_time("evening 6 o'clock") == (18, 0)
    assert parse_time("ಸಂಜೆ 5 ಗಂಟೆಗೆ") == (17, 0)
    assert parse_time("सुबह 11 बजे") == (11, 0)


def test_language_switch_and_stay():
    assert detect_language("मैं हिंदी में बात करूँगा", "kn") == "hi"
    assert detect_language("ok", "kn") == "kn"
    assert detect_language("yes yes", "hi") == "hi"
    assert detect_language("Please tell me in English", "kn") == "en"
    assert detect_language("naanu naale pay madtini", "en") == "kn"


# --- the call ---------------------------------------------------------------
def test_every_line_exists_in_every_language():
    keys = {lang: set(LINES[lang]) for lang in LINES}
    assert keys["kn"] == keys["hi"] == keys["en"]


def test_opening_discloses_and_hides_dues():
    for lang in ("kn", "hi", "en"):
        text = brain(lang).flow.last_reply
        assert text.startswith(("ನಮಸ್ಕಾರ", "Namaskara"))
        assert spoken.rupees(12450, lang) not in text
    assert "demo" in brain("en").flow.last_reply and "automated" in brain("en").flow.last_reply and "recorded" in brain("en").flow.last_reply


def test_kannada_happy_path():
    b = brain()
    said = talk(b, "ಹೌದು, ನಾನೇ", "ಜನವರಿ 15 ಒಳಗೆ ಕಟ್ತೀನಿ", "ಇಲ್ಲ, ಅಷ್ಟೇ")
    assert "ಹನ್ನೆರಡು ಸಾವಿರದ ನಾನೂರ ಐವತ್ತು ರೂಪಾಯಿ" in said[0]
    assert "ಜನವರಿ ಹದಿನೈದನೇ" in said[1]
    r = b.flow.finish()
    assert (r.call_status, r.main_outcome, r.promised_date, r.language) == ("completed", "will_pay", date(2027, 1, 15), "kannada")


def test_dues_never_revealed_before_confirmation():
    for turn in ("how much is it?", "ಎಷ್ಟು ಬಾಕಿ?", "कितना टैक्स है?", "I will pay tomorrow", "amount is wrong"):
        b = brain("en")
        said = talk(b, turn)[0]
        for lang in ("kn", "hi", "en"):
            assert spoken.rupees(12450, lang) not in said


def test_someone_else_gets_no_dues():
    b = brain("en")
    said = talk(b, "He is not at home, I am his son", "call tomorrow evening 6 o'clock")
    assert "twelve thousand" not in " ".join(said)
    r = b.flow.finish()
    assert r.main_outcome == "not_the_owner" and r.callback_date == date(2026, 12, 24) and r.callback_time == "18:00"


def test_vague_date_asked_once_then_blank():
    b = brain()
    said = talk(b, "haudu", "next week kodtini", "gottilla")
    assert said[1] in LINES["kn"]["ask_date"]
    r = b.flow.finish()
    assert r.main_outcome == "will_pay" and r.promised_date is None and r.call_status == "completed"


def test_no_money_then_no_date_goes_to_officer():
    b = brain("hi"); talk(b, "जी हाँ", "अभी पैसे नहीं हैं", "पता नहीं", "नहीं")
    r = b.flow.finish()
    assert (r.main_outcome, r.reason, r.requests) == ("needs_help", "money", ["officer_callback"])


def test_already_paid():
    b = brain("en")
    talk(b, "yes speaking", "I already paid", "10th December", "no")
    r = b.flow.finish()
    assert r.main_outcome == "already_paid" and r.paid_date == date(2026, 12, 10)


def test_do_not_call_any_stage_any_language():
    for text in ("don't call me again", "ಮತ್ತೆ ಕರೆ ಮಾಡಬೇಡಿ", "मुझे फ़ोन मत करो", "phone mat karo"):
        b = brain()
        talk(b, text)
        assert b.flow.ended and "do_not_call" in b.flow.finish().requests


def test_scam_angry_human_sold_wrong_number_dispute():
    b = brain("en"); said = talk(b, "is this a scam?")
    assert "official website" in said[0] and not b.flow.ended
    b = brain("en"); said = talk(b, "yes", "this is nonsense, stop harassing me")
    assert said[1].count("sorry") == 1 and "officer_callback" in b.flow.finish().requests and b.flow.ended
    b = brain("hi"); talk(b, "जी हाँ", "अधिकारी से बात कराओ")
    assert "officer_callback" in b.flow.finish().requests
    b = brain(); talk(b, "ಹೌದು", "ಆ ಮನೆ ಮಾರಿದ್ದೇವೆ")
    assert b.flow.finish().flags == ["sold_property"]
    b = brain("en"); talk(b, "wrong number")
    assert b.flow.finish().flags == ["wrong_number"]
    b = brain("en"); talk(b, "yes", "the amount is wrong, I have only one floor", "no thanks")
    r = b.flow.finish()
    assert r.flags == ["disputed_assessment"] and "one floor" in r.owner_words and r.reason == "amount_wrong"


def test_silence_ends_after_two_prompts_without_dues():
    b = brain()
    said = [b.flow.silence() for _ in range(3)]
    assert [s.end for s in said] == [False, False, True]
    assert b.flow.finish().call_status == "no_answer"


def test_switch_language_within_one_turn():
    b = brain()
    said = talk(b, "ಹೌದು", "हिंदी में बोलिए, कितना है?")
    assert "बारह हज़ार चार सौ पचास रुपये" in said[1]
    talk(b, "ok, January 5", "bas")
    r = b.flow.finish()
    assert r.language == "mixed" and r.promised_date == date(2027, 1, 5)


def test_many_properties_in_one_call():
    b = brain("en", [Dues("BW-1", Decimal(1000), "2026-27"), Dues("BW-2", Decimal(2500), "2025-26")])
    said = talk(b, "yes")[0]
    assert "two properties" in said and "three thousand five hundred rupees in total" in said


def test_drop_mid_call():
    b = brain("en"); talk(b, "yes")
    r = b.flow.finish()
    assert r.call_status == "dropped" and r.main_outcome == "unclear"


# --- the model's leash --------------------------------------------------------
class FakeStream:
    def __init__(self, chunks): self.chunks = chunks
    async def __aenter__(self): return self
    async def __aexit__(self, *a): ...
    def __aiter__(self): return self._go()
    async def _go(self):
        for c in self.chunks:
            if isinstance(c, float): await asyncio.sleep(c)
            else: yield c


class FakeModel:
    def __init__(self, *chunks): self.chunks = chunks
    def chat(self, **kw): return FakeStream(self.chunks)


def chunk(text=None, tool=None, args="{}"):
    from livekit.agents import llm
    calls = [llm.FunctionToolCall(name=tool, arguments=args, call_id="1")] if tool else []
    return llm.ChatChunk(id="x", delta=llm.ChoiceDelta(role="assistant", content=text, tool_calls=calls))


def with_model(*chunks, lang="en"):
    b = brain(lang); talk(b, "yes")
    b.model, b.timeout = FakeModel(*chunks), 0.3
    return b


ODD = "well my brother-in-law handles these papers you see"


def test_model_tool_is_used():
    b = with_model(chunk(tool="will_pay", args='{"date": "2027-01-20"}'))
    assert "twentieth of January" in talk(b, ODD)[0]


def test_model_cannot_invent_facts():
    for bad in ("You owe 9000 rupees.", "You will get a discount.", "Pay at www.fake.com", "I am a real person."):
        b = with_model(chunk(bad))
        assert bad not in talk(b, ODD)[0]
    assert not allowed_free_text("ನೀವು ಐದು ಸಾವಿರ ಕಟ್ಟಬೇಕು", "kn")
    b = with_model(chunk(tool="will_pay", args='{"date": "2031-01-01"}'))
    talk(b, ODD)
    assert b.flow.result.promised_date is None


def test_model_is_never_told_the_dues():
    text = instructions(brain("en").flow)
    assert "12450" not in text and "12,450" not in text and "BW-104" not in text


def test_slow_model_falls_back():
    b = with_model(1.0, chunk("late"))
    assert talk(b, ODD)[0] in LINES["en"]["clarify"]


def test_every_tool_has_an_action():
    for tool in TOOLS:
        assert hasattr(CallFlow, f"_do_{tool.info.name}")
