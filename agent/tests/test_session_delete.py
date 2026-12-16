"""Authenticated hard deletion of one chat, including interrupted subgraphs."""
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from app_main import app
from core import identity
from core.workflow.checkpoint_store import open_checkpointer
from core.workflow.runner import make_config, pending_confirmation, run_turn
from service import chat_service as service
from test_graph import R, World, say
from test_short_term import make


@pytest.mark.asyncio
async def test_delete_interrupted_thread_and_cache_only_for_owner(rw, tmp_path, monkeypatch):
    password = uuid4().hex
    identity.provision("river", password)
    sid = uuid4().hex
    path = tmp_path / "chats.sqlite3"
    cache, _ = await make()
    target = ("river", sid)
    others = [("sky", sid), ("river", sid + "-other")]
    endpoint = "/api/sessions/" + sid
    config = make_config(*target)
    thread = config["configurable"]["thread_id"]
    key = cache._key(*target)
    try:
        async with open_checkpointer(path) as saver, World(saver) as world, httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://localhost",
            headers={"X-WingDesk": "1"},
        ) as client:
            monkeypatch.setattr(service, "graph", world.graph)
            monkeypatch.setattr(service, "memory", SimpleNamespace(short_term=cache))
            world.llm.routes = [R("booking_agent")]
            world.llm.script = [world.booking_call()]
            card = (await run_turn(world.graph, *target, "帮我订票")).confirm
            assert card and await pending_confirmation(world.graph, config)
            before = world.reservations("river")
            for user, session in others:
                world.llm.routes = [R("flight_search_agent")]
                world.llm.script = [say("其他会话")]
                await run_turn(world.graph, user, session, "查询")
            for pair in [target, *others]:
                await cache.append_message(*pair, "user", "消息")
                await cache.incr_turns(*pair)
            assert await cache._client.exists(key, key + ":turns") == 2

            async def rows(table):
                async with saver.conn.execute(f"SELECT count(*) FROM {table} WHERE thread_id=?", (thread,)) as cur:
                    return (await cur.fetchone())[0]

            assert await rows("checkpoints") and await rows("writes")
            assert (await client.delete(endpoint)).status_code == 401
            response = await client.post("/api/auth/login", json={"username": "river", "password": password})
            assert response.status_code == 200
            assert (await client.delete(endpoint)).status_code == 403
            client.headers["X-Session"] = (await client.get("/api/auth/me")).json()["nonce"]
            assert (await client.delete("/api/sessions/sky:" + sid)).status_code == 422
            lock = service.TurnLock(*target)
            assert await lock.acquire()
            try:
                assert (await client.delete(endpoint)).status_code == 409
            finally:
                lock.release()
            assert await cache._client.exists(key, key + ":turns") == 2
            with monkeypatch.context() as patch:
                async def offline(*args):
                    raise ConnectionError("private redis details")
                patch.setattr(cache._client, "delete", offline)
                failed = await client.delete(endpoint)
                assert failed.status_code == 503 and "private" not in failed.text
                assert await pending_confirmation(world.graph, config)
            with monkeypatch.context() as patch:
                patch.setattr(saver, "adelete_thread", offline)
                assert (await client.delete(endpoint)).status_code == 503
                assert await cache._client.exists(key, key + ":turns") == 0
                assert await pending_confirmation(world.graph, config)
            for _ in range(2):
                response = await client.delete(endpoint)
                assert response.status_code == 204 and not response.content
            assert await rows("checkpoints") == await rows("writes") == 0
            assert await cache._client.exists(key, key + ":turns") == 0
            for pair in others:
                assert await cache.get_messages(*pair)
                assert (await world.state(*pair))["messages"]
            replay = await client.post("/api/chat", json={"session_id": sid, "query": "确认",
                "confirm": True, "operation_id": card["operation_id"]})
            assert "确认请求已失效" in replay.text
            assert world.reservations("river") == before
        async with open_checkpointer(path) as reopened:
            assert await reopened.aget_tuple(config) is None
            for pair in others:
                assert await reopened.aget_tuple(make_config(*pair))
    finally:
        for pair in [target, *others]:
            await cache.clear(*pair)
        await cache.close()
