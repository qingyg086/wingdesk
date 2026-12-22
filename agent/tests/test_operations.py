import json
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from backends.mysql_backend import MySQLBackend


def book(user="river"):
    return dict(origin="JFK", destination="SEA", flight_type="one_way", cabin="economy",
                flights=[dict(flight_number="WD101", date="2026-04-20")],
                passengers=[dict(first_name="Passenger", last_name="One", dob="1990-01-01")],
                payment_methods=[dict(payment_id="gift_" + user, amount=162)],
                total_baggages=0, nonfree_baggages=0, insurance="no")


def balance(db):
    return json.loads(db.get_user_details("river"))["payment_methods"]["gift_river"]["amount"]


def seats(db):
    return json.loads(db.search_direct_flight("JFK", "SEA", "2026-04-20"))[0]["available_seats"]["economy"]


def test_concurrent_replay_then_new_connection(rw):
    key = uuid4().hex
    before = seats(rw)
    def submit(db):
        return db.execute_write("river", key, "book_reservation", **book())
    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(submit, [rw] * 12))
    assert len(set(outcomes)) == 1 and "reservation_id" in outcomes[0]
    assert balance(rw) == 438 and seats(rw) == before-1
    assert submit(MySQLBackend("wingdesk_test")) == outcomes[0]
    assert "conflict" in rw.execute_write("sky", key, "book_reservation", **book("sky"))
    assert "conflict" in rw.execute_write("river", key, "book_reservation", **dict(book(), insurance="yes"))
    assert "conflict" in rw.execute_write("river", key, "send_certificate", reservation_id="WD001A", amount=60)


def test_last_seat_two_accounts(rw):
    with rw._tx() as cur:
        cur.execute("UPDATE flight_instances SET seats_economy=1 WHERE flight_number='WD101'")
    def submit(user):
        return rw.execute_write(user, uuid4().hex, "book_reservation", **book(user))
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, ("river", "sky")))
    assert sum("reservation_id" in result for result in results) == 1
    assert seats(rw) == 0


def test_rollback_and_retry(rw, monkeypatch):
    key = uuid4().hex
    before = seats(rw)
    def fail(*args):
        raise RuntimeError("injected failure")
    with monkeypatch.context() as patch:
        patch.setattr(rw, "_write_flights", fail)
        with pytest.raises(RuntimeError):
            rw.execute_write("river", key, "book_reservation", **book())
    assert not rw.operation_result("river", key)
    assert balance(rw) == 600 and seats(rw) == before
    assert "reservation_id" in rw.execute_write("river", key, "book_reservation", **book())


def test_all_actions_replay_once(rw):
    def apply(action, **params):
        key = uuid4().hex
        result = rw.execute_write("river", key, action, **params)
        assert not result.startswith("Error:"), result
        assert rw.execute_write("river", key, action, **params) == result
        return result
    before = seats(rw)
    rid = json.loads(apply("book_reservation", **book()))["reservation_id"]
    apply("update_reservation_passengers", reservation_id=rid, passengers=book()["passengers"])
    apply("update_reservation_flights", reservation_id=rid, cabin="business",
          flights=book()["flights"], payment_id="gift_river")
    assert json.loads(rw.get_reservation_details(rid))["cabin"] == "business"
    apply("update_reservation_baggages", reservation_id=rid, total_baggages=4, nonfree_baggages=1,
          payment_id="gift_river")
    assert "not found" in rw.execute_write("sky", uuid4().hex, "cancel_reservation", reservation_id=rid)
    apply("cancel_reservation", reservation_id=rid)
    assert "cancelled" in rw.execute_write("river", uuid4().hex, "cancel_reservation", reservation_id=rid)
    assert balance(rw) == 600 and seats(rw) == before
    with rw._tx() as cur:
        cur.execute("UPDATE flight_instances SET status='cancelled' WHERE flight_number='WD101' AND date='2026-04-20'")
    apply("send_certificate", reservation_id="WD001A", amount=120)
    assert rw.get_user_details("river").count('"source": "certificate"') == 1


def test_invalid_write_has_no_side_effect(rw):
    for changes in ({"nonfree_baggages": 3}, {"payment_methods": [{"payment_id": "gift_sky", "amount":162}]}):
        assert rw.execute_write("river", uuid4().hex, "book_reservation", **dict(book(), **changes)).startswith("Error:")
    assert balance(rw) == 600


@pytest.mark.asyncio
async def test_connection_lock_blocks_independent_workers(rw):
    from service.chat_service import TurnLock
    import asyncio
    first = TurnLock("river", "conversation")
    other = TurnLock("river", "conversation")
    other.local = asyncio.Lock()  # a different process would not share asyncio locks
    assert await first.acquire()
    try:
        assert not await other.acquire()
    finally:
        first.release()
    assert await other.acquire()
    other.release()


def test_rejection_is_durable_and_replays_without_side_effects(rw):
    key = uuid4().hex
    payload = dict(book(), payment_methods=[{"payment_id": "gift_river", "amount": 1}])
    error = rw.execute_write("river", key, "book_reservation", **payload)
    assert error.startswith("Error:")
    assert rw.operation_result("river", key)["result"] == error
    assert rw.execute_write("river", key, "book_reservation", **payload) == error
    assert "conflict" in rw.execute_write("river", key, "book_reservation", **book())
    assert balance(rw) == 600
