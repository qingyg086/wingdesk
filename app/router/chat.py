from fastapi import APIRouter, Depends, HTTPException, Path
from fastapi.responses import StreamingResponse
from schemas.chat import ChatRequest, SESSION_ID_PATTERN
from service.chat_service import delete_session, stream_chat
from core.observability import event, new_trace_id
from core.identity import transaction
from router.auth import current_user

router = APIRouter()


@router.post("/chat")
async def chat_endpoint(request: ChatRequest, user=Depends(current_user)):
    trace_id = new_trace_id()
    return StreamingResponse(
        stream_chat(request.query, user["user_id"], request.session_id, request.confirm,
                    trace_id=trace_id, operation_id=request.operation_id),
        media_type="text/event-stream", headers={"X-Trace-ID": trace_id, "X-Accel-Buffering": "no"}
    )


@router.delete("/sessions/{session_id}", status_code=204)
async def delete_chat_session(session_id: str = Path(pattern=SESSION_ID_PATTERN), user=Depends(current_user)):
    """删除本人会话。重复删除或会话不存在也返回 204。"""
    try:
        deleted = await delete_session(user["user_id"], session_id)
    except Exception as exc:
        event("session.delete_failed", error_type=type(exc).__name__)
        raise HTTPException(503, "暂时无法完成删除，请稍后重试") from None
    if not deleted:
        raise HTTPException(409, "这条会话还在处理中，请稍后重试")


@router.get("/operations/{operation_id}")
def receipt(operation_id: str = Path(pattern="^[0-9a-f]{32}$"), user=Depends(current_user)):
    with transaction() as cur:
        cur.execute("SELECT action,result FROM write_operations WHERE operation_id=%s AND user_id=%s",
                    (operation_id, user["user_id"]))
        row = cur.fetchone()
    if not row:
        raise HTTPException(404, "未查到已提交结果")
    return {**row, "operation_id": operation_id,
            "status": "rejected" if row["result"].startswith("Error:") else "committed"}
