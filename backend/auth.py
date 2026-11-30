"""Đăng nhập cho giao diện: mật khẩu quản trị + phiên cookie HttpOnly ký HMAC.

Thay cho việc nhúng TRAFFIC_API_TOKEN vào file JavaScript (ai mở được trang là đọc
được token). Token API vẫn dùng được cho script/tự động hóa qua header.

Cấu hình:
- TRAFFIC_ADMIN_USERNAME (mặc định "admin")
- TRAFFIC_ADMIN_PASSWORD_HASH (khuyên dùng; tạo bằng ``python -m backend.auth hash``)
  hoặc TRAFFIC_ADMIN_PASSWORD (mật khẩu thường, tiện cho máy cá nhân)
- TRAFFIC_SESSION_SECRET: khóa ký phiên; không đặt thì tạo ngẫu nhiên mỗi lần khởi
  động (đăng nhập lại sau khi khởi động lại backend)
- TRAFFIC_SESSION_HOURS (mặc định 12), TRAFFIC_COOKIE_SECURE=1 khi chạy sau HTTPS
"""
import base64
import getpass
import hashlib
import hmac
import json
import logging
import os
import secrets
import sys
import time
from collections import defaultdict, deque
from threading import Lock

logger = logging.getLogger("trafficmind")

SESSION_COOKIE = "trafficmind_session"
PBKDF2_ITERATIONS = 310_000
LOGIN_ATTEMPT_WINDOW_SECONDS = 60
LOGIN_ATTEMPT_LIMIT = 5

_RANDOM_SECRET = secrets.token_bytes(32)
_failed_attempts: dict[str, deque] = defaultdict(deque)
_attempts_lock = Lock()


# --------------------------------------------------------------------------- mật khẩu
def hash_password(password: str, iterations: int = PBKDF2_ITERATIONS) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return "pbkdf2_sha256${}${}${}".format(
        iterations,
        base64.urlsafe_b64encode(salt).decode(),
        base64.urlsafe_b64encode(digest).decode(),
    )


def verify_password_hash(password: str, encoded: str) -> bool:
    try:
        algorithm, iterations, salt, expected = encoded.split("$")
        if algorithm != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), base64.urlsafe_b64decode(salt), int(iterations)
        )
        return hmac.compare_digest(digest, base64.urlsafe_b64decode(expected))
    except (ValueError, TypeError):
        return False


def admin_username() -> str:
    return os.getenv("TRAFFIC_ADMIN_USERNAME", "admin").strip() or "admin"


def password_login_configured() -> bool:
    return bool(os.getenv("TRAFFIC_ADMIN_PASSWORD_HASH", "").strip() or os.getenv("TRAFFIC_ADMIN_PASSWORD", ""))


def check_credentials(username: str, password: str) -> bool:
    # Luôn so sánh cả hai để thời gian phản hồi không lộ tên đăng nhập đúng/sai.
    username_ok = hmac.compare_digest(username.encode("utf-8"), admin_username().encode("utf-8"))
    encoded = os.getenv("TRAFFIC_ADMIN_PASSWORD_HASH", "").strip()
    if encoded:
        password_ok = verify_password_hash(password, encoded)
    else:
        plain = os.getenv("TRAFFIC_ADMIN_PASSWORD", "")
        password_ok = bool(plain) and hmac.compare_digest(password.encode("utf-8"), plain.encode("utf-8"))
    return username_ok and password_ok


# --------------------------------------------------------------------------- phiên
def _session_secret() -> bytes:
    configured = os.getenv("TRAFFIC_SESSION_SECRET", "")
    return configured.encode("utf-8") if configured else _RANDOM_SECRET


def session_max_age_seconds() -> int:
    try:
        hours = float(os.getenv("TRAFFIC_SESSION_HOURS", "12"))
    except ValueError:
        hours = 12.0
    return max(300, int(hours * 3600))


def _sign(payload: bytes) -> str:
    return base64.urlsafe_b64encode(hmac.new(_session_secret(), payload, hashlib.sha256).digest()).decode().rstrip("=")


def create_session_token(username: str) -> str:
    payload = json.dumps(
        {"u": username, "exp": int(time.time()) + session_max_age_seconds()}, separators=(",", ":")
    ).encode("utf-8")
    body = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    return f"{body}.{_sign(payload)}"


def read_session_token(token: str | None) -> str | None:
    """Trả về tên người dùng nếu phiên hợp lệ và chưa hết hạn."""
    if not token or "." not in token:
        return None
    body, signature = token.rsplit(".", 1)
    try:
        payload = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
    except (ValueError, TypeError):
        return None
    if not hmac.compare_digest(_sign(payload), signature):
        return None
    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or int(data.get("exp", 0)) < time.time():
        return None
    username = data.get("u")
    # Đổi tên quản trị thì phiên cũ hết hiệu lực.
    return username if username == admin_username() else None


def cookie_secure() -> bool:
    return os.getenv("TRAFFIC_COOKIE_SECURE", "").strip().lower() in {"1", "true", "yes", "on"}


# --------------------------------------------------------------------------- chống dò mật khẩu
def login_allowed(client_key: str) -> bool:
    now = time.monotonic()
    with _attempts_lock:
        attempts = _failed_attempts[client_key]
        while attempts and now - attempts[0] > LOGIN_ATTEMPT_WINDOW_SECONDS:
            attempts.popleft()
        return len(attempts) < LOGIN_ATTEMPT_LIMIT


def record_failed_login(client_key: str) -> None:
    with _attempts_lock:
        _failed_attempts[client_key].append(time.monotonic())


def clear_failed_logins(client_key: str) -> None:
    with _attempts_lock:
        _failed_attempts.pop(client_key, None)


def _cli() -> None:
    if len(sys.argv) >= 2 and sys.argv[1] == "hash":
        password = getpass.getpass("Mật khẩu quản trị: ")
        if password != getpass.getpass("Nhập lại: "):
            raise SystemExit("Hai lần nhập không khớp.")
        if len(password) < 8:
            raise SystemExit("Mật khẩu cần ít nhất 8 ký tự.")
        print(hash_password(password))
        print("\nĐặt giá trị trên vào biến môi trường TRAFFIC_ADMIN_PASSWORD_HASH.", file=sys.stderr)
    else:
        raise SystemExit("Dùng: python -m backend.auth hash")


if __name__ == "__main__":
    _cli()
