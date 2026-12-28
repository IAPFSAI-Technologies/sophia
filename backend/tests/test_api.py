import json
import threading
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.services import service
from app.api.api import app
from app.core.config import config
from app.db.db import Audit, Call, Dues, User, session
from app.conversation.flow import Result
from app.core.security import encrypt_bytes, hash_password
from .conftest import HEAD
from .test_service import OWNERS, campaign, claim, load

PASSWORD = "a-long-test-password"


@pytest.fixture
def people(clean):
    with session() as s:
        for name, role, wards in (("off", "officer", ["Rajajinagar"]), ("sup", "supervisor", []), ("adm", "administrator", []), ("aud", "auditor", [])):
            s.add(User(username=name, name=name, role=role, wards=wards, password_hash=hash_password(PASSWORD)))

    def sign_in(name: str) -> TestClient:
        c = TestClient(app)
        assert c.post("/api/login", json={"username": name, "password": PASSWORD}).status_code == 200
        return c
    return sign_in


def saved_call(ward="Rajajinagar", **kw) -> str:
    with session() as s:
        d = s.scalars(select(Dues).where(Dues.ward == ward)).first()
        c = service.new_call(s, service.owner_dues(s, d.phone_hash, d.owner_key), "simulated")
        config().recordings_dir.mkdir(parents=True, exist_ok=True)
        (config().recordings_dir / f"{c.id}.enc").write_bytes(encrypt_bytes(b"OggS-audio"))
        service.finish_call(s, c.id, Result(call_status="completed", **{"main_outcome": "will_pay", "language": "kannada", **kw}), [{"who": "agent", "text": "hi"}], recording=f"{c.id}.enc")
        return c.id


def test_health_is_public_and_checks_database_and_storage(clean, monkeypatch):
    from app.core import storage

    monkeypatch.setattr(storage, "configured", lambda: True)
    monkeypatch.setattr(storage, "check_storage", lambda: None)
    response = TestClient(app).get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok", "object_storage": "ok"}


def test_health_fails_when_neon_storage_is_not_configured(clean, monkeypatch):
    from app.core import storage

    monkeypatch.setattr(storage, "configured", lambda: False)
    response = TestClient(app).get("/api/health")
    assert response.status_code == 503


def test_everything_needs_sign_in(clean):
    c = TestClient(app)
    for route in app.routes:
        path = getattr(route, "path", "")
        if path.startswith("/api") and path not in ("/api/login", "/api/logout", "/api/health", "/api/setup/status", "/api/setup/admin", "/api/simulations/invitations/{invite}"):
            method = next(iter(route.methods - {"HEAD"}))
            url = path.replace("{kind}", "pdf").replace("{action}", "start").replace("{campaign_id}", "1").replace("{item_id}", "1").replace("{user_id}", "1")
            assert c.request(method, url).status_code == 401, path


def test_login_is_throttled(people):
    c = TestClient(app)
    codes = [c.post("/api/login", json={"username": "off", "password": "x"}).status_code for _ in range(7)]
    assert codes[:6] == [401] * 6 and codes[6] == 429


def test_officer_sees_only_own_wards(people):
    load()
    mine, other = saved_call(), saved_call("Vijayanagar")
    off = people("off")
    assert off.get(f"/api/calls/{mine}").status_code == 200
    assert off.get(f"/api/calls/{other}").status_code == 404
    assert off.post(f"/api/calls/{other}/recording-link").status_code == 404
    assert off.get("/api/calls").json()["total"] == 1
    assert off.get("/api/calls?ward=Vijayanagar").json()["total"] == 0
    assert {w["ward"] for w in off.get("/api/dashboard").json()["wards"]} == {"Rajajinagar"}
    assert "Vijayanagar" not in off.get("/api/export/outcomes.csv").text
    assert {r["ward"] for r in off.get("/api/worklist").json()["rows"]} == {"Rajajinagar"}
    assert "9000000001" not in off.get("/api/dues").text + off.get(f"/api/calls/{mine}").text


def test_auditor_can_only_read(people):
    load()
    call = saved_call()
    aud = people("aud")
    assert aud.get("/api/audit").json()["intact"] is True
    assert aud.post(f"/api/calls/{call}/correct", json={"main_outcome": "refuses", "why": "test"}).status_code == 403
    assert aud.post("/api/campaigns", json={"name": "xx"}).status_code == 403
    assert aud.post("/api/do-not-call", json={"phone": "9000000001"}).status_code == 403
    assert people("off").get("/api/audit").status_code == 403


def test_recording_link_is_personal_and_expires(people, monkeypatch):
    load()
    call = saved_call()
    off, sup = people("off"), people("sup")
    url = off.post(f"/api/calls/{call}/recording-link").json()["url"]
    assert off.get(url).content == b"OggS-audio"
    assert sup.get(url).status_code == 403 and TestClient(app).get(url).status_code == 401
    import app.api.api as api
    monkeypatch.setattr(api, "LINK_SECONDS", -1)
    assert off.get(url).status_code == 403
    with session() as s:
        assert s.scalar(select(Audit).where(Audit.action == "recording_played")).who == "off"


