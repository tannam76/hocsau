"""Test tự tìm khung player YouTube trên ảnh màn hình bằng lớp màu đánh dấu."""
import sys
import types
import unittest
from unittest.mock import patch

import cv2
import numpy as np
from fastapi.testclient import TestClient

from backend import main
from backend.vision.screen_locator import find_marker_rect, validate_marker_color

MAGENTA = (255, 0, 200)
CYAN = (0, 229, 255)


def desktop(width=1920, height=1080):
    """Ảnh màn hình giả: nền nhiễu + vài khối màu gây nhiễu."""
    rng = np.random.default_rng(7)
    frame = rng.integers(0, 255, (height, width, 3), dtype=np.uint8)
    frame[50:90, 100:900] = (40, 40, 40)
    return frame


def paint(frame, rect, color_rgb):
    x, y, w, h = rect
    frame[y:y + h, x:x + w] = color_rgb[::-1]
    return frame


class FindMarkerRectTests(unittest.TestCase):
    def test_finds_exact_marker_rectangle(self):
        frame = paint(desktop(), (1320, 700, 560, 315), MAGENTA)
        self.assertEqual(
            find_marker_rect(frame, MAGENTA, cv2, np),
            {"x": 1320, "y": 700, "width": 560, "height": 315, "fill": 1.0},
        )

    def test_tolerates_color_shift_and_rounded_corners(self):
        frame = paint(desktop(), (300, 200, 640, 360), (236, 22, 181))  # lệch màu do profile màn hình
        for cx, cy in ((300, 200), (939, 200), (300, 559), (939, 559)):  # bo góc 10px
            cv2.rectangle(frame, (cx - 5, cy - 5), (cx + 5, cy + 5), (30, 30, 30), -1)
        rect = find_marker_rect(frame, MAGENTA, cv2, np)
        self.assertEqual((rect["x"], rect["y"], rect["width"], rect["height"]), (300, 200, 640, 360))
        self.assertGreater(rect["fill"], 0.99)

    def test_ignores_other_colors_small_and_hollow_shapes(self):
        frame = paint(desktop(), (300, 200, 640, 360), CYAN)
        self.assertIsNone(find_marker_rect(frame, MAGENTA, cv2, np))
        small = paint(desktop(), (10, 10, 40, 40), MAGENTA)  # nhỏ hơn 64px
        self.assertIsNone(find_marker_rect(small, MAGENTA, cv2, np))
        hollow = desktop()
        cv2.rectangle(hollow, (100, 100), (700, 500), MAGENTA[::-1], 6)  # chỉ có viền
        self.assertIsNone(find_marker_rect(hollow, MAGENTA, cv2, np))

    def test_picks_largest_solid_rectangle(self):
        frame = paint(desktop(), (50, 600, 100, 80), MAGENTA)
        paint(frame, (800, 300, 480, 270), MAGENTA)
        rect = find_marker_rect(frame, MAGENTA, cv2, np)
        self.assertEqual((rect["x"], rect["y"]), (800, 300))

    def test_marker_color_must_be_saturated_rgb(self):
        self.assertEqual(validate_marker_color([255, 0, 200]), (255, 0, 200))
        for bad in ([128, 128, 128], [255, 0], [300, 0, 0], ["255", 0, 0], [True, 0, 255]):
            with self.assertRaises(ValueError, msg=bad):
                validate_marker_color(bad)


class FakeScreens:
    """Thay cho mss.mss(): hai màn hình, player nằm ở màn hình thứ hai."""

    def __init__(self, frames):
        self.frames = frames
        self.monitors = [{"left": 0, "top": 0, "width": 3840, "height": 1080}] + [
            {"left": index * 1920, "top": 0, "width": frame.shape[1], "height": frame.shape[0]}
            for index, frame in enumerate(frames)
        ]

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def grab(self, monitor):
        frame = self.frames[self.monitors.index(monitor) - 1]
        return cv2.cvtColor(frame, cv2.COLOR_BGR2BGRA)


class LocateEndpointTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)

    def locate(self, frames, color):
        fake_mss = types.SimpleNamespace(mss=lambda: FakeScreens(frames))
        with patch.dict(sys.modules, {"mss": fake_mss}), \
                patch("backend.routes.screen.find_spec", return_value=object()), \
                patch("backend.routes.screen.require_local_screen_client"), \
                patch("backend.routes.screen.require_physical_screen_coordinates"):
            return self.client.post("/api/screen/locate", json={"color": list(color)})

    def test_returns_region_relative_to_the_monitor_showing_the_marker(self):
        frames = [desktop(), paint(desktop(), (1000, 420, 800, 450), MAGENTA)]
        response = self.locate(frames, MAGENTA)
        self.assertEqual(response.status_code, 200)
        match, = response.json()["matches"]
        self.assertEqual(
            {key: match[key] for key in ("monitor_index", "x", "y", "width", "height")},
            {"monitor_index": 2, "x": 1000, "y": 420, "width": 800, "height": 450},
        )
        self.assertEqual(match["monitor"], {"left": 1920, "top": 0, "width": 1920, "height": 1080})

    def test_no_marker_returns_empty_list_and_bad_color_is_rejected(self):
        self.assertEqual(self.locate([desktop()], MAGENTA).json(), {"matches": []})
        self.assertEqual(self.locate([desktop()], (120, 120, 120)).status_code, 422)

    def test_endpoint_is_local_only(self):
        fake_mss = types.SimpleNamespace(mss=lambda: FakeScreens([desktop()]))
        with patch.dict(sys.modules, {"mss": fake_mss}):
            response = self.client.post(
                "/api/screen/locate", json={"color": list(MAGENTA)}, headers={"Origin": "https://evil.example"},
            )
        self.assertEqual(response.status_code, 403)


if __name__ == "__main__":
    unittest.main()


class StartAfterStaleSessionTests(unittest.TestCase):
    """Trạng thái cũ còn sót (luồng đã chết) không được chặn phiên Screen Capture mới."""

    def setUp(self):
        from backend.routes import screen

        self.screen = screen
        self.client = TestClient(main.app)
        self.saved_state = dict(screen.SCREEN_CAPTURE_STATE)
        self.saved_thread = screen.SCREEN_CAPTURE_THREAD

    def tearDown(self):
        self.screen.SCREEN_CAPTURE_STATE.update(self.saved_state)
        self.screen.SCREEN_CAPTURE_THREAD = self.saved_thread

    def start(self):
        fake_mss = types.SimpleNamespace(mss=lambda: FakeScreens([desktop()]))
        with patch.dict(sys.modules, {"mss": fake_mss}), \
                patch("backend.routes.screen.find_spec", return_value=object()), \
                patch("backend.routes.screen.require_local_screen_client"), \
                patch("backend.routes.screen.require_physical_screen_coordinates"), \
                patch("backend.routes.screen.require_ai_runtime"), \
                patch("backend.routes.screen.run_screen_capture"):
            return self.client.post("/api/screen/start", json={
                "monitor_index": 1, "x": 100, "y": 100, "width": 640, "height": 360,
            })

    def test_stale_running_status_without_thread_allows_new_session(self):
        self.screen.SCREEN_CAPTURE_THREAD = None
        self.screen.SCREEN_CAPTURE_STATE.update({"status": "stopping", "session_id": "old"})
        response = self.start()
        self.assertEqual(response.status_code, 200)
        self.assertNotEqual(response.json()["session_id"], "old")

    def test_live_capture_thread_still_blocks_second_session(self):
        import threading

        release = threading.Event()
        thread = threading.Thread(target=release.wait, daemon=True)
        thread.start()
        self.addCleanup(release.set)
        self.screen.SCREEN_CAPTURE_THREAD = thread
        self.assertEqual(self.start().status_code, 409)
