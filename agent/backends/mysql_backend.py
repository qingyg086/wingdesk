"""
MySQLBackend：航空业务后端，读写 MySQL 的 wingdesk 库。

设计要点：
1. 连接池：DBUtils.PooledDB。MCP Server 进程里多个工具调用并发执行（各自在线程池里跑），
   每次从池里借一个连接、用完归还，避免每次调用都重新建 TCP 连接和认证。
2. 事务：每个写操作在一个事务里完成（例如订票 = 写订单 + 航段 + 乘客 + 支付流水 + 扣礼品卡余额），
   任何一步失败都回滚，不会出现"订单写了一半"。
3. 行锁：写操作开头对用户行和支付方式行加 SELECT ... FOR UPDATE，
   同一用户的并发订票会排队执行，防止同一张礼品卡被重复扣款（超卖 / 双花）。
4. 每次借出连接都以 commit/rollback 结束：InnoDB 默认 REPEATABLE READ，
   连接复用时如果不结束事务，会一直读到旧快照。
"""

import copy
import hashlib
from collections import Counter
from core.policy_rules import (ancillary_fees, EXTRA_BAG_USD, MIN_CONNECTION_MINUTES, MAX_CONNECTION_MINUTES,
                               validate_baggage_update, validate_booking, validate_cancellation,
                               validate_compensation, validate_flight_change, validate_itinerary, has_departed)
import json
import os
import random
import re
import string
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Callable, Optional

import pymysql
from dotenv import load_dotenv

from backends.base import AirlineBackend, WRITE_TOOLS
from core import clock, timetable

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

CABINS = ("basic_economy", "economy", "business")
ADDRESS_KEYS = ("address1", "address2", "city", "country", "state", "zip")
TIME_KEYS = ("actual_departure_time_est", "actual_arrival_time_est",
             "estimated_departure_time_est", "estimated_arrival_time_est")
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


# ------------------------------------------------------------------------------ 小工具
def _num(v):

    if isinstance(v, Decimal):
        return int(v) if v == int(v) else float(v)
    return v


def _iso(v):
    return v.isoformat() if v is not None else None