def test_correction_keeps_the_original_and_moves_the_work(people):
    load()
    call = saved_call()
    off = people("off")
    body = {"main_outcome": "disputes_dues", "flags": ["disputed_assessment"], "why": "Heard on the recording"}
    assert off.post(f"/api/calls/{call}/correct", json=body).status_code == 200
    page = off.get(f"/api/calls/{call}").json()
    assert page["outcome"] == "disputes_dues" and page["original"]["main_outcome"] == "will_pay" and page["corrections"][0]["by"] == "off"
    counts = off.get("/api/worklist").json()["counts"]
    assert counts.get("disputes") == 1 and not counts.get("will_pay")


def test_worklist_assign_note_done(people):
    load()
    saved_call()
    off = people("off")
    data = off.get("/api/worklist").json()
    item, who = data["rows"][0]["id"], next(o["id"] for o in data["officers"] if o["name"] == "off")
    assert off.patch(f"/api/worklist/{item}", json={"assigned_to": who}).status_code == 200
    assert off.post(f"/api/worklist/{item}/notes", json={"text": "Visited"}).status_code == 200
    row = off.get("/api/worklist?mine=true").json()["rows"][0]
    assert row["assignee"] == "off" and row["notes"][0]["text"] == "Visited"
    off.patch(f"/api/worklist/{item}", json={"done": True})
    assert off.get("/api/worklist").json()["rows"] == [] and len(off.get("/api/worklist?done=true").json()["rows"]) == 1


def test_campaign_from_upload_to_stop(people):
    sup = people("sup")
    assert sup.post("/api/dues/upload", files={"file": ("d.csv", OWNERS.encode())}).json()["new"] == 3
    cid = sup.post("/api/campaigns", json={"name": "Dec", "wards": ["Rajajinagar"]}).json()["id"]
    for action, code in (("pause", 409), ("start", 200), ("pause", 200), ("start", 200), ("stop", 200), ("start", 409)):
        assert sup.post(f"/api/campaigns/{cid}/{action}").status_code == code, action
    row = sup.get("/api/campaigns").json()[0]
    assert row["status"] == "stopped" and row["progress"] == {"waiting": 1}


def test_campaign_hours(people):
    sup = people("sup")
    load()

    def rules(**more):
        r = sup.post("/api/campaigns", json={"name": "Hours", **more})
        return r.json()["id"] and sup.get("/api/campaigns").json()[0]["rules"] if r.status_code == 200 else r.status_code
    usual, late = rules(), rules(window_start="09:30", window_end="20:30")
    assert (usual["window_start"], usual["window_end"], usual["test"]) == ("10:00", "19:00", False)
    assert (late["window_start"], late["window_end"]) == ("09:30", "20:30")
    assert rules(window_start="20:00") == 422 and rules(window_end="25:00") == 422
    assert rules(test=True)["test"] is True
    assert sup.get("/api/me").json()["window"] == ["10:00", "19:00"]


def test_typed_call_is_saved_and_in_the_worklist_at_once(people):
    load()
    off = people("off")
    dues = off.get("/api/dues").json()["rows"][0]["id"]
    call = off.post("/api/simulations/text", json={"dues_id": dues, "language": "en"}).json()
    out = {}
    for line in ("Yes, speaking", "I will pay tomorrow", "No, that's all"):
        out = off.post(f"/api/simulations/text/{call['call_id']}/messages", json={"text": line}).json()
    assert out["ended"]
    rows = off.get("/api/worklist").json()["rows"]
    assert rows[0]["call"]["id"] == call["call_id"] and rows[0]["call"]["promised_date"] == str(service.today() + timedelta(days=1))


def test_reports_and_settings(people):
    load()
    saved_call()
    adm = people("adm")
    assert adm.get("/api/reports/weekly.pdf").content.startswith(b"%PDF") and adm.get("/api/reports/weekly.xlsx").content.startswith(b"PK")
    values = adm.get("/api/settings").json()["values"]
    assert adm.put("/api/settings", json={**values, "max_attempts": 2}).status_code == 200
    assert adm.get("/api/settings").json()["values"]["max_attempts"] == 2
    assert people("sup").put("/api/settings", json=values).status_code == 403


def test_voice_and_phone_say_what_is_missing(people):
    load()
    sup = people("sup")
    for kind in ("voice", "phone"):
        r = sup.post(f"/api/simulations/{kind}", json={"dues_id": 1})
        assert r.status_code == 409 and "not set up" in r.json()["detail"]


