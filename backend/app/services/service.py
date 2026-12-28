"""Business rules: dues upload, campaigns, checks before every dial, saving a call, retention."""
from __future__ import annotations

import csv
import io
import statistics
from collections import Counter
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import config
from app.db.db import ActiveLine, Call, CallDues, Campaign, DoNotCall, Dues, Target, Turn, Ward, WorkItem, audit, now, settings
from app.conversation.flow import CallFacts, Result
from app.conversation.flow import Dues as SpokenDues
from app.core.security import normalise_phone, phone_hash

IST = ZoneInfo("Asia/Kolkata")
LANGUAGE_CODES = {"kannada": "kn", "kn": "kn", "hindi": "hi", "hi": "hi", "english": "en", "en": "en", "": "kn"}
REQUIRED = ["property_id", "owner_name", "phone", "amount_due", "period", "ward"]
OPTIONAL = ["preferred_language", "last_payment_date"]
RETRY = {"no_answer", "busy", "switched_off", "dropped", "failed"}


def today() -> date:
    return now().astimezone(IST).date()


# --- dues in -----------------------------------------------------------------
def import_dues(s: Session, raw: bytes, who: str) -> dict[str, Any]:
    """Every row ends in exactly one bucket: new, updated, unchanged or rejected with a reason."""
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
        reader.fieldnames = [(h or "").strip().lower().replace(" ", "_") for h in reader.fieldnames or []]
        rows = list(reader)
    except (UnicodeDecodeError, csv.Error):
        raise ValueError("This is not a readable CSV file. Save it as CSV UTF-8 and try again.") from None
    if missing := [c for c in REQUIRED if c not in reader.fieldnames]:
        raise ValueError(f"Missing columns: {', '.join(missing)}")
    counts: Counter[str] = Counter()
    rejected: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    known = {w.name.lower(): w.name for w in s.scalars(select(Ward))}
    for line, row in enumerate(rows, start=2):
        values = {k: (row.get(k) or "").strip() for k in REQUIRED + OPTIONAL}
        parsed, problem = _parse_row(values)
        key = (values["property_id"], values["period"])
        if not problem and key in seen:
            problem = "Same property and period appears twice in this file"
        existing = None if problem else s.scalar(select(Dues).where(Dues.property_id == key[0], Dues.period == key[1]))
        if not problem and existing is None and parsed["amount"] == 0:
            problem = "Nothing is due on this row"
        if problem:
            counts["rejected"] += 1
            rejected.append({"row": line, "property_id": values["property_id"], "reason": problem})
            continue
        seen.add(key)
        ward = known.get(parsed["ward"].lower())
        if ward is None:
            ward = known[parsed["ward"].lower()] = parsed["ward"]
            s.add(Ward(name=ward))
            s.flush()
        parsed["ward"] = ward
        if existing is None:
            s.add(Dues(property_id=key[0], period=key[1], **parsed))
            counts["new"] += 1
        else:
            counts["updated" if _refresh(existing, parsed) else "unchanged"] += 1
    s.flush()
    report = {"rows": len(rows), **{k: counts[k] for k in ("new", "updated", "unchanged", "rejected")}, "rejections": rejected}
    audit(s, who, "dues_uploaded", **{k: v for k, v in report.items() if k != "rejections"})
    return report


def _parse_row(v: dict[str, str]) -> tuple[dict[str, Any], str | None]:
    if empty := [c for c in REQUIRED if not v[c]]:
        return {}, f"Missing {', '.join(empty)}"
    phone = normalise_phone(v["phone"])
    if not phone:
        return {}, "Phone is not a valid Indian mobile number"
    try:
        amount = Decimal(v["amount_due"].replace(",", "").replace("₹", "").strip()).quantize(Decimal("0.01"))
        if not Decimal(0) <= amount < Decimal(10) ** 11:
            raise InvalidOperation
    except InvalidOperation:
        return {}, "Amount is not a valid number"
    language = LANGUAGE_CODES.get(v["preferred_language"].lower())
    if language is None:
        return {}, "Preferred language must be Kannada, Hindi or English"
    paid = None
    if v["last_payment_date"]:
        for pattern in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y"):
            try:
                paid = datetime.strptime(v["last_payment_date"], pattern).date()
                break
            except ValueError:
                continue
        if paid is None:
            return {}, "Last payment date must look like 2026-12-31 or 31/12/2026"
    for column, limit in (("property_id", 60), ("owner_name", 160), ("period", 20), ("ward", 80)):
        if len(v[column]) > limit:
            return {}, f"{column} is too long"
    return {"owner_name": v["owner_name"], "owner_key": " ".join(v["owner_name"].lower().split()), "phone": phone, "phone_hash": phone_hash(phone),
            "phone_last4": phone[-4:], "amount": amount, "ward": v["ward"], "language": language, "last_payment_date": paid}, None


