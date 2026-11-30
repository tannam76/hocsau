"""Đăng nhập / đăng xuất cho giao diện (phiên cookie HttpOnly)."""
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from ..auth import (
    SESSION_COOKIE,
    admin_username,
    check_credentials,
    clear_failed_logins,
    cookie_secure,
    create_session_token,
    login_allowed,
    password_login_configured,
    record_failed_login,
    session_max_age_seconds,
)
from ..security import auth_required, connection_is_authorized, session_user

router = APIRouter()


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=512)


@router.get("/api/auth/me")
def me(request: Request):
    user = session_user(request)
    return {
        "auth_required": auth_required(),
        "password_login": password_login_configured(),
        "authenticated": connection_is_authorized(request),
        "username": user,
    }


@router.post("/api/auth/login")
def login(request: LoginRequest, http_request: Request, response: Response):
    if not password_login_configured():
        raise HTTPException(
            status_code=400,
            detail="Chưa cấu hình mật khẩu quản trị (TRAFFIC_ADMIN_PASSWORD_HASH hoặc TRAFFIC_ADMIN_PASSWORD).",
        )
    client_key = http_request.client.host if http_request.client else "unknown"
    if not login_allowed(client_key):
        raise HTTPException(status_code=429, detail="Thử sai quá nhiều lần. Hãy đợi một phút rồi thử lại.")
    if not check_credentials(request.username, request.password):
        record_failed_login(client_key)
        raise HTTPException(status_code=401, detail="Tên đăng nhập hoặc mật khẩu không đúng.")
    clear_failed_logins(client_key)
    response.set_cookie(
        SESSION_COOKIE,
        create_session_token(admin_username()),
        max_age=session_max_age_seconds(),
        httponly=True,
        samesite="strict",
        secure=cookie_secure(),
        path="/",
    )
    return {"authenticated": True, "username": admin_username()}


@router.post("/api/auth/logout")
def logout(response: Response):
    response.delete_cookie(SESSION_COOKIE, path="/", samesite="strict", secure=cookie_secure(), httponly=True)
    return {"authenticated": False}