def test_language_model_over_http(people, monkeypatch):
    """A real client against a small local model server: tool choice, two turns, and no dues sent out."""
    seen: list[str] = []

    class Fake(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(self.rfile.read(int(self.headers["Content-Length"])).decode())
            names = [t["function"]["name"] for t in json.loads(seen[-1])["tools"]]
            call = {"index": 0, "id": "1", "type": "function", "function": {"name": "confirm_owner" if "confirm_owner" in names else names[0], "arguments": "{}"}}
            chunk = {"id": "1", "object": "chat.completion.chunk", "created": 1, "model": "m", "choices": [{"index": 0, "delta": {"role": "assistant", "tool_calls": [call]}, "finish_reason": None}]}
            end = {**chunk, "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]}
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(f"data: {json.dumps(chunk)}\n\ndata: {json.dumps(end)}\n\ndata: [DONE]\n\n".encode())

        def log_message(self, *_):
            pass
    srv = HTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    c = config()
    monkeypatch.setattr(c, "llm_provider", "openai_compatible")
    monkeypatch.setattr(c, "llm_base_url", f"http://127.0.0.1:{srv.server_port}/v1")
    monkeypatch.setattr(c, "llm_model", "m")
    load()
    off = people("off")
    call = off.post("/api/simulations/text", json={"dues_id": 1, "language": "en"}).json()
    sources = [off.post(f"/api/simulations/text/{call['call_id']}/messages", json={"text": t}).json()["source"] for t in ("well the thing with that is it depends", "the neighbours were telling something about it")]
    srv.shutdown()
    print(sources)
    assert seen and "5000" not in "".join(seen) and "9000000001" not in "".join(seen)


def test_first_admin_is_created_through_database_setup(clean):
    from app.db.db import Setting

    token = "test-initial-admin-setup-token-with-32-bytes"
    client = TestClient(app)
    assert client.get("/api/setup/status").json() == {"setup_required": True, "setup_available": True}

    response = client.post("/api/setup/admin", json={
        "setup_token": token,
        "username": "root.admin",
        "name": "First Administrator",
        "password": "a-strong-password-123",
    })
    assert response.status_code == 200
    assert response.json()["role"] == "administrator"
    assert client.get("/api/setup/status").json() == {"setup_required": False, "setup_available": False}
    assert client.get("/api/me").status_code == 200
    with session() as s:
        user = s.scalar(select(User).where(User.username == "root.admin"))
        assert user is not None and user.password_hash != "a-strong-password-123"
        assert s.get(Setting, "initial_admin_setup_token") is None
    assert client.post("/api/setup/admin", json={
        "setup_token": token, "username": "second.admin",
        "name": "Second Administrator", "password": "another-strong-password-123",
    }).status_code == 409


def test_first_admin_setup_rejects_invalid_token(clean):
    client = TestClient(app)
    response = client.post("/api/setup/admin", json={
        "setup_token": "wrong-token-value-1234567890",
        "username": "root.admin", "name": "Administrator",
        "password": "a-strong-password-123",
    })
    assert response.status_code == 403
    assert client.get("/api/setup/status").json() == {"setup_required": True, "setup_available": True}


def test_shared_database_requires_a_valid_encryption_key(monkeypatch):
    from app.core import security
    from app.core.config import config

    settings = config()
    monkeypatch.setattr(settings, "database_url", "postgresql://example.invalid/db")
    monkeypatch.setattr(settings, "data_key", "")
    security._fernet.cache_clear()
    security._key.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="Set DATA_KEY"):
            security.validate_encryption_key()
    finally:
        security._fernet.cache_clear()
        security._key.cache_clear()



def test_first_admin_setup_is_available_when_database_only_has_staff_users(clean):
    from app.db.db import User
    from app.core.security import hash_password
    client = TestClient(app)
    with session() as s:
        s.add(User(username="officer1", name="Officer", role="officer", wards=[], password_hash=hash_password(PASSWORD)))
    assert client.get("/api/setup/status", headers={"X-Request-ID": "support-123"}).json() == {"setup_required": True, "setup_available": True}
    assert client.get("/api/setup/status", headers={"X-Request-ID": "support-123"}).headers["x-request-id"] == "support-123"


def test_structured_logs_allowlist_fields_and_escape_control_characters():
    import json
    import logging
    from app.core.logging_config import JsonFormatter, request_id_var

    token = request_id_var.set("request-123")
    try:
        record = logging.LogRecord("sophia", logging.INFO, __file__, 1, "authentication_failed", (), None)
        record.event_fields = {
            "reason": "invalid\ncredential",
            "actor": "administrator",
            "password": "must-never-appear",
            "setup_token": "must-never-appear",
            "phone": "+919999999999",
        }
        output = JsonFormatter().format(record)
    finally:
        request_id_var.reset(token)
    parsed = json.loads(output)
    assert parsed["request_id"] == "request-123"
    assert parsed["reason"] == "invalid credential"
    assert parsed["actor"] == "administrator"
    assert "password" not in output and "setup_token" not in output and "9999999999" not in output



def test_validation_errors_never_echo_setup_token_or_password(clean):
    client = TestClient(app)
    token = "sensitive-setup-token-that-must-not-echo"
    password = "tiny"
    response = client.post("/api/setup/admin", json={
        "setup_token": token, "username": "root.admin",
        "name": "Administrator", "password": password,
    })
    assert response.status_code == 422
    assert token not in response.text
    assert password not in response.text
