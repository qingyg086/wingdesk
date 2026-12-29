"""
航空客服 MCP Server（FastMCP，stdio 传输）：把 MySQLBackend 的 14 个方法暴露成 14 个 MCP 工具。

启动方式：由后端的 MCPToolRegistry 按 config/mcp_servers.json 拉起，整个应用生命周期只拉起一次。
单独调试：  cd agent && python -m mcp_servers.airline_server

几个要点：
1. stdio 传输下，stdout 是 JSON-RPC 协议通道，任何 print 都会破坏协议。日志一律写 stderr。
2. 工具函数是 async 的，真正查库的同步代码放到线程池里跑（anyio.to_thread），
   否则一个慢查询会卡住整个 Server 的事件循环，其他并发的工具调用都得等着。
3. 防越权（第二道防线）：涉及用户数据的工具都带 user_id 参数，这个参数由后端拦截器
   UserIdInjector 根据当前登录用户强制注入，模型看不到也改不了；涉及订单的工具还会检查
   订单是否属于该用户。不属于时返回和"订单不存在"完全相同的错误，不泄露订单是否存在。
"""

import functools
import logging
import sys
import time
from pathlib import Path
from typing import Annotated, Literal, Union

import anyio
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, Field

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))          # agent/
from backends.base import safe_calculate                                # noqa: E402
from backends.mysql_backend import MySQLBackend                         # noqa: E402
from core.observability import event  # noqa: E402

logging.basicConfig(stream=sys.stderr, level=logging.INFO,
                    format="%(asctime)s [airline-mcp] %(levelname)s %(message)s")
log = logging.getLogger("airline-mcp")

mcp = FastMCP("AirlineMCPServer")
_backend: MySQLBackend | None = None
def backend() -> MySQLBackend:
    global _backend
    if _backend is None:
        _backend = MySQLBackend()
        log.info("MySQLBackend 已连接，库 %s", _backend.database)
    return _backend


async def run(fn, *args, **kwargs):
    """把同步的数据库调用放到线程池执行，不阻塞事件循环。"""
    try:
        trace_id = getattr(mcp.get_context().request_context.meta, "trace_id", None)
    except (LookupError, AttributeError, ValueError):
        trace_id = None
    started = time.perf_counter()
    try:
        result = await anyio.to_thread.run_sync(functools.partial(fn, *args, **kwargs))
        event("mcp.db.finished", trace_id=trace_id, operation=fn.__name__,
              duration_ms=round((time.perf_counter() - started) * 1000))
        return result
    except Exception as exc:
        event("mcp.db.failed", trace_id=trace_id, operation=fn.__name__,
              duration_ms=round((time.perf_counter() - started) * 1000), error_type=type(exc).__name__)
        raise


async def owns(reservation_id: str, user_id: str) -> bool:
    return await run(backend().get_reservation_owner, reservation_id) == user_id


# ------------------------------------------------------------------ 参数类型
Cabin = Literal["basic_economy", "economy", "business"]
CancelReason = Literal["change_of_plan", "airline_cancelled", "weather", "health", "other"]
Number = Union[int, float]          # 用 int|float 而不是 float：传 100 时保持整数 100，否则会变成 100.0
UserId = Annotated[str, Field(description="当前登录用户的 ID。由系统根据登录态自动注入，调用时无需也无法指定。")]
ResId = Annotated[str, Field(description="The reservation ID, such as 'WD001A'.")]
PayId = Annotated[str, Field(description="The payment id stored in user profile, such as 'credit_card_river', "
                                         "'gift_card_river', 'certificate_river'.")]
Airport = Annotated[str, Field(description="Airport code (PEK) or city name (北京 includes PEK and PKX).")]
Date = Annotated[str, Field(description="The date of the flight in the format 'YYYY-MM-DD', such as '2026-04-01'.")]


class FlightRef(BaseModel):
    flight_number: str = Field(description="Flight number, such as 'WD101'.")
    date: str = Field(description="The date for the flight in the format 'YYYY-MM-DD', such as '2026-04-01'.")


class PassengerInfo(BaseModel):
    first_name: str = Field(description="The first name of the passenger, such as 'Noah'.")
    last_name: str = Field(description="The last name of the passenger, such as 'Brown'.")
    dob: str = Field(description="The date of birth of the passenger in the format 'YYYY-MM-DD', such as '1990-01-01'.")


class PaymentItem(BaseModel):
    payment_id: str = Field(description="The payment id stored in user profile, such as 'credit_card_river', "
                                        "'gift_card_river', 'certificate_river'.")
    amount: Number = Field(description="The amount to be paid.")


def dump(items):
    return [i.model_dump() for i in items]


# ================================================================== 只读工具
@mcp.tool()
async def get_user_details(user_id: UserId) -> str:
    """Get the details of an user, including their reservations."""
    return await run(backend().get_user_details, user_id)


@mcp.tool()
async def get_reservation_details(reservation_id: Annotated[str, Field(description="The reservation id, such as 'WD001A'.")],
                                  user_id: UserId) -> str:
    """Get the details of a reservation."""
    if not await owns(reservation_id, user_id):
        return "Error: user not found"
    return await run(backend().get_reservation_details, reservation_id)


@mcp.tool()
async def list_all_airports() -> str:
    """List all airports and their cities."""
    return await run(backend().list_all_airports)


@mcp.tool()
async def search_direct_flight(date: Date, origin: Airport = "", destination: Airport = "",
                               flight_number: str = "") -> str:
    """Search by origin and destination, or by flight_number alone (e.g. WD201), on a local service date."""
    return await run(backend().search_direct_flight, origin, destination, date, flight_number)


