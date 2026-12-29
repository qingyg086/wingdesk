"""Shared schedule. Service dates are local, operational timestamps use WingDesk's fixed EST."""
import csv
import json
from datetime import timedelta
from pathlib import Path

from core.clock import BEIJING_OFFSET

DATA = Path(__file__).resolve().parents[2] / "data" / "airline"
AIRPORTS = json.loads((DATA / "airports_zh.json").read_text(encoding="utf-8"))
OFFSET_MIN = BEIJING_OFFSET // timedelta(minutes=1)
CITIES = {}
ALIASES = {}
for code, airport in AIRPORTS.items():
    city = airport["city_zh"]
    CITIES.setdefault(city, []).append(code)
    ALIASES[city] = ALIASES[airport["city"].upper()] = city
    ALIASES[code] = ALIASES[airport["name_zh"]] = code
    if airport.get("region") == "CN":
        short = airport["name_zh"].removesuffix("机场").removesuffix("国际")
        for name in (short, short.removeprefix(city)):
            if name and name != city:
                ALIASES[name] = ALIASES[name + "机场"] = code


def resolve(name):
    token = ALIASES.get(name.strip().upper())
    return tuple(CITIES.get(token, [token])) if token else ()


def domestic(name):
    return any(AIRPORTS[c].get("region") == "CN" for c in resolve(name))


def minutes(value):
    h, m = value.removesuffix("+1").split(":")[:2]
    return int(h) * 60 + int(m) + (1440 if value.endswith("+1") else 0)


def _time(n):
    return f"{n // 60 % 24:02}:{n % 60:02}:00" + ("+1" if n >= 1440 else "")


def _load():
    flights = json.loads((DATA / "flights.json").read_text(encoding="utf-8"))
    with (DATA / "china_flights.csv").open(encoding="utf-8", newline="") as src:
        for r in csv.DictReader(src):
            fn, o, d = r["flight_number"], r["origin"], r["destination"]
            dep, arr = minutes(r["departure_bjt"]), minutes(r["arrival_bjt"])
            if (fn in flights or not domestic(o) or not domestic(d) or o == d
                    or not 0 <= dep < 1440 or not 0 < arr - dep < 1440):
                raise ValueError(f"Invalid schedule for {fn}")
            est = (dep - OFFSET_MIN) % 1440
            flights[fn] = dict(origin=o, destination=d, aircraft=r["aircraft"],
                               scheduled_departure_time_est=_time(est),
                               scheduled_arrival_time_est=_time(est + arr - dep),
                               base_fare=int(r["base_fare_usd"]))
    return flights


FLIGHTS = _load()
CHINA = {fn for fn, f in FLIGHTS.items() if domestic(f["origin"])}


def est_day(fn, day):
    """07:00 on a Beijing service date is 18:00 on the preceding EST day."""
    if fn in CHINA and minutes(FLIGHTS[fn]["scheduled_departure_time_est"]) >= 1440 - OFFSET_MIN:
        return day - timedelta(days=1)
    return day


def public_flight(f):
    fn, o, d = f["flight_number"], f["origin"], f["destination"]
    out = dict(flight_number=fn, origin=o, destination=d)
    dep, arr = f["scheduled_departure_time_est"], f["scheduled_arrival_time_est"]
    if fn not in CHINA:
        return dict(out, scheduled_departure_time_est=dep, scheduled_arrival_time_est=arr)
    duration = minutes(arr) - minutes(dep)
    local = (minutes(dep) + OFFSET_MIN) % 1440
    return dict(out, departure_time=_time(local), arrival_time=_time(local + duration),
                time_zone="北京时间", duration_min=duration, aircraft=FLIGHTS[fn]["aircraft"],
                origin_name=AIRPORTS[o]["name_zh"], destination_name=AIRPORTS[d]["name_zh"],
                origin_terminal=AIRPORTS[o]["terminal"], destination_terminal=AIRPORTS[d]["terminal"])
