import tempfile
import unittest
import os
from pathlib import Path
import sqlite3
from contextlib import closing
from unittest.mock import patch

from backend.analysis import DirectionRuleTracker, resolve_model_path, validate_direction_zones
from backend import main
from backend.config import settings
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
        # Xác nhận sau đúng confirm_frames bước ngược chiều liên tiếp (mặc định 6), rồi giữ nguyên.
        self.assertEqual(states.index("violation"), tracker.confirm_frames)
        self.assertEqual(states.count("violation"), len(states) - tracker.confirm_frames)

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

    def test_long_detection_gap_resets_direction_evidence(self):
        tracker = build_tracker()
        tracker.update(8, (100, 50), 0)
        tracker.update(8, (100, 56), 1)

        state, zone_id = tracker.update(8, (100, 120), 10)

        self.assertEqual(state, "normal")
        self.assertEqual(zone_id, "lane-a")
        self.assertNotIn(8, tracker.confirmed_tracks)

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

    def test_model_path_resolves_from_project_root_and_rejects_missing_weights(self):
        self.assertEqual(resolve_model_path("yolo26n.pt").name, "yolo26n.pt")
        with self.assertRaisesRegex(FileNotFoundError, "TRAFFIC_YOLO_MODEL"):
            resolve_model_path("missing-test-weights.pt")


class CameraConfigApiTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.previous_database_path = settings.database_path
        settings.database_path = Path(self.temporary_directory.name) / "trafficmind-test.sqlite3"
        main.initialize_storage()
        self.client = TestClient(main.app)

    def tearDown(self):
        settings.database_path = self.previous_database_path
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

    def test_health_and_dashboard_keep_real_empty_state_contract(self):
        health = self.client.get("/api/health")
        dashboard = self.client.get("/api/dashboard")

        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json()["status"], "ok")
        self.assertIsInstance(health.json()["features"]["vehicle_detection"], bool)
        self.assertEqual(dashboard.status_code, 200)
        self.assertEqual(dashboard.json()["summary"]["analysis_runs"], 0)
        self.assertEqual(dashboard.json()["summary"]["vehicles"], 0)

    def test_violation_history_includes_video_playback_url(self):
        output_path = Path(self.temporary_directory.name) / "job-video-playback-annotated.mp4"
        output_path.write_bytes(b"video")
        main.SQLiteStorage(settings.database_path).save_analysis_run(
            "job-video-playback",
            "video-id",
            "traffic.mp4",
            "2026-11-28T12:00:00",
            {
                "violation_candidates": [{
                    "type": "Sự kiện AI",
                    "vehicle": "Ô tô",
                    "time_seconds": 7,
                }],
            },
        )
        main.SQLiteStorage(settings.database_path).save_analysis_job(
            "job-video-playback",
            "video-id",
            "completed",
            progress=100,
            output_path=str(output_path),
        )

        response = self.client.get("/api/violations")

        self.assertEqual(response.status_code, 200)
        item = response.json()["items"][0]
        self.assertEqual(item["camera"], "traffic.mp4")
        self.assertEqual(item["video_url"], "/api/analysis/job-video-playback/video")
        self.assertEqual(item["video_kind"], "analysis_result")

    def test_video_history_falls_back_to_uploaded_original(self):
        source_path = Path(self.temporary_directory.name) / "traffic.mp4"
        source_path.write_bytes(b"original")
        video_id = "00000000-0000-0000-0000-000000000001"
        main.SQLiteStorage(settings.database_path).save_analysis_run(
            "job-original-playback",
            video_id,
            "traffic.mp4",
            "2026-11-28T12:00:00",
            {"violation_candidates": [{"type": "Sự kiện AI", "time_seconds": 2}]},
        )

        with patch("backend.routes.system.find_video", return_value=source_path), \
                patch("backend.routes.videos.find_video", return_value=source_path):
            response = self.client.get("/api/violations")
            video = self.client.get(f"/api/videos/{video_id}/file")

        self.assertEqual(response.status_code, 200)
        item = response.json()["items"][0]
        self.assertEqual(item["video_url"], f"/api/videos/{video_id}/file")
        self.assertEqual(item["video_kind"], "original")
        self.assertEqual(video.status_code, 200)
        self.assertEqual(video.content, b"original")
        self.assertEqual(video.headers["content-type"], "video/mp4")
        self.assertNotIn("content-disposition", video.headers)

    def test_legacy_rows_survive_idempotent_storage_migration(self):
        with closing(sqlite3.connect(settings.database_path)) as connection:
            connection.execute(
                """INSERT INTO camera_configs
                (camera_id, direction_zones_json, light_roi_json, updated_at)
                VALUES (?, ?, ?, ?)""",
                ("legacy-camera", "[]", None, "2024-01-01T00:00:00"),
            )
            connection.commit()

        main.initialize_storage()
        main.initialize_storage()

        config = self.client.get(
            "/api/camera/config", params={"camera_id": "legacy-camera"}
        ).json()
        with closing(sqlite3.connect(settings.database_path)) as connection:
            versions = connection.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            ).fetchall()
            indexes = {
                row[1] for row in connection.execute("PRAGMA index_list(analysis_runs)")
            }
        self.assertEqual(config["updated_at"], "2024-01-01T00:00:00")
        # Các migration được áp dụng đúng thứ tự, không trùng (migration mới chỉ thêm vào cuối).
        self.assertEqual(versions, [(version,) for version in range(1, len(versions) + 1)])
        self.assertGreaterEqual(len(versions), 6)
        self.assertIn("idx_analysis_runs_created_at", indexes)
        self.assertIn("idx_analysis_runs_video_id", indexes)
        with closing(sqlite3.connect(settings.database_path)) as connection:
            camera_indexes = {
                row[1] for row in connection.execute("PRAGMA index_list(camera_configs)")
            }
        self.assertIn("idx_camera_configs_updated_at", camera_indexes)

    def test_live_events_are_persisted_and_returned_by_violations(self):
        storage = main.SQLiteStorage(settings.database_path)
        storage.save_live_events(
            "camera-01",
            "Webcam · camera-01",
            [{
                "track_id": 7,
                "vehicle": "Ô tô",
                "type": "Đi ngược chiều",
                "frame": 42,
                "time_seconds": 1.4,
            }],
        )

        response = self.client.get("/api/violations")
        self.assertEqual(response.status_code, 200)
        live_items = [item for item in response.json()["items"] if item["id"].startswith("LIVE-")]
        self.assertEqual(len(live_items), 1)
        self.assertEqual(live_items[0]["type"], "Đi ngược chiều")
        self.assertEqual(live_items[0]["camera"], "Webcam · camera-01")

    def test_live_event_video_route_serves_recorded_file(self):
        previous_uploads = settings.uploads_dir
        settings.uploads_dir = Path(self.temporary_directory.name)
        try:
            video_path = settings.uploads_dir / "session-live.mp4"
            video_path.write_bytes(b"video")
            main.SQLiteStorage(settings.database_path).save_live_events(
                "camera-01",
                "Webcam · camera-01",
                [{"track_id": 1, "vehicle": "Ô tô", "type": "Vượt đèn đỏ", "frame": 5, "time_seconds": 0.5}],
                video_path=str(video_path),
                session_id="session",
            )
            items = self.client.get("/api/violations").json()["items"]
            live_item = next(item for item in items if item["id"].startswith("LIVE-"))
            self.assertIsNotNone(live_item["video_url"])
            response = self.client.get(live_item["video_url"])
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.content, b"video")
            self.assertEqual(self.client.get("/api/live-events/missing/video").status_code, 404)
        finally:
            settings.uploads_dir = previous_uploads

    def test_malformed_persisted_json_fails_closed(self):
        with closing(sqlite3.connect(settings.database_path)) as connection:
            connection.execute(
                """INSERT INTO camera_configs
                (camera_id, direction_zones_json, light_roi_json, updated_at)
                VALUES (?, ?, ?, ?)""",
                ("malformed-camera", "{not-json", "[broken", "2024-01-01T00:00:00"),
            )
            connection.commit()

        config = self.client.get(
            "/api/camera/config", params={"camera_id": "malformed-camera"}
        ).json()

        self.assertEqual(config["direction_zones"], [])
        self.assertIsNone(config["light_roi"])

    def test_put_preflight_is_allowed_for_local_vite_origin(self):
        response = self.client.options(
            "/api/camera/config",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "PUT",
                "Access-Control-Request-Headers": "content-type",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("PUT", response.headers["access-control-allow-methods"])

    def test_invalid_camera_light_roi_is_rejected(self):
        response = self.client.put(
            "/api/camera/config",
            json={
                "camera_id": "camera-roi",
                "direction_zones": [],
                "light_roi": [0.8, 0.1, 0.2, 0.3],
            },
        )
        self.assertEqual(response.status_code, 422)

    def test_decoded_frames_are_bounded_by_pixels_and_dimensions(self):
        class FakeFrame:
            shape = (4000, 4000, 3)

        self.assertTrue(main._frame_exceeds_limits(FakeFrame()))

        FakeFrame.shape = (1080, 1920, 3)
        self.assertFalse(main._frame_exceeds_limits(FakeFrame()))

    def test_mutations_require_configured_api_token(self):
        previous_token = os.environ.get("TRAFFIC_API_TOKEN")
        os.environ["TRAFFIC_API_TOKEN"] = "test-api-token"
        try:
            unauthorized = self.client.put(
                "/api/camera/config",
                json={"camera_id": "camera-secure", "direction_zones": [], "light_roi": None},
            )
            authorized = self.client.put(
                "/api/camera/config",
                json={"camera_id": "camera-secure", "direction_zones": [], "light_roi": None},
                headers={"X-API-Token": "test-api-token"},
            )
        finally:
            if previous_token is None:
                os.environ.pop("TRAFFIC_API_TOKEN", None)
            else:
                os.environ["TRAFFIC_API_TOKEN"] = previous_token
        self.assertEqual(unauthorized.status_code, 401)
        self.assertEqual(authorized.status_code, 200)

    def test_job_status_survives_to_storage_and_is_readable_by_id(self):
        storage = main.SQLiteStorage(settings.database_path)
        storage.save_analysis_job(
            "job-persisted",
            "video-persisted",
            "completed",
            progress=100,
            result={"vehicles_detected": 3},
            output_path="/tmp/trafficmind-job-persisted.mp4",
        )
        storage.save_training_job(
            "train-persisted",
            "failed",
            error="training interrupted",
        )

        analysis = storage.load_analysis_job("job-persisted")
        training = storage.load_training_job("train-persisted")
        self.assertEqual(analysis["status"], "completed")
        self.assertEqual(analysis["result"]["vehicles_detected"], 3)
        self.assertEqual(training["status"], "failed")
        self.assertEqual(training["error"], "training interrupted")

    def test_require_token_startup_policy_fails_closed_when_enabled(self):
        previous_require = os.environ.get("TRAFFIC_REQUIRE_API_TOKEN")
        previous_token = os.environ.get("TRAFFIC_API_TOKEN")
        os.environ["TRAFFIC_REQUIRE_API_TOKEN"] = "1"
        os.environ.pop("TRAFFIC_API_TOKEN", None)
        try:
            with self.assertRaisesRegex(RuntimeError, "requires TRAFFIC_API_TOKEN"):
                main.validate_deployment_security()
        finally:
            if previous_require is None:
                os.environ.pop("TRAFFIC_REQUIRE_API_TOKEN", None)
            else:
                os.environ["TRAFFIC_REQUIRE_API_TOKEN"] = previous_require
            if previous_token is None:
                os.environ.pop("TRAFFIC_API_TOKEN", None)
            else:
                os.environ["TRAFFIC_API_TOKEN"] = previous_token

    def test_job_status_indexes_are_migrated_additively(self):
        with closing(sqlite3.connect(settings.database_path)) as connection:
            analysis_indexes = {
                row[1] for row in connection.execute("PRAGMA index_list(analysis_jobs)")
            }
            training_indexes = {
                row[1] for row in connection.execute("PRAGMA index_list(training_jobs)")
            }
        self.assertIn("idx_analysis_jobs_status_updated", analysis_indexes)
        self.assertIn("idx_training_jobs_status_updated", training_indexes)


if __name__ == "__main__":
    unittest.main()
