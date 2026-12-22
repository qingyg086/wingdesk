"""FastAPI dependencies, cookie lifecycle and account-bound receipts."""
import sys
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "app"))
from app_main import app
from core import identity
from router import auth
from router import chat

PASSWORD = "correct horse local test"


@pytest.fixture
def client(rw, monkeypatch):
    # Do not start the real LLM, Redis and Milvus lifespan.
    monkeypatch.setattr(auth, "SECURE", True)
    identity.provision("river", PASSWORD)
    c = TestClient(app, base_url="https://localhost", headers={"X-WingDesk": "1"})
    yield c
    c.close()


def sign_in(c):
    result = c.post("/api/auth/login", json={"username": "river", "password": PASSWORD})
    assert result.status_code == 200
    cookie = result.headers["set-cookie"].lower()
    assert all(flag in cookie for flag in ("httponly", "secure", "samesite=strict"))
    profile = c.get("/api/auth/me").json()
    assert profile["user_id"] == "river"
    c.headers["X-Session"] = profile["nonce"]
    return c.cookies[auth.COOKIE]


def test_login_is_required_and_no_client_identity(client, monkeypatch):
    payload = {"session_id": "new-session", "query": "hello"}
    assert client.post("/api/chat", json=payload).status_code == 401
    assert client.post("/api/auth/login", json={"username": "river", "password": "wrong"}).status_code == 401
    assert client.post("/api/auth/login", headers={"X-WingDesk": ""}, json={}).status_code == 403
    token = sign_in(client)
    assert client.post("/api/chat", json={**payload, "user_id": "sky"}).status_code == 422
    assert client.post("/api/chat", json={**payload, "session_id": "a:b"}).status_code == 422
    assert client.post("/api/chat", json={**payload, "confirm": True}).status_code == 422
    assert client.post("/api/chat", headers={"X-Session": "stale"}, json=payload).status_code == 403

    async def fake(query, user_id, session_id, confirm, **kwargs):
        yield user_id
    monkeypatch.setattr(chat, "stream_chat", fake)
    assert client.post("/api/chat", json=payload).text == "river"
    assert client.post("/api/auth/logout").status_code == 204
    assert identity.resolve(token) is None
    assert client.get("/api/auth/me").status_code == 401


def test_session_rotation_expiry_and_revoke(client):
    previous = sign_in(client)
    token = sign_in(client)
    assert previous != token and not identity.resolve(previous)
    with identity.transaction() as cur:
        cur.execute("UPDATE auth_sessions SET last_seen=UTC_TIMESTAMP()-INTERVAL 31 MINUTE")
    assert client.get("/api/auth/me").status_code == 401
    sign_in(client)
    identity.provision("river", PASSWORD + " changed")
    assert client.get("/api/auth/me").status_code == 401
    identity.provision("river", None)
    assert identity.login("river", PASSWORD + " changed", "cli") is None


def test_rate_limit(client):
    for _ in range(8):
        assert client.post("/api/auth/login", json={"username":"sky","password":"wrong"}).status_code == 401
    assert client.post("/api/auth/login", json={"username":"sky","password":"wrong"}).status_code == 429


def test_concurrent_attempts_share_limits(rw):
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=10) as workers:
        allowed = list(workers.map(lambda n: identity._allow("river", f"client-{n}"), range(20)))
    assert sum(allowed) == 8
    with identity.transaction() as cur:
        cur.execute("SELECT DATABASE() AS db")
        assert cur.fetchone()["db"] == "wingdesk_test"


def test_receipts_are_scoped(client, rw):
    first, second = "a"*32, "b"*32
    rw.execute_write("river", first, "cancel_reservation", reservation_id="WD001A", reason="change_of_plan")
    rw.execute_write("sky", second, "cancel_reservation", reservation_id="WD002A", reason="change_of_plan")
    sign_in(client)
    assert client.get("/api/operations/" + first).json()["status"] == "committed"
    assert client.get("/api/operations/" + second).status_code == 404


@pytest.mark.asyncio
async def test_authenticated_sse_to_mcp_and_receipt(rw, monkeypatch):
    import httpx
    import json
    from service import chat_service as service
    from test_graph import World, R, say

    def events(response):
        assert response.status_code == 200
        return [json.loads(e[6:]) for e in response.text.splitlines() if e.startswith("data: ")]

    identity.provision("river", PASSWORD)
    async with World() as world, httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
            base_url="https://localhost", headers={"X-WingDesk": "1"}) as browser:
        monkeypatch.setattr(service, "graph", world.graph)
        monkeypatch.setattr(service, "memory", None)
        login = await browser.post("/api/auth/login", json={"username":"river", "password":PASSWORD})
        assert login.status_code == 200
        browser.headers["X-Session"] = (await browser.get("/api/auth/me")).json()["nonce"]
        world.llm.routes = [R("booking_agent")]
        world.llm.script = [world.booking_call(), say("已下单")]
        payload = {"session_id":"web", "query":"订票"}
        first = events(await browser.post("/api/chat", json=payload))
        card = next(e["confirm"] for e in first if "confirm" in e)
        assert "user_id" not in card["args"]
        payload.update(operation_id=card["operation_id"], confirm=True)
        order = events(await browser.post("/api/chat", json=payload))
        assert order[-1]["done"]
        retry = events(await browser.post("/api/chat", json=payload))
        assert "未重复执行" in retry[0]["content"]
        receipt = (await browser.get("/api/operations/" + card["operation_id"])).json()
        assert receipt["status"] == "committed"
        assert json.loads(receipt["result"])["user_id"] == "river"
        assert len(world.reservations("river")) == 2


def test_expired_cookie_and_disabled_account(client):
    sign_in(client)
    with identity.transaction() as cur:
        cur.execute("UPDATE auth_sessions SET expires_at=UTC_TIMESTAMP()-INTERVAL 1 SECOND")
    assert client.get("/api/auth/me").status_code == 401
    sign_in(client)
    identity.provision("river", None)
    assert client.get("/api/auth/me").status_code == 401


def test_bad_credentials_never_echo_secrets(client):
    res = client.post("/api/auth/login", json={"username": "river", "password": PASSWORD * 8})
    assert res.status_code == 422 and PASSWORD not in res.text
    assert res.headers["cache-control"] == "no-store"
