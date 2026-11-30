"""Test hàng đợi job, phiên camera IP chạy nền, và xác thực token trên mọi route."""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from fastapi.testclient import TestClient

from backend import main
from backend.config import settings
from backend.services import jobs, live
from backend.services.jobs import JobQueue


class TemporaryStorageMixin:
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.previous_paths = (settings.database_path, settings.uploads_dir)
        settings.uploads_dir = Path(self.temporary_directory.name)
        settings.database_path = settings.uploads_dir / "services.sqlite3"
        main.initialize_storage()
        self.client = TestClient(main.app)

    def tearDown(self):
        settings.database_path, settings.uploads_dir = self.previous_paths
        self.temporary_directory.cleanup()


class JobQueueTests(unittest.TestCase):
    def test_jobs_run_in_order_on_one_worker(self):
        queue = JobQueue()
        order = []
        futures = [queue.submit(f"job-{index}", lambda index=index: order.append(index)) for index in range(3)]
        for future in futures:
            future.result(timeout=5)
        self.assertEqual(order, [0, 1, 2])

    def test_cancel_marks_pending_and_running_jobs(self):
        queue = JobQueue()
        started = threading.Event()
        release = threading.Event()
        seen = {}

        def blocking():
            started.set()
            release.wait(5)
            seen["running_cancelled"] = queue.is_cancelled("running")

        def pending():
            seen["pending_cancelled"] = queue.is_cancelled("pending")

        running = queue.submit("running", blocking)
        queued = queue.submit("pending", pending)
        self.assertTrue(started.wait(5))
        self.assertTrue(queue.cancel("running"))
        self.assertTrue(queue.cancel("pending"))
        self.assertFalse(queue.cancel("unknown"))
        release.set()
        running.result(timeout=5)
        queued.result(timeout=5)
        self.assertEqual(seen, {"running_cancelled": True, "pending_cancelled": True})

    def test_run_sync_returns_result_and_raises_errors(self):
        queue = JobQueue()
        self.assertEqual(queue.run_sync("ok", lambda: 42), 42)
        with self.assertRaises(ValueError):
            queue.run_sync("bad", lambda: (_ for _ in ()).throw(ValueError("boom")))


class AnalysisJobApiTests(TemporaryStorageMixin, unittest.TestCase):
    def _upload(self):
        response = self.client.post(
            "/api/videos",
            files={"file": ("road.mp4", b"not-really-a-video", "video/mp4")},
        )
        self.assertEqual(response.status_code, 200)
        return response.json()["id"]

    def test_completed_job_is_readable_and_has_video_url(self):
        video_id = self._upload()

        def fake_analyze(source, output, direction, line, progress, config=None):
            progress(50)
            output.write_bytes(b"annotated")
            return {"vehicles_detected": 2, "vehicles_crossed": 1, "violation_candidates": []}

        with patch.object(jobs, "analyze_video", fake_analyze), \
                patch("backend.routes.videos.require_ai_runtime"):
            response = self.client.post(f"/api/videos/{video_id}/analyze", json={})
            self.assertEqual(response.status_code, 202)
            job_id = response.json()["job_id"]
            status = self._wait_for(job_id, {"completed"})

        self.assertEqual(status["result"]["vehicles_crossed"], 1)
        self.assertNotIn("output_path", status)
        jobs.ANALYSIS_JOBS.pop(job_id)  # như sau khi khởi động lại backend
        reloaded = self.client.get(f"/api/analysis/{job_id}").json()
        self.assertEqual(reloaded["annotated_video_url"], f"/api/analysis/{job_id}/video")
        video = self.client.get(reloaded["annotated_video_url"])
        self.assertEqual(video.content, b"annotated")

    def test_running_job_can_be_cancelled(self):
        video_id = self._upload()
        started = threading.Event()

        def slow_analyze(source, output, direction, line, progress, config=None):
            started.set()
            for _ in range(200):
                progress(10)
                time.sleep(0.01)
            return {}

        with patch.object(jobs, "analyze_video", slow_analyze), \
                patch("backend.routes.videos.require_ai_runtime"):
            job_id = self.client.post(f"/api/videos/{video_id}/analyze", json={}).json()["job_id"]
            self.assertTrue(started.wait(5))
            cancel = self.client.post(f"/api/analysis/{job_id}/cancel")
            self.assertTrue(cancel.json()["cancelled"])
            status = self._wait_for(job_id, {"cancelled"})
        self.assertEqual(status["status"], "cancelled")
        stored = main.SQLiteStorage(settings.database_path).load_analysis_job(job_id)
        self.assertEqual(stored["status"], "cancelled")

    def _wait_for(self, job_id, statuses, timeout=5):
        deadline = time.time() + timeout
        while time.time() < deadline:
            status = self.client.get(f"/api/analysis/{job_id}").json()
            if status["status"] in statuses:
                return status
            time.sleep(0.02)
        self.fail(f"Job {job_id} không đạt trạng thái {statuses}")


