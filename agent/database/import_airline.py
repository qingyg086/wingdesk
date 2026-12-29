"""
把 WingDesk 数据（data/airline/*.json）导入 MySQL 的 wingdesk 库。

用法（在项目根目录）：
    python agent/database/import_airline.py                      # 初始化空库 wingdesk
    python agent/database/import_airline.py --database wingdesk_test   # 导入测试库（pytest 会自动调用）

- 仅测试库可重复初始化。
- 整个导入在一个事务里完成：中途出错会回滚，不会留下"导了一半"的数据。
- 导入后自动核对行数，与 原始 JSON 对不上就以非 0 退出码结束。
- 连接信息读 agent/.env 里的 MYSQL_HOST / MYSQL_PORT / MYSQL_USER / MYSQL_PASSWORD。
"""

import json
import os
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import pymysql
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]          # 项目根目录
sys.path.insert(0, str(ROOT / "agent"))
from core import timetable  # noqa: E402

DATA = ROOT / "data" / "airline"
SCHEMA = Path(__file__).resolve().parent / "airline_schema.sql"
DB_NAME = "wingdesk"
BATCH = 1000
ADDRESS_KEYS = ["address1", "address2", "city", "country", "state", "zip"]   # 导入 JSON 的字段顺序

load_dotenv(ROOT / "agent" / ".env")


def connect():
    return pymysql.connect(
        unix_socket=os.getenv("MYSQL_UNIX_SOCKET"),
        host=os.getenv("MYSQL_HOST", "localhost"),
        port=int(os.getenv("MYSQL_PORT", "3306")),
        user=os.getenv("MYSQL_USER", "root"),
        password=os.getenv("MYSQL_PASSWORD", ""),
        connect_timeout=5, read_timeout=30, write_timeout=30,
        charset="utf8mb4",
        autocommit=False,
    )


def schema_statements():
    lines = [ln for ln in SCHEMA.read_text(encoding="utf-8").splitlines()
             if not ln.lstrip().startswith("--")]
    return [stmt.strip() for stmt in "\n".join(lines).split(";") if stmt.strip()]


def upgrade_schema(cur):
    """给已有数据库补上后来新增的表（脚本里带 IF NOT EXISTS 的表），可重复执行。调用前先选中数据库。"""
    for stmt in schema_statements():
        if stmt.startswith("CREATE TABLE IF NOT EXISTS"):
            cur.execute(stmt)


def run_schema(cur, database=DB_NAME):
    """执行建表脚本。去掉 -- 注释行后按分号拆成单条语句（脚本里的字符串不含分号）。
    database 不是 wingdesk 时，把脚本里的库名替换掉（测试库用）。"""
    import re
    if not re.fullmatch(r"[a-zA-Z0-9_]{1,64}", database):
        raise ValueError("Invalid database name")
    sql = ";\n".join(schema_statements())
    if database != DB_NAME:
        sql = (sql.replace(f"CREATE DATABASE IF NOT EXISTS {DB_NAME} ", f"CREATE DATABASE IF NOT EXISTS {database} ")
                  .replace(f"USE {DB_NAME};", f"USE {database};"))
    if database in {"wingdesk_test", "wingdesk_demo_test"}:
        # Keep destructive setup out of both the production schema and regular imports.
        cur.execute(f"CREATE DATABASE IF NOT EXISTS {database} DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_bin")
        for table in ("auth_sessions", "auth_accounts", "auth_attempts", "write_operations",
                      "compensations", "flight_disruptions",
                      "payment_history", "reservation_passengers", "reservation_flights", "reservations",
                      "flight_instances", "flights", "airports", "saved_passengers", "payment_methods", "users"):
            cur.execute(f"DROP TABLE IF EXISTS {database}.{table}")
    else:
        cur.execute("SELECT 1 FROM information_schema.tables WHERE table_schema=%s LIMIT 1", (database,))
        if cur.fetchone():
            raise RuntimeError("初始化需要空库，拒绝覆盖现有数据。")
    for stmt in sql.split(";"):
        if stmt.strip():
            cur.execute(stmt)


def dt(s):
    """'2026-04-02T03:10:19' -> '2026-04-02 03:10:19'；None 原样返回。"""
    return s.replace("T", " ") if s else None


def insert(cur, table, cols, rows):
    sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})"
    for i in range(0, len(rows), BATCH):
        cur.executemany(sql, rows[i:i + BATCH])
    return len(rows)


