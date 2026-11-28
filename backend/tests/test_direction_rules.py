import tempfile
import unittest
from pathlib import Path

from backend.analysis import DirectionRuleTracker, validate_direction_zones
from backend import main
from fastapi.testclient import TestClient


def build_tracker():
    zone = {
        "id": "lane-a",
        "name": "Làn A",
        "polygon": [[0.05, 0.05], [0.95, 0.05], [0.95, 0.95], [0.05, 0.95]],
        "direction_start": [0.5, 0.2],
        "direction_end": [0.5, 0.8],
    }
    return DirectionRuleTracker([zone], 200, 200)


class DirectionRuleTrackerTests(unittest.TestCase):
    def test_correct_direction_does_not_create_violation(self):
        tracker = build_tracker()
        states = [
            tracker.update(1, (100, 50 + frame * 6), frame)[0]
            for frame in range(15)
        ]
        self.assertNotIn("violation", states)
        self.assertNotIn(1, tracker.confirmed_tracks)

    def test_sustained_opposite_direction_is_confirmed_once(self):
        tracker = build_tracker()
        states = [
            tracker.update(7, (100, 150 - frame * 6), frame)[0]
            for frame in range(15)
        ]
        self.assertIn("violation", states)
        self.assertEqual(tracker.confirmed_tracks, {7})
        self.assertEqual(states.count("violation"), 7)

    def test_stationary_track_is_not_flagged(self):
        tracker = build_tracker()
        states = [
            tracker.update(2, (100, 100), frame)[0]
            for frame in range(30)
        ]
        self.assertEqual(set(states), {"normal"})
        self.assertFalse(tracker.confirmed_tracks)

    def test_turn_and_lane_change_are_not_wrong_way(self):
        tracker = build_tracker()
        positions = [
            (100, 70), (100, 76), (100, 82), (100, 88),
            (106, 88), (112, 88), (118, 88), (124, 88),
            (124, 94), (124, 100), (124, 106), (124, 112),
        ]
        states = [
            tracker.update(3, point, frame)[0]
            for frame, point in enumerate(positions)
        ]
        self.assertNotIn("violation", states)
        self.assertNotIn(3, tracker.confirmed_tracks)

    def test_valid_u_turn_after_allowed_motion_needs_review_not_violation(self):
        tracker = build_tracker()
        positions = [
            (100, 80), (100, 86), (100, 92), (100, 98),
            (96, 102), (90, 103), (84, 101), (80, 96),
            (80, 90), (80, 84), (80, 78), (80, 72), (80, 66),
        ]
        states = [
            tracker.update(4, point, frame)[0]
            for frame, point in enumerate(positions)
        ]
        self.assertNotIn("violation", states)
        self.assertNotIn(4, tracker.confirmed_tracks)

    def test_invalid_polygon_and_zero_direction_are_rejected(self):
        zone = {
            "id": "bad",
            "name": "Bad zone",
            "polygon": [[0.1, 0.1], [0.5, 0.5], [0.9, 0.9]],
            "direction_start": [0.4, 0.4],
            "direction_end": [0.4, 0.4],
        }
        with self.assertRaisesRegex(ValueError, "điểm đầu và điểm cuối khác nhau"):
            validate_direction_zones([zone])


class CameraConfigApiTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.previous_database_path = main.DATABASE_PATH
        main.DATABASE_PATH = Path(self.temporary_directory.name) / "trafficmind-test.sqlite3"
        main.initialize_storage()
        self.client = TestClient(main.app)

    def tearDown(self):
        main.DATABASE_PATH = self.previous_database_path
        self.temporary_directory.cleanup()

    def test_camera_config_is_persisted_per_camera(self):
        zone = {
            "id": "lane-a",
            "name": "Làn A",
            "polygon": [[0.1, 0.1], [0.8, 0.1], [0.8, 0.8], [0.1, 0.8]],
            "direction_start": [0.5, 0.2],
            "direction_end": [0.5, 0.7],
        }
        saved = self.client.put(
            "/api/camera/config",
            json={
                "camera_id": "camera-a",
                "direction_zones": [zone],
                "light_roi": [0.4, 0.05, 0.48, 0.15],
            },
        )
        self.assertEqual(saved.status_code, 200)
        loaded = self.client.get("/api/camera/config", params={"camera_id": "camera-a"})
        other = self.client.get("/api/camera/config", params={"camera_id": "camera-b"})
        self.assertEqual(loaded.json()["direction_zones"], [zone])
        self.assertEqual(loaded.json()["light_roi"], [0.4, 0.05, 0.48, 0.15])
        self.assertEqual(other.json()["direction_zones"], [])
        self.assertIsNone(other.json()["light_roi"])


if __name__ == "__main__":
    unittest.main()