def _next_day(date: str) -> str:
    return (datetime.strptime(date, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")


def _at(day, clock_time: str) -> datetime:
    """航班日期 + 计划时刻。时刻带 "+1" 表示次日。"""
    t = datetime.strptime(clock_time.removesuffix("+1"), "%H:%M:%S").time()
    return datetime.combine(day, t) + timedelta(days=clock_time.endswith("+1"))


def _dec(v) -> Decimal:
    """写库前把 int/float 转成 Decimal，避免 float 二进制误差（如 0.1 + 0.2）。"""
    return Decimal(str(v))


def _valid_date(s) -> bool:

    if not isinstance(s, str) or not _DATE_RE.fullmatch(s):
        return False
    try:
        datetime.strptime(s, "%Y-%m-%d")
        return True
    except ValueError:
        return False


# ------------------------------------------------------------------------------ 编号生成
def random_reservation_id(cur) -> str:
    """6 位大写字母+数字，查重后返回。"""
    alphabet = string.ascii_uppercase + string.digits
    while True:
        rid = "".join(random.choices(alphabet, k=6))
        cur.execute("SELECT 1 FROM reservations WHERE reservation_id=%s", (rid,))
        if not cur.fetchone():
            return rid


def random_certificate_id(cur, user_id: str) -> str:
    """certificate_ + 7 位数字，全局查重。"""
    while True:
        pid = f"certificate_{random.randint(1000000, 9999999)}"
        cur.execute("SELECT 1 FROM payment_methods WHERE payment_id=%s", (pid,))
        if not cur.fetchone():
            return pid


class MySQLBackend(AirlineBackend):
    def __init__(self, database: Optional[str] = None, *, pool_size: int = 10,
                 new_reservation_id: Callable = random_reservation_id,
                 new_certificate_id: Callable = random_certificate_id):
        from dbutils.pooled_db import PooledDB

        self.database = database or os.getenv("MYSQL_DATABASE", "wingdesk")
        self._new_reservation_id = new_reservation_id
        self._new_certificate_id = new_certificate_id
        self._pool = PooledDB(
            creator=pymysql, maxconnections=pool_size, mincached=1, blocking=True,
            ping=1,                         # 借出前检查连接是否存活（MySQL 会断开长时间空闲的连接）
            unix_socket=os.getenv("MYSQL_UNIX_SOCKET"),
            host=os.getenv("MYSQL_HOST", "localhost"),
            port=int(os.getenv("MYSQL_PORT", "3306")),
            user=os.getenv("MYSQL_USER", "root"),
            password=os.getenv("MYSQL_PASSWORD", ""),
            database=self.database, charset="utf8mb4", autocommit=False,
            cursorclass=pymysql.cursors.DictCursor,
        )

    # ============================================================== 连接与事务
    @contextmanager
    def _tx(self):
        """借一个连接，开一个事务。正常结束 commit，异常 rollback，最后归还连接。"""
        conn = self._pool.connection()
        try:
            conn.begin()
            cur = conn.cursor()
            yield cur
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()          # PooledDB 的 close() 是"归还到池里"，不是真的断开

    def _q(self, cur, sql, *args):
        cur.execute(sql, args)
        return cur.fetchall()

    def _q1(self, cur, sql, *args):
        cur.execute(sql, args)
        return cur.fetchone()

    def _load_user(self, cur, user_id, lock=False):
        """lock=True 时对用户行和支付方式行加行锁（写操作用）。"""
        fu = " FOR UPDATE" if lock else ""
        u = self._q1(cur, f"SELECT * FROM users WHERE user_id=%s{fu}", user_id)
        if not u:
            return None
        pms = {}
        for p in self._q(cur, f"SELECT * FROM payment_methods WHERE user_id=%s AND status='active' "
                              f"ORDER BY seq{fu}", user_id):
            d = {"source": p["source"]}
            if p["source"] == "credit_card":
                d.update(brand=p["brand"], last_four=p["last_four"])
            else:
                d["amount"] = _num(p["amount"])
            d["id"] = p["payment_id"]
            pms[p["payment_id"]] = d
        saved = [{"first_name": x["first_name"], "last_name": x["last_name"], "dob": _iso(x["dob"])}
                 for x in self._q(cur, "SELECT * FROM saved_passengers WHERE user_id=%s ORDER BY id", user_id)]
        rids = [x["reservation_id"] for x in self._q(
            cur, "SELECT reservation_id FROM reservations WHERE user_id=%s ORDER BY user_seq", user_id)]
        return {
            "name": {"first_name": u["first_name"], "last_name": u["last_name"]},
            "address": {k: u[k] for k in ADDRESS_KEYS},
            "email": u["email"], "dob": _iso(u["dob"]), "payment_methods": pms,
            "saved_passengers": saved, "membership": u["membership"], "reservations": rids,
        }

    def _load_reservation(self, cur, reservation_id, lock=False):
        fu = " FOR UPDATE" if lock else ""
        r = self._q1(cur, f"SELECT * FROM reservations WHERE reservation_id=%s{fu}", reservation_id)
        if not r:
            return None
        flights = [{"origin": x["origin"], "destination": x["destination"],
                    "flight_number": x["flight_number"], "date": _iso(x["date"]), "price": x["price"]}
                   for x in self._q(cur, "SELECT * FROM reservation_flights WHERE reservation_id=%s "
                                         "ORDER BY seq", reservation_id)]
        pax = [{"first_name": x["first_name"], "last_name": x["last_name"], "dob": _iso(x["dob"])}
               for x in self._q(cur, "SELECT * FROM reservation_passengers WHERE reservation_id=%s "
                                     "ORDER BY seq", reservation_id)]
        pay = [{"payment_id": x["payment_id"], "amount": _num(x["amount"])}
               for x in self._q(cur, "SELECT * FROM payment_history WHERE reservation_id=%s ORDER BY id",
                                reservation_id)]
        out = {
            "reservation_id": r["reservation_id"], "user_id": r["user_id"], "origin": r["origin"],
            "destination": r["destination"], "flight_type": r["flight_type"], "cabin": r["cabin"],
            "flights": flights, "passengers": pax, "payment_history": pay,
            "created_at": _iso(r["created_at"]), "total_baggages": r["total_baggages"],
            "nonfree_baggages": r["nonfree_baggages"], "insurance": r["insurance"],
        }
        out["status"] = r["status"]
        return out

    _flight_base = staticmethod(timetable.public_flight)

    @staticmethod
    def _instance(x):
        d = {"status": x["status"]}
        if (x["flight_number"] in timetable.CHINA and x["status"] == "available"
                and x["date"] <= (clock.now() + clock.BEIJING_OFFSET).date()):
            return {"status": "closed"}
        if x["status"] == "available":
            d["available_seats"] = {c: x[f"seats_{c}"] for c in CABINS}
            d["prices"] = {c: x[f"price_{c}"] for c in CABINS}
        for k in TIME_KEYS:
            if x[k] is not None:
                d[k] = _iso(x[k])
        return d

    def _load_flight(self, cur, flight_number):
        f = self._q1(cur, "SELECT * FROM flights WHERE flight_number=%s", flight_number)
        return self._flight_base(f) if f else None

    def _load_instance(self, cur, flight_number, date):
        if not _valid_date(date):
            return None
        x = self._q1(cur, "SELECT * FROM flight_instances WHERE flight_number=%s AND date=%s",
                     flight_number, date)
        return self._instance(x) if x else None

    def _active_payment(self, cur, user_id, payment_id):
        p = self._q1(cur, "SELECT * FROM payment_methods WHERE payment_id=%s AND user_id=%s "
                          "AND status='active' FOR UPDATE", payment_id, user_id)
        if p and p["amount"] is not None:
            p["amount"] = _num(p["amount"])
        return p

    def get_reservation_owner(self, reservation_id: str) -> Optional[str]:
        with self._tx() as cur:
            r = self._q1(cur, "SELECT user_id FROM reservations WHERE reservation_id=%s", reservation_id)
        return r["user_id"] if r else None

    # ============================================================== 只读工具
    def get_user_details(self, user_id: str) -> str:
        with self._tx() as cur:
            u = self._load_user(cur, user_id)
        return json.dumps(u) if u else "Error: user not found"

    def get_reservation_details(self, reservation_id: str) -> str:
        with self._tx() as cur:
            r = self._load_reservation(cur, reservation_id)
        return json.dumps(r) if r else "Error: user not found"

    def list_all_airports(self) -> str:
        with self._tx() as cur:
            rows = self._q(cur, "SELECT code, city, name_zh FROM airports ORDER BY seq")
        return json.dumps({r["code"]: r["name_zh"] if timetable.domestic(r["code"]) else r["city"]
                           for r in rows}, ensure_ascii=False)

    @classmethod
    def direct_options(cls, cur, origin, destination, day):
        origins, destinations = timetable.resolve(origin), timetable.resolve(destination)
        if not origins or not destinations or not _valid_date(day):
            return []
        cur.execute("""
            SELECT f.origin, f.destination, f.scheduled_departure_time_est, f.scheduled_arrival_time_est, fi.*
            FROM flights f JOIN flight_instances fi ON fi.flight_number = f.flight_number
            WHERE f.origin IN %s AND f.destination IN %s AND fi.date=%s AND fi.status='available'
            ORDER BY f.flight_number""", (origins, destinations, day))
        options = [{**cls._flight_base(r), **cls._instance(r)} for r in cur.fetchall()]
        return sorted((f for f in options if f["status"] == "available"),
                      key=lambda f: f.get("departure_time", ""))

    def search_direct_flight(self, origin: str, destination: str, date: str, flight_number: str = "") -> str:
        number = flight_number.strip().upper()
        if number:
            flight = timetable.FLIGHTS.get(number)
            if not flight:
                return "[]"
            origin = origin or flight["origin"]
            destination = destination or flight["destination"]
        with self._tx() as cur:
            rows = self.direct_options(cur, origin, destination, date)
        if number:
            rows = [r for r in rows if r["flight_number"] == number]
        return json.dumps(rows, ensure_ascii=False)

    def search_onestop_flight(self, origin: str, destination: str, date: str) -> str:
        origins, destinations = timetable.resolve(origin), timetable.resolve(destination)
        if not origins or not destinations or not _valid_date(date):
            return "[]"
        with self._tx() as cur:
            f1s = [self._flight_base(f) for f in self._q(
                cur, "SELECT * FROM flights WHERE origin IN %s ORDER BY flight_number", origins)]
            f2s = [self._flight_base(f) for f in self._q(
                cur, "SELECT * FROM flights WHERE destination IN %s ORDER BY flight_number", destinations)]
            # 预先把可能用到的航班实例一次查出来，避免在双重循环里逐条查库（N+1 查询）
            cand_dates = {date}
            try:
                cand_dates.add(_next_day(date))
            except ValueError:
                pass
            cand_dates = [d for d in cand_dates if _valid_date(d)]
            fns = list({f["flight_number"] for f in f1s + f2s})
            inst = {}
            if fns and cand_dates:
                ph_f, ph_d = ", ".join(["%s"] * len(fns)), ", ".join(["%s"] * len(cand_dates))
                for x in self._q(cur, f"SELECT * FROM flight_instances WHERE flight_number IN ({ph_f}) "
                                      f"AND date IN ({ph_d})", *fns, *cand_dates):
                    inst[(x["flight_number"], _iso(x["date"]))] = self._instance(x)

        results = []
        for flight1 in f1s:
            for flight2 in f2s:
                if flight1["destination"] != flight2["origin"]:
                    continue
                arrival = flight1.get("arrival_time") or flight1["scheduled_arrival_time_est"]
                departure = flight2.get("departure_time") or flight2["scheduled_departure_time_est"]
                date2 = _next_day(date) if "+1" in arrival else date
                wait = timetable.minutes(departure) - timetable.minutes(arrival) % 1440
                if wait < 0 or ("time_zone" in flight1 and not MIN_CONNECTION_MINUTES <= wait <= MAX_CONNECTION_MINUTES):
                    continue
                d1, d2 = inst.get((flight1["flight_number"], date)), inst.get((flight2["flight_number"], date2))
                if d1 and d2 and d1["status"] == "available" and d2["status"] == "available":
                    result1 = {**flight1, **d1, "date": date}
                    result2 = {**flight2, **d2, "date": date2}
                    if "time_zone" in flight1:
                        result1["layover_min"] = wait
                    results.append([result1, result2])
        if timetable.domestic(origin):
            results.sort(key=lambda p: p[0]["duration_min"] + p[0]["layover_min"] + p[1]["duration_min"])
            results = results[:6]
        return json.dumps(results, ensure_ascii=False)

    # ============================================================== 写工具
    def operation_result(self, user_id, operation_id):
        with self._tx() as cur:
            return self._q1(cur, "SELECT action, result FROM write_operations "
                             "WHERE operation_id=%s AND user_id=%s", operation_id, user_id)

    def execute_write(self, user_id, operation_id, action, **params):
        """Serialize by account, then operation, then order and sorted flight instances.

        Never commit a claimed operation without its outcome. A second connection
        waits for the first insert to commit or roll back before checking the digest.
        """
        if action not in WRITE_TOOLS or not re.fullmatch(r"[0-9a-f]{32}", operation_id or ""):
            return "Error: missing or invalid confirmed operation"
        raw = json.dumps([action, params], sort_keys=True, separators=(",", ":"), allow_nan=False)
        digest = hashlib.sha256(raw.encode()).hexdigest()
        with self._tx() as cur:
            if not self._q1(cur, "SELECT user_id FROM users WHERE user_id=%s FOR UPDATE", user_id):
                return "Error: user not found"
            cur.execute("INSERT INTO write_operations(operation_id,user_id,action,fingerprint) "
                        "VALUES (%s,%s,%s,%s) ON DUPLICATE KEY UPDATE operation_id=operation_id",
                        (operation_id, user_id, action, digest))
            record = self._q1(cur, "SELECT * FROM write_operations WHERE operation_id=%s FOR UPDATE", operation_id)
            if record["user_id"] != user_id or record["fingerprint"] != digest:
                return "Error: operation conflict"
            if record["result"] is not None:
                return record["result"]
            cur.execute("SAVEPOINT business")
            result = self._apply(cur, user_id, action, params)
            if result.startswith("Error:"):
                cur.execute("ROLLBACK TO SAVEPOINT business")
            cur.execute("UPDATE write_operations SET result=%s WHERE operation_id=%s", (result, operation_id))
            return result

    def _apply(self, cur, user_id, action, params):
        if action == "send_certificate":
            return self._send_certificate(cur, user_id, **params)
        if action == "book_reservation":
            return self._book_reservation(cur, user_id, **params)
        order = self._load_reservation(cur, params["reservation_id"], lock=True)
        if not order or order["user_id"] != user_id:
            return "Error: reservation not found"
        if order.get("status") == "cancelled":
            return "Error: reservation is cancelled"
        if action == "update_reservation_baggages":
            error = validate_baggage_update(self._load_user(cur, user_id), order, params)
            if error:
                return error
            if params["total_baggages"] < order["total_baggages"]:
                return "Error: cannot remove baggage"
        return getattr(self, "_" + action)(cur, reservation=order, **params)

    def _lock_legs(self, cur, *itineraries):
        """Lock every flight instance involved, in primary-key order, and return its live status and times."""
        keys = sorted({(f["flight_number"], f["date"]) for flights in itineraries for f in flights
                       if _valid_date(f["date"])})
        if not keys:
            return {}
        rows = self._q(cur, f"""
            SELECT fi.flight_number, fi.date, fi.status, fi.actual_departure_time_est,
                   fi.estimated_departure_time_est, f.origin, f.destination,
                   f.scheduled_departure_time_est, f.scheduled_arrival_time_est
            FROM flight_instances fi JOIN flights f ON f.flight_number = fi.flight_number
            WHERE (fi.flight_number, fi.date) IN ({", ".join(["(%s,%s)"] * len(keys))})
            ORDER BY fi.flight_number, fi.date FOR UPDATE OF fi""", *[v for key in keys for v in key])
        legs = {}
        for x in rows:
            day = timetable.est_day(x["flight_number"], x["date"])
            departure = _at(day, x["scheduled_departure_time_est"])
            legs[x["flight_number"], _iso(x["date"])] = {
                "flight_number": x["flight_number"], "date": _iso(x["date"]), "status": x["status"],
                "origin": x["origin"], "destination": x["destination"],
                "departure": x["actual_departure_time_est"] or x["estimated_departure_time_est"] or departure,
                "scheduled_departure": departure,
                "arrival": _at(day, x["scheduled_arrival_time_est"])}
        return legs

    @staticmethod
    def _itinerary(legs, flights):
        """Planned times of an itinerary. Delays do not make an already booked connection invalid."""
        return [{**leg, "departure": leg["scheduled_departure"]}
                for leg in (legs[f["flight_number"], f["date"]] for f in flights)]

    def _record_disruptions(self, cur, reservation_id, legs):
        for leg in legs:
            if leg["status"] in ("delayed", "cancelled"):
                cur.execute("INSERT IGNORE INTO flight_disruptions (reservation_id, flight_number, date, kind) "
                            "VALUES (%s,%s,%s,%s)",
                            (reservation_id, leg["flight_number"], leg["date"], leg["status"]))

    def _inventory(self, cur, passengers, old=None, new=None):
        """Net old/new seat counts in a deterministic locking order."""
        changes = Counter()
        for itinerary, sign in ((old, 1), (new, -1)):
            if itinerary:
                for leg in itinerary["flights"]:
                    changes[leg["flight_number"], leg["date"], itinerary["cabin"]] += sign * passengers
        for (fn, day, cabin), delta in sorted(changes.items()):
            if delta:
                assert cabin in CABINS
                col = "seats_" + cabin
                if delta > 0:
                    # Sales close on the day of departure and seat counts are cleared: nothing to give back.
                    row = self._q1(cur, "SELECT status FROM flight_instances WHERE flight_number=%s AND date=%s "
                                        "FOR UPDATE", fn, day)
                    if row and row["status"] != "available":
                        continue
                cur.execute(f"UPDATE flight_instances SET {col}={col}+%s WHERE flight_number=%s "
                            f"AND date=%s AND status='available' AND {col}+%s >= 0", (delta, fn, day, delta))
                if cur.rowcount != 1:
                    return False
        return True

    def _book_reservation(self, cur, user_id, origin, destination, flight_type, cabin, flights, passengers,
                         payment_methods, total_baggages, nonfree_baggages, insurance) -> str:
        user = self._load_user(cur, user_id, lock=True)
        if not user:
            return "Error: user not found"
        if cabin not in CABINS:
            return f"Error: invalid cabin {cabin}"
        if not flights or not payment_methods:
            return "Error: missing itinerary or payment"
        error = validate_booking(user, {"cabin": cabin, "passengers": passengers,
            "payment_methods": payment_methods, "total_baggages": total_baggages,
            "nonfree_baggages": nonfree_baggages})
        if error:
            return error
        bad = [p for p in passengers if not _valid_date(p.get("dob"))]
        if bad:
            return f"Error: invalid date of birth {bad[0].get('dob')}"

        reservation_id = self._new_reservation_id(cur)
        created_at = clock.now().isoformat()
        reservation = {
            "reservation_id": reservation_id, "user_id": user_id, "origin": origin,
            "destination": destination, "flight_type": flight_type, "cabin": cabin,
            "flights": copy.deepcopy(flights), "passengers": passengers,
            "payment_history": payment_methods, "created_at": created_at,
            "total_baggages": total_baggages, "nonfree_baggages": nonfree_baggages,
            "insurance": insurance,
        }

        legs = self._lock_legs(cur, flights)
        total_price = 0
        for flight in reservation["flights"]:
            fn = flight["flight_number"]
            base = self._load_flight(cur, fn)
            if not base:
                return f"Error: flight {fn} not found"
            d = self._load_instance(cur, fn, flight["date"])
            if not d:
                return f"Error: flight {fn} not found on date {flight['date']}"
            if d["status"] != "available":
                return f"Error: flight {fn} not available on date {flight['date']}"
            if d["available_seats"][cabin] < len(passengers):
                return f"Error: not enough seats on flight {fn}"
            flight["price"] = d["prices"][cabin]
            flight["origin"] = base["origin"]
            flight["destination"] = base["destination"]
            total_price += flight["price"] * len(passengers)

        error = validate_itinerary(origin, destination, flight_type, self._itinerary(legs, flights))
        if error:
            return error

        total_price += ancillary_fees(nonfree_baggages, len(passengers), insurance == "yes")

        for pm in payment_methods:
            pid, amount = pm["payment_id"], pm["amount"]
            if pid not in user["payment_methods"]:
                return f"Error: payment method {pid} not found"
            src = user["payment_methods"][pid]
            if src["source"] in ("gift_card", "certificate") and src["amount"] < amount:
                return f"Error: not enough balance in payment method {pid}"
        paid = sum(_dec(p["amount"]) for p in payment_methods)
        if paid != total_price:
            return f"Error: payment amount does not add up, total price is {total_price}, but paid {paid}"

        # ---- 校验全部通过，开始写（同一个事务）----
        for pm in payment_methods:
            src = user["payment_methods"][pm["payment_id"]]["source"]
            if src == "gift_card":
                cur.execute("UPDATE payment_methods SET amount = amount - %s WHERE payment_id=%s",
                            (_dec(pm["amount"]), pm["payment_id"]))
            elif src == "certificate":
                cur.execute("UPDATE payment_methods SET status='used' WHERE payment_id=%s",
                            (pm["payment_id"],))
        if not self._inventory(cur, len(passengers), new=reservation):
            return "Error: seats no longer available"
        seq = self._q1(cur, "SELECT COALESCE(MAX(user_seq), -1) + 1 AS n FROM reservations "
                            "WHERE user_id=%s", user_id)["n"]
        cur.execute("INSERT INTO reservations (reservation_id, user_id, user_seq, origin, destination, "
                    "flight_type, cabin, created_at, total_baggages, nonfree_baggages, insurance) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (reservation_id, user_id, seq, origin, destination, flight_type, cabin,
                     created_at.replace("T", " "), total_baggages, nonfree_baggages, insurance))
        self._write_flights(cur, reservation_id, reservation["flights"])
        self._write_passengers(cur, reservation_id, passengers)
        for pm in payment_methods:
            self._append_payment(cur, reservation_id, pm["payment_id"], pm["amount"])
        return json.dumps(reservation)

    def _update_reservation_flights(self, cur, reservation, reservation_id, cabin, flights, payment_id) -> str:
        if cabin not in CABINS:
            return f"Error: invalid cabin {cabin}"
        if not flights:
            return "Error: empty itinerary"
        error = validate_flight_change(reservation, flights)
        if error:
            return error
        n_pax = len(reservation["passengers"])
        legs = self._lock_legs(cur, reservation["flights"], flights)
        kept = {(f["flight_number"], f["date"]) for f in flights}
        dropped = [legs[key] for f in reservation["flights"]
                   if (key := (f["flight_number"], f["date"])) not in kept]
        if any(has_departed(leg, clock.now()) for leg in dropped):
            return "Error: a flight that has already departed cannot be changed"

        total_price = 0
        flights = copy.deepcopy(flights)
        for flight in flights:
            # 已有航段（同航班号、同日期、舱位不变）：保留原价，不按当前价格重算
            same = [f for f in reservation["flights"]
                    if f["flight_number"] == flight["flight_number"] and f["date"] == flight["date"]
                    and cabin == reservation["cabin"]]
            if same:
                total_price += same[0]["price"] * n_pax
                flight["price"] = same[0]["price"]
                flight["origin"] = same[0]["origin"]
                flight["destination"] = same[0]["destination"]
                continue
            fn = flight["flight_number"]
            base = self._load_flight(cur, fn)
            if not base:
                return f"Error: flight {fn} not found"
            d = self._load_instance(cur, fn, flight["date"])
            if not d:
                return f"Error: flight {fn} not found on date {flight['date']}"
            if d["status"] != "available":
                return f"Error: flight {fn} not available on date {flight['date']}"
            if d["available_seats"][cabin] < n_pax:
                return f"Error: not enough seats on flight {fn}"
            flight["price"] = d["prices"][cabin]
            flight["origin"] = base["origin"]
            flight["destination"] = base["destination"]
            total_price += flight["price"] * n_pax
        error = validate_itinerary(reservation["origin"], reservation["destination"], reservation["flight_type"],
                                   self._itinerary(legs, flights))
        if error:
            return error
        total_price -= sum(f["price"] for f in reservation["flights"]) * n_pax

        pm = self._active_payment(cur, reservation["user_id"], payment_id)
        if not pm:
            return "Error: payment method not found"
        if pm["source"] == "certificate":
            return "Error: certificate cannot be used to update reservation"
        if pm["source"] == "gift_card" and pm["amount"] < total_price:
            return "Error: gift card balance is not enough"

        if pm["source"] == "gift_card":       # total_price 为负数时相当于退回礼品卡
            cur.execute("UPDATE payment_methods SET amount = amount - %s WHERE payment_id=%s",
                        (_dec(total_price), payment_id))
        if not self._inventory(cur, n_pax, reservation, {"flights": flights, "cabin": cabin}):
            return "Error: seats no longer available"
        self._record_disruptions(cur, reservation_id, dropped)
        cur.execute("UPDATE reservations SET cabin=%s WHERE reservation_id=%s", (cabin, reservation_id))
        reservation["cabin"] = cabin
        cur.execute("DELETE FROM reservation_flights WHERE reservation_id=%s", (reservation_id,))
        self._write_flights(cur, reservation_id, flights)
        reservation["flights"] = flights
        if total_price != 0:
            self._append_payment(cur, reservation_id, payment_id, total_price)
            reservation["payment_history"].append({"payment_id": payment_id, "amount": total_price})
        return json.dumps(reservation)

    def _update_reservation_passengers(self, cur, reservation, reservation_id, passengers) -> str:
        if len(passengers) != len(reservation["passengers"]):
            return "Error: number of passengers does not match"
        bad = [p for p in passengers if not _valid_date(p.get("dob"))]
        if bad:
            return f"Error: invalid date of birth {bad[0].get('dob')}"
        cur.execute("DELETE FROM reservation_passengers WHERE reservation_id=%s", (reservation_id,))
        self._write_passengers(cur, reservation_id, passengers)
        reservation["passengers"] = passengers
        return json.dumps(reservation)

    def _update_reservation_baggages(self, cur, reservation, reservation_id, total_baggages, nonfree_baggages, payment_id) -> str:
        total_price = EXTRA_BAG_USD * max(0, nonfree_baggages - reservation["nonfree_baggages"])
        pm = self._active_payment(cur, reservation["user_id"], payment_id)
        if not pm:
            return "Error: payment method not found"
        if pm["source"] == "certificate":
            return "Error: certificate cannot be used to update reservation"
        if pm["source"] == "gift_card" and pm["amount"] < total_price:
            return "Error: gift card balance is not enough"

        cur.execute("UPDATE reservations SET total_baggages=%s, nonfree_baggages=%s WHERE reservation_id=%s",
                    (total_baggages, nonfree_baggages, reservation_id))
        reservation["total_baggages"] = total_baggages
        reservation["nonfree_baggages"] = nonfree_baggages
        if pm["source"] == "gift_card":
            cur.execute("UPDATE payment_methods SET amount = amount - %s WHERE payment_id=%s",
                        (_dec(total_price), payment_id))
        if total_price != 0:
            self._append_payment(cur, reservation_id, payment_id, total_price)
            reservation["payment_history"].append({"payment_id": payment_id, "amount": total_price})
        return json.dumps(reservation)

    def _cancel_reservation(self, cur, reservation, reservation_id, reason=None) -> str:
        legs = list(self._lock_legs(cur, reservation["flights"]).values())
        error = validate_cancellation(reservation, legs, reason, clock.now())
        if error:
            return error
        self._record_disruptions(cur, reservation_id, legs)
        # 冲正：对每一笔历史支付追加一条金额相反的记录。
        if not self._inventory(cur, len(reservation["passengers"]), old=reservation):
            return "Error: seat inventory could not be updated"
        refunds = [{"payment_id": p["payment_id"], "amount": -p["amount"]}
                   for p in reservation["payment_history"]]
        for r in refunds:
            cur.execute("UPDATE payment_methods SET amount=amount+%s WHERE payment_id=%s "
                        "AND source='gift_card'", (-_dec(r["amount"]), r["payment_id"]))
            self._append_payment(cur, reservation_id, r["payment_id"], r["amount"])
        cur.execute("UPDATE reservations SET status='cancelled' WHERE reservation_id=%s", (reservation_id,))
        reservation["payment_history"].extend(refunds)
        reservation["status"] = "cancelled"
        return json.dumps(reservation)

    def _send_certificate(self, cur, user_id, reservation_id, amount) -> str:
        user = self._load_user(cur, user_id, lock=True)
        order = self._load_reservation(cur, reservation_id, lock=True)
        if not order or order["user_id"] != user_id:
            return "Error: reservation not found"
        if self._q1(cur, "SELECT 1 FROM compensations WHERE reservation_id=%s FOR UPDATE", reservation_id):
            return "Error: this order has already been compensated"
        kinds = {x["kind"] for x in self._q(
            cur, "SELECT kind FROM flight_disruptions WHERE reservation_id=%s", reservation_id)}
        if order["status"] == "active":
            kinds |= {"cancelled" for leg in self._lock_legs(cur, order["flights"]).values()
                      if leg["status"] == "cancelled"}
        error = validate_compensation(user, order, kinds, amount)
        if error:
            return error
        payment_id = self._new_certificate_id(cur, user_id)
        if payment_id is None:
            return "Error: no certificate id available"
        seq = self._q1(cur, "SELECT COALESCE(MAX(seq), -1) + 1 AS n FROM payment_methods WHERE user_id=%s",
                       user_id)["n"]
        cur.execute("INSERT INTO payment_methods (payment_id, user_id, seq, source, amount) "
                    "VALUES (%s,%s,%s,'certificate',%s)", (payment_id, user_id, seq, _dec(amount)))
        cur.execute("INSERT INTO compensations (reservation_id, payment_id, amount) VALUES (%s,%s,%s)",
                    (reservation_id, payment_id, _dec(amount)))
        return f"Certificate {payment_id} added to user {user_id} with amount {amount}."

    # ============================================================== 写库小工具
    def _write_flights(self, cur, reservation_id, flights):
        cur.executemany(
            "INSERT INTO reservation_flights (reservation_id, seq, flight_number, date, origin, destination, price) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s)",
            [(reservation_id, i, f["flight_number"], f["date"], f["origin"], f["destination"], f["price"])
             for i, f in enumerate(flights)])

    def _write_passengers(self, cur, reservation_id, passengers):
        cur.executemany(
            "INSERT INTO reservation_passengers (reservation_id, seq, first_name, last_name, dob) "
            "VALUES (%s,%s,%s,%s,%s)",
            [(reservation_id, i, p["first_name"], p["last_name"], p["dob"]) for i, p in enumerate(passengers)])

    def _append_payment(self, cur, reservation_id, payment_id, amount):
        cur.execute("INSERT INTO payment_history (reservation_id, payment_id, amount) VALUES (%s,%s,%s)",
                    (reservation_id, payment_id, _dec(amount)))
