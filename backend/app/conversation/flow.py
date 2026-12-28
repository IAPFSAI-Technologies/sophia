"""The call itself: a small state machine that owns every fact and every outcome.

The language model only chooses an action; this class decides what is said and
what is saved. It therefore cannot reveal dues before the owner confirms, cannot
change an amount, and always ends with exactly one call status.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from app.conversation import spoken
from app.conversation.lines import LINES, WHEN
from app.conversation.understand import asks_for_language, detect_language, is_mixed

CALL_STATUSES = ("completed", "no_answer", "busy", "switched_off", "invalid_number", "dropped", "failed")
OUTCOMES = ("will_pay", "already_paid", "needs_help", "disputes_dues", "refuses", "call_back_later", "not_the_owner", "unclear")
REASONS = ("money", "did_not_know", "bill_not_received", "amount_wrong", "payment_problem", "away", "other")
FLAGS = ("wrong_owner", "wrong_number", "sold_property", "disputed_assessment", "wrong_property_details")
REQUESTS = ("officer_callback", "callback_time", "do_not_call")
LANGUAGES = {"kn": "kannada", "hi": "hindi", "en": "english"}
FAQ_TOPICS = ("how_to_pay", "dues", "scam", "are_you_ai", "who_is_calling", "waiver_or_rules", "other")
MAX_PROMISE_DAYS = 180


@dataclass
class Dues:
    property_id: str
    amount: Decimal
    period: str
    ward: str = ""


@dataclass
class CallFacts:
    owner_name: str
    dues: list[Dues]
    today: date
    language: str = "kn"
    corporation: str = "Bengaluru West City Corporation"
    demo: bool = True
    kind: str = "first"  # first | reminder_before | reminder_after
    promised_date: date | None = None


@dataclass
class Reply:
    text: str
    end: bool = False


@dataclass
class Result:
    call_status: str = "completed"
    main_outcome: str | None = None
    promised_date: date | None = None
    paid_date: date | None = None
    reason: str | None = None
    flags: list[str] = field(default_factory=list)
    requests: list[str] = field(default_factory=list)
    callback_date: date | None = None
    callback_time: str | None = None
    language: str = "kannada"
    summary: str = ""
    owner_words: str | None = None


class CallFlow:
    """Stages: confirm -> intent -> ask_date/ask_paid_date/ask_reason -> wrap_up -> ended."""

    def __init__(self, facts: CallFacts) -> None:
        self.facts = facts
        self.stage = "confirm"
        self.language = facts.language if facts.language in LINES else "kn"
        self.confirmed = False
        self.result = Result()
        self.last_owner_words = ""
        self.last_reply = ""
        self.owner_spoke = False
        self.ended = False
        self._heard: set[str] = set()
        self._used: dict[str, int] = {}
        self._confirm_tries = self._unclear = self._silences = 0
        self._said_channels = False
        self._language_settled = False
        self._other_language: str | None = None

    # --- speaking -----------------------------------------------------------
    def line(self, key: str, **values: str) -> str:
        variants = LINES[self.language][key]
        used = self._used.get(key, 0)
        self._used[key] = used + 1
        text = variants[used % len(variants)].format(**values)
        return text.replace("ತಾರೀಖು ಒಳಗೆ", "ತಾರೀಖಿನೊಳಗೆ")  # Kannada case ending before "within"

    @property
    def _name(self) -> str:
        return spoken.name(self.facts.owner_name, self.language)

    @property
    def _corp(self) -> str:
        return spoken.name(self.facts.corporation, self.language)

    def _say(self, *parts: str, end: bool = False) -> Reply:
        text = " ".join(p.strip() for p in parts if p)
        self.last_reply = text
        if end:
            self.stage, self.ended = "ended", True
        return Reply(text, end)

    def opening(self) -> Reply:
        # The caller cannot know the owner's preferred language before hearing them.
        # Use a short multilingual greeting, then follow the first detected response.
        if self.facts.demo:
            greet = (
                "ನಮಸ್ಕಾರ. नमस्ते. Hello. I’m Sophia, an automated assistant for a property-tax demo. "
                "This is a demo conversation and may be recorded. You can speak in Kannada, Hindi or English."
            )
        else:
            greet = (
                "ನಮಸ್ಕಾರ. नमस्ते. Hello. I’m Sophia, an automated assistant calling about property tax. "
                "This call may be recorded. You can speak in Kannada, Hindi or English."
            )
        return self._say(greet, f"Am I speaking with {self.facts.owner_name}?")

    def _dues_text(self) -> str:
        lang, dues = self.language, self.facts.dues
        if len(dues) == 1:
            d = dues[0]
            return self.line("dues_one", pid=spoken.property_id(d.property_id, lang), period=spoken.period(d.period, lang), amount=spoken.rupees(d.amount, lang))
        parts = [self.line("dues_many", count=spoken.number(len(dues), lang))]
        parts += [self.line("dues_item", pid=spoken.property_id(d.property_id, lang), period=spoken.period(d.period, lang), amount=spoken.rupees(d.amount, lang)) for d in dues]
        parts.append(self.line("dues_total", amount=spoken.rupees(sum(d.amount for d in dues), lang)))
        return " ".join(parts)

    def _after_confirm(self) -> Reply:
        self.stage = "intent"
        question = self.line("ask_intent")
        if self.facts.kind != "first" and self.facts.promised_date:
            question = self.line(self.facts.kind, date=spoken.spoken_date(self.facts.promised_date, self.language))
        return self._say(self._dues_text(), question)

    # --- listening ----------------------------------------------------------
    def heard(self, text: str, stt_language: str | None = None) -> None:
        """Call once per owner turn, before any action."""
        self.owner_spoke = True
        self._silences = 0
        self.last_owner_words = text.strip()
        self._follow_language(text, stt_language)
        self._heard.add(self.language)
        if is_mixed(text):
            self._heard.add("mixed")

    def _follow_language(self, text: str, stt_language: str | None) -> None:
        """Follow the owner's language at once at the start or on a full sentence, but not on one misheard word."""
        found = detect_language(text, self.language, stt_language)
        if found == self.language or not self._language_settled or len(text.split()) >= 3 or found == self._other_language or asks_for_language(text):
            self.language, self._other_language = found, None
        else:
            self._other_language = found  # a second time in a row and it is believed
        self._language_settled = True

    # --- undoing and reopening a turn ------------------------------------------
    def checkpoint(self) -> dict:
        return copy.deepcopy({k: v for k, v in vars(self).items() if k != "facts"})

    def restore(self, point: dict) -> None:
        vars(self).update(copy.deepcopy(point))

    def reopen(self) -> bool:
        """The owner spoke over our goodbye: keep what is saved and listen. Never after "do not call"."""
        if not self.ended or self.result.call_status != "completed" or "do_not_call" in self.result.requests:
            return False
        self.ended, self.stage = False, "wrap_up" if self.confirmed else "confirm"
        return True

    def act(self, action: str, args: dict | None = None) -> Reply:
        """Run one action by name. Unknown or malformed input becomes a polite clarification."""
        if self.ended:
            return Reply("", True)
        handler = getattr(self, f"_do_{action}", None)
        if handler is None:
            return self.unclear()
        args = {k: v for k, v in (args or {}).items() if v not in (None, "", "null", "none", "unknown")}
        self._unclear = 0
        if not self.confirmed and action in ("will_pay", "cannot_pay_now", "refuses", "dispute", "needs_help"):
            return self._say(self.line("need_person_first", name=self._name))
        return handler(args)

    def unclear(self) -> Reply:
        self._unclear += 1
        if self._unclear >= 3:
            self._set(outcome=self.result.main_outcome or "unclear")
            self._request("officer_callback")
            return self._say(self.line("give_up"), end=True)
        if not self.confirmed and self.stage == "confirm":
            return self._say(self.line("ask_person_again", name=self._name))
        return self._say(self.line("clarify"))

    def go_on(self) -> Reply:
        """The owner only said "wait" or "one minute": give them the floor. Not a misunderstanding."""
        previous = self.last_reply
        reply = self._say(self.line("go_on"))
        self.last_reply = previous
        return reply

    def silence(self) -> Reply:
        """Two prompts, then end. No dues are ever mentioned here."""
        self._silences += 1
        if self._silences <= 2:
            previous = self.last_reply
            reply = self._say(self.line(f"silence_{self._silences}"))
            self.last_reply = previous
            return reply
        return self._say(self.line("silence_end"), end=True)

    def voicemail(self) -> None:
        self.result = Result(call_status="no_answer", summary="Voicemail or operator message. Nothing was said about dues.")
        self.stage, self.ended = "ended", True

    # --- saving -------------------------------------------------------------
    def _set(self, *, outcome: str, reason: str | None = None) -> None:
        self.result.main_outcome = outcome
        if reason in REASONS:
            self.result.reason = reason
        if outcome != "will_pay":
            self.result.promised_date = None

    def _flag(self, flag: str) -> None:
        if flag not in self.result.flags:
            self.result.flags.append(flag)

    def _request(self, request: str) -> None:
        if request not in self.result.requests:
            self.result.requests.append(request)

    def _wrap_up(self, *parts: str, channels: bool = False) -> Reply:
        self.stage = "wrap_up"
        extra = ""
        if channels and not self._said_channels:
            self._said_channels, extra = True, self.line("channels")
        return self._say(*parts, extra, self.line("anything_else"))

    def _date(self, args: dict, *, past: bool = False) -> date | None:
        try:
            value = date.fromisoformat(str(args.get("date", ""))[:10])
        except ValueError:
            return None
        today = self.facts.today
        if past:
            return value if today - timedelta(days=730) <= value <= today else None
        return value if today <= value <= today + timedelta(days=MAX_PROMISE_DAYS) else None

    # --- actions (names shared with the language model's tools) ---------------
    def _do_confirm_person(self, args: dict) -> Reply:
        answer = args.get("answer")
        if self.confirmed:
            return self._say(self.line("go_on"))
        if answer == "yes":
            self.confirmed = True
            return self._after_confirm()
        if answer in ("someone_else", "no"):
            self.stage = "ask_time"
            self._set(outcome="not_the_owner")
            return self._say(self.line("ask_good_time"))
        self._confirm_tries += 1
        if self._confirm_tries >= 3:
            self._set(outcome="unclear")
            return self._say(self.line("callback_later"), end=True)
        return self._say(self.line("ask_person_again", name=self._name))

    def _do_will_pay(self, args: dict) -> Reply:
        self._set(outcome="will_pay", reason=args.get("reason"))
        when = self._date(args)
        if when:
            self.result.promised_date = when
            return self._wrap_up(self.line("will_pay", date=spoken.spoken_date(when, self.language)), channels=True)
        if self.stage != "ask_date":
            self.stage = "ask_date"
            return self._say(self.line("ask_date"))
        return self._wrap_up(self.line("will_pay_no_date"), channels=True)

    def _do_no_date(self, args: dict) -> Reply:
        """Asked for a day and got "don't know". Local rules only, not a model tool."""
        return self._do_will_pay({}) if self.result.main_outcome == "will_pay" else self._do_cannot_pay_now({})

    def _do_cannot_pay_now(self, args: dict) -> Reply:
        reason = args.get("reason")
        if reason in ("bill_not_received", "payment_problem"):
            return self._do_needs_help(args)
        if self.stage in ("ask_date", "ask_reason"):
            self._set(outcome="needs_help", reason=reason or self.result.reason or "other")
            self._request("officer_callback")
            return self._wrap_up(self.line("noted_unable"))
        if reason:
            self._set(outcome="unclear", reason=reason)
            self.stage = "ask_date"
            return self._say(self.line("empathy_money" if reason == "money" else "empathy_other"))
        self._set(outcome="unclear")
        self.stage = "ask_reason"
        return self._say(self.line("ask_reason"))

    def _do_already_paid(self, args: dict) -> Reply:
        self._set(outcome="already_paid")
        self.result.paid_date = self._date(args, past=True) or self.result.paid_date
        if not self.result.paid_date and self.stage != "ask_paid_date":
            self.stage = "ask_paid_date"
            return self._say(self.line("already_paid_ask"))
        return self._wrap_up(self.line("already_paid"))

    def _do_needs_help(self, args: dict) -> Reply:
        self._set(outcome="needs_help", reason=args.get("reason", "other"))
        self._request("officer_callback")
        return self._wrap_up(self.line("needs_help"))

    def _do_dispute(self, args: dict) -> Reply:
        details = args.get("kind") == "property_details"
        self._set(outcome="disputes_dues", reason=None if details else "amount_wrong")
        self._flag("wrong_property_details" if details else "disputed_assessment")
        self._request("officer_callback")
        self.result.owner_words = self.last_owner_words
        return self._wrap_up(self.line("dispute"))

    def _do_refuses(self, args: dict) -> Reply:
        self._set(outcome="refuses", reason=args.get("reason"))
        self.result.owner_words = self.last_owner_words
        return self._say(self.line("refuses"), end=True)

    def _do_not_the_owner(self, args: dict) -> Reply:
        kind = args.get("kind") if args.get("kind") in ("wrong_number", "sold_property", "wrong_owner") else "wrong_owner"
        self._set(outcome="not_the_owner")
        self._flag(kind)
        self.result.owner_words = self.last_owner_words
        return self._say(self.line(kind), end=True)

    def _do_call_back_later(self, args: dict) -> Reply:
        if self.stage != "ask_time":  # keep not_the_owner when someone else answered
            self._set(outcome="call_back_later")
        self._request("callback_time")
        when, clock = self._date(args), args.get("time")
        try:
            hour, minute = (int(x) for x in str(clock).split(":")[:2])
            if not (0 <= hour <= 23 and 0 <= minute <= 59):
                raise ValueError
        except ValueError:
            hour = minute = -1
        self.result.callback_date = when
        if hour >= 0:
            self.result.callback_time = f"{hour:02d}:{minute:02d}"
        if when and hour >= 0:
            text = WHEN[self.language].format(date=spoken.spoken_date(when, self.language), time=spoken.spoken_time(hour, minute, self.language))
            return self._say(self.line("callback_at", when=text), end=True)
        return self._say(self.line("callback_later"), end=True)

    def _do_do_not_call(self, args: dict) -> Reply:
        self._request("do_not_call")
        if not self.result.main_outcome:
            self._set(outcome="refuses")
        return self._say(self.line("dnc"), end=True)

    def _do_request_officer(self, args: dict) -> Reply:
        self._request("officer_callback")
        if self.result.main_outcome in (None, "unclear"):
            self._set(outcome="needs_help", reason=self.result.reason or "other")
        self.result.owner_words = self.result.owner_words or self.last_owner_words
        return self._say(self.line("officer_angry" if args.get("why") == "angry" else "officer_human"), end=True)

    def _do_answer_question(self, args: dict) -> Reply:
        topic = args.get("topic") if args.get("topic") in FAQ_TOPICS else "other"
        if not self.confirmed:
            # Public answers only. Anything about dues waits for the owner.
            if topic in ("scam", "are_you_ai", "who_is_calling"):
                return self._say(self.line(f"faq_{topic}", **({"corp": self._corp} if topic == "who_is_calling" else {})), self.line("ask_person_again", name=self._name))
            return self._say(self.line("need_person_first", name=self._name))
        if topic == "dues":
            return self._say(self._dues_text(), self._question())
        if topic == "how_to_pay":
            self._said_channels = True
            return self._say(self.line("channels"), self._question())
        if topic == "who_is_calling":
            return self._say(self.line("faq_who_is_calling", corp=self._corp), self._question())
        if topic in ("waiver_or_rules", "other"):
            self._request("officer_callback")
        return self._say(self.line(f"faq_{topic}"), self._question())

    def _question(self) -> str:
        """Bring the call back to where it was after a side question."""
        return {"intent": lambda: self.line("ask_intent"), "ask_date": lambda: self.line("ask_date"), "ask_reason": lambda: self.line("ask_reason"),
                "ask_paid_date": lambda: self.line("already_paid_ask")}.get(self.stage, lambda: self.line("anything_else"))()

    def _do_repeat(self, args: dict) -> Reply:
        if self.stage == "confirm":
            return self.opening()
        if self.stage == "intent":
            return self._after_confirm()  # re-rendered, so it follows a language switch
        return self._say(self.last_reply)

    def _do_end_call(self, args: dict) -> Reply:
        if not self.result.main_outcome:
            self._set(outcome="unclear")
        if self.stage == "ask_time":
            return self._say(self.line("callback_later"), end=True)
        return self._say(self.line("bye"), end=True)

    # --- finishing ------------------------------------------------------------
    def finish(self) -> Result:
        """Close the books, whether the call ended politely or the line dropped."""
        r = self.result
        if r.call_status != "completed":
            return r
        if not self.owner_spoke:
            return Result(call_status="no_answer", summary="Answered but nobody spoke. Nothing was said about dues.")
        if not self.ended and self.stage != "wrap_up":
            r.call_status = "dropped"
        if not r.main_outcome:
            r.main_outcome = "unclear"
        spoken_languages = self._heard - {"mixed"}
        r.language = "mixed" if "mixed" in self._heard or len(spoken_languages) > 1 else LANGUAGES[next(iter(spoken_languages), self.language)]
        r.summary = self._summary()
        return r

    def _summary(self) -> str:
        r = self.result
        first = {
            "will_pay": f"Owner says they will pay by {r.promised_date:%d %b %Y}." if r.promised_date else "Owner says they will pay, but gave no date.",
            "already_paid": f"Owner says the tax is already paid{f' (about {r.paid_date:%d %b %Y})' if r.paid_date else ''}. Check the payment record.",
            "needs_help": "Owner needs help from a revenue officer.",
            "disputes_dues": "Owner disputes the property details." if "wrong_property_details" in r.flags else "Owner disputes the assessment.",
            "refuses": "Owner refused to pay or to continue.",
            "call_back_later": "Owner asked to be called at another time.",
            "not_the_owner": {"wrong_number": "Wrong number for this owner.", "sold_property": "Property has been sold.", "wrong_owner": "Person says the property is not theirs."}.get(next(iter(r.flags), ""), "Someone other than the owner answered. No dues were shared."),
            "unclear": "The owner's intent was not clear.",
        }[r.main_outcome or "unclear"]
        second = []
        if r.reason:
            second.append(f"Reason: {r.reason.replace('_', ' ')}.")
        if "officer_callback" in r.requests:
            second.append("Officer call-back requested.")
        if "callback_time" in r.requests:
            when = " ".join(x for x in (f"{r.callback_date:%d %b %Y}" if r.callback_date else "", r.callback_time or "") if x)
            second.append(f"Call back: {when or 'no time given'}.")
        if "do_not_call" in r.requests:
            second.append("Asked not to be called again; number blocked.")
        if r.call_status == "dropped":
            second.append("The call dropped before it finished.")
        return first + ("\n" + " ".join(second) if second else "")