def _refresh(d: Dues, new: dict[str, Any]) -> bool:
    newer_payment = new["last_payment_date"] and (not d.last_payment_date or new["last_payment_date"] > d.last_payment_date)
    if new["amount"] < d.amount and (newer_payment or new["amount"] == 0):
        d.paid_amount += d.amount - new["amount"]
        d.paid_on = new["last_payment_date"] or today()
    if new["last_payment_date"] is None:
        new = {**new, "last_payment_date": d.last_payment_date}
    changed = any(getattr(d, k) != v for k, v in new.items())
    if changed:
        for k, v in new.items():
            setattr(d, k, v)
        d.updated_at = now()
    return changed


# --- campaigns -----------------------------------------------------------------
def start_campaign(s: Session, c: Campaign, who: str) -> None:
    """Build the call list once per owner and number. Starting again adds only new owners."""
    query = select(Dues.phone_hash, Dues.owner_key).join(Ward, Ward.name == Dues.ward).where(Dues.amount > 0, Ward.control.is_(False))
    f = c.filters
    if f.get("wards"):
        query = query.where(Dues.ward.in_(f["wards"]))
    if f.get("period"):
        query = query.where(Dues.period == f["period"])
    if f.get("min_amount"):
        query = query.where(Dues.amount >= Decimal(str(f["min_amount"])))
    if f.get("max_amount"):
        query = query.where(Dues.amount <= Decimal(str(f["max_amount"])))
    have = {tuple(r) for r in s.execute(select(Target.phone_hash, Target.owner_key).where(Target.campaign_id == c.id, Target.kind == "first"))}
    for owner in {tuple(r) for r in s.execute(query)} - have:
        s.add(Target(campaign_id=c.id, phone_hash=owner[0], owner_key=owner[1]))
    c.status = "running"
    s.flush()
    audit(s, who, "campaign_started", f"campaign:{c.id}")


def owner_dues(s: Session, phone_h: str, owner_key: str, filters: dict | None = None) -> list[Dues]:
    query = select(Dues).join(Ward, Ward.name == Dues.ward).where(Dues.phone_hash == phone_h, Dues.owner_key == owner_key, Dues.amount > 0, Ward.control.is_(False)).order_by(Dues.id)
    if filters and filters.get("period"):
        query = query.where(Dues.period == filters["period"])
    if filters and filters.get("wards"):
        query = query.where(Dues.ward.in_(filters["wards"]))
    return list(s.scalars(query))


def _clock(value: str) -> time:
    return time.fromisoformat(value)


def window_open(rules: dict, at: datetime) -> bool:
    if rules.get("test"):  # reason_not_to_dial keeps these to consented numbers
        return True
    local = at.astimezone(IST)
    if local.weekday() == 6 and not rules["call_on_sundays"] or local.date().isoformat() in rules["holidays"]:
        return False
    return _clock(rules["window_start"]) <= local.time() < _clock(rules["window_end"])


def next_slot(rules: dict, wanted: datetime) -> datetime:
    """The first allowed moment at or after the wanted one."""
    local = wanted.astimezone(IST)
    start, end = _clock(rules["window_start"]), _clock(rules["window_end"])
    for _ in range(60):
        if window_open(rules, local):
            return local
        if local.time() >= end or not window_open(rules, datetime.combine(local.date(), start, IST)):
            local = datetime.combine(local.date() + timedelta(days=1), start, IST)
        else:
            local = datetime.combine(local.date(), start, IST)
    raise ValueError("No calling day in the next 60 days: check the holiday list")


