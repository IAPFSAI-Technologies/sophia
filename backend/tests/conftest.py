"""Every test run uses its own empty database and never the demo one or a real .env key."""
import os
import tempfile
from pathlib import Path

import pytest

_tmp = Path(tempfile.mkdtemp())
os.environ.update(DATABASE_URL=os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{_tmp / 'test.db'}", RECORDINGS_DIR=str(_tmp / "rec"), DEMO_MODE="true", DIALER="simulate", LLM_PROVIDER="none",
                  SARVAM_API_KEY="", LIVEKIT_URL="", LIVEKIT_API_KEY="", LIVEKIT_API_SECRET="", SIP_TRUNK_ID="", CONSENTED_NUMBERS="9000000001", INITIAL_ADMIN_SETUP_TOKEN="test-initial-admin-setup-token-with-32-bytes")
if not os.environ.get("DATA_KEY"):
    from cryptography.fernet import Fernet
    os.environ["DATA_KEY"] = Fernet.generate_key().decode()

HEAD = "property_id,owner_name,phone,amount_due,period,ward,preferred_language,last_payment_date\n"


@pytest.fixture
def clean():
    from app.api import api
    from app.db import db
    db.Base.metadata.drop_all(db.engine())
    db.engine.cache_clear()
    api._failures.clear()
    api._active_simulations.clear()
    yield
