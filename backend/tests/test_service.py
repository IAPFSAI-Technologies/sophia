import asyncio
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DatabaseError

from app.voice import dialer
from app.services import reports, service
from app.core.config import DEFAULT_SETTINGS, config
from app.db.db import ActiveLine, Audit, Call, Campaign, DoNotCall, Dues, Setting, Target, Turn, Ward, WorkItem, audit, audit_intact, now, session
from app.conversation.flow import Result
from app.services.service import IST, block_number, claim_next, finish_call, import_dues, next_slot, retry_at, start_campaign, window_open
from .conftest import HEAD

pytestmark = pytest.mark.usefixtures("clean")
ALWAYS = {**DEFAULT_SETTINGS, "window_start": "00:00", "window_end": "23:59", "call_on_sundays": True, "holidays": []}
OWNERS = HEAD + "A1,Ramesh Kumar,9000000001,5000,2026-27,Rajajinagar,Kannada,\nA2,Ramesh Kumar,9000000001,3000,2026-27,Rajajinagar,Kannada,\nB1,Priya Nair,9000000002,9000,2026-27,Vijayanagar,English,\n"


def load(text_: str = OWNERS) -> dict:
    with session() as s:
        return import_dues(s, text_.encode(), "t")


def campaign(rules: dict = ALWAYS, **filters) -> int:
    with session() as s:
        c = Campaign(name="c", created_by="t", rules=rules, filters=filters)
        s.add(c)
        s.flush()
        start_campaign(s, c, "t")
        return c.id


def claim(at=None, channel="simulated") -> str | None:
    with session() as s:
        c = claim_next(s, channel, at)
        return c.id if c else None


def finish(call_id: str, status="completed", **kw) -> None:
    with session() as s:
        finish_call(s, call_id, Result(call_status=status, **kw), [{"who": "agent", "text": "Namaskara"}])


def test_upload_rejects_with_reason_and_never_duplicates():
    bad = HEAD + "A1,Ramesh,9000000001,5000,2026-27,W,,\n,X,9000000001,1,p,W,,\nA3,X,12345,1,p,W,,\nA4,X,9000000001,abc,p,W,,\nA1,Ramesh,9000000001,5000,2026-27,W,,\nA5,X,9000000001,-4,p,W,,\n"
    r = load(bad)
    assert (r["new"], r["rejected"]) == (1, 5)
    assert [x["row"] for x in r["rejections"]] == [3, 4, 5, 6, 7] and all(x["reason"] for x in r["rejections"])
    r = load(bad)
    assert (r["new"], r["unchanged"]) == (0, 1)
    with pytest.raises(ValueError, match="Missing columns"):
        load("a,b\n1,2\n")


def test_payment_is_found_on_the_next_upload():
    load()
    r = load(HEAD + "B1,Priya Nair,9000000002,0,2026-27,Vijayanagar,English,2026-12-20\n")
    assert r["updated"] == 1
    with session() as s:
        d = s.scalar(select(Dues).where(Dues.property_id == "B1"))
        assert d.amount == 0 and d.paid_amount == Decimal(9000) and d.paid_on == date(2026, 12, 20)


def test_phone_is_encrypted_on_disk():
    load()
    with session() as s:
        raw = s.execute(text("select phone from dues limit 1")).scalar()
        assert "9000000001" not in str(raw)


def test_one_call_per_owner_covers_all_properties_and_no_parallel():
    load()
    cid = campaign()
    first, second = claim(), claim()
    assert first and second and claim() is None
    with session() as s:
        assert sorted(len(c.items) for c in s.scalars(select(Call))) == [1, 2]
    other = campaign()  # another campaign cannot ring a number that is already on a call
    assert cid != other and claim() is None
    finish(first)
    assert claim() is not None


def test_calls_at_once_limit():
    load()
    campaign({**ALWAYS, "calls_at_once": 1})
    assert claim() and claim() is None


@pytest.mark.parametrize("when,ok", [("2026-12-23 09:59", False), ("2026-12-23 10:00", True), ("2026-12-23 18:59", True), ("2026-12-23 19:00", False), ("2026-12-27 12:00", False), ("2027-01-26 12:00", False)])
def test_calling_window(when, ok):
    at = datetime.fromisoformat(when).replace(tzinfo=IST)
    assert window_open(DEFAULT_SETTINGS, at) is ok
    assert window_open(DEFAULT_SETTINGS, next_slot(DEFAULT_SETTINGS, at))


def test_nothing_is_dialled_outside_the_window():
    load()
    campaign(DEFAULT_SETTINGS)
    assert claim(datetime(2026, 12, 27, 12, tzinfo=IST)) is None


def test_retries_are_on_other_days_and_times():
    a, b = retry_at(DEFAULT_SETTINGS, 1).astimezone(IST), retry_at(DEFAULT_SETTINGS, 2).astimezone(IST)
    assert a.date() > service.today() and a.time() != b.time()


def test_three_attempts_then_stop():
    load(HEAD + "B1,Priya Nair,9000000002,9000,2026-27,Vijayanagar,English,\n")
    campaign()
    for n in range(3):
        call = claim(now() + timedelta(days=30 * n))
        assert call
        finish(call, "no_answer")
        assert claim() is None  # never again the same day
        with session() as s:  # bring the retry forward
            assert s.scalar(select(Target)).attempts == n + 1
    with session() as s:
        assert s.scalar(select(Target)).status == "done"
    assert claim(now() + timedelta(days=365)) is None


