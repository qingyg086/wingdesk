"""Authenticated, read-only flight board. Booking goes through the existing chat confirmation."""
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException

from backends.mysql_backend import MySQLBackend
from core import clock, identity, timetable
from router.auth import current_user

router = APIRouter(prefix="/flights", dependencies=[Depends(current_user)])


@router.get("/network")
def network():
    today = (clock.now() + clock.BEIJING_OFFSET).date()
    with identity.transaction() as cur:
        cur.execute("""
            SELECT DISTINCT a.city_zh AS origin, b.city_zh AS destination
            FROM flights f JOIN airports a ON a.code=f.origin JOIN airports b ON b.code=f.destination
            ORDER BY a.city_zh, b.city_zh""")
        routes = {}
        for row in cur.fetchall():
            if timetable.domestic(row["origin"]):
                routes.setdefault(row["origin"], []).append(row["destination"])
        cur.execute("""SELECT MAX(date) AS last_day FROM flight_instances
                       WHERE status='available' AND flight_number IN %s""", (tuple(timetable.CHINA),))
        last = cur.fetchone()["last_day"]
    return {"routes": routes, "first": today + timedelta(days=1), "last": last}


@router.get("")
def options(origin: str, destination: str, date: date):
    if not (timetable.domestic(origin) and timetable.domestic(destination)):
        raise HTTPException(422, "请选择中国大陆城市或机场")
    with identity.transaction() as cur:
        return MySQLBackend.direct_options(cur, origin, destination, date.isoformat())