def sync_schedule(cur):
    """Add newly published routes. Never reset inventory or replace a booked flight."""
    cur.execute("SELECT code FROM airports")
    existing = {r["code"] for r in cur.fetchall()}
    insert(cur, "airports", COLUMNS["airports"], [
        (code, seq, a["city"], a["city_zh"], a["name_en"], a["name_zh"])
        for seq, (code, a) in enumerate(timetable.AIRPORTS.items()) if code not in existing])
    cur.execute("SELECT flight_number FROM flights")
    known = {r["flight_number"] for r in cur.fetchall()}
    insert(cur, "flights", COLUMNS["flights"], [
        (fn, f["origin"], f["destination"], f["scheduled_departure_time_est"], f["scheduled_arrival_time_est"])
        for fn, f in timetable.FLIGHTS.items() if fn not in known])


def schedule():
    """Materialize a small deterministic schedule from our route templates."""
    flights = {fn: f.copy() for fn, f in timetable.FLIGHTS.items()}
    for flight in flights.values():
        fare = flight["base_fare"]
        seats = {"A320neo": (34, 78, 8), "B737-800": (32, 72, 8),
                 "A321neo": (42, 92, 12), "A330-300": (52, 124, 24)}.get(flight.get("aircraft"), (26, 48, 8))
        flight["dates"] = {
            (date(2026, 4, 15) + timedelta(days=i)).isoformat(): {
                "status": "available",
                "available_seats": dict(zip(("basic_economy", "economy", "business"), seats)),
                "prices": {"basic_economy": fare, "economy": fare + 40, "business": fare + 210},
            } for i in range(16)
        }
    return flights


def build_rows(users, flights, reservations, airports):
    r = {k: [] for k in ["users", "payment_methods", "saved_passengers", "airports", "flights",
                         "flight_instances", "reservations", "reservation_flights",
                         "reservation_passengers", "payment_history"]}

    codes = [c for c in airports if not c.startswith("_")]
    for seq, code in enumerate(codes):
        a = airports[code]
        r["airports"].append((code, seq, a["city"], a["city_zh"], a["name_en"], a["name_zh"]))

    user_seq = {}  # reservation_id -> 在用户 reservations 列表里的位置
    for uid, u in users.items():
        addr = u["address"]
        r["users"].append((uid, u["name"]["first_name"], u["name"]["last_name"], u["email"], u["dob"],
                           *(addr[k] for k in ADDRESS_KEYS), u["membership"]))
        for seq, (pid, p) in enumerate(u["payment_methods"].items()):
            r["payment_methods"].append((pid, uid, seq, p["source"], p.get("brand"),
                                         p.get("last_four"), p.get("amount")))
        for p in u["saved_passengers"]:
            r["saved_passengers"].append((uid, p["first_name"], p["last_name"], p["dob"]))
        for seq, rid in enumerate(u["reservations"]):
            user_seq[rid] = seq

    for fn, f in flights.items():
        r["flights"].append((fn, f["origin"], f["destination"],
                             f["scheduled_departure_time_est"], f["scheduled_arrival_time_est"]))
        for date, d in f["dates"].items():
            seats, prices = d.get("available_seats", {}), d.get("prices", {})
            r["flight_instances"].append((
                fn, date, d["status"],
                seats.get("basic_economy"), seats.get("economy"), seats.get("business"),
                prices.get("basic_economy"), prices.get("economy"), prices.get("business"),
                dt(d.get("actual_departure_time_est")), dt(d.get("actual_arrival_time_est")),
                dt(d.get("estimated_departure_time_est")), dt(d.get("estimated_arrival_time_est")),
            ))

    for rid, x in reservations.items():
        r["reservations"].append((rid, x["user_id"], user_seq[rid], x["origin"], x["destination"],
                                  x["flight_type"], x["cabin"], dt(x["created_at"]),
                                  x["total_baggages"], x["nonfree_baggages"], x["insurance"],
                                  x.get("status", "active")))
        for seq, s in enumerate(x["flights"]):
            r["reservation_flights"].append((rid, seq, s["flight_number"], s["date"],
                                             s["origin"], s["destination"], s["price"]))
        for seq, p in enumerate(x["passengers"]):
            r["reservation_passengers"].append((rid, seq, p["first_name"], p["last_name"], p["dob"]))
        for p in x["payment_history"]:
            r["payment_history"].append((rid, p["payment_id"], p["amount"]))
    return r


