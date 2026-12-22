"""演示模式开关。只有 WINGDESK_DEMO=1 时启用，默认关闭。

演示模式用预设回复模型和内存检索代替通义千问与 Milvus，其余链路不变：
LangGraph 编排、MCP 工具、确认卡片、MySQL 事务和业务规则校验都真实执行。
"""

import os

ENV_KEY = "WINGDESK_DEMO"
# 仅用于演示库的公开账号，登录页会直接显示。
USERNAME = "river"
PASSWORD = "wingdesk-demo-2026"


def enabled() -> bool:
    return os.getenv(ENV_KEY, "0") == "1"


def public_info() -> dict | None:
    """给登录页和工作台用的演示信息。非演示模式返回 None。"""
    return {"username": USERNAME, "password": PASSWORD} if enabled() else None
