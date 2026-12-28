"""Tables, plus an audit log the database itself refuses to change."""
from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from functools import lru_cache
from typing import Any

from sqlalchemy import JSON, Date, DateTime, Engine, ForeignKey, Index, Numeric, String, Text, TypeDecorator, UniqueConstraint, create_engine, event, inspect, select, text
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker

from app.core.config import DEFAULT_SETTINGS, ROOT, config
from app.core.security import decrypt, encrypt


def now() -> datetime:
    return datetime.now(UTC)


class Moment(TypeDecorator):
    """Always UTC and timezone-aware, on SQLite as well as PostgreSQL."""
    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        return value.astimezone(UTC) if value else None

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        return value.replace(tzinfo=UTC) if value and value.tzinfo is None else value


class Secret(TypeDecorator):
    """Text encrypted before it reaches the database."""
    impl = Text
    cache_ok = True

    def process_bind_param(self, value: str | None, dialect: Any) -> str | None:
        return encrypt(value) if value is not None else None

    def process_result_value(self, value: str | None, dialect: Any) -> str | None:
        return decrypt(value) if value is not None else None


class Base(DeclarativeBase):
    type_annotation_map = {dict: JSON, list: JSON, datetime: Moment, date: Date, Decimal: Numeric(14, 2)}


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(60), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(20))  # officer | supervisor | administrator | auditor
    wards: Mapped[list] = mapped_column(default=list)  # officers only
    password_hash: Mapped[str] = mapped_column(String(200))
    active: Mapped[bool] = mapped_column(default=True)


class Ward(Base):
    __tablename__ = "wards"
    name: Mapped[str] = mapped_column(String(80), primary_key=True)
    control: Mapped[bool] = mapped_column(default=False)  # "not called", for comparison


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON)


class Dues(Base):
    __tablename__ = "dues"
    __table_args__ = (UniqueConstraint("property_id", "period"), Index("ix_dues_owner", "phone_hash", "owner_key"))
    id: Mapped[int] = mapped_column(primary_key=True)
    property_id: Mapped[str] = mapped_column(String(60))
    period: Mapped[str] = mapped_column(String(20))
    owner_name: Mapped[str] = mapped_column(String(160))
    owner_key: Mapped[str] = mapped_column(String(160))  # lower-case name: one call per owner and number
    phone: Mapped[str] = mapped_column(Secret)
    phone_hash: Mapped[str] = mapped_column(String(64))
    phone_last4: Mapped[str] = mapped_column(String(4))
    amount: Mapped[Decimal]
    ward: Mapped[str] = mapped_column(ForeignKey("wards.name"), index=True)
    language: Mapped[str] = mapped_column(String(2), default="kn")
    last_payment_date: Mapped[date | None]
    paid_on: Mapped[date | None]
    paid_amount: Mapped[Decimal] = mapped_column(default=Decimal(0))
    updated_at: Mapped[datetime] = mapped_column(default=now)


class DoNotCall(Base):
    __tablename__ = "do_not_call"
    phone_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    phone_last4: Mapped[str] = mapped_column(String(4))
    source: Mapped[str] = mapped_column(String(80))
    at: Mapped[datetime] = mapped_column(default=now)


class Campaign(Base):
    __tablename__ = "campaigns"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(12), default="draft")  # draft | running | paused | stopped | finished
    filters: Mapped[dict] = mapped_column(default=dict)
    rules: Mapped[dict] = mapped_column(default=dict)
    created_by: Mapped[str] = mapped_column(String(60))
    created_at: Mapped[datetime] = mapped_column(default=now)


class Target(Base):
    """One owner on one number inside a campaign: the unit that gets dialled."""
    __tablename__ = "targets"
    __table_args__ = (UniqueConstraint("campaign_id", "phone_hash", "owner_key", "kind", "for_date"), Index("ix_targets_queue", "status", "next_at"))
    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id"))
    phone_hash: Mapped[str] = mapped_column(String(64))
    owner_key: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(16), default="first")  # first | reminder_before | reminder_after
    for_date: Mapped[str] = mapped_column(String(10), default="")  # promised date a reminder belongs to
    status: Mapped[str] = mapped_column(String(10), default="waiting")  # waiting | dialling | done | skipped
    note: Mapped[str] = mapped_column(String(80), default="")
    attempts: Mapped[int] = mapped_column(default=0)
    next_at: Mapped[datetime] = mapped_column(default=now)
    campaign: Mapped[Campaign] = relationship()