COLUMNS = {
    "users": ["user_id", "first_name", "last_name", "email", "dob", *ADDRESS_KEYS, "membership"],
    "payment_methods": ["payment_id", "user_id", "seq", "source", "brand", "last_four", "amount"],
    "saved_passengers": ["user_id", "first_name", "last_name", "dob"],
    "airports": ["code", "seq", "city", "city_zh", "name_en", "name_zh"],
    "flights": ["flight_number", "origin", "destination",
                "scheduled_departure_time_est", "scheduled_arrival_time_est"],
    "flight_instances": ["flight_number", "date", "status",
                         "seats_basic_economy", "seats_economy", "seats_business",
                         "price_basic_economy", "price_economy", "price_business",
                         "actual_departure_time_est", "actual_arrival_time_est",
                         "estimated_departure_time_est", "estimated_arrival_time_est"],
    "reservations": ["reservation_id", "user_id", "user_seq", "origin", "destination", "flight_type",
                     "cabin", "created_at", "total_baggages", "nonfree_baggages", "insurance", "status"],
    "reservation_flights": ["reservation_id", "seq", "flight_number", "date",
                            "origin", "destination", "price"],
    "reservation_passengers": ["reservation_id", "seq", "first_name", "last_name", "dob"],
    "payment_history": ["reservation_id", "payment_id", "amount"],
}

# 插入顺序要满足外键依赖：先被引用的表，后引用别人的表
ORDER = ["airports", "users", "payment_methods", "saved_passengers", "flights", "flight_instances",
         "reservations", "reservation_flights", "reservation_passengers", "payment_history"]

# 检查 *_zh 生成列没有 NULL（出现 NULL 说明数据里有 enums_zh.json 没覆盖的枚举值）
ZH_CHECKS = {
    "users": ["membership_zh"],
    "payment_methods": ["source_zh"],
    "flight_instances": ["status_zh"],
    "reservations": ["flight_type_zh", "cabin_zh", "insurance_zh", "status_zh"],
}


def import_all(database=DB_NAME, verbose=True):
    """导入并核对，返回是否全部通过。pytest 里用 import_all("wingdesk_test", verbose=False)。"""
    out = print if verbose else (lambda *a, **k: None)
    t0 = time.time()
    load = lambda name: json.loads((DATA / name).read_text(encoding="utf-8"))
    users, flights = load("users.json"), schedule()
    reservations, airports = load("reservations.json"), load("airports_zh.json")
    for order in reservations.values():
        for leg in order["flights"]:
            seats = flights[leg["flight_number"]]["dates"][leg["date"]]["available_seats"]
            seats[order["cabin"]] -= len(order["passengers"])
    rows = build_rows(users, flights, reservations, airports)

    env_db = os.getenv("MYSQL_DATABASE")
    if database == DB_NAME and env_db != DB_NAME:
        out(f"[WARN]  agent/.env 里 MYSQL_DATABASE={env_db}，后端要用航空数据需改成 {DB_NAME}")

    conn = connect()
    try:
        with conn.cursor() as cur:
            out(f"执行建表脚本 {SCHEMA.name}（库 {database}）…")
            run_schema(cur, database)     # DDL 在 MySQL 里会隐式提交，所以放在事务之前
            conn.commit()
            out("导入数据（单个事务）…")
            cur.execute(f"USE {database}")
            for t in ORDER:
                n = insert(cur, t, COLUMNS[t], rows[t])
                out(f"  {t:<24}{n:>6} 行")
            conn.commit()
    except Exception:
        conn.rollback()
        out("[FAIL] 导入失败，已回滚")
        raise

    # ---------------- 核对 ----------------
    ok = True
    with conn.cursor() as cur:
        out("核对行数（期望值由原始 JSON 计算）…")
        for t in ORDER:
            cur.execute(f"SELECT COUNT(*) FROM {t}")
            n, exp = cur.fetchone()[0], len(rows[t])
            ok &= n == exp
            out(f"  {'[OK]' if n == exp else '[FAIL]'} {t:<24}{n:>6} / 期望 {exp}")
        for t, cols in ZH_CHECKS.items():
            for c in cols:
                cur.execute(f"SELECT COUNT(*) FROM {t} WHERE {c} IS NULL")
                n = cur.fetchone()[0]
                ok &= n == 0
                if n:
                    out(f"  [FAIL] {t}.{c} 有 {n} 行为 NULL，enums_zh.json 缺少对照")
        cur.execute("SELECT status, status_zh, COUNT(*) FROM flight_instances "
                    "GROUP BY status, status_zh ORDER BY COUNT(*) DESC")
        out("  航班状态分布：" + "，".join(f"{s}/{z} {n}" for s, z, n in cur.fetchall()))
    conn.close()
    out(f"{'导入完成' if ok else '[FAIL] 核对未通过'}，用时 {time.time() - t0:.1f}s")
    return ok


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--database", default=DB_NAME, help="目标库名，默认 wingdesk；测试用 wingdesk_test")
    args = ap.parse_args()
    sys.exit(0 if import_all(args.database) else 1)


if __name__ == "__main__":
    main()
