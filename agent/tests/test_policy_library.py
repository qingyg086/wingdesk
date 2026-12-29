"""Check the same sources, fees and boundaries across browser, demo and transactions."""
from datetime import datetime, timedelta
import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.policy_rules import FREE_BAGS, expected_nonfree, validate_itinerary, validate_cancellation
from demo import intent
from demo.retriever import get_memory_retriever
from demo.topics import _TOPICS, sections_for
from router import policies

DATA = Path(__file__).resolve().parents[2] / "data" / "airline"


def test_every_topic_and_preset_has_matching_current_evidence():
    rows = policies.library()["sections"]
    sources = {(r["source"], r["section"]): r for r in rows}
    assert len(rows) == len(sources)
    assert all(r["body"] and len(r["body"]) < 500 for r in rows)
    assert all(s in sources for _, *sections in _TOPICS for s in sections)
    for item in json.loads((DATA / "cache/preset_qa.json").read_text())["items"]:
        refs = [sources[item["source"], title] for title in item["sections"]]
        expected = "\n\n".join(r["body"] for r in refs)
        assert " ".join(item["answer"].split("出处：")[0].split()) == " ".join(expected.split())
        assert refs[0]["title"] in item["answer"]


@pytest.mark.parametrize("query,title", [
    ("飞国内航班需要什么证件？", "有效证件"), ("托运行李单件有多重？", "普通托运行李尺寸与重量"),
    ("能开电子发票吗？", "订单凭证与发票"), ("中转行李可以直挂吗？", "中转行李直挂"),
    ("国内航班中转时间有哪些限制？", "中转时间"), ("国内航班可以当天买票吗？", "售票窗口与候补"),
    ("行李延误怎么赔偿？", "行李延误"), ("登机口什么时候关闭？", "登机"),
    ("买了机票能换机场吗？", "同城不同机场"), ("删除会话会取消订单吗？", "删除会话与取消订单"),
    ("礼品卡退款多久能到账？", "改签与退款时的支付"), ("随身充电宝需要3C标识吗？", "锂电池与充电宝"),
])
def test_policy_routing_and_evidence(query, title):
    assert intent.choose_agent(query, "flight_search_agent") == "policy_agent"
    assert title in [name for _, name in sections_for(query)]
    assert title in [r["section"] for r in get_memory_retriever().search(query)]
    if "行李延误" in query:
        assert all("compensation" not in path for path, _ in sections_for(query))


def test_policy_api(backend):
    app = FastAPI()
    app.include_router(policies.router)
    client = TestClient(app)
    for route in ["/policies", "/policies/estimate"]:
        assert client.get(route, headers={"X-WingDesk": "1"}).status_code == 401
    app.dependency_overrides[policies.current_user] = lambda: {"user_id": "river"}
    assert client.get("/policies").json() == policies.library()
    for level, cabins in FREE_BAGS.items():
        for cabin in cabins:
            params = dict(membership=level, cabin=cabin, passengers=2, bags=3, insured=True)
            result = client.get("/policies/estimate", params=params).json()
            assert result["total"] == expected_nonfree(3, level, cabin, 2) * 35 + 36
    for bad in [dict(bags=-1), dict(passengers=6), dict(cabin="invalid")]:
        assert client.get("/policies/estimate", params={**params, **bad}).status_code == 422


def test_domestic_connection_and_turnaround():
    now = datetime(2026, 4, 18, 10)
    first = dict(origin="LJG", destination="CAN", arrival=now)
    for wait in (59, 60, 360, 361):
        second = dict(origin="CAN", destination="HAK", departure=now + timedelta(minutes=wait))
        error = validate_itinerary("LJG", "HAK", "one_way", [first, second])
        assert (error is None) == (60 <= wait <= 360)
    back = dict(origin="CAN", destination="LJG", departure=now + timedelta(days=1))
    assert not validate_itinerary("LJG", "CAN", "round_trip", [first, back])


def test_cancelled_flight_did_not_depart_at_its_planned_time():
    now = datetime(2026, 4, 18, 10)
    cancelled = dict(status="cancelled", departure=now - timedelta(hours=1))
    order = dict(created_at="2026-04-15T10:00:00", cabin="economy", insurance="no")
    assert not validate_cancellation(order, [cancelled], None, now)
    assert validate_cancellation(order, [dict(cancelled, status="landed"), cancelled], None, now)