def retry_at(rules: dict, attempts: int) -> datetime:
    """Another day and another time of day: middle, then late, then early in the window."""
    start, end = _clock(rules["window_start"]), _clock(rules["window_end"])
    minutes = (end.hour - start.hour) * 60 + end.minute - start.minute
    share = (0.5, 0.85, 0.1)[(attempts - 1) % 3]
    day = today() + timedelta(days=rules["retry_gap_days"] * attempts)
    return next_slot(rules, datetime.combine(day, start, IST) + timedelta(minutes=int(minutes * share)))


def reason_not_to_dial(s: Session, t: Target, dues: list[Dues], at: datetime, *, real_phone: bool) -> tuple[str, bool] | None:
    """Checked before every dial. Returns (reason, permanent), or None when the call may go."""
    rules = t.campaign.rules
    if s.get(DoNotCall, t.phone_hash):
        return "do not call", True
    if not dues:
        return "nothing due any more", True
    if s.scalar(select(Call.id).join(CallDues).where(CallDues.dues_id.in_([d.id for d in dues]), Call.phone_hash == t.phone_hash, Call.main_outcome == "already_paid", Call.channel != "text").limit(1)):
        return "says already paid, being checked", True
    if t.attempts >= rules["max_attempts" if t.kind == "first" else "reminder_attempts"]:
        return "attempt limit reached", True
    if real_phone and (config().demo_mode or rules.get("test")) and dues[0].phone not in config().consented:
        return f"{'demo' if config().demo_mode else 'test'}: number has not consented", True
    if t.campaign.status != "running":
        return "campaign is not running", False
    if not window_open(rules, at):
        return "outside calling hours", False
    if s.get(ActiveLine, t.phone_hash):
        return "number is on another call", False
    return None


def claim_next(s: Session, channel: str, at: datetime | None = None) -> Call | None:
    """Pick the next owner who may be called and lock the number."""
    at = at or now()
    for c in s.scalars(select(Campaign).where(Campaign.status == "running").order_by(Campaign.id)):
        if not window_open(c.rules, at):
            continue
        busy = s.scalar(select(func.count()).select_from(Target).where(Target.campaign_id == c.id, Target.status == "dialling")) or 0
        if busy >= c.rules["calls_at_once"]:
            continue
        query = select(Target).where(Target.campaign_id == c.id, Target.status == "waiting", Target.next_at <= at).order_by(Target.next_at, Target.id).limit(50).with_for_update(skip_locked=True)
        for t in s.scalars(query):
            dues = owner_dues(s, t.phone_hash, t.owner_key, c.filters)
            if stop := reason_not_to_dial(s, t, dues, at, real_phone=channel == "phone"):
                if stop[1]:
                    t.status, t.note = "skipped", stop[0]
                continue
            call = new_call(s, dues, channel, target=t)
            if call:
                return call
        s.flush()
        left = s.scalar(select(func.count()).select_from(Target).where(Target.campaign_id == c.id, Target.status.in_(("waiting", "dialling"))))
        if not left:
            c.status = "finished"
            audit(s, "system", "campaign_finished", f"campaign:{c.id}")
    return None


def new_call(s: Session, dues: list[Dues], channel: str, target: Target | None = None, who: str = "system") -> Call | None:
    first = dues[0]
    call = Call(channel=channel, owner_name=first.owner_name, owner_key=first.owner_key, phone_hash=first.phone_hash, phone_last4=first.phone_last4,
                items=[CallDues(dues_id=d.id, amount=d.amount) for d in dues])
    if target:
        call.target_id, call.campaign_id, call.kind, call.attempt = target.id, target.campaign_id, target.kind, target.attempts + 1
    try:
        with s.begin_nested():
            s.add(call)
            s.flush()
            if channel in ("phone", "simulated"):
                s.add(ActiveLine(phone_hash=first.phone_hash, call_id=call.id))
                s.flush()
    except IntegrityError:
        return None  # someone else is dialling this number
    if target:
        target.status = "dialling"
        target.attempts += 1
    audit(s, who, "call_started", f"call:{call.id}", channel=channel, attempt=call.attempt)
    return call