class FakeCapture:
    def __init__(self, frames):
        self.frames = list(frames)
        self.released = False

    def read(self):
        if self.frames:
            return True, self.frames.pop(0)
        time.sleep(0.01)
        return False, None

    def release(self):
        self.released = True


class FakeAnalyzer:
    def process_frame(self, frame):
        return frame, {
            "vehicle_count": 1, "track_count": 1, "vehicles_crossed": 0, "violation_count": 0,
            "wrong_way_count": 0, "fps": 5.0, "events": [], "detections": [],
        }


class IpCameraSessionTests(TemporaryStorageMixin, unittest.TestCase):
    def test_background_session_serves_latest_frame_and_stops_cleanly(self):
        frames = [np.full((120, 160, 3), value, dtype=np.uint8) for value in (10, 20, 30)]
        capture = FakeCapture(frames)
        with patch.object(live, "get_live_analyzer", return_value=(FakeAnalyzer(), threading.Lock())):
            session = live.IpCameraSession(capture, "camera-test")
            live.IP_CAMERA.replace(session)
            try:
                response = self.client.get("/api/camera/frame")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers["content-type"], "image/jpeg")
                self.assertEqual(response.headers["x-vehicle-count"], "1")
            finally:
                disconnect = self.client.post("/api/camera/disconnect")
        self.assertEqual(disconnect.json(), {"connected": False})
        self.assertTrue(capture.released)
        self.assertIsNone(live.IP_CAMERA.current())
        self.assertEqual(self.client.get("/api/camera/frame").status_code, 409)

    def test_lost_signal_is_reported_instead_of_hanging(self):
        capture = FakeCapture([])
        with patch.object(live.IpCameraSession, "MAX_CONSECUTIVE_FAILURES", 3):
            session = live.IpCameraSession(capture, "camera-lost")
            live.IP_CAMERA.replace(session)
            try:
                response = self.client.get("/api/camera/frame")
            finally:
                live.IP_CAMERA.replace(None)
        self.assertEqual(response.status_code, 502)
        self.assertIn("Mất tín hiệu", response.json()["detail"])


class TokenEverywhereTests(TemporaryStorageMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.previous_token = os.environ.get("TRAFFIC_API_TOKEN")
        os.environ["TRAFFIC_API_TOKEN"] = "secret-token"

    def tearDown(self):
        if self.previous_token is None:
            os.environ.pop("TRAFFIC_API_TOKEN", None)
        else:
            os.environ["TRAFFIC_API_TOKEN"] = self.previous_token
        super().tearDown()

    def test_read_endpoints_now_require_token(self):
        for path in ("/api/dashboard", "/api/violations", "/api/reports.xlsx", "/api/camera/config?camera_id=a"):
            self.assertEqual(self.client.get(path).status_code, 401, path)
            self.assertEqual(
                self.client.get(path, headers={"X-API-Token": "secret-token"}).status_code, 200, path
            )

    def test_health_stays_public_and_media_accepts_query_token(self):
        self.assertEqual(self.client.get("/api/health").status_code, 200)
        missing = "/api/videos/00000000-0000-0000-0000-000000000009/file"
        self.assertEqual(self.client.get(missing).status_code, 401)
        self.assertEqual(self.client.get(f"{missing}?access_token=secret-token").status_code, 404)

    def test_websocket_accepts_token_in_start_message(self):
        with patch("backend.routes.screen.require_local_screen_client"), \
                patch("backend.routes.screen.ai_runtime_available", return_value=False):
            with self.client.websocket_connect("/api/screen/ws") as socket:
                socket.send_json({"type": "start"})
                self.assertIn("xác thực", socket.receive_json()["error"])
            with self.client.websocket_connect("/api/screen/ws") as socket:
                socket.send_json({"type": "start", "access_token": "secret-token"})
                # Qua bước xác thực, dừng ở kiểm tra model (không có trong môi trường test).
                self.assertIn("model", socket.receive_json()["error"])


class LifespanTests(TemporaryStorageMixin, unittest.TestCase):
    def test_startup_initialises_storage_and_shutdown_closes_sessions(self):
        settings.database_path.unlink(missing_ok=True)
        with patch.object(live, "close_all_live_sessions") as close_sessions, \
                patch("backend.main.close_all_live_sessions", close_sessions):
            with TestClient(main.app) as client:
                self.assertEqual(client.get("/api/dashboard").status_code, 200)
            close_sessions.assert_called_once()
        self.assertTrue(settings.database_path.exists())


if __name__ == "__main__":
    unittest.main()
