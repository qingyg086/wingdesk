"""Domestic service dates, search boundaries and authenticated flight board."""
import json
from datetime import date, datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient

from core import timetable
from database.demo_data import scheduled_times
from demo import intent
from router import flights

DAY = "2026-04-20"


def test_route_catalog():
    pairs = set()
    slots = set()
    for fn in timetable.CHINA:
        f = timetable.FLIGHTS[fn]
        pair = f["origin"], f["destination"]
        pairs.add(pair)
        slot = (*pair, f["scheduled_departure_time_est"])
        assert slot not in slots
        slots.add(slot)
        assert f["aircraft"] and f["base_fare"] > 0
    assert len(pairs) >= 318
    assert {(d, o) for o, d in pairs} == pairs
    assert {o for o, d in pairs} == {k for k, v in timetable.AIRPORTS.items() if v.get("region") == "CN"}
    assert intent.airports("北京到上海") == ["北京", "上海"]
    assert intent.airports("从北京 PEK 飞上海虹桥机场") == ["PEK", "SHA"]
    assert intent.airports("去浦东，从成都天府出发") == ["TFU", "PVG"]


def test_beijing_service_day_and_midnight():
    fn = "WD201"
    f = timetable.FLIGHTS[fn]
    assert scheduled_times(timetable.est_day(fn, date.fromisoformat(DAY)),
                           f["scheduled_departure_time_est"], f["scheduled_arrival_time_est"]) == (
        datetime(2026, 4, 19, 18), datetime(2026, 4, 19, 20, 15))
    late = timetable.public_flight(dict(timetable.FLIGHTS["WD318"], flight_number="WD318"))
    assert late["arrival_time"] == "00:15:00+1" and late["duration_min"] == 150


def test_airports_and_connections(backend):
    assert json.loads(backend.search_direct_flight("北京", "上海", "2026-04-16")) == []
    assert len(json.loads(backend.search_direct_flight("首都", "虹桥", DAY))) == 4
    assert json.loads(backend.search_direct_flight("", "", DAY, "wd203"))[0]["departure_time"] == "11:30:00"
    assert json.loads(backend.search_direct_flight("大兴", "虹桥", DAY, "WD201")) == []
    plans = json.loads(backend.search_onestop_flight("丽江", "海口", DAY))
    assert plans
    for first, second in plans:
        assert first["destination"] == second["origin"]
        assert 60 <= first["layover_min"] <= 360


def test_flight_board_uses_authenticated_inventory(backend):
    app = FastAPI()
    app.include_router(flights.router)
    client = TestClient(app)
    assert client.get("/flights/network", headers={"X-WingDesk": "1"}).status_code == 401
    app.dependency_overrides[flights.current_user] = lambda: {"user_id": "river"}
    network = client.get("/flights/network").json()
    assert network["first"] == "2026-04-17" and "上海" in network["routes"]["北京"]
    params = dict(origin="北京", destination="上海", date=DAY)
    results = client.get("/flights", params=params).json()
    assert len(results) == 10 and results == json.loads(backend.search_direct_flight(**params))
    assert client.get("/flights", params={**params, "date": "bad"}).status_code == 422
