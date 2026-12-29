"""导入 WingDesk 航线。"""

import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from neo4j import GraphDatabase

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent"))
from core import timetable  # noqa: E402

load_dotenv(ROOT / "agent" / ".env")


def build():
    nodes = [{"code": code, **a} for code, a in timetable.AIRPORTS.items()]
    edges = []
    for fn, f in timetable.FLIGHTS.items():
        local = timetable.public_flight(dict(f, flight_number=fn))
        dep = local.get("departure_time", f["scheduled_departure_time_est"])
        arr = local.get("arrival_time", f["scheduled_arrival_time_est"])
        edges.append(dict(local, departure=dep, arrival=arr, overnight="+1" in arr,
                          departure_min=timetable.minutes(dep), arrival_min=timetable.minutes(arr) % 1440,
                          duration_min=timetable.minutes(arr) - timetable.minutes(dep),
                          time_zone=local.get("time_zone", "美国东部时间")))
    return nodes, edges


ONESTOP_QUERY = """
MATCH (a:WingDeskAirport {code: $origin})-[f1:WD_FLIGHT]->(m:WingDeskAirport)-[f2:WD_FLIGHT]->(b:WingDeskAirport {code: $destination})
WHERE f1.arrival_min <= f2.departure_min
RETURN f1.flight_number AS first, m.code AS via, f2.flight_number AS second,
       f1.departure AS dep, f2.arrival AS arr, f1.overnight AS overnight
ORDER BY dep
"""


def main():
    nodes, edges = build()
    driver = GraphDatabase.driver(
        os.getenv("NEO4J_URI", "bolt://localhost:7687"),
        auth=(os.getenv("NEO4J_USER", "neo4j"), os.getenv("NEO4J_PASSWORD", "")),
    )
    with driver.session(database=os.getenv("NEO4J_DATABASE", "neo4j")) as s:
        s.run("CREATE CONSTRAINT wingdesk_airport_code IF NOT EXISTS FOR (a:WingDeskAirport) REQUIRE a.code IS UNIQUE")
        s.run("UNWIND $rows AS r MERGE (a:WingDeskAirport {code:r.code}) SET a += r", rows=nodes)
        s.run("""
            UNWIND $rows AS r
            MATCH (a:WingDeskAirport {code: r.origin}), (b:WingDeskAirport {code: r.destination})
            MERGE (a)-[f:WD_FLIGHT {flight_number: r.flight_number}]->(b)
            SET f += r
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