def test_do_not_call_wins_everywhere():
    load()
    campaign()
    call = claim()
    finish(call, main_outcome="refuses", requests=["do_not_call"])
    with session() as s:
        blocked = s.scalar(select(DoNotCall)).phone_hash
        assert s.get(Call, call).phone_hash == blocked
    campaign()
    while c := claim():
        with session() as s:
            assert s.get(Call, c).phone_hash != blocked
        finish(c)


def test_demo_never_rings_a_phone_without_consent():
    load()
    campaign()
    calls = []
    while c := claim(channel="phone"):
        calls.append(c)
    assert len(calls) == 1
    with session() as s:
        assert s.get(Call, calls[0]).phone_last4 == "0001"
        assert "consented" in s.scalar(select(Target.note).where(Target.status == "skipped"))


def test_control_ward_is_not_called():
    load()
    with session() as s:
        s.get(Ward, "Vijayanagar").control = True
    campaign()
    assert claim() and claim() is None


def test_paid_owner_is_not_called():
    load()
    campaign()
    load(HEAD + "B1,Priya Nair,9000000002,0,2026-27,Vijayanagar,English,2026-12-20\n")
    with_dues = [claim(), claim()]
    assert with_dues[1] is None


def test_promise_plans_reminders_and_a_second_save_changes_nothing():
    load(HEAD + "B1,Priya Nair,9000000002,9000,2026-27,Vijayanagar,English,\n")
    campaign()
    call = claim()
    day = service.today() + timedelta(days=10)
    finish(call, main_outcome="will_pay", promised_date=day, language="english")
    finish(call, main_outcome="refuses")
    with session() as s:
        kinds = {t.kind: t.next_at.astimezone(IST).date() for t in s.scalars(select(Target).where(Target.kind != "first"))}
        assert kinds["reminder_before"] >= day - timedelta(days=1) and kinds["reminder_after"] >= day + timedelta(days=2)
        c = s.get(Call, call)
        assert c.main_outcome == "will_pay" and [w.tab for w in c.work] == ["will_pay"] and not s.scalar(select(ActiveLine))


def test_worker_crash_frees_the_number():
    load()
    campaign()
    call = claim()
    with session() as s:
        s.get(Call, call).started_at = now() - timedelta(hours=1)
    with session() as s:
        assert service.release_stuck_calls(s) == 1
        assert s.get(Call, call).call_status == "failed"


def test_audit_log_cannot_be_changed():
    with session() as s:
        audit(s, "a", "one")
        audit(s, "a", "two")
    for sql in ("update audit set who='x'", "delete from audit"):
        with pytest.raises(DatabaseError), session() as s:
            s.execute(text(sql))
    with session() as s:
        assert audit_intact(s) and s.scalar(select(func.count()).select_from(Audit)) == 2


def test_retention_really_deletes():
    load()
    campaign()
    call = claim()
    config().recordings_dir.mkdir(parents=True, exist_ok=True)
    f = config().recordings_dir / "x.enc"
    f.write_bytes(b"1")
    with session() as s:
        finish_call(s, call, Result(call_status="completed", main_outcome="will_pay"), [{"who": "agent", "text": "hi"}], recording="x.enc")
        s.merge(Setting(key="retention_days", value=30))
        s.get(Call, call).started_at = now() - timedelta(days=31)
    with session() as s:
        assert service.apply_retention(s) == 1
    with session() as s:
        assert not f.exists() and not s.get(Call, call) and not s.scalar(select(Turn)) and not s.scalar(select(WorkItem))


def test_csv_out_is_safe_to_open_in_excel():
    assert reports.safe_cell("=1+1") == "'=1+1" and reports.safe_cell("Ravi") == "Ravi" and reports.safe_cell("") == ""


def test_dry_run_of_500_records():
    names = ["Ramesh Kumar", "Priya Nair", "Anitha Rao"]
    load(HEAD + "".join(f"P{i},{names[i % 3]} {i},9{i:09d},{1000 + i},2026-27,W{i % 5},{('Kannada', 'Hindi', 'English')[i % 3]},\n" for i in range(500)))
    campaign()
    assert asyncio.run(dialer.tick()) == 500
    with session() as s:
        ended = s.scalar(select(func.count()).select_from(Call).where(Call.state == "ended"))
        assert ended == 500 and not s.scalar(select(ActiveLine))
        lost = s.scalar(select(func.count()).select_from(Call).where(Call.call_status == "completed", Call.main_outcome.is_(None)))
        assert lost == 0 and audit_intact(s)
        t = service.today()
        assert reports.weekly_pdf(s, None, t).startswith(b"%PDF") and reports.weekly_xlsx(s, None, t).startswith(b"PK")
        assert reports.outcomes_csv(s, None, t, t, "http://x").count("\n") == 501


def test_a_test_campaign_runs_at_any_hour_but_only_rings_consented_numbers(monkeypatch):
    load()
    night = datetime(2099, 1, 4, 23, 30, tzinfo=IST)  # a Sunday
    campaign(DEFAULT_SETTINGS)
    assert claim(night, channel="phone") is None
    monkeypatch.setattr(config(), "demo_mode", False)  # the limit must not depend on demo mode
    campaign({**DEFAULT_SETTINGS, "test": True})
    calls = []
    while c := claim(night, channel="phone"):
        calls.append(c)
    with session() as s:
        assert [s.get(Call, c).phone_last4 for c in calls] == ["0001"]
        assert "consented" in s.scalar(select(Target.note).where(Target.status == "skipped"))