@mcp.tool()
async def search_onestop_flight(origin: Airport, destination: Airport, date: Date) -> str:
    """Search one-stop flights (with exactly one connection) between two cities on a specific date."""
    return await run(backend().search_onestop_flight, origin, destination, date)


async def write(action: str, user_id: str, **params):
    # Only the trusted confirmation wrapper supplies request metadata.
    meta = mcp.get_context().request_context.meta
    operation_id = getattr(meta, "operation_id", None)
    return await run(backend().execute_write, user_id, operation_id, action, **params)


# ================================================================== 写工具（Agent 侧在执行前会经过人工确认）
@mcp.tool()
async def book_reservation(
    user_id: UserId,
    origin: Annotated[str, Field(description="The IATA code for the origin city, such as 'SFO'.")],
    destination: Annotated[str, Field(description="The IATA code for the destination city, such as 'JFK'.")],
    flight_type: Literal["one_way", "round_trip"],
    cabin: Cabin,
    flights: Annotated[list[FlightRef], Field(description="An array of objects containing details about each piece of flight.")],
    passengers: Annotated[list[PassengerInfo], Field(description="An array of objects containing details about each passenger.")],
    payment_methods: Annotated[list[PaymentItem], Field(description="An array of objects containing details about each payment method.")],
    total_baggages: Annotated[int, Field(description="The total number of baggage items included in the reservation.")],
    nonfree_baggages: Annotated[int, Field(description="The number of non-free baggage items included in the reservation.")],
    insurance: Literal["yes", "no"],
) -> str:
    """Book a reservation."""
    return await write("book_reservation", user_id,
                       origin=origin,
                       destination=destination,
                       flight_type=flight_type,
                       cabin=cabin,
                       flights=dump(flights),
                       passengers=dump(passengers),
                       payment_methods=dump(payment_methods),
                       total_baggages=total_baggages,
                       nonfree_baggages=nonfree_baggages,
                       insurance=insurance)


@mcp.tool()
async def update_reservation_flights(
    reservation_id: ResId,
    cabin: Cabin,
    flights: Annotated[list[FlightRef], Field(description="An array of objects containing details about each piece of "
                                              "flight in the ENTIRE new reservation. Even if the a flight segment is "
                                              "not changed, it should still be included in the array.")],
    payment_id: PayId,
    user_id: UserId,
) -> str:
    """Update the flight information of a reservation."""
    return await write("update_reservation_flights", user_id,
                       reservation_id=reservation_id,
                       cabin=cabin,
                       flights=dump(flights),
                       payment_id=payment_id)


@mcp.tool()
async def update_reservation_passengers(
    reservation_id: ResId,
    passengers: Annotated[list[PassengerInfo], Field(description="An array of objects containing details about each passenger.")],
    user_id: UserId,
) -> str:
    """Update the passenger information of a reservation."""
    return await write("update_reservation_passengers", user_id,
                       reservation_id=reservation_id,
                       passengers=dump(passengers))


@mcp.tool()
async def update_reservation_baggages(
    reservation_id: ResId,
    total_baggages: Annotated[int, Field(description="The updated total number of baggage items included in the reservation.")],
    nonfree_baggages: Annotated[int, Field(description="The updated number of non-free baggage items included in the reservation.")],
    payment_id: PayId,
    user_id: UserId,
) -> str:
    """Update the baggage information of a reservation."""
    return await write("update_reservation_baggages", user_id,
                       reservation_id=reservation_id,
                       total_baggages=total_baggages,
                       nonfree_baggages=nonfree_baggages,
                       payment_id=payment_id)


@mcp.tool()
async def cancel_reservation(
    reservation_id: ResId,
    reason: Annotated[CancelReason, Field(description="The reason the user gave. Ask if they have not given one. "
                                                      "Never suggest a reason that would make the order eligible.")],
    user_id: UserId,
) -> str:
    """Cancel the whole reservation. The server checks eligibility and refuses ineligible orders."""
    return await write("cancel_reservation", user_id,
                       reservation_id=reservation_id,
                       reason=reason)


@mcp.tool()
async def send_certificate(reservation_id: ResId, user_id: UserId,
                           amount: Annotated[Number, Field(description="Certificate amount to send.")]) -> str:
    """Send a compensation certificate for a disrupted reservation, at most once per reservation. The server checks
    eligibility, the disruption and the exact amount."""
    return await write("send_certificate", user_id,
                       reservation_id=reservation_id,
                       amount=amount)


# ================================================================== 不访问数据库的工具
@mcp.tool()
async def calculate(expression: Annotated[str, Field(description="The mathematical expression to calculate, such as "
                                                    "'2 + 2'. The expression can contain numbers, operators "
                                                    "(+, -, *, /), parentheses, and spaces.")]) -> str:
    """Calculate the result of a mathematical expression."""
    return safe_calculate(expression)          # 纯计算，不需要连数据库


@mcp.tool()
async def think(thought: Annotated[str, Field(description="A thought to think about.")]) -> str:
    """Use the tool to think about something. It will not obtain new information or change the database, but just
    append the thought to the log. Use it when complex reasoning is needed."""
    return ""


@mcp.tool()
async def transfer_to_human_agents(summary: Annotated[str, Field(description="A summary of the user's issue.")]) -> str:
    """Transfer the user to a human agent, with a summary of the user's issue. Only transfer if the user explicitly
    asks for a human agent, or if the user's issue cannot be resolved by the agent with the available tools."""
    return "Transfer successful"


if __name__ == "__main__":
    log.info("Airline MCP Server 启动（stdio）")
    mcp.run(transport="stdio")
