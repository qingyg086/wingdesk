"""航空工具契约与受限算术计算器。"""

import ast
import operator
from abc import ABC, abstractmethod
from typing import Any

# 写操作工具：执行前需要用户确认（interrupt 用这个列表）
WRITE_TOOLS = {
    "book_reservation", "update_reservation_flights", "update_reservation_passengers",
    "update_reservation_baggages", "cancel_reservation", "send_certificate",
}

ALL_TOOLS = [
    "get_user_details", "get_reservation_details", "list_all_airports",
    "search_direct_flight", "search_onestop_flight", "calculate", "think",
    "book_reservation", "update_reservation_flights", "update_reservation_passengers",
    "update_reservation_baggages", "cancel_reservation", "send_certificate",
    "transfer_to_human_agents",
]


class AirlineBackend(ABC):
    # ------------------------------------------------------------------ 只读
    @abstractmethod
    def get_user_details(self, user_id: str) -> str: ...

    @abstractmethod
    def get_reservation_details(self, reservation_id: str) -> str: ...

    @abstractmethod
    def list_all_airports(self) -> str: ...

    @abstractmethod
    def search_direct_flight(self, origin: str, destination: str, date: str, flight_number: str = "") -> str: ...

    @abstractmethod
    def search_onestop_flight(self, origin: str, destination: str, date: str) -> str: ...

    # ------------------------------------------------------------------ 写
    @abstractmethod
    def execute_write(self, user_id: str, operation_id: str, action: str, **params) -> str: ...

    def calculate(self, expression: str) -> str:
        return safe_calculate(expression)

    def think(self, thought: str) -> str:
        return ""

    def transfer_to_human_agents(self, summary: str) -> str:
        return "Transfer successful"


# ======================================================================================
_ALLOWED_CHARS = set("0123456789+-*/(). ")
_BINOPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}


def _eval_node(node: ast.AST) -> Any:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
        return _BINOPS[type(node.op)](_eval_node(node.left), _eval_node(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _UNARY[type(node.op)](_eval_node(node.operand))
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Pow):
        raise ValueError("exponent (**) is not supported")
    raise ValueError(f"unsupported expression: {type(node).__name__}")


def safe_calculate(expression: str) -> str:
    if not all(ch in _ALLOWED_CHARS for ch in expression):
        return "Error: invalid characters in expression"
    try:
        tree = ast.parse(expression.lstrip(" "), filename="<string>", mode="eval")
        return str(round(float(_eval_node(tree)), 2))
    except Exception as e:
        return f"Error: {e}"
