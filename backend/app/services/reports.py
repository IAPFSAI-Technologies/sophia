"""Dashboard numbers, the outcome CSV and the weekly report (Excel and PDF)."""
from __future__ import annotations

import csv
import io
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.config import config
from app.db.db import Call, CallDues, Dues, Ward
from app.services.service import IST

CONNECTED = ("completed", "dropped")
OUT_COLUMNS = ["property_id", "period", "ward", "call_time", "call_status", "outcome", "promised_date", "reason", "flags", "requests", "language", "recording_link", "transcript_link"]


def day_range(start: date, end: date) -> tuple[datetime, datetime]:
    return datetime.combine(start, time(), IST), datetime.combine(end + timedelta(days=1), time(), IST)


def calls_query(wards: list[str] | None, start: date, end: date, campaign: int | None = None):
    low, high = day_range(start, end)
    query = select(Call).where(Call.started_at >= low, Call.started_at < high, Call.state == "ended", Call.channel != "text")  # typed tests are not calls
    if wards is not None:
        query = query.where(Call.items.any(CallDues.dues.has(Dues.ward.in_(wards))))
    if campaign:
        query = query.where(Call.campaign_id == campaign)
    return query.options(selectinload(Call.items).selectinload(CallDues.dues)).order_by(Call.started_at)


