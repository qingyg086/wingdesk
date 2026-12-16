"""导入 WingDesk 航线。"""

import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from neo4j import GraphDatabase

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data" / "airline"
load_dotenv(ROOT / "agent" / ".env")


def to_min(t: str) -> int:
    h, m, s = map(int, t.replace("+1", "").split(":"))
    return h * 60 + m + (1440 if "+1" in t else 0)


def build():
    airports = json.loads((DATA / "airports_zh.json").read_text(encoding="utf-8"))
    flights = json.loads((DATA / "flights.json").read_text(encoding="utf-8"))
    nodes = [{"code": c, "city": a["city"], "city_zh": a["city_zh"], "name_zh": a["name_zh"]}
             for c, a in airports.items() if not c.startswith("_")]
    edges = []
    for fn, f in flights.items():
        dep, arr = f["scheduled_departure_time_est"], f["scheduled_arrival_time_est"]
        edges.append({
            "flight_number": fn, "origin": f["origin"], "destination": f["destination"],
            "scheduled_departure_time_est": dep, "scheduled_arrival_time_est": arr,
            "overnight": "+1" in arr, "duration_min": to_min(arr) - to_min(dep),
        })
    return nodes, edges


ONESTOP_QUERY = """
MATCH (a:WingDeskAirport {code: $origin})-[f1:WD_FLIGHT]->(m:WingDeskAirport)-[f2:WD_FLIGHT]->(b:WingDeskAirport {code: $destination})
WHERE f1.scheduled_arrival_time_est <= f2.scheduled_departure_time_est
RETURN f1.flight_number AS first, m.code AS via, f2.flight_number AS second,
       f1.scheduled_departure_time_est AS dep, f2.scheduled_arrival_time_est AS arr, f1.overnight AS overnight
ORDER BY dep
"""


def main():
    nodes, edges = build()
    driver = GraphDatabase.driver(
        os.getenv("NEO4J_URI", "bolt://localhost:7687"),
        auth=(os.getenv("NEO4J_USER", "neo4j"), os.getenv("NEO4J_PASSWORD", "")),
    )
    with driver.session(database=os.getenv("NEO4J_DATABASE", "neo4j")) as s:
        s.run("MATCH (a:WingDeskAirport) DETACH DELETE a")
        s.run("CREATE CONSTRAINT wingdesk_airport_code IF NOT EXISTS FOR (a:WingDeskAirport) REQUIRE a.code IS UNIQUE")
        s.run("UNWIND $rows AS r CREATE (a:WingDeskAirport) SET a = r", rows=nodes)
        s.run("""
            UNWIND $rows AS r
            MATCH (a:WingDeskAirport {code: r.origin}), (b:WingDeskAirport {code: r.destination})
            CREATE (a)-[:WD_FLIGHT {
                flight_number: r.flight_number,
                scheduled_departure_time_est: r.scheduled_departure_time_est,
                scheduled_arrival_time_est: r.scheduled_arrival_time_est,
                overnight: r.overnight,
                duration_min: r.duration_min
            }]->(b)
        """, rows=edges)

        n_nodes = s.run("MATCH (a:WingDeskAirport) RETURN count(a) AS n").single()["n"]
        n_edges = s.run("MATCH ()-[f:WD_FLIGHT]->() RETURN count(f) AS n").single()["n"]
        n_routes = s.run("MATCH (a:WingDeskAirport)-[:WD_FLIGHT]->(b:WingDeskAirport) "
                         "RETURN count(DISTINCT [a.code, b.code]) AS n").single()["n"]
        expected = len(nodes), len(edges), len({(e["origin"], e["destination"]) for e in edges})
        ok = (n_nodes, n_edges, n_routes) == expected
        print("机场、航班、航线", (n_nodes, n_edges, n_routes), "期望", expected)
        rows = s.run(ONESTOP_QUERY, origin="JFK", destination="SEA").data()
        print(f"示例：JFK→SEA 一次中转的航班组合 {len(rows)} 种，前 3 种：")
        for r in rows[:3]:
            print(f"   {r['first']} → {r['via']} → {r['second']}  "
                  f"{r['dep']} 出发，{r['arr']} 到达{'（第一段次日到达）' if r['overnight'] else ''}")
    driver.close()
    print("图谱导入完成" if ok else "[FAIL] 核对未通过")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
