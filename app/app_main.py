import asyncio
import logging
import os
import sys

# 将 agent 目录加入 sys.path
AGENT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "agent")
sys.path.insert(0, AGENT_DIR)

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from contextlib import asynccontextmanager

from router import auth, chat, flights, policies
from service.chat_service import close_agent_system, init_agent_system
from core.mcp.mcp_manager import mcp_registry
from core import clock, demo
from core.workflow.checkpoint_store import open_checkpointer
from config import get_settings

logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("database.demo_data").setLevel(logging.INFO)

@asynccontextmanager
async def lifespan(app: FastAPI):
    # 启动时：先连上 MCP Server，再打开持久化 checkpoint 并初始化 Agent 图和记忆。
    await mcp_registry.start()
    try:
        async with open_checkpointer(get_settings().checkpoint_db_path) as checkpointer:
            roll_task = None
            try:
                await init_agent_system(checkpointer)
                # 实时时钟（演示）模式：定时补齐未来航班、推进航班状态。
                if not clock.is_fixed():
                    from database.demo_data import roll_periodically
                    roll_task = asyncio.create_task(roll_periodically())
                print(f"系统时钟：{clock.mode()}，当前时间 {clock.now_text()}")
                yield
            finally:
                if roll_task:
                    roll_task.cancel()
                    await asyncio.gather(roll_task, return_exceptions=True)
                await close_agent_system()
    finally:
        await mcp_registry.stop()

app = FastAPI(title="WingDesk API", version="0.2.0", description="翼枢 WingDesk 航空客服多智能体平台", lifespan=lifespan)


@app.exception_handler(RequestValidationError)
async def validation_error(request, exc):
    # Validation errors can include the raw password supplied to the login endpoint.
    return JSONResponse({"detail": "请求格式不正确"}, status_code=422)


@app.middleware("http")
async def private_api(request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


app.include_router(auth.router, prefix="/api")
# 注册路由
app.include_router(flights.router, prefix="/api")
app.include_router(policies.router, prefix="/api")
app.include_router(chat.router, prefix="/api")


@app.get("/api/health")
async def health():
    """健康检查（readiness probe）：MCP 工具服务全部连通时返回 200，否则 503。"""
    mcp = await mcp_registry.check()           # 主动 ping，而不是读缓存的状态
    body = {"status": "ok" if mcp["healthy"] else "degraded", "clock": clock.mode(),
            "now": clock.now_text(), "mcp": mcp, "demo": demo.public_info()}
    return JSONResponse(body, status_code=200 if mcp["healthy"] else 503)


# 演示镜像由后端直接提供构建好的网页，不用另起前端服务。必须放在所有 API 路由之后。
if web_dist := os.getenv("WINGDESK_WEB_DIST"):
    app.mount("/", StaticFiles(directory=web_dist, html=True), name="web")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app_main:app", host="127.0.0.1", port=5000, reload=True)