def facts_for(s: Session, call: Call) -> CallFacts:
    items = [i.dues for i in call.items]
    target = s.get(Target, call.target_id) if call.target_id else None
    return CallFacts(
        owner_name=call.owner_name, dues=[SpokenDues(i.dues.property_id, i.amount, i.dues.period, i.dues.ward) for i in call.items], today=today(),
        language=items[0].language, corporation=config().corporation, demo=config().demo_mode, kind=call.kind,
        promised_date=date.fromisoformat(target.for_date) if target and target.for_date else None)


# --- saving a call ---------------------------------------------------------------
def tabs_for(call: Call) -> set[str]:
    tabs: set[str] = set()
    if call.main_outcome == "will_pay":
        tabs.add("will_pay")
    if call.main_outcome == "needs_help" or "officer_callback" in call.requests and call.main_outcome != "disputes_dues":
        tabs.add("needs_help")
    if call.main_outcome == "disputes_dues":
        tabs.add("disputes")
    if set(call.flags) - {"disputed_assessment"} or call.main_outcome == "already_paid":
        tabs.add("corrections")
    return tabs


def sync_work(s: Session, call: Call) -> None:
    """Worklist rows follow the outcome, including after an officer corrects it."""
    wanted = {(tab, ward) for tab in tabs_for(call) for ward in {i.dues.ward for i in call.items}}
    for item in list(call.work):
        if (item.tab, item.ward) in wanted:
            wanted.discard((item.tab, item.ward))
        elif not item.done and not item.notes:
            call.work.remove(item)
    call.work.extend(WorkItem(tab=tab, ward=ward) for tab, ward in sorted(wanted))


def block_number(s: Session, phone_h: str, last4: str, source: str, who: str) -> None:
    if not s.get(DoNotCall, phone_h):
        s.add(DoNotCall(phone_hash=phone_h, phone_last4=last4, source=source))
        audit(s, who, "do_not_call_added", source)
    for t in s.scalars(select(Target).where(Target.phone_hash == phone_h, Target.status == "waiting")):
        t.status, t.note = "skipped", "do not call"
    s.flush()


def finish_call(s: Session, call_id: str, result: Result, turns: list[dict[str, Any]], *, tokens: tuple[int, int] = (0, 0), recording: str | None = None,
                ended_at: datetime | None = None) -> Call | None:
    """Save the outcome once. A second attempt to save the same call changes nothing."""
    call = s.get(Call, call_id, with_for_update=True)
    if call is None or call.state == "ended":
        return None
    call.state, call.ended_at, call.recording = "ended", ended_at or now(), recording
    r = result
    call.call_status, call.main_outcome, call.promised_date, call.paid_date, call.reason = r.call_status, r.main_outcome, r.promised_date, r.paid_date, r.reason
    call.flags, call.requests, call.summary, call.owner_words = list(r.flags), list(r.requests), r.summary, r.owner_words
    connected = r.call_status in ("completed", "dropped")
    call.language = r.language if connected else None
    if r.callback_date or r.callback_time:
        clock = _clock(r.callback_time) if r.callback_time else time(11, 0)
        moment = datetime.combine(r.callback_date or today(), clock, IST)
        call.callback_at = moment if moment > now() else moment + timedelta(days=1)
    if r.call_status == "invalid_number":
        call.flags = ["wrong_number"]
    call.original = {"call_status": call.call_status, "main_outcome": call.main_outcome, "promised_date": call.promised_date.isoformat() if call.promised_date else None,
                     "reason": call.reason, "flags": call.flags, "requests": call.requests}
    call.turns = [Turn(seq=i, who=t["who"], text=t["text"], at=t.get("at") or now(), gap_ms=t.get("gap_ms"), interrupted=t.get("interrupted")) for i, t in enumerate(turns)]
    if gaps := [t["gap_ms"] for t in turns if t.get("gap_ms")]:
        call.reply_gap_ms, call.reply_gap_max_ms = int(statistics.median(gaps)), max(gaps)
    call.cost = _cost(settings(s), call, turns, tokens)
    sync_work(s, call)
    s.execute(delete(ActiveLine).where(ActiveLine.call_id == call.id))
    if "do_not_call" in call.requests:
        block_number(s, call.phone_hash, call.phone_last4, f"call:{call.id}", "system")
    if call.target_id:
        _plan_next(s, call)
    audit(s, "system", "call_saved", f"call:{call.id}", status=call.call_status, outcome=call.main_outcome)
    return call