def dashboard(s: Session, wards: list[str] | None, start: date, end: date, campaign: int | None = None) -> dict[str, Any]:
    dues_query = select(Dues)
    if wards is not None:
        dues_query = dues_query.where(Dues.ward.in_(wards))
    control = {w.name for w in s.scalars(select(Ward).where(Ward.control))}
    owners: dict[str, set] = defaultdict(set)
    for ward, phone, owner in s.execute(dues_query.where(or_(Dues.amount > 0, Dues.paid_amount > 0)).with_only_columns(Dues.ward, Dues.phone_hash, Dues.owner_key)):
        owners[ward].add((phone, owner))
    amounts = dict(s.execute(dues_query.with_only_columns(Dues.ward, func.sum(Dues.amount)).group_by(Dues.ward)).all())
    rows: dict[str, dict[str, Any]] = {w: {"ward": w, "control": w in control, "owners": len(o), "dues": Decimal(amounts.get(w) or 0), "attempted": set(), "connected": set(),
                                          "promised": Decimal(0), "paid_after": Decimal(0), "paid_owners": set()} for w, o in owners.items()}
    outcomes: Counter[str] = Counter()
    statuses: Counter[str] = Counter()
    languages: Counter[str] = Counter()
    by_day: dict[str, Counter[str]] = defaultdict(Counter)
    latest: dict[int, tuple[Call, Decimal, str]] = {}
    first_contact: dict[int, tuple[date, Dues]] = {}
    cost, gaps = Decimal(0), []
    for call in s.scalars(calls_query(wards, start, end, campaign)):
        who = (call.phone_hash, call.owner_key)
        connected = call.call_status in CONNECTED
        statuses[call.call_status or "failed"] += 1
        cost += call.cost or 0
        day = call.started_at.astimezone(IST).date()
        by_day[day.isoformat()]["calls"] += 1
        if connected:
            by_day[day.isoformat()]["connected"] += 1
            outcomes[call.main_outcome or "unclear"] += 1
            languages[call.language or "kannada"] += 1
        if call.reply_gap_ms:
            gaps.append(call.reply_gap_ms)
        for item in call.items:
            row = rows.get(item.dues.ward)
            if row is None or wards is not None and item.dues.ward not in wards:
                continue
            row["attempted"].add(who)
            if connected:
                row["connected"].add(who)
                first_contact.setdefault(item.dues_id, (day, item.dues))
                latest[item.dues_id] = (call, item.amount, item.dues.ward)
    for call, amount, ward in latest.values():
        if call.main_outcome == "will_pay":
            rows[ward]["promised"] += amount
    for day, d in first_contact.values():
        if d.paid_on and d.paid_on >= day:
            rows[d.ward]["paid_after"] += d.paid_amount
            rows[d.ward]["paid_owners"].add((d.phone_hash, d.owner_key))
    # Control wards were not called: count everyone who paid in the period, as the comparison.
    low, high = start, end
    paid_in_period: dict[str, set] = defaultdict(set)
    for ward, phone, owner in s.execute(dues_query.where(and_(Dues.paid_on >= low, Dues.paid_on <= high)).with_only_columns(Dues.ward, Dues.phone_hash, Dues.owner_key)):
        paid_in_period[ward].add((phone, owner))
    table = []
    for w in sorted(rows):
        r = rows[w]
        table.append({**r, "attempted": len(r["attempted"]), "connected": len(r["connected"]), "paid_owners": len(r["paid_owners"]), "paid_in_period": len(paid_in_period[w])})
    total = {k: sum((r[k] for r in table), Decimal(0) if k in ("dues", "promised", "paid_after") else 0) for k in ("owners", "dues", "attempted", "connected", "promised", "paid_after", "paid_owners")}
    return {"totals": {**total, "calls": sum(statuses.values()), "cost": cost, "cost_per_contact": round(cost / total["connected"], 2) if total["connected"] else None,
                       "reply_gap_ms": sorted(gaps)[len(gaps) // 2] if gaps else None},
            "outcomes": dict(outcomes), "statuses": dict(statuses), "languages": dict(languages),
            "days": [{"day": d, "calls": c["calls"], "connected": c["connected"]} for d, c in sorted(by_day.items())], "wards": table}


def safe_cell(value: Any) -> Any:
    """Stop a spreadsheet from running text as a formula."""
    return f"'{value}" if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")) else value


def outcomes_csv(s: Session, wards: list[str] | None, start: date, end: date, base_url: str) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(OUT_COLUMNS)
    for c in s.scalars(calls_query(wards, start, end)):
        for i in c.items:
            if wards is not None and i.dues.ward not in wards:
                continue
            page = f"{base_url}/call?id={c.id}"
            writer.writerow([safe_cell(v) for v in (
                i.dues.property_id, i.dues.period, i.dues.ward, c.started_at.astimezone(IST).strftime("%Y-%m-%d %H:%M"), c.call_status, c.main_outcome or "", c.promised_date or "", c.reason or "",
                ";".join(c.flags), ";".join(c.requests), c.language or "", f"{page}#recording" if c.recording else "", f"{page}#transcript")])
    return out.getvalue()


def _weekly(s: Session, wards: list[str] | None, start: date) -> tuple[date, dict, list[Call]]:
    end = start + timedelta(days=6)
    fixes = [c for c in s.scalars(calls_query(wards, start, end)) if set(c.flags) or c.main_outcome == "already_paid"]
    return end, dashboard(s, wards, start, end), fixes


WARD_HEAD = ["Ward", "Group", "Owners with dues", "Attempted", "Connected", "Promised (Rs)", "Paid after call (Rs)", "Owners paid this week"]


def _ward_rows(data: dict) -> list[list[Any]]:
    return [[w["ward"], "Not called (control)" if w["control"] else "Called", w["owners"], w["attempted"], w["connected"], float(w["promised"]), float(w["paid_after"]), w["paid_in_period"]] for w in data["wards"]]


def _fix_rows(fixes: list[Call], wards: list[str] | None) -> list[list[Any]]:
    return [[i.dues.property_id, i.dues.ward, c.owner_name, ", ".join(f.replace("_", " ") for f in c.flags) or "says already paid", c.started_at.astimezone(IST).strftime("%d %b %Y")]
            for c in fixes for i in c.items if wards is None or i.dues.ward in wards]


def _headline(data: dict) -> list[tuple[str, Any]]:
    t = data["totals"]
    return [("Owners with dues", t["owners"]), ("Owners attempted", t["attempted"]), ("Owners connected", t["connected"]), ("Calls made", t["calls"]), ("Amount promised (Rs)", float(t["promised"])),
            ("Paid after a call (Rs)", float(t["paid_after"])), ("Estimated call cost (Rs)", float(t["cost"])), ("Cost per contact (Rs)", float(t["cost_per_contact"]) if t["cost_per_contact"] is not None else "-")]


def weekly_xlsx(s: Session, wards: list[str] | None, start: date) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font
    end, data, fixes = _weekly(s, wards, start)
    book = Workbook()

    def sheet(title: str, head: list[str], rows: list) -> None:
        ws = book.create_sheet(title)
        ws.append(head)
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for row in rows:
            ws.append([safe_cell(v) for v in row])
        ws.freeze_panes = "A2"
        for column in ws.columns:
            ws.column_dimensions[column[0].column_letter].width = min(max(len(str(c.value or "")) for c in column) + 2, 50)
    book.remove(book.active)  # type: ignore[arg-type]
    sheet("Summary", [f"Week {start:%d %b} to {end:%d %b %Y}", config().corporation], _headline(data))
    sheet("Outcomes", ["Outcome", "Calls"], [[k.replace("_", " "), v] for k, v in sorted(data["outcomes"].items(), key=lambda p: -p[1])])
    sheet("Wards", WARD_HEAD, _ward_rows(data))
    sheet("Record corrections", ["Property ID", "Ward", "Owner on record", "What to check", "Call date"], _fix_rows(fixes, wards))
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def weekly_pdf(s: Session, wards: list[str] | None, start: date) -> bytes:
    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    end, data, fixes = _weekly(s, wards, start)
    styles, out = getSampleStyleSheet(), io.BytesIO()
    small = styles["BodyText"].clone("small", fontSize=8, leading=10)

    def table(rows: list[list[Any]]) -> Table:
        shown = [[Paragraph(escape((f"{v:,.0f}" if v == int(v) else f"{v:,.2f}") if isinstance(v, float) else str(v)), small) for v in r] for r in rows]
        t = Table(shown, repeatRows=1, hAlign="LEFT", colWidths=[770 / len(rows[0])] * len(rows[0]))
        t.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.HexColor("#cfd6d2")), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8efeb")), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        return t
    fix_rows = _fix_rows(fixes, wards)
    story: list[Any] = [
        Paragraph("Property tax outreach: weekly report", styles["Title"]), Paragraph(f"{escape(config().corporation)}, {start:%d %b} to {end:%d %b %Y}", styles["Normal"]),
        *([Paragraph("Demo data. Owners and dues are made up.", styles["Normal"])] if config().demo_mode else []), Spacer(1, 12),
        table([["Measure", "This week"], *[[k, v] for k, v in _headline(data)]]), Spacer(1, 14),
        Paragraph("Outcomes of connected calls", styles["Heading2"]), table([["Outcome", "Calls"], *[[k.replace("_", " "), v] for k, v in sorted(data["outcomes"].items(), key=lambda p: -p[1])]]), Spacer(1, 14),
        Paragraph("By ward", styles["Heading2"]), table([WARD_HEAD, *_ward_rows(data)]), Spacer(1, 14),
        Paragraph("Records to correct", styles["Heading2"]),
        table([["Property ID", "Ward", "Owner on record", "What to check", "Call date"], *fix_rows]) if fix_rows else Paragraph("None this week.", styles["Normal"]),
    ]
    SimpleDocTemplate(out, pagesize=landscape(A4), leftMargin=36, rightMargin=36, topMargin=36, bottomMargin=36, title="Weekly report").build(story)
    return out.getvalue()
