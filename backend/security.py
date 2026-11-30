"""Xác thực token API và giới hạn truy cập Screen Capture."""
import ipaddress
import os
import secrets

from fastapi import HTTPException
from starlette.requests import HTTPConnection

from .auth import SESSION_COOKIE, password_login_configured, read_session_token
from .config import LOCAL_UI_ORIGINS, windows_dpi_error


def supplied_token(connection: HTTPConnection) -> str | None:
    authorization = connection.headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        return authorization[7:]
    token = connection.headers.get("x-api-token")
    if token is None:
        # Dùng cho <video src>, WebSocket: trình duyệt không gửi được header.
        token = connection.query_params.get("access_token")
    return token


def api_token_configured() -> bool:
    return bool(os.getenv("TRAFFIC_API_TOKEN"))


def auth_required() -> bool:
    """Chỉ yêu cầu xác thực khi đã cấu hình mật khẩu quản trị hoặc token API."""
    return password_login_configured() or api_token_configured()


def token_is_valid(token: str | None) -> bool:
    """Token API (cho script). Chưa cấu hình xác thực nào thì luôn hợp lệ."""
    required_token = os.getenv("TRAFFIC_API_TOKEN")
    if not required_token:
        return not auth_required()
    return token is not None and secrets.compare_digest(token, required_token)


def session_user(connection: HTTPConnection) -> str | None:
    return read_session_token(connection.cookies.get(SESSION_COOKIE))


def connection_is_authorized(connection: HTTPConnection, extra_token: str | None = None) -> bool:
    if not auth_required():
        return True
    if session_user(connection) is not None:
        return True
    return any(
        token is not None and token_is_valid(token)
        for token in (supplied_token(connection), extra_token)
    )


def require_api_authorization(request: HTTPConnection) -> None:
    """Dependency cho mọi route /api (trừ health và /api/auth/*).

    Chấp nhận phiên đăng nhập (cookie HttpOnly) hoặc token API. Không làm gì khi chưa
    cấu hình mật khẩu lẫn token (chạy cục bộ cho phát triển).
    """
    if not connection_is_authorized(request):
        raise HTTPException(
            status_code=401,
            detail="Cần đăng nhập hoặc token API.",
            headers={"WWW-Authenticate": "Bearer"},
        )


def require_local_screen_client(request: HTTPConnection):
    origin = request.headers.get("origin")
    fetch_site = request.headers.get("sec-fetch-site")
    if (origin is not None and origin not in LOCAL_UI_ORIGINS) or (
        fetch_site == "cross-site" and origin not in LOCAL_UI_ORIGINS
    ):
        raise HTTPException(status_code=403, detail="Screen Capture API chỉ cho phép giao diện cục bộ đã cấu hình.")
    client = request.client
    try:
        address = ipaddress.ip_address(client.host) if client is not None else None
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
            address = address.ipv4_mapped
    except ValueError:
        address = None
    if address is None or not address.is_loopback:
        raise HTTPException(status_code=403, detail="Screen Capture API chỉ cho phép truy cập từ máy backend.")


def require_physical_screen_coordinates():
    if windows_dpi_error():
        raise HTTPException(status_code=503, detail=windows_dpi_error())
