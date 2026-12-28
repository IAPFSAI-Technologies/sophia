"""HTTP API for the officer screens:  uvicorn app.api:app"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import time
from collections import defaultdict
from collections.abc import Iterator
from contextlib import asynccontextmanager
from datetime import date, timedelta
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session, selectinload

from app.services import reports

from app.services import service
from app.conversation.brain import Brain
from app.core.config import DEFAULT_SETTINGS, ROOT, config
from app.db.db import Audit, Call, CallDues, Campaign, Correction, DoNotCall, Dues, Note, Setting, Target, User, Ward, WorkItem, audit, audit_intact, now, session, settings
from app.conversation.flow import FLAGS, OUTCOMES, REASONS, REQUESTS, CallFlow
from app.conversation.model import language_model
from app.core.logging_config import configure_logging, log_event, new_request_id, request_id_var
from app.core.security import check_password, decrypt_bytes, hash_password, mask, normalise_phone, phone_hash, sign, unsign, validate_encryption_key

COOKIE, SESSION_SECONDS, LINK_SECONDS = "session", 8 * 3600, 300


def ensure_initial_admin_token(s: Session) -> str | None:
    if s.scalar(select(func.count()).select_from(User).where(User.role == "administrator")) != 0:
        return None
    configured = config().initial_admin_setup_token
    if configured is None:
        return None
    # The one-time token is an operator-held environment secret. Do not persist
    # even its digest in the application database; compare it directly at claim time.
    return hashlib.sha256(configured.get_secret_value().encode()).hexdigest()


@asynccontextmanager
async def lifespan(_: FastAPI):
    configure_logging()
    validate_encryption_key()
    with session() as s:
        if ensure_initial_admin_token(s) is None and s.scalar(select(func.count()).select_from(User).where(User.role == "administrator")) == 0:
            log_event("initial_admin_setup_unconfigured", level=logging.WARNING, action="initial_admin_setup", outcome="blocked", reason="temporary setup secret is not configured")
    yield


app = FastAPI(title="Property tax calling agent", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    request_id = request_id_var.get()
    safe_errors = []
    for error in exc.errors():
        location = [part if isinstance(part, (str, int)) else str(part) for part in error.get("loc", [])]
        safe_errors.append({"loc": location, "msg": str(error.get("msg", "Invalid value"))[:160], "type": str(error.get("type", "value_error"))[:80]})
    log_event("request_validation_failed", level=logging.WARNING, method=request.method,
              route=getattr(request.scope.get("route"), "path", "/unmatched"),
              status_code=422, reason="request validation failed")
    return JSONResponse(status_code=422, content={"detail": safe_errors},
                        headers={"X-Request-ID": request_id})


@app.middleware("http")
async def headers(request: Request, call_next):
    request_id = new_request_id(request.headers.get("x-request-id"))
    token = request_id_var.set(request_id)
    started = time.perf_counter()
    try:
        response = await call_next(request)
        response.headers.update({
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "same-origin",
            "X-Request-ID": request_id,
        })
        if request.url.path.startswith("/api"):
            response.headers["Cache-Control"] = "no-store"
        route = getattr(request.scope.get("route"), "path", "/unmatched")
        log_event(
            "http_request",
            level=logging.WARNING if response.status_code >= 400 else logging.INFO,
            method=request.method,
            route=route,
            status_code=response.status_code,
            duration_ms=round((time.perf_counter() - started) * 1000, 2),
        )
        return response
    except Exception as exc:
        route = getattr(request.scope.get("route"), "path", "/unmatched")
        log_event(
            "http_request_failed",
            level=logging.ERROR,
            method=request.method,
            route=route,
            status_code=500,
            duration_ms=round((time.perf_counter() - started) * 1000, 2),
            error_type=type(exc).__name__,
        )
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error", "request_id": request_id},
            headers={"X-Request-ID": request_id},
        )
    finally:
        request_id_var.reset(token)


def db() -> Iterator[Session]:
    with session() as s:
        yield s


# scope="function" commits before the response is sent, so the next request always sees the change.
DB = Annotated[Session, Depends(db, scope="function")]


@app.get("/api/health", include_in_schema=False)
def health(s: DB) -> dict:
    """Platform probe: verify PostgreSQL and required Neon Object Storage."""
    s.execute(text("SELECT 1"))
    from app.core.storage import check_storage, configured as storage_configured
    if not storage_configured():
        raise HTTPException(503, "Neon Object Storage is not configured")
    try:
        check_storage()
    except Exception as exc:
        raise HTTPException(503, "Neon Object Storage is unavailable or the bucket is missing") from exc
    return {"status": "ok", "database": "ok", "object_storage": "ok"}


def signed_in(request: Request, s: DB) -> User:
    data = unsign("session", request.cookies.get(COOKIE, ""), SESSION_SECONDS)
    user = s.get(User, data["id"]) if data else None
    if not user or not user.active:
        raise HTTPException(401, "Please sign in")
    return user


Me = Annotated[User, Depends(signed_in, scope="function")]


def role(*allowed: str):
    def check(me: Me) -> User:
        if me.role not in allowed:
            raise HTTPException(403, "Your role cannot do this")
        return me
    return Depends(check, scope="function")


Editor = Annotated[User, role("officer", "supervisor", "administrator")]
Manager = Annotated[User, role("supervisor", "administrator")]
Admin = Annotated[User, role("administrator")]
Reader = Annotated[User, role("administrator", "auditor")]


def my_wards(me: User, ward: str | None = None) -> list[str] | None:
    """None means every ward. An officer asking for another ward gets nothing."""
    if me.role == "officer":
        return [w for w in me.wards if ward in (None, "", w)]
    return [ward] if ward else None


def visible_call(s: Session, me: User, call_id: str) -> Call:
    call = s.get(Call, call_id)
    wards = my_wards(me)
    if not call or wards is not None and not any(i.dues.ward in wards for i in call.items):
        raise HTTPException(404, "Call not found")
    return call


# --- signing in ------------------------------------------------------------------
_failures: dict[str, list[float]] = defaultdict(list)


class Login(BaseModel):
    username: str = Field(max_length=60)
    password: str = Field(max_length=200)


class InitialAdmin(BaseModel):
    setup_token: str = Field(min_length=20, max_length=200)
    username: str = Field(min_length=3, max_length=60, pattern=r"^[a-zA-Z0-9_.-]+$")
    name: str = Field(min_length=2, max_length=120)
    password: str = Field(min_length=12, max_length=200)


@app.get("/api/setup/status")
def setup_status(s: DB) -> dict:
    required = s.scalar(select(func.count()).select_from(User).where(User.role == "administrator")) == 0
    available = ensure_initial_admin_token(s) is not None if required else False
    return {"setup_required": required, "setup_available": available}


@app.post("/api/setup/admin")
def create_initial_admin(body: InitialAdmin, request: Request, response: Response, s: DB) -> dict:
    # Serialize first-admin claims across workers before checking the empty table.
    if s.get_bind().dialect.name == "postgresql":
        s.execute(text("SELECT pg_advisory_xact_lock(7018)"))
    if s.scalar(select(func.count()).select_from(User).where(User.role == "administrator")) != 0:
        raise HTTPException(409, "Administrator setup has already been completed. Please sign in.")
    configured = config().initial_admin_setup_token
    supplied_digest = hashlib.sha256(body.setup_token.encode()).hexdigest()
    expected_digest = hashlib.sha256(configured.get_secret_value().encode()).hexdigest() if configured else ""
    if configured is None or not hmac.compare_digest(expected_digest, supplied_digest):
        log_event("initial_admin_setup_rejected", level=logging.WARNING, action="initial_admin_setup", outcome="denied", reason="invalid setup authorization")
        raise HTTPException(403, "The one-time setup token is invalid or setup authorization is not configured.")
    username = body.username.strip().lower()
    if s.scalar(select(User.id).where(User.username == username)):
        raise HTTPException(409, "That username is already in use.")
    user = User(username=username, name=body.name.strip(), role="administrator", wards=[], password_hash=hash_password(body.password))
    s.add(user)
    s.flush()
    audit(s, username, "initial_admin_created", f"user:{username}", role="administrator")
    log_event("initial_admin_created", action="initial_admin_setup", actor="administrator", outcome="success")
    response.set_cookie(COOKIE, sign("session", {"id": user.id}), max_age=SESSION_SECONDS, httponly=True, samesite="strict", secure=config().secure_cookies)
    return me_json(user, s)


@app.post("/api/login")
def login(body: Login, request: Request, response: Response, s: DB) -> dict:
    name = body.username.strip().lower()
    key = f"{request.client.host if request.client else ''}:{name}"
    _failures[key] = [t for t in _failures[key] if time.time() - t < 900]
    if len(_failures[key]) >= 6:
        raise HTTPException(429, "Too many attempts. Try again in 15 minutes.")
    user = s.scalar(select(User).where(User.username == name, User.active))
    if not check_password(user.password_hash if user else None, body.password) or user is None:
        _failures[key].append(time.time())
        log_event("authentication_failed", level=logging.WARNING, action="login", outcome="denied", reason="invalid credentials")
        raise HTTPException(401, "Username or password is not right")
    _failures.pop(key, None)
    response.set_cookie(COOKIE, sign("session", {"id": user.id}), max_age=SESSION_SECONDS, httponly=True, samesite="strict", secure=config().secure_cookies)
    audit(s, user.username, "signed_in")
    log_event("authentication_succeeded", action="login", actor=user.role, outcome="success")
    return me_json(user, s)


@app.post("/api/logout")
def logout(response: Response) -> dict:
    response.delete_cookie(COOKIE)
    return {}


@app.get("/api/me")
def me_view(me: Me, s: DB) -> dict:
    return me_json(me, s)


def me_json(u: User, s: Session) -> dict:
    wards = [w for w in s.scalars(select(Ward.name).order_by(Ward.name)) if u.role != "officer" or w in u.wards]
    c, rules = config(), settings(s)
    return {"id": u.id, "name": u.name, "username": u.username, "role": u.role, "wards": wards, "corporation": c.corporation, "demo": c.demo_mode, "voice_ready": c.voice_ready, "window": [rules["window_start"], rules["window_end"]],
            "phone_ready": c.phone_ready, "dialer": c.dialer, "today": service.today()}


# --- dashboard and lists -------------------------------------------------------------
Day = Annotated[date | None, Query()]


@app.get("/api/dashboard")
def dashboard(me: Me, s: DB, ward: str | None = None, campaign: int | None = None, start: Day = None, end: Day = None) -> dict:
    end = end or service.today()
    return reports.dashboard(s, my_wards(me, ward), start or end - timedelta(days=29), end, campaign)


def call_row(c: Call) -> dict:
    return {"id": c.id, "owner": c.owner_name, "phone": mask(c.phone_last4), "at": c.started_at, "channel": c.channel, "state": c.state, "call_status": c.call_status, "outcome": c.main_outcome, "promised_date": c.promised_date,
            "reason": c.reason, "flags": c.flags, "requests": c.requests, "language": c.language, "attempt": c.attempt, "kind": c.kind, "campaign_id": c.campaign_id,
            "seconds": int((c.ended_at - c.answered_at).total_seconds()) if c.ended_at and c.answered_at else None, "corrected": bool(c.corrections),
            "properties": [{"property_id": i.dues.property_id, "ward": i.dues.ward, "period": i.dues.period, "amount": i.amount} for i in c.items]}


_with_rows = (selectinload(Call.items).selectinload(CallDues.dues), selectinload(Call.corrections))


@app.get("/api/calls")
def calls(me: Me, s: DB, ward: str | None = None, outcome: str | None = None, page: int = Query(1, ge=1)) -> dict:
    query = select(Call)
    if (wards := my_wards(me, ward)) is not None:
        query = query.where(Call.items.any(CallDues.dues.has(Dues.ward.in_(wards))))
    if outcome:
        query = query.where(or_(Call.main_outcome == outcome, Call.call_status == outcome))
    total = s.scalar(select(func.count()).select_from(query.subquery()))
    rows = s.scalars(query.options(*_with_rows).order_by(Call.started_at.desc()).offset((page - 1) * 50).limit(50))
    return {"total": total, "rows": [call_row(c) for c in rows]}


@app.get("/api/calls/{call_id}")
def call_page(call_id: str, me: Me, s: DB) -> dict:
    c = visible_call(s, me, call_id)
    ids = [i.dues_id for i in c.items]
    history = s.scalars(select(Call).where(Call.id != c.id, Call.items.any(CallDues.dues_id.in_(ids))).options(*_with_rows).order_by(Call.started_at.desc()).limit(30))
    audit(s, me.username, "call_viewed", f"call:{c.id}")
    return {**call_row(c), "summary": c.summary, "owner_words": c.owner_words, "callback_at": c.callback_at, "paid_date": c.paid_date, "original": c.original, "has_recording": bool(c.recording),
            "reply_gap_ms": c.reply_gap_ms, "reply_gap_max_ms": c.reply_gap_max_ms, "cost": c.cost,
            "turns": [{"who": t.who, "text": t.text, "at": t.at, "gap_ms": t.gap_ms, "interrupted": bool(t.interrupted)} for t in c.turns],
            "corrections": [{"by": x.by, "at": x.at, "why": x.why, "changes": x.changes} for x in c.corrections], "history": [call_row(h) for h in history]}


class Fix(BaseModel):
    main_outcome: Literal[OUTCOMES]  # type: ignore[valid-type]
    promised_date: date | None = None
    reason: Literal[REASONS] | None = None  # type: ignore[valid-type]
    flags: list[Literal[FLAGS]] = []  # type: ignore[valid-type]
    requests: list[Literal[REQUESTS]] = []  # type: ignore[valid-type]
    why: str = Field(min_length=3, max_length=500)


@app.post("/api/calls/{call_id}/correct")
def correct(call_id: str, body: Fix, me: Editor, s: DB) -> dict:
    c = visible_call(s, me, call_id)
    if c.state != "ended" or c.call_status not in reports.CONNECTED:
        raise HTTPException(409, "Only a finished, connected call can be corrected")
    if body.promised_date and body.main_outcome != "will_pay":
        raise HTTPException(422, "A promised date only goes with 'Will pay'")
    changes = {}
    for field in ("main_outcome", "promised_date", "reason", "flags", "requests"):
        old, new = getattr(c, field), getattr(body, field)
        if old != new:
            changes[field] = [str(old) if isinstance(old, date) else old, str(new) if isinstance(new, date) else new]
            setattr(c, field, new)
    if not changes:
        raise HTTPException(409, "Nothing was changed")
    c.corrections.append(Correction(by=me.username, why=body.why, changes=changes))
    service.sync_work(s, c)
    if "do_not_call" in body.requests:
        service.block_number(s, c.phone_hash, c.phone_last4, f"call:{c.id}", me.username)
    if c.campaign_id and "promised_date" in changes and body.promised_date and (campaign := s.get(Campaign, c.campaign_id)):
        service.plan_reminders(s, c, campaign.rules)
    audit(s, me.username, "outcome_corrected", f"call:{c.id}", fields=sorted(changes))
    return {}


@app.post("/api/calls/{call_id}/recording-link")
def recording_link(call_id: str, me: Me, s: DB) -> dict:
    c = visible_call(s, me, call_id)
    if not c.recording:
        raise HTTPException(404, "This call has no recording")
    return {"url": f"/api/recordings/{sign('recording', {'call': c.id, 'user': me.id})}", "expires_in": LINK_SECONDS}


@app.get("/api/recordings/{token}")
def recording(token: str, me: Me, s: DB) -> Response:
    data = unsign("recording", token, LINK_SECONDS)
    if not data or data["user"] != me.id:
        raise HTTPException(403, "This link has expired. Open the call again.")
    c = visible_call(s, me, data["call"])
    if not c.recording:
        raise HTTPException(404, "The recording file is missing")
    try:
        from app.core.storage import configured as storage_configured, get_recording
        if storage_configured():
            encrypted = get_recording(c.recording)
        else:
            path = config().recordings_dir / c.recording
            if not path.is_file():
                raise HTTPException(404, "The recording file is missing")
            encrypted = path.read_bytes()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, "Recording storage is temporarily unavailable") from exc
    audit(s, me.username, "recording_played", f"call:{c.id}")
    return Response(decrypt_bytes(encrypted), media_type="audio/ogg", headers={"Content-Disposition": 'inline; filename="call.ogg"'})


# --- worklist -------------------------------------------------------------------------
@app.get("/api/worklist")
def worklist(me: Me, s: DB, tab: str = "will_pay", ward: str | None = None, done: bool = False, mine: bool = False) -> dict:
    wards = my_wards(me, ward)

    def scope(query):
        query = query.where(WorkItem.done == done)
        if wards is not None:
            query = query.where(WorkItem.ward.in_(wards))
        return query.where(WorkItem.assigned_to == me.id) if mine else query
    counts = dict(s.execute(scope(select(WorkItem.tab, func.count()).group_by(WorkItem.tab))).all())
    query = scope(select(WorkItem).join(Call).where(WorkItem.tab == tab)).options(selectinload(WorkItem.call).options(*_with_rows), selectinload(WorkItem.notes), selectinload(WorkItem.assignee))
    order = (Call.promised_date.is_(None), Call.promised_date, Call.started_at) if tab == "will_pay" else (Call.started_at.desc(),)
    rows = [{"id": w.id, "ward": w.ward, "done": w.done, "assigned_to": w.assigned_to, "assignee": w.assignee.name if w.assignee else None, "summary": w.call.summary, "owner_words": w.call.owner_words,
             "notes": [{"by": n.by, "text": n.text, "at": n.at} for n in w.notes], "call": call_row(w.call)} for w in s.scalars(query.order_by(*order).limit(200))]
    people = s.scalars(select(User).where(User.active, User.role.in_(("officer", "supervisor"))).order_by(User.name))
    return {"counts": counts, "rows": rows, "officers": [{"id": u.id, "name": u.name, "wards": u.wards, "role": u.role} for u in people]}


def my_item(s: Session, me: User, item_id: int) -> WorkItem:
    item = s.get(WorkItem, item_id)
    wards = my_wards(me)
    if not item or wards is not None and item.ward not in wards:
        raise HTTPException(404, "Not found")
    return item


class ItemChange(BaseModel):
    done: bool | None = None
    assigned_to: int | None = None


@app.patch("/api/worklist/{item_id}")
def change_item(item_id: int, body: ItemChange, me: Editor, s: DB) -> dict:
    item = my_item(s, me, item_id)
    if "assigned_to" in body.model_fields_set:
        person = s.get(User, body.assigned_to) if body.assigned_to else None
        if body.assigned_to and (not person or not person.active or person.role == "auditor" or person.role == "officer" and item.ward not in person.wards):
            raise HTTPException(422, "That person does not work in this ward")
        item.assigned_to = body.assigned_to
    if body.done is not None:
        item.done = body.done
    audit(s, me.username, "worklist_changed", f"item:{item.id}", **body.model_dump(exclude_unset=True))
    return {}


class NoteIn(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


@app.post("/api/worklist/{item_id}/notes")
def add_note(item_id: int, body: NoteIn, me: Editor, s: DB) -> dict:
    item = my_item(s, me, item_id)
    item.notes.append(Note(by=me.username, text=body.text.strip()))
    audit(s, me.username, "note_added", f"item:{item.id}")
    return {}


# --- dues and campaigns ------------------------------------------------------------------
@app.post("/api/dues/upload")
def upload(me: Manager, s: DB, file: Annotated[UploadFile, File()]) -> dict:
    raw = file.file.read(20_000_001)
    if len(raw) > 20_000_000:
        raise HTTPException(413, "The file is larger than 20 MB. Split it by ward.")
    try:
        return service.import_dues(s, raw, me.username)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@app.get("/api/dues")
def dues_list(me: Me, s: DB, ward: str | None = None, q: str = "") -> dict:
    query = select(Dues)
    if (wards := my_wards(me, ward)) is not None:
        query = query.where(Dues.ward.in_(wards))
    if q:
        query = query.where(or_(Dues.property_id.icontains(q, autoescape=True), Dues.owner_name.icontains(q, autoescape=True)))
    total = s.scalar(select(func.count()).select_from(query.subquery()))
    return {"total": total, "rows": [{"id": d.id, "property_id": d.property_id, "owner": d.owner_name, "phone": mask(d.phone_last4), "amount": d.amount, "period": d.period, "ward": d.ward, "language": d.language,
                                     "paid_on": d.paid_on} for d in s.scalars(query.order_by(Dues.id).limit(100))]}


class CampaignIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    wards: list[str] = []
    period: str | None = None
    min_amount: float | None = Field(None, ge=0)
    max_amount: float | None = Field(None, ge=0)
    max_attempts: int | None = Field(None, ge=1, le=10)
    calls_at_once: int | None = Field(None, ge=1, le=100)
    window_start: str | None = Field(None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")  # left out: the hours in Settings
    window_end: str | None = Field(None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    test: bool = False  # any hour of any day, but only ever rings CONSENTED_NUMBERS


@app.get("/api/campaigns")
def campaigns(me: Me, s: DB) -> list[dict]:
    counts: dict[int, dict[str, int]] = defaultdict(dict)
    for cid, status, n in s.execute(select(Target.campaign_id, Target.status, func.count()).group_by(Target.campaign_id, Target.status)):
        counts[cid][status] = n
    skipped: dict[int, dict[str, int]] = defaultdict(dict)
    for cid, note, n in s.execute(select(Target.campaign_id, Target.note, func.count()).where(Target.status == "skipped").group_by(Target.campaign_id, Target.note)):
        skipped[cid][note] = n
    upcoming = dict(s.execute(select(Target.campaign_id, func.min(Target.next_at)).where(Target.status == "waiting").group_by(Target.campaign_id)).all())
    live = dict(s.execute(select(Call.campaign_id, func.count()).where(Call.state != "ended").group_by(Call.campaign_id)).all())
    return [{"id": c.id, "name": c.name, "status": c.status, "filters": c.filters, "rules": c.rules, "created_by": c.created_by, "created_at": c.created_at, "progress": counts[c.id], "skipped": skipped[c.id],
             "next_at": upcoming.get(c.id), "live": live.get(c.id, 0), "window_open": service.window_open(c.rules, now())} for c in s.scalars(select(Campaign).order_by(Campaign.id.desc()))]


@app.post("/api/campaigns")
def create_campaign(body: CampaignIn, me: Manager, s: DB) -> dict:
    if body.min_amount is not None and body.max_amount is not None and body.min_amount > body.max_amount:
        raise HTTPException(422, "The lowest amount is above the highest amount")
    rules = {k: v for k, v in settings(s).items() if not k.startswith("rate_") and k != "retention_days"}
    rules.update({k: v for k in ("max_attempts", "calls_at_once", "window_start", "window_end") if (v := getattr(body, k)) is not None})
    if rules["window_start"] >= rules["window_end"]:
        raise HTTPException(422, "Calling hours must end after they start")
    rules["test"] = body.test
    c = Campaign(name=body.name.strip(), created_by=me.username, rules=rules, filters=body.model_dump(include={"wards", "period", "min_amount", "max_amount"}, exclude_none=True))
    s.add(c)
    s.flush()
    audit(s, me.username, "campaign_created", f"campaign:{c.id}", hours="any (test)" if body.test else f"{rules['window_start']}-{rules['window_end']}")
    return {"id": c.id}


@app.post("/api/campaigns/{campaign_id}/{action}")
def drive_campaign(campaign_id: int, action: Literal["start", "pause", "stop"], me: Manager, s: DB) -> dict:
    c = s.get(Campaign, campaign_id, with_for_update=True)
    if not c:
        raise HTTPException(404, "Campaign not found")
    if c.status == "stopped" or action == "pause" and c.status != "running":
        raise HTTPException(409, f"This campaign is {c.status}")
    if action == "start":
        service.start_campaign(s, c, me.username)
    else:
        c.status = "paused" if action == "pause" else "stopped"
        audit(s, me.username, f"campaign_{c.status}", f"campaign:{c.id}")
    return {}


# --- files out ------------------------------------------------------------------------------
def file(data: bytes | str, media: str, name: str) -> Response:
    return Response(data, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/export/outcomes.csv")
def export(request: Request, me: Me, s: DB, ward: str | None = None, start: Day = None, end: Day = None) -> Response:
    end = end or service.today()
    start = start or end - timedelta(days=29)
    audit(s, me.username, "outcomes_exported", start=start, end=end, ward=ward or "all")
    return file("\ufeff" + reports.outcomes_csv(s, my_wards(me, ward), start, end, str(request.base_url).rstrip("/")), "text/csv; charset=utf-8", f"outcomes-{start}-to-{end}.csv")


@app.get("/api/reports/weekly.{kind}")
def weekly(kind: Literal["xlsx", "pdf"], me: Me, s: DB, start: Day = None, ward: str | None = None) -> Response:
    today = service.today()
    start = start or today - timedelta(days=today.weekday())
    audit(s, me.username, "report_downloaded", kind=kind, start=start)
    if kind == "pdf":
        return file(reports.weekly_pdf(s, my_wards(me, ward), start), "application/pdf", f"weekly-{start}.pdf")
    return file(reports.weekly_xlsx(s, my_wards(me, ward), start), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", f"weekly-{start}.xlsx")


# --- administration ---------------------------------------------------------------------------
class SettingsIn(BaseModel):
    max_attempts: int = Field(ge=1, le=10)
    window_start: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    window_end: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    call_on_sundays: bool
    holidays: list[date]
    retry_gap_days: int = Field(ge=1, le=30)
    reminder_days_before: int = Field(ge=0, le=30)
    reminder_days_after: int = Field(ge=0, le=30)
    calls_at_once: int = Field(ge=1, le=100)
    retention_days: int = Field(ge=1, le=3650)
    rate_phone_per_min: float = Field(ge=0, le=100)


@app.get("/api/settings")
def read_settings(me: Reader, s: DB) -> dict:
    blocked = s.scalar(select(func.count()).select_from(DoNotCall))
    return {"values": settings(s), "wards": [{"name": w.name, "control": w.control} for w in s.scalars(select(Ward).order_by(Ward.name))], "do_not_call": blocked,
            "users": [{"id": u.id, "username": u.username, "name": u.name, "role": u.role, "wards": u.wards, "active": u.active} for u in s.scalars(select(User).order_by(User.id))]}


@app.put("/api/settings")
def save_settings(body: SettingsIn, me: Admin, s: DB) -> dict:
    if body.window_start >= body.window_end:
        raise HTTPException(422, "Calling hours must end after they start")
    new, old = body.model_dump(mode="json"), settings(s)
    changed = [k for k, v in new.items() if old[k] != v]
    for key in changed:
        s.merge(Setting(key=key, value=new[key]))
    audit(s, me.username, "settings_changed", fields=changed)
    return {}


@app.put("/api/wards/{name}")
def ward_control(name: str, control: bool, me: Admin, s: DB) -> dict:
    w = s.get(Ward, name)
    if not w:
        raise HTTPException(404, "Ward not found")
    w.control = control
    audit(s, me.username, "ward_control_changed", f"ward:{name}", control=control)
    return {}


class UserIn(BaseModel):
    username: str = Field(pattern=r"^[a-z0-9._-]{3,60}$")
    name: str = Field(min_length=2, max_length=120)
    role: Literal["officer", "supervisor", "administrator", "auditor"]
    wards: list[str] = []
    password: str = Field(min_length=12, max_length=200)


@app.post("/api/users")
def add_user(body: UserIn, me: Admin, s: DB) -> dict:
    if s.scalar(select(User).where(User.username == body.username)):
        raise HTTPException(409, "That username is taken")
    s.add(User(**body.model_dump(exclude={"password"}), password_hash=hash_password(body.password)))
    audit(s, me.username, "user_added", f"user:{body.username}", role=body.role)
    return {}


@app.post("/api/users/{user_id}/active")
def set_active(user_id: int, active: bool, me: Admin, s: DB) -> dict:
    u = s.get(User, user_id)
    if not u or u.id == me.id:
        raise HTTPException(409, "You cannot change this account")
    u.active = active
    audit(s, me.username, "user_changed", f"user:{u.username}", active=active)
    return {}


class BlockIn(BaseModel):
    phone: str = Field(max_length=20)


@app.post("/api/do-not-call")
def block(body: BlockIn, me: Editor, s: DB) -> dict:
    phone = normalise_phone(body.phone)
    if not phone:
        raise HTTPException(422, "Not a valid Indian mobile number")
    service.block_number(s, phone_hash(phone), phone[-4:], f"user:{me.username}", me.username)
    return {}


@app.get("/api/audit")
def audit_log(me: Reader, s: DB, page: int = Query(1, ge=1), action: str | None = None) -> dict:
    query = select(Audit)
    if action:
        query = query.where(Audit.action == action)
    total = s.scalar(select(func.count()).select_from(query.subquery()))
    rows = s.scalars(query.order_by(Audit.id.desc()).offset((page - 1) * 100).limit(100))
    return {"total": total, "intact": audit_intact(s), "actions": sorted(s.scalars(select(Audit.action).distinct())),
            "rows": [{"id": a.id, "at": a.at, "who": a.who, "action": a.action, "subject": a.subject, "detail": json.loads(a.detail)} for a in rows]}


# --- controlled agent simulations ----------------------------------------------------------------
class SimulationCall(BaseModel):
    dues_id: int
    language: Literal["kn", "hi", "en"] | None = None


_active_simulations: dict[str, tuple[Brain, list[dict], int, float]] = {}  # typed simulation sessions, held in this process


def _eligible_owner_dues_for_simulation(s: Session, me: User, dues_id: int) -> list[Dues]:
    if not config().demo_mode:
        raise HTTPException(403, "Call simulations are switched off outside demo mode")
    d = s.get(Dues, dues_id)
    wards = my_wards(me)
    if not d or wards is not None and d.ward not in wards:
        raise HTTPException(404, "Owner not found")
    found = service.owner_dues(s, d.phone_hash, d.owner_key)
    if not found:
        raise HTTPException(409, "Nothing is due for this owner, or the ward is marked 'not called'")
    return found


@app.post("/api/simulations/text")
def start_text_simulation(body: SimulationCall, me: Editor, s: DB) -> dict:
    dues = _eligible_owner_dues_for_simulation(s, me, body.dues_id)
    call = service.new_call(s, dues, "text", who=me.username)
    assert call
    facts = service.facts_for(s, call)
    facts.language = body.language or facts.language
    call.state, call.answered_at = "talking", now()
    brain = Brain(CallFlow(facts), language_model())
    text = brain.opening()
    for old in [k for k, v in _active_simulations.items() if time.time() - v[3] > 1800]:
        _active_simulations.pop(old)
    _active_simulations[call.id] = (brain, [{"who": "agent", "text": text, "at": now()}], me.id, time.time())
    return {"call_id": call.id, "text": text, "model": brain.model is not None}


class Said(BaseModel):
    text: str = Field(default="", max_length=500)  # empty: the owner stayed silent


def _simulation_session(call_id: str, me: User) -> tuple[Brain, list[dict]]:
    entry = _active_simulations.get(call_id)
    if not entry or entry[2] != me.id:
        raise HTTPException(404, "This simulation session is no longer active")
    return entry[0], entry[1]


@app.post("/api/simulations/text/{call_id}/messages")
def continue_text_simulation(call_id: str, body: Said, me: Editor, s: DB) -> dict:
    brain, turns = _simulation_session(call_id, me)
    started = time.monotonic()
    if body.text.strip():
        turns.append({"who": "owner", "text": body.text.strip(), "at": now()})
        if brain.model:
            brain.model = language_model()  # each request has its own event loop, so its own client
        answer = asyncio.run(brain.reply(body.text))
    else:
        answer = brain.flow.silence().text
    turns.append({"who": "agent", "text": answer, "at": now()})
    if brain.flow.ended:
        _active_simulations.pop(call_id, None)
        service.finish_call(s, call_id, brain.flow.finish(), turns)
    return {"text": answer, "ended": brain.flow.ended, "language": brain.flow.language, "source": brain.last_source, "ms": int((time.monotonic() - started) * 1000)}


@app.post("/api/simulations/text/{call_id}/end")
def end_text_simulation(call_id: str, me: Editor, s: DB) -> dict:
    brain, turns = _simulation_session(call_id, me)
    _active_simulations.pop(call_id, None)
    service.finish_call(s, call_id, brain.flow.finish(), turns)
    return {}


@app.post("/api/simulations/voice")
def start_voice_simulation(body: SimulationCall, me: Editor, s: DB) -> dict:
    """Talk to the agent from this browser's microphone."""
    from livekit import api

    from app.voice.dialer import AGENT_NAME
    c = config()
    if not c.voice_ready:
        raise HTTPException(409, "Voice is not set up yet. Add the LiveKit and Sarvam keys to backend/.env")
    call = service.new_call(s, _eligible_owner_dues_for_simulation(s, me, body.dues_id), "browser", who=me.username)
    assert call
    room = f"call-{call.id}"
    token = (api.AccessToken(c.livekit_api_key, c.livekit_api_secret).with_identity("owner").with_ttl(timedelta(minutes=10))
             .with_grants(api.VideoGrants(room_join=True, room=room, can_publish=True, can_subscribe=True))
             .with_room_config(api.RoomConfiguration(agents=[api.RoomAgentDispatch(agent_name=AGENT_NAME, metadata=json.dumps({"call_id": call.id}))])).to_jwt())
    return {"call_id": call.id, "url": c.livekit_public_url or c.livekit_url, "token": token}