class ActiveLine(Base):
    """A number being dialled right now. The primary key makes a second parallel call impossible."""
    __tablename__ = "active_lines"
    phone_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    call_id: Mapped[str] = mapped_column(String(36))
    since: Mapped[datetime] = mapped_column(default=now)


class Call(Base):
    __tablename__ = "calls"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    target_id: Mapped[int | None] = mapped_column(ForeignKey("targets.id"))
    campaign_id: Mapped[int | None] = mapped_column(ForeignKey("campaigns.id"), index=True)
    channel: Mapped[str] = mapped_column(String(10))  # phone | browser | text | simulated
    kind: Mapped[str] = mapped_column(String(16), default="first")
    attempt: Mapped[int] = mapped_column(default=1)
    owner_name: Mapped[str] = mapped_column(String(160))
    owner_key: Mapped[str] = mapped_column(String(160))
    phone_hash: Mapped[str] = mapped_column(String(64), index=True)
    phone_last4: Mapped[str] = mapped_column(String(4))
    started_at: Mapped[datetime] = mapped_column(default=now, index=True)
    answered_at: Mapped[datetime | None]
    ended_at: Mapped[datetime | None]
    state: Mapped[str] = mapped_column(String(12), default="dialling")  # dialling | talking | ended
    call_status: Mapped[str | None] = mapped_column(String(16))
    main_outcome: Mapped[str | None] = mapped_column(String(20), index=True)
    promised_date: Mapped[date | None]
    paid_date: Mapped[date | None]
    reason: Mapped[str | None] = mapped_column(String(20))
    flags: Mapped[list] = mapped_column(default=list)
    requests: Mapped[list] = mapped_column(default=list)
    callback_at: Mapped[datetime | None]
    language: Mapped[str | None] = mapped_column(String(10))
    summary: Mapped[str | None] = mapped_column(Secret)
    owner_words: Mapped[str | None] = mapped_column(Secret)
    original: Mapped[dict | None] = mapped_column(JSON)  # as the agent saved it; never edited
    recording: Mapped[str | None] = mapped_column(String(60))
    reply_gap_ms: Mapped[int | None]  # median
    reply_gap_max_ms: Mapped[int | None]
    cost: Mapped[Decimal] = mapped_column(Numeric(10, 4), default=Decimal(0))
    items: Mapped[list[CallDues]] = relationship(cascade="all, delete-orphan")
    turns: Mapped[list[Turn]] = relationship(cascade="all, delete-orphan", order_by="Turn.seq")
    work: Mapped[list[WorkItem]] = relationship(cascade="all, delete-orphan", back_populates="call")
    corrections: Mapped[list[Correction]] = relationship(cascade="all, delete-orphan", order_by="Correction.id")


class CallDues(Base):
    __tablename__ = "call_dues"
    call_id: Mapped[str] = mapped_column(ForeignKey("calls.id"), primary_key=True)
    dues_id: Mapped[int] = mapped_column(ForeignKey("dues.id"), primary_key=True, index=True)
    amount: Mapped[Decimal]  # as spoken on the call
    dues: Mapped[Dues] = relationship()


class Turn(Base):
    __tablename__ = "turns"
    call_id: Mapped[str] = mapped_column(ForeignKey("calls.id"), primary_key=True)
    seq: Mapped[int] = mapped_column(primary_key=True)
    who: Mapped[str] = mapped_column(String(6))  # agent | owner
    text: Mapped[str] = mapped_column(Secret)
    at: Mapped[datetime] = mapped_column(default=now)
    gap_ms: Mapped[int | None]
    interrupted: Mapped[bool | None]  # the owner spoke over this; text holds only what was heard


