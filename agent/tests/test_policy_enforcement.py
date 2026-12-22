"""订票、改签、退票和补偿的资格由后端判断。这里绕过模型直接提交写操作，相当于模型判断失误的情形。"""

import json
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from database.import_airline import upgrade_schema

DAY, NEXT = "2026-04-20", "2026-04-21"
RIVER_RES, SKY_RES = "WD001A", "WD002A"
FARE = {"basic_economy": 0, "economy": 40, "business": 210}


def leg(number="WD101", day=DAY):
    return {"flight_number": number, "date": day}


def run(db, sql, *args):
    with db._tx() as cur:
        cur.execute(sql, args)
        return cur.fetchall()


def write(db, action, user="river", **params):
    return db.execute_write(user, uuid4().hex, action, **params)


def snapshot(db):
    tables = ("reservations", "reservation_flights", "payment_methods", "payment_history", "flight_instances",
              "flight_disruptions", "compensations")
    return {t: run(db, f"SELECT * FROM {t}") for t in tables}


def refused(db, action, message, user="river", **params):
    """被拒绝，并且业务数据没有任何变化。"""
    before = snapshot(db)
    result = write(db, action, user, **params)
    assert result.startswith("Error:") and message in result, result
    assert snapshot(db) == before


def accepted(db, action, user="river", **params):
    result = write(db, action, user, **params)
    assert not result.startswith("Error:"), result
    return result


def booking(cabin="economy", flights=None, origin="JFK", destination="SEA", flight_type="one_way",
            fares=122, passengers=1, **extra):
    flights = flights or [leg()]
    people = [{"first_name": "River", "last_name": f"Lin{i}", "dob": "1991-02-16"} for i in range(passengers)]
    total = (fares + FARE[cabin] * len(flights)) * passengers
    return {"origin": origin, "destination": destination, "flight_type": flight_type, "cabin": cabin,
            "flights": flights, "passengers": people, "total_baggages": 0, "nonfree_baggages": 0, "insurance": "no",
            "payment_methods": [{"payment_id": "card_river", "amount": total}], **extra}


def book(db, **kwargs):
    return json.loads(accepted(db, "book_reservation", **booking(**kwargs)))["reservation_id"]


def change(rid, *flights, cabin="economy"):
    return {"reservation_id": rid, "cabin": cabin, "flights": list(flights), "payment_id": "card_river"}


def old_order(db, rid=RIVER_RES, **columns):
    """下单已超过 24 小时，其余列按需覆盖。"""
    columns = {"created_at": "2026-04-10 01:00:00", **columns}
    run(db, f"UPDATE reservations SET {', '.join(f'{c}=%s' for c in columns)} WHERE reservation_id=%s",
        *columns.values(), rid)


def set_flight(db, status, number="WD101", day=DAY, departure=None):
    """航班进入起飞当天后的状态：余座和价格清空。"""
    run(db, "UPDATE flight_instances SET status=%s, seats_basic_economy=NULL, seats_economy=NULL, seats_business=NULL,"
            "price_basic_economy=NULL, price_economy=NULL, price_business=NULL, estimated_departure_time_est=%s "
            "WHERE flight_number=%s AND date=%s", status, departure, number, day)


# ------------------------------------------------------------------ 行程
@pytest.mark.parametrize("params, message", [
    (dict(origin="BOS", destination="SFO"), "do not match"),
    (dict(flights=[leg("WD101"), leg("WD106", NEXT)], fares=249), "do not connect"),
    (dict(flights=[leg("WD101", NEXT), leg("WD102", DAY)], fares=245, flight_type="round_trip"), "overlap"),
    (dict(flight_type="round_trip"), "do not match"),
    (dict(origin="JFK", destination="JFK"), "invalid origin"),
])
def test_booking_requires_a_consistent_itinerary(rw, params, message):
    refused(rw, "book_reservation", message, **booking(**params))


def test_connection_and_round_trip_can_be_booked(rw):
    book(rw, flights=[leg("WD103"), leg("WD104")], fares=249)
    book(rw, flights=[leg("WD101"), leg("WD102")], fares=245, flight_type="round_trip")


# ------------------------------------------------------------------ 改签
def test_basic_economy_can_upgrade_but_not_change_flights(rw):
    rid = book(rw, cabin="basic_economy")
    refused(rw, "update_reservation_flights", "basic economy",
            **change(rid, leg(day=NEXT), cabin="basic_economy"))
    refused(rw, "update_reservation_flights", "basic economy", **change(rid, leg(day=NEXT)))
    accepted(rw, "update_reservation_flights", **change(rid, leg()))


def test_change_keeps_route_and_trip_type(rw):
    refused(rw, "update_reservation_flights", "do not match", **change(RIVER_RES, leg("WD103", NEXT)))
    refused(rw, "update_reservation_flights", "do not match",
            **change(RIVER_RES, leg("WD101", NEXT), leg("WD102", NEXT)))
    accepted(rw, "update_reservation_flights", **change(RIVER_RES, leg(day=NEXT)))