@app.post("/api/simulations/invitations")
def create_simulation_invitation(body: SimulationCall, request: Request, me: Editor, s: DB) -> dict:
    """Create a short-lived browser link for a synthetic-owner conversation with Sophia."""
    c = config()
    if not c.voice_ready:
        raise HTTPException(409, "Browser voice is not configured. LiveKit and Sarvam credentials are required.")
    call = service.new_call(s, _eligible_owner_dues_for_simulation(s, me, body.dues_id), "browser", who=me.username)
    assert call
    invite = sign("browser_call_invite", {"call_id": call.id})
    base = str(request.base_url).rstrip("/")
    return {"call_id": call.id, "invite_url": f"{base}/join?invite={invite}", "expires_in": 900}


@app.post("/api/simulations/invitations/{invite}")
def redeem_simulation_invitation(invite: str) -> dict:
    """Redeem a short-lived invite and return a narrowly scoped LiveKit token."""
    from livekit import api
    from app.voice.dialer import AGENT_NAME

    data = unsign("browser_call_invite", invite, max_age=900)
    if not data or not isinstance(data.get("call_id"), str):
        raise HTTPException(410, "This call link has expired. Ask the officer for a new link.")
    c = config()
    if not c.voice_ready:
        raise HTTPException(503, "Browser voice is temporarily unavailable.")
    call_id = data["call_id"]
    with session() as s:
        call = s.get(Call, call_id)
        if call is None or call.state == "ended":
            raise HTTPException(410, "This call is no longer available.")
        if call.channel != "browser":
            raise HTTPException(403, "This link is not a browser call.")
    room = f"call-{call_id}"
    token = (api.AccessToken(c.livekit_api_key, c.livekit_api_secret).with_identity("owner").with_ttl(timedelta(minutes=10))
             .with_grants(api.VideoGrants(room_join=True, room=room, can_publish=True, can_subscribe=True))
             .with_room_config(api.RoomConfiguration(agents=[api.RoomAgentDispatch(agent_name=AGENT_NAME, metadata=json.dumps({"call_id": call_id}))])).to_jwt())
    return {"call_id": call_id, "url": c.livekit_public_url or c.livekit_url, "token": token}