class WorkItem(Base):
    __tablename__ = "work_items"
    __table_args__ = (UniqueConstraint("call_id", "tab", "ward"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    call_id: Mapped[str] = mapped_column(ForeignKey("calls.id"))
    tab: Mapped[str] = mapped_column(String(12), index=True)  # will_pay | needs_help | disputes | corrections
    ward: Mapped[str] = mapped_column(String(80), index=True)
    assigned_to: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    done: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(default=now)
    call: Mapped[Call] = relationship(back_populates="work")
    assignee: Mapped[User | None] = relationship()
    notes: Mapped[list[Note]] = relationship(cascade="all, delete-orphan", order_by="Note.id")


class Note(Base):
    __tablename__ = "notes"
    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("work_items.id"))
    by: Mapped[str] = mapped_column(String(60))
    text: Mapped[str] = mapped_column(Secret)
    at: Mapped[datetime] = mapped_column(default=now)


class Correction(Base):
    __tablename__ = "corrections"
    id: Mapped[int] = mapped_column(primary_key=True)
    call_id: Mapped[str] = mapped_column(ForeignKey("calls.id"))
    by: Mapped[str] = mapped_column(String(60))
    why: Mapped[str] = mapped_column(Secret)
    changes: Mapped[dict]
    at: Mapped[datetime] = mapped_column(default=now)


class Audit(Base):
    __tablename__ = "audit"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[str] = mapped_column(String(40))
    who: Mapped[str] = mapped_column(String(60))
    action: Mapped[str] = mapped_column(String(40), index=True)
    subject: Mapped[str] = mapped_column(String(120))
    detail: Mapped[str] = mapped_column(Text)
    previous: Mapped[str] = mapped_column(String(64))
    digest: Mapped[str] = mapped_column(String(64))


def _digest(previous: str, at: str, who: str, action: str, subject: str, detail: str) -> str:
    return hashlib.sha256(json.dumps([previous, at, who, action, subject, detail]).encode()).hexdigest()


def audit(s: Session, who: str, action: str, subject: str = "", **detail: Any) -> None:
    """Append one line. Never pass names, phone numbers or transcripts in detail."""
    if s.get_bind().dialect.name == "postgresql":
        s.execute(text("SELECT pg_advisory_xact_lock(7017)"))  # one writer, so the chain cannot fork
    previous = s.scalar(select(Audit.digest).order_by(Audit.id.desc()).limit(1)) or ""
    at, body = now().isoformat(), json.dumps(detail, default=str, sort_keys=True)
    s.add(Audit(at=at, who=who, action=action, subject=subject, detail=body, previous=previous, digest=_digest(previous, at, who, action, subject, body)))
    s.flush()


def audit_intact(s: Session) -> bool:
    previous = ""
    for a in s.scalars(select(Audit).order_by(Audit.id)).yield_per(1000):
        if a.previous != previous or a.digest != _digest(previous, a.at, a.who, a.action, a.subject, a.detail):
            return False
        previous = a.digest
    return True


_GUARDS = {
    "sqlite": [f"CREATE TRIGGER IF NOT EXISTS audit_no_{op} BEFORE {op} ON audit BEGIN SELECT RAISE(ABORT, 'audit log cannot be changed'); END" for op in ("update", "delete")],
    "postgresql": [
        "CREATE OR REPLACE FUNCTION audit_locked() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'audit log cannot be changed'; END $$",
        "CREATE OR REPLACE TRIGGER audit_locked BEFORE UPDATE OR DELETE OR TRUNCATE ON audit FOR EACH STATEMENT EXECUTE FUNCTION audit_locked()",
    ],
}


def make_engine(url: str) -> Engine:
    if not url.startswith("sqlite"):
        # The project installs psycopg 3 (not psycopg2). Neon supplies a
        # postgresql:// URL, so select SQLAlchemy's psycopg 3 dialect explicitly.
        if url.startswith("postgres://"):
            url = "postgresql+psycopg://" + url.removeprefix("postgres://")
        elif url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url.removeprefix("postgresql://")
        return create_engine(url, pool_pre_ping=True)
    engine = create_engine(url, connect_args={"timeout": 30, "check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _connect(connection: Any, _: Any) -> None:
        connection.isolation_level = None  # we issue BEGIN ourselves
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")

    @event.listens_for(engine, "begin")
    def _begin(connection: Any) -> None:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
    return engine


@lru_cache
def engine() -> Engine:
    (ROOT / "data").mkdir(exist_ok=True)
    e = make_engine(config().database_url)
    Base.metadata.create_all(e)
    with e.begin() as c:
        if not any(col["name"] == "interrupted" for col in inspect(c).get_columns("turns")):  # databases made before Dec 2026
            c.exec_driver_sql("ALTER TABLE turns ADD COLUMN " + ("IF NOT EXISTS " if e.dialect.name == "postgresql" else "") + "interrupted BOOLEAN")
        for statement in _GUARDS[e.dialect.name]:
            c.exec_driver_sql(statement)
    return e


@contextmanager
def session() -> Iterator[Session]:
    with sessionmaker(engine(), expire_on_commit=False)() as s, s.begin():
        yield s


def settings(s: Session) -> dict[str, Any]:
    return {**DEFAULT_SETTINGS, **{r.key: r.value for r in s.scalars(select(Setting))}}