def _cost(rates: dict, call: Call, turns: list[dict], tokens: tuple[int, int]) -> Decimal:
    if call.channel == "text" or not call.answered_at:
        return Decimal(0)
    minutes = max((call.ended_at - call.answered_at).total_seconds(), 0) / 60  # type: ignore[operator]
    letters = sum(len(t["text"]) for t in turns if t["who"] == "agent")
    phone = rates["rate_phone_per_min"] if call.channel != "browser" else 0
    total = minutes * (phone + rates["rate_stt_per_min"]) + letters / 1000 * rates["rate_tts_per_1000_chars"]
    total += (tokens[0] * rates["rate_llm_in_per_million"] + tokens[1] * rates["rate_llm_out_per_million"]) / 1_000_000
    return Decimal(str(round(total, 4)))


def _plan_next(s: Session, call: Call) -> None:
    t = s.get(Target, call.target_id)
    assert t is not None
    rules = t.campaign.rules
    limit = rules["max_attempts" if t.kind == "first" else "reminder_attempts"]
    settled = call.main_outcome not in (None, "unclear", "call_back_later") and not (call.main_outcome == "not_the_owner" and not call.flags)
    if t.status == "skipped":  # the number was just blocked
        return
    if call.callback_at and "do_not_call" not in call.requests:
        t.status, t.note, t.next_at = "waiting", "owner asked for this time", next_slot(rules, call.callback_at)
    elif "callback_time" in call.requests or call.call_status in RETRY and not settled:
        t.status, t.note, t.next_at = "waiting", (call.call_status or "").replace("_", " "), retry_at(rules, t.attempts)
    else:
        t.status, t.note = "done", (call.main_outcome or call.call_status or "").replace("_", " ")
    if t.status == "waiting" and t.attempts >= limit:
        t.status, t.note = "done", "attempt limit reached"
    if call.main_outcome == "will_pay" and call.promised_date:
        plan_reminders(s, call, rules)


def plan_reminders(s: Session, call: Call, rules: dict) -> None:
    pending = select(Target).where(Target.phone_hash == call.phone_hash, Target.owner_key == call.owner_key, Target.kind != "first", Target.status == "waiting")
    for old in s.scalars(pending):
        old.status, old.note = "skipped", "replaced by a new date"
    if not call.campaign_id or not call.promised_date:
        return
    promised = call.promised_date.isoformat()
    for kind, offset in (("reminder_before", -rules["reminder_days_before"]), ("reminder_after", rules["reminder_days_after"])):
        day = call.promised_date + timedelta(days=offset)
        if day <= today():
            continue
        exists = s.scalar(select(Target).where(Target.campaign_id == call.campaign_id, Target.phone_hash == call.phone_hash, Target.owner_key == call.owner_key, Target.kind == kind, Target.for_date == promised))
        when = next_slot(rules, datetime.combine(day, _clock(rules["window_start"]), IST) + timedelta(hours=1))
        if exists:
            exists.status, exists.note, exists.next_at = "waiting", "", when
        else:
            s.add(Target(campaign_id=call.campaign_id, phone_hash=call.phone_hash, owner_key=call.owner_key, kind=kind, for_date=promised, next_at=when))
    s.flush()


def release_stuck_calls(s: Session, older_than: timedelta = timedelta(minutes=12)) -> int:
    """A worker that died must not block a number for ever."""
    stuck = list(s.scalars(select(Call).where(Call.state != "ended", Call.started_at < now() - older_than)))
    for call in stuck:
        finish_call(s, call.id, Result(call_status="failed", summary="The call ended without a result. A technical fault, not the owner."), [])
    return len(stuck)


def apply_retention(s: Session, who: str = "system") -> int:
    """Really delete calls past the retention period: transcript, notes, outcome and recording file."""
    limit = now() - timedelta(days=settings(s)["retention_days"])
    old = list(s.scalars(select(Call).where(Call.started_at < limit, Call.state == "ended")))
    for call in old:
        if call.recording:
            (config().recordings_dir / call.recording).unlink(missing_ok=True)
        s.delete(call)
    if old:
        s.flush()
        audit(s, who, "retention_delete", calls=len(old))
    return len(old)
