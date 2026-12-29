"""演示库初始化：导入并平移演示数据，加一张不能退的订单，开通演示账号。

由演示镜像在启动时执行：python -m demo.setup（工作目录 agent）。
只在空库上初始化一次。遇到不是由本脚本建好的库会报错退出，不会改动里面的数据。
"""

import sys
from datetime import datetime, time, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import clock, demo                                        # noqa: E402
from core.identity import provision, transaction                    # noqa: E402
from database.demo_data import default_database, rebase, roll             # noqa: E402
from database.import_airline import connect                         # noqa: E402

MARKER = "one_click_demo"
SHOWCASE_ORDER = "WD003A"


def _state(database: str) -> str:
    """empty 空库；ready 已由本脚本建好；other 其他内容或初始化中断。"""
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema=%s", (database,))
            tables = {row[0] for row in cur.fetchall()}
            if not tables:
                return "empty"
            if "demo_meta" in tables:
                cur.execute(f"SELECT 1 FROM {database}.demo_meta WHERE k=%s", (MARKER,))
                if cur.fetchone():
                    return "ready"
            return "other"
    finally:
        conn.close()


def add_showcase_order(user_id: str = demo.USERNAME) -> None:
    """三天前下单、经济舱、没有保险：不满足任何退票条件，用来展示后端拒绝违规退票。"""
    today = clock.today()
    travel, created = today + timedelta(days=7), datetime.combine(today - timedelta(days=3), time(10, 0))
    price = 162
    with transaction() as cur:
        cur.execute("SELECT first_name, last_name, dob FROM users WHERE user_id=%s", (user_id,))
        person = cur.fetchone()
        cur.execute("INSERT INTO reservations (reservation_id, user_id, user_seq, origin, destination, flight_type, "
                    "cabin, created_at, total_baggages, nonfree_baggages, insurance) "
                    "VALUES (%s,%s,1,'JFK','SEA','one_way','economy',%s,0,0,'no')",
                    (SHOWCASE_ORDER, user_id, created))
        cur.execute("INSERT INTO reservation_flights (reservation_id, seq, flight_number, date, origin, destination, "
                    "price) VALUES (%s,0,'WD101',%s,'JFK','SEA',%s)", (SHOWCASE_ORDER, travel, price))
        cur.execute("INSERT INTO reservation_passengers (reservation_id, seq, first_name, last_name, dob) "
                    "VALUES (%s,0,%s,%s,%s)", (SHOWCASE_ORDER, person["first_name"], person["last_name"], person["dob"]))
        cur.execute("INSERT INTO payment_history (reservation_id, payment_id, amount) VALUES (%s,%s,%s)",
                    (SHOWCASE_ORDER, f"card_{user_id}", price))
        cur.execute("UPDATE flight_instances SET seats_economy=seats_economy-1 WHERE flight_number='WD101' AND date=%s",
                    (travel,))


def main() -> None:
    if not demo.enabled():
        sys.exit(f"只能在演示模式下运行，请设置 {demo.ENV_KEY}=1")
    database = default_database()
    state = _state(database)
    if state == "other":
        sys.exit(f"数据库 {database} 不是完整的演示库，已停止，没有改动任何数据。"
                 "如果是上次启动中断，运行 docker compose -f docker-compose.demo.yml down -v 后重试。")
    if state == "ready":
        roll(database)
        print("演示数据已就绪，沿用现有数据")
        return
    print("正在准备演示数据…")
    rebase(database, verbose=False)
    add_showcase_order()
    provision(demo.USERNAME, demo.PASSWORD)
    with transaction() as cur:
        cur.execute("INSERT INTO demo_meta (k, v) VALUES (%s, %s)", (MARKER, clock.now().isoformat()))
    print("演示数据准备完成")


if __name__ == "__main__":
    main()
