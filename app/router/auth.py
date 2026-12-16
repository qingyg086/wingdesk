"""Same-origin browser API. Only the opaque session cookie authenticates a passenger."""
import hmac
import os

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from core import identity

router = APIRouter(prefix="/auth")
SECURE = os.getenv("WINGDESK_LOCAL_HTTP", "0") != "1"
COOKIE = "__Host-wingdesk" if SECURE else "wingdesk_local"


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,32}$")
    password: SecretStr = Field(min_length=1, max_length=128)


def browser(request: Request):
    # Reject simple cross-site form posts. No cross-origin CORS permissions.
    if request.headers.get("X-WingDesk") != "1" or request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "请从翼枢页面重新发起请求")
    if not SECURE and request.url.hostname not in ("127.0.0.1", "localhost", "::1", "testserver"):
        raise HTTPException(403, "非本地访问需要 HTTPS")


def current_user(request: Request, _=Depends(browser)):
    token = request.cookies.get(COOKIE, "")
    profile = identity.resolve(token)
    if not profile:
        raise HTTPException(401, "登录已失效")
    # Bind a page to its original login even if another tab replaces the cookie.
    nonce = identity.digest("page:" + token)
    if request.method != "GET" and not hmac.compare_digest(request.headers.get("X-Session", "").encode(),
                                                          nonce.encode()):
        raise HTTPException(403, "登录已变更，请刷新页面")
    return {**profile, "nonce": nonce}


@router.post("/login", dependencies=[Depends(browser)])
def sign_in(credentials: Credentials, request: Request, response: Response):
    try:
        token = identity.login(credentials.username, credentials.password.get_secret_value(),
                               request.client.host if request.client else "unknown", request.cookies.get(COOKIE, ""))
    except identity.RateLimited:
        raise HTTPException(429, "尝试次数过多，请稍后再试") from None
    if not token:
        raise HTTPException(401, "账号或密码错误")
    response.set_cookie(COOKIE, token, max_age=identity.SESSION_SECONDS, path="/", secure=SECURE,
                        httponly=True, samesite="strict")
    return {"authenticated": True}


@router.get("/me")
def me(user=Depends(current_user)):
    return user


@router.post("/logout", status_code=204)
def sign_out(request: Request, response: Response, user=Depends(current_user)):
    identity.revoke(request.cookies[COOKIE])
    response.delete_cookie(COOKIE, path="/", secure=SECURE, httponly=True, samesite="strict")
