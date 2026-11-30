"""Test đăng nhập bằng mật khẩu, phiên cookie, token API và chống dò mật khẩu."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend import auth, main
from backend.config import settings, validate_deployment_security

AUTH_ENV = (
    "TRAFFIC_ADMIN_USERNAME", "TRAFFIC_ADMIN_PASSWORD", "TRAFFIC_ADMIN_PASSWORD_HASH",
    "TRAFFIC_API_TOKEN", "TRAFFIC_SESSION_SECRET", "TRAFFIC_REQUIRE_AUTH", "TRAFFIC_REQUIRE_API_TOKEN",
)


class AuthTestBase(unittest.TestCase):
    env = {}

    def setUp(self):
        self.saved_env = {name: os.environ.get(name) for name in AUTH_ENV}
        for name in AUTH_ENV:
            os.environ.pop(name, None)
        os.environ.update(self.env)
        auth._failed_attempts.clear()
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.previous_paths = (settings.database_path, settings.uploads_dir)
        settings.uploads_dir = Path(self.temporary_directory.name)
        settings.database_path = settings.uploads_dir / "auth.sqlite3"
        main.initialize_storage()
        self.client = TestClient(main.app)

    def tearDown(self):
        settings.database_path, settings.uploads_dir = self.previous_paths
        self.temporary_directory.cleanup()
        for name, value in self.saved_env.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


class PasswordHashTests(unittest.TestCase):
    def test_hash_roundtrip_and_rejects_wrong_password(self):
        encoded = auth.hash_password("đúng-mật-khẩu", iterations=1000)
        self.assertTrue(encoded.startswith("pbkdf2_sha256$1000$"))
        self.assertTrue(auth.verify_password_hash("đúng-mật-khẩu", encoded))
        self.assertFalse(auth.verify_password_hash("sai", encoded))
        self.assertFalse(auth.verify_password_hash("x", "not-a-hash"))

    def test_session_token_is_signed_and_expires(self):
        with patch.dict(os.environ, {"TRAFFIC_SESSION_SECRET": "s1"}):
            token = auth.create_session_token("admin")
            self.assertEqual(auth.read_session_token(token), "admin")
            body, signature = token.rsplit(".", 1)
            self.assertIsNone(auth.read_session_token(f"{body}.{signature[:-2]}xx"))
            self.assertIsNone(auth.read_session_token("garbage"))
        with patch.dict(os.environ, {"TRAFFIC_SESSION_SECRET": "other"}):
            self.assertIsNone(auth.read_session_token(token))  # đổi khóa → phiên cũ vô hiệu
        with patch.dict(os.environ, {"TRAFFIC_SESSION_SECRET": "s1"}), \
                patch.object(auth.time, "time", return_value=time.time() + 13 * 3600):
            self.assertIsNone(auth.read_session_token(token))


class OpenModeTests(AuthTestBase):
    def test_without_any_credentials_the_local_api_stays_open(self):
        me = self.client.get("/api/auth/me").json()
        self.assertEqual(me, {"auth_required": False, "password_login": False, "authenticated": True, "username": None})
        self.assertEqual(self.client.get("/api/dashboard").status_code, 200)
        self.assertEqual(self.client.post("/api/auth/login", json={"username": "a", "password": "b"}).status_code, 400)


class PasswordLoginTests(AuthTestBase):
    env = {
        "TRAFFIC_ADMIN_PASSWORD_HASH": auth.hash_password("mat-khau-manh", iterations=1000),
        "TRAFFIC_SESSION_SECRET": "test-secret",
    }

    def test_login_sets_httponly_cookie_that_grants_access(self):
        self.assertEqual(self.client.get("/api/dashboard").status_code, 401)
        me = self.client.get("/api/auth/me").json()
        self.assertTrue(me["auth_required"])
        self.assertFalse(me["authenticated"])

        response = self.client.post("/api/auth/login", json={"username": "admin", "password": "mat-khau-manh"})
        self.assertEqual(response.status_code, 200)
        cookie = response.headers["set-cookie"]
        self.assertIn(f"{auth.SESSION_COOKIE}=", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=strict", cookie)

        self.assertEqual(self.client.get("/api/dashboard").status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me").json()["username"], "admin")

        self.client.post("/api/auth/logout")
        self.assertEqual(self.client.get("/api/dashboard").status_code, 401)

    def test_wrong_credentials_are_rejected_and_rate_limited(self):
        for _ in range(auth.LOGIN_ATTEMPT_LIMIT):
            wrong = self.client.post("/api/auth/login", json={"username": "admin", "password": "sai"})
            self.assertEqual(wrong.status_code, 401)
        blocked = self.client.post("/api/auth/login", json={"username": "admin", "password": "mat-khau-manh"})
        self.assertEqual(blocked.status_code, 429)
        self.assertEqual(
            self.client.post("/api/auth/login", json={"username": "khac", "password": "mat-khau-manh"}).status_code,
            429,
        )

    def test_wrong_username_is_rejected(self):
        response = self.client.post("/api/auth/login", json={"username": "root", "password": "mat-khau-manh"})
        self.assertEqual(response.status_code, 401)

    def test_media_and_websocket_accept_session_cookie(self):
        self.client.post("/api/auth/login", json={"username": "admin", "password": "mat-khau-manh"})
        missing = self.client.get("/api/videos/00000000-0000-0000-0000-000000000009/file")
        self.assertEqual(missing.status_code, 404)  # qua xác thực, chỉ là không có file
        with patch("backend.routes.screen.require_local_screen_client"), \
                patch("backend.routes.screen.ai_runtime_available", return_value=False):
            with self.client.websocket_connect("/api/screen/ws") as socket:
                socket.send_json({"type": "start"})
                self.assertIn("model", socket.receive_json()["error"])


class TokenAndPasswordTogetherTests(AuthTestBase):
    env = {"TRAFFIC_ADMIN_PASSWORD": "plain-password", "TRAFFIC_API_TOKEN": "script-token"}

    def test_api_token_still_works_for_scripts(self):
        self.assertEqual(self.client.get("/api/dashboard").status_code, 401)
        self.assertEqual(
            self.client.get("/api/dashboard", headers={"X-API-Token": "script-token"}).status_code, 200
        )
        self.assertEqual(
            self.client.get("/api/dashboard", headers={"Authorization": "Bearer wrong"}).status_code, 401
        )
        login = self.client.post("/api/auth/login", json={"username": "admin", "password": "plain-password"})
        self.assertEqual(login.status_code, 200)


class StartupPolicyTests(AuthTestBase):
    env = {"TRAFFIC_REQUIRE_AUTH": "1"}

    def test_require_auth_fails_closed_without_credentials(self):
        with self.assertRaises(RuntimeError):
            validate_deployment_security()
        os.environ["TRAFFIC_ADMIN_PASSWORD_HASH"] = auth.hash_password("x" * 12, iterations=1000)
        validate_deployment_security()  # có mật khẩu là đủ


if __name__ == "__main__":
    unittest.main()