@app.post("/api/simulations/phone")
def start_phone_simulation(body: SimulationCall, me: Manager) -> dict:
    """Ring a consented phone once, at any hour: only numbers on the consent list get this far."""
    from app.voice.dialer import dispatch_agent
    if not config().phone_ready:
        raise HTTPException(409, "Phone calling is not set up yet. Add the SIP trunk to backend/.env")
    with session() as s:
        dues = _eligible_owner_dues_for_simulation(s, me, body.dues_id)
        if dues[0].phone not in config().consented:
            raise HTTPException(409, "This number is not on the consent list (CONSENTED_NUMBERS), so it cannot be called in a demo")
        if s.get(DoNotCall, dues[0].phone_hash):
            raise HTTPException(409, "This number asked not to be called")
        call = service.new_call(s, dues, "phone", who=me.username)
        if not call:
            raise HTTPException(409, "This number is already on a call")
        call_id = call.id
    try:
        asyncio.run(dispatch_agent(call_id))
    except Exception:
        from app.conversation.flow import Result
        with session() as s:
            service.finish_call(s, call_id, Result(call_status="failed", summary="The voice server did not answer."), [])
        raise HTTPException(502, "The voice server did not answer. Is LiveKit running?") from None
    return {"call_id": call_id}


@app.get("/api/calls/{call_id}/state")
def call_state(call_id: str, me: Me, s: DB) -> dict:
    return {"state": visible_call(s, me, call_id).state}


# --- the built screens, when present ------------------------------------------------------------------
SCREENS = (ROOT.parent / "frontend" / "out").resolve()


@app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
def screens(path: str) -> FileResponse:
    if path.startswith("api/") or not SCREENS.is_dir():
        raise HTTPException(404)
    for name in (path or "index.html", f"{path}.html"):
        target = (SCREENS / name).resolve()
        if target.is_file() and target.is_relative_to(SCREENS):
            forever = path.startswith("_next/static/")  # these names change with their content
            return FileResponse(target, headers={"Cache-Control": "public, max-age=31536000, immutable" if forever else "no-cache"})
    return FileResponse(SCREENS / "404.html", status_code=404)
