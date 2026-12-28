"""Sample data for the demo:  python -m app.seed

Owners, properties and amounts are made up. Phone numbers are placeholders; to
ring a real phone, put that person's number in the CSV, with their agreement,
and in CONSENTED_NUMBERS.
"""
from __future__ import annotations

import asyncio
import secrets

from sqlalchemy import select

from app.core.config import ROOT, config
from app.db.db import Campaign, User, Ward, session, settings
from app.core.security import hash_password
from app.services.service import import_dues, start_campaign

USERS = [("officer", "Officer, Rajajinagar", "officer", ["Rajajinagar", "Malleshwaram"]), ("supervisor", "Revenue Supervisor", "supervisor", []),
         ("admin", "Administrator", "administrator", []), ("auditor", "Auditor", "auditor", [])]


def main() -> None:
    if not config().demo_mode:
        raise SystemExit("Sample data is only for DEMO_MODE=true")
    with session() as s:
        if s.scalar(select(User.id).limit(1)):
            raise SystemExit("This database already has users. Delete data/demo.db to start again.")
        logins = []
        for username, name, role, wards in USERS:
            password = secrets.token_urlsafe(12)
            logins.append(f"{username:<12}{password}")
            s.add(User(username=username, name=name, role=role, wards=wards, password_hash=hash_password(password)))
        report = import_dues(s, (ROOT / "data" / "sample_dues.csv").read_bytes(), "seed")
        s.get_one(Ward, "Nagarabhavi").control = True
        c = Campaign(name="December reminder (sample)", created_by="supervisor", filters={}, rules={**settings(s), "window_start": "00:00", "window_end": "23:59", "call_on_sundays": True, "holidays": [], "calls_at_once": 5})
        s.add(c)
        s.flush()
        start_campaign(s, c, "seed")
    if config().dialer == "simulate":
        from app.voice.dialer import tick
        asyncio.run(tick())
        with session() as s:
            c = s.get_one(Campaign, 1)
            c.rules = {k: v for k, v in settings(s).items()}  # back to real calling hours
    path = ROOT / "data" / "demo-logins.txt"
    path.touch(mode=0o600)
    path.write_text("\n".join(logins) + "\n")
    print(f"Loaded {report['new']} sample dues. Sign-in details are in {path}")


if __name__ == "__main__":
    main()