def test_departed_flight_cannot_be_swapped_out(rw):
    set_flight(rw, "flying")
    refused(rw, "update_reservation_flights", "already departed", **change(RIVER_RES, leg(day=NEXT)))


# ------------------------------------------------------------------ 退票
def cancel(rid=RIVER_RES, reason="change_of_plan"):
    return {"reservation_id": rid, "reason": reason}


@pytest.mark.parametrize("columns, reason", [
    ({}, "change_of_plan"),
    ({}, "health"),                                   # 没有保险，理由不起作用
    ({}, "airline_cancelled"),                        # 航班并未取消，以航班记录为准
    ({"insurance": "yes"}, "change_of_plan"),
    ({"insurance": "yes"}, None),
    ({"cabin": "basic_economy"}, "change_of_plan"),
])
def test_ineligible_cancellation_is_refused(rw, columns, reason):
    old_order(rw, **columns)
    refused(rw, "cancel_reservation", "not eligible", **cancel(reason=reason))


@pytest.mark.parametrize("columns, reason", [
    ({"created_at": "2026-04-14 15:00:00"}, "change_of_plan"),       # 恰好 24 小时
    ({"cabin": "business"}, "change_of_plan"),
    ({"insurance": "yes"}, "weather"),
    ({"insurance": "yes"}, "health"),
])
def test_eligible_cancellation(rw, columns, reason):
    old_order(rw, **columns)
    accepted(rw, "cancel_reservation", **cancel(reason=reason))


def test_cancellation_window_closes_after_24_hours(rw):
    old_order(rw, created_at="2026-04-14 14:59:59")
    refused(rw, "cancel_reservation", "not eligible", **cancel())


def test_airline_cancelled_flight_can_be_refunded(rw):
    old_order(rw)
    set_flight(rw, "cancelled")
    accepted(rw, "cancel_reservation", **cancel(reason="airline_cancelled"))


@pytest.mark.parametrize("status, departure", [("flying", None), ("landed", None),
                                               ("on time", "2026-04-15 14:59:00")])
def test_departed_trip_cannot_be_cancelled(rw, status, departure):
    old_order(rw, cabin="business")
    set_flight(rw, status, departure=departure)
    refused(rw, "cancel_reservation", "already departed", **cancel())


# ------------------------------------------------------------------ 补偿
def voucher(amount, rid=RIVER_RES):
    return {"reservation_id": rid, "amount": amount}


def test_no_compensation_without_a_disruption(rw):
    refused(rw, "send_certificate", "no compensable disruption", **voucher(60))
    refused(rw, "send_certificate", "not found", **voucher(60, SKY_RES))


def test_cancelled_flight_pays_exact_amount_once(rw):
    set_flight(rw, "cancelled")
    refused(rw, "send_certificate", "exactly 120", **voucher(600))
    accepted(rw, "send_certificate", **voucher(120))
    refused(rw, "send_certificate", "already been compensated", **voucher(120))
    accepted(rw, "cancel_reservation", **cancel())
    refused(rw, "send_certificate", "already been compensated", **voucher(120))


def test_concurrent_requests_pay_once(rw):
    set_flight(rw, "cancelled")
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: write(rw, "send_certificate", **voucher(120)), range(4)))
    assert sum(r.startswith("Certificate") for r in results) == 1


def test_amount_scales_with_passengers(rw):
    rid = book(rw, passengers=2)
    set_flight(rw, "cancelled")
    refused(rw, "send_certificate", "exactly 240", **voucher(120, rid))
    accepted(rw, "send_certificate", **voucher(240, rid))


@pytest.mark.parametrize("action", ["change", "cancel"])
def test_delay_pays_only_after_change_or_cancellation(rw, action):
    set_flight(rw, "delayed", departure="2026-04-20 11:00:00")
    refused(rw, "send_certificate", "only after", **voucher(60))
    if action == "change":
        accepted(rw, "update_reservation_flights", **change(RIVER_RES, leg(day=NEXT)))
    else:
        accepted(rw, "cancel_reservation", **cancel())
    accepted(rw, "send_certificate", **voucher(60))


@pytest.mark.parametrize("columns, eligible", [({}, False), ({"insurance": "yes"}, True), ({"cabin": "business"}, True)])
def test_regular_member_needs_insurance_or_business(rw, columns, eligible):
    run(rw, "UPDATE users SET membership='regular' WHERE user_id='river'")
    old_order(rw, **columns)
    set_flight(rw, "cancelled")
    if eligible:
        accepted(rw, "send_certificate", **voucher(120))
    else:
        refused(rw, "send_certificate", "not eligible", **voucher(120))


def test_existing_database_gets_new_tables(rw):
    run(rw, "DROP TABLE compensations")
    run(rw, "DROP TABLE flight_disruptions")
    with rw._tx() as cur:
        upgrade_schema(cur)
        upgrade_schema(cur)
    set_flight(rw, "cancelled")
    accepted(rw, "send_certificate", **voucher(120))
