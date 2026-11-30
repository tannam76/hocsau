"""Test bảng events hợp nhất, rà soát sự kiện, vùng làn theo camera, quản lý video và dọn file."""
import io
import os
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend import main
from backend.config import settings
from backend.services import jobs
from backend.storage import SQLiteStorage

LANE = {"name": "lane-1", "polygon": [[0.1, 0.3], [0.5, 0.3], [0.5, 1.0], [0.1, 1.0]], "allowed_classes": ["car"]}


class EventsTestBase(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.previous_paths = (settings.database_path, settings.uploads_dir)
        settings.uploads_dir = Path(self.temporary_directory.name)
        settings.database_path = settings.uploads_dir / "events.sqlite3"
        main.initialize_storage()
        self.storage = SQLiteStorage(settings.database_path)
        self.client = TestClient(main.app)

    def tearDown(self):
        settings.database_path, settings.uploads_dir = self.previous_paths
        self.temporary_directory.cleanup()

    def save_run(self, job_id="job-a", video_id="video-a", events=None, direction_zones=None, created_at="2026-11-28T10:00:00"):
        result = {
            "vehicles_detected": 5,
            "vehicles_crossed": 2,
            "violation_candidates": events if events is not None else [
                {"track_id": 1, "vehicle": "Ô tô", "type": "Vượt đèn đỏ", "frame": 10, "time_seconds": 1.0},
                {"track_id": 2, "vehicle": "Xe máy", "type": "Đi ngược chiều", "frame": 20, "time_seconds": 2.0},
                {"track_id": 3, "vehicle": "Ô tô", "type": "Nhận diện biển số", "frame": 30, "time_seconds": 3.0, "plate": "43A12345"},
            ],
        }
        if direction_zones is not None:
            result["direction_zones"] = direction_zones
        self.storage.save_analysis_run(job_id, video_id, "road.mp4", created_at, result)


class EventsApiTests(EventsTestBase):
    def test_run_events_are_stored_and_paginated(self):
        self.save_run()
        self.storage.save_live_events(
            "camera-01", "Webcam · camera-01",
            [{"track_id": 9, "vehicle": "Xe tải", "type": "Đi sai làn", "frame": 4, "time_seconds": 0.4,
              "detected_ts": time.time()}],
            session_id="s1",
        )
        page = self.client.get("/api/events", params={"size": 2}).json()
        self.assertEqual(page["total"], 3)  # dòng "Nhận diện biển số" cũ không còn được liệt kê
        self.assertEqual(page["pages"], 2)
        self.assertEqual(len(page["items"]), 2)
        self.assertEqual(page["items"][0]["source_type"], "webcam")  # mới nhất trước

        red = self.client.get("/api/events", params={"type": "Vượt đèn đỏ"}).json()
        self.assertEqual([item["original_type"] for item in red["items"]], ["Vượt đèn đỏ"])
        # Tính năng biển số đã gỡ: không tìm theo biển số, không trả trường plate.
        self.assertEqual(self.client.get("/api/events", params={"q": "43A"}).json()["total"], 0)
        searched = self.client.get("/api/events", params={"q": "Webcam"}).json()
        self.assertEqual(searched["total"], 1)
        self.assertNotIn("plate", searched["items"][0])

    def test_legacy_wrong_way_is_marked_for_reanalysis(self):
        self.save_run()
        items = self.client.get("/api/violations").json()["items"]
        stale = next(item for item in items if item["original_type"] == "Đi ngược chiều")
        self.assertEqual(stale["type"], "Cần phân tích lại hướng")
        self.assertTrue(stale["analysis_stale"])

        self.save_run(job_id="job-b", direction_zones=[{"id": "z"}])
        fresh = self.client.get("/api/events", params={"type": "Đi ngược chiều"}).json()["items"]
        self.assertEqual({item["analysis_stale"] for item in fresh}, {True, False})

    def test_review_lifecycle_and_dashboard_counts(self):
        self.save_run()
        event = next(
            item for item in self.client.get("/api/events").json()["items"]
            if item["original_type"] == "Vượt đèn đỏ"
        )
        confirmed = self.client.patch(
            f"/api/events/{event['event_id']}",
            json={"review_status": "confirmed", "reviewer_note": "Đã kiểm tra video"},
        )
        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(confirmed.json()["review_status"], "confirmed")
        self.assertIsNotNone(confirmed.json()["reviewed_at"])
        self.assertFalse(confirmed.json()["review_required"])

        self.assertEqual(self.client.patch("/api/events/999999", json={"review_status": "rejected"}).status_code, 404)
        self.assertEqual(
            self.client.patch(f"/api/events/{event['event_id']}", json={"review_status": "maybe"}).status_code, 422
        )
        pending = self.client.get("/api/events", params={"status": "confirmed"}).json()
        self.assertEqual(pending["total"], 1)

        summary = self.client.get("/api/dashboard").json()["summary"]
        self.assertEqual(summary["analysis_runs"], 1)
        self.assertEqual(summary["vehicles"], 5)
        self.assertEqual(summary["violations"], 2)  # không tính nhận diện biển số
        self.assertEqual(summary["review"], {"pending": 1, "confirmed": 1, "rejected": 0})

    def test_resaving_a_run_replaces_its_events(self):
        self.save_run()
        self.save_run(events=[{"track_id": 5, "vehicle": "Ô tô", "type": "Đi sai làn", "frame": 1, "time_seconds": 0.1}])
        items = self.client.get("/api/events").json()["items"]
        self.assertEqual([item["original_type"] for item in items], ["Đi sai làn"])

    def test_version_changes_on_new_events_and_reviews(self):
        first = self.client.get("/api/events/version").json()["version"]
        self.assertEqual(first, self.client.get("/api/events/version").json()["version"])
        self.save_run()
        second = self.client.get("/api/events/version").json()["version"]
        self.assertNotEqual(first, second)
        event_id = self.client.get("/api/events").json()["items"][0]["event_id"]
        self.client.patch(f"/api/events/{event_id}", json={"review_status": "rejected"})
        third = self.client.get("/api/events/version").json()["version"]
        self.assertNotEqual(second, third)
        self.client.patch(f"/api/events/{event_id}", json={"review_status": "pending"})
        self.assertEqual(second, self.client.get("/api/events/version").json()["version"])

    def test_excel_contains_review_status(self):
        from openpyxl import load_workbook

        self.save_run()
        response = self.client.get("/api/reports.xlsx")
        self.assertEqual(response.status_code, 200)
        workbook = load_workbook(io.BytesIO(response.content))
        rows = list(workbook["Su kien"].values)
        self.assertIn("Trạng thái rà soát", rows[0])
        self.assertEqual(len(rows), 3)  # tiêu đề + 2 sự kiện (dòng biển số cũ bị ẩn)
        self.assertNotIn("Biển số", rows[0])
        self.assertIn("Chờ rà soát", rows[1])


class LegacyMigrationTests(unittest.TestCase):
    def test_v6_database_is_backfilled_into_events(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "legacy.sqlite3"
            with closing(sqlite3.connect(database)) as connection:
                connection.executescript("""
                    CREATE TABLE analysis_runs (job_id TEXT PRIMARY KEY, video_id TEXT NOT NULL,
                        source_name TEXT NOT NULL, created_at TEXT NOT NULL, result_json TEXT NOT NULL);
                    CREATE TABLE uploaded_videos (video_id TEXT PRIMARY KEY, filename TEXT NOT NULL);
                    CREATE TABLE camera_configs (camera_id TEXT PRIMARY KEY, direction_zones_json TEXT NOT NULL,
                        light_roi_json TEXT, updated_at TEXT NOT NULL);
                    CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
                    CREATE TABLE analysis_jobs (job_id TEXT PRIMARY KEY, video_id TEXT NOT NULL, status TEXT NOT NULL,
                        progress INTEGER NOT NULL DEFAULT 0, result_json TEXT, output_path TEXT, error TEXT,
                        updated_at TEXT NOT NULL);
                    CREATE TABLE training_jobs (job_id TEXT PRIMARY KEY, status TEXT NOT NULL, weights_path TEXT,
                        error TEXT, updated_at TEXT NOT NULL);
                    CREATE TABLE live_events (event_key TEXT PRIMARY KEY, camera_id TEXT NOT NULL,
                        source_name TEXT NOT NULL, track_id INTEGER NOT NULL, vehicle TEXT NOT NULL, plate TEXT,
                        event_type TEXT NOT NULL, time_seconds REAL NOT NULL DEFAULT 0, frame INTEGER NOT NULL DEFAULT 0,
                        detected_at TEXT NOT NULL, video_path TEXT);
                    INSERT INTO schema_migrations VALUES (1,'x'),(2,'x'),(3,'x'),(4,'x'),(5,'x'),(6,'x');
                    INSERT INTO uploaded_videos VALUES ('v1', 'old.mp4');
                    INSERT INTO camera_configs VALUES ('cam', '[]', NULL, '2024-01-01T00:00:00');
                    INSERT INTO analysis_runs VALUES ('j1', 'v1', 'old.mp4', '2026-11-25T19:54:41',
                        '{"vehicles_detected": 7, "violation_candidates": [{"track_id": 116, "vehicle": "Xe tải", "type": "Đi ngược chiều", "frame": 76, "time_seconds": 2.54}]}');
                    INSERT INTO analysis_runs VALUES ('j2', 'v1', 'broken.mp4', '2026-11-25T20:00:00', '{not json');
                    INSERT INTO live_events VALUES ('cam:s:4:Vượt đèn đỏ:12', 'cam', 'Camera trực tiếp · cam', 4,
                        'Ô tô', NULL, 'Vượt đèn đỏ', 3.5, 12, '2026-11-26T08:00:00', NULL);
                """)
                connection.commit()
            storage = SQLiteStorage(database)
            storage.initialize()
            storage.initialize()  # chạy lại không nhân đôi
            items, total = storage.list_events(size=None)
            self.assertEqual(total, 2)
            by_type = {item["event_type"]: item for item in items}
            self.assertTrue(by_type["Đi ngược chiều"]["analysis_stale"])
            self.assertEqual(by_type["Đi ngược chiều"]["video_offset_seconds"], 2.54)
            self.assertEqual(by_type["Vượt đèn đỏ"]["source_type"], "ip_camera")
            self.assertEqual(storage.run_totals()["vehicles"], 7)
            self.assertEqual(storage.load_camera_config("cam")["lane_zones"], [])


class LaneZoneConfigTests(EventsTestBase):
    def test_lane_zones_are_saved_and_kept_when_omitted(self):
        saved = self.client.put(
            "/api/camera/config",
            json={"camera_id": "cam-lane", "direction_zones": [], "light_roi": None, "lane_zones": [LANE]},
        )
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["lane_zones"], [LANE])
        # Giao diện cũ không gửi lane_zones: không được xóa mất vùng làn.
        kept = self.client.put("/api/camera/config", json={"camera_id": "cam-lane", "direction_zones": []})
        self.assertEqual(kept.json()["lane_zones"], [LANE])
        cleared = self.client.put(
            "/api/camera/config", json={"camera_id": "cam-lane", "direction_zones": [], "lane_zones": []}
        )
        self.assertEqual(cleared.json()["lane_zones"], [])

    def test_invalid_lane_zone_is_rejected(self):
        bad = dict(LANE, allowed_classes=["bicycle"])
        response = self.client.put(
            "/api/camera/config", json={"camera_id": "cam-bad", "direction_zones": [], "lane_zones": [bad]}
        )
        self.assertEqual(response.status_code, 422)

    def test_analysis_job_uses_camera_lane_zones(self):
        self.client.put(
            "/api/camera/config",
            json={"camera_id": "cam-lane", "direction_zones": [], "lane_zones": [LANE]},
        )
        upload = self.client.post("/api/videos", files={"file": ("a.mp4", b"abc", "video/mp4")}).json()
        captured = {}

        def fake_analyze(source, output, direction, line, progress, config=None):
            captured.update(config)
            output.write_bytes(b"x")
            return {"violation_candidates": []}

        with patch.object(jobs, "analyze_video", fake_analyze), patch("backend.routes.videos.require_ai_runtime"):
            job_id = self.client.post(
                f"/api/videos/{upload['id']}/analyze", json={"camera_id": "cam-lane"}
            ).json()["job_id"]
            for _ in range(250):
                if self.client.get(f"/api/analysis/{job_id}").json()["status"] == "completed":
                    break
                time.sleep(0.02)
        self.assertEqual(captured["lane_zones"], [LANE])


class VideoManagementTests(EventsTestBase):
    def upload(self, content=b"same-bytes", name="a.mp4"):
        return self.client.post("/api/videos", files={"file": (name, content, "video/mp4")}).json()

    def test_duplicate_upload_reuses_existing_video(self):
        first = self.upload()
        second = self.upload(name="copy.mp4")
        other = self.upload(content=b"different")
        self.assertFalse(first["duplicate"])
        self.assertTrue(second["duplicate"])
        self.assertEqual(second["id"], first["id"])
        self.assertNotEqual(other["id"], first["id"])
        videos = self.client.get("/api/videos").json()["items"]
        self.assertEqual(len(videos), 2)
        self.assertEqual(len(list(settings.uploads_dir.glob("*.mp4"))), 2)
        self.assertTrue(all(video["file_available"] for video in videos))

    def test_delete_video_removes_files_runs_and_events(self):
        video = self.upload()
        output = settings.uploads_dir / "job-del-annotated.mp4"
        output.write_bytes(b"annotated")
        self.storage.save_analysis_job("job-del", video["id"], "completed", progress=100, output_path=str(output))
        self.save_run(job_id="job-del", video_id=video["id"])
        self.assertEqual(self.client.get("/api/events").json()["total"], 2)

        response = self.client.delete(f"/api/videos/{video['id']}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(sorted(response.json()["removed_files"]), sorted([output.name, f"{video['id']}.mp4"]))
        self.assertEqual(self.client.get("/api/events").json()["total"], 0)
        self.assertEqual(self.client.get("/api/dashboard").json()["summary"]["analysis_runs"], 0)
        self.assertEqual(self.client.get("/api/videos").json()["items"], [])
        self.assertEqual(self.client.delete(f"/api/videos/{video['id']}").status_code, 404)

    def test_delete_is_refused_while_video_is_being_analysed(self):
        video = self.upload()
        jobs.ANALYSIS_JOBS["busy-job"] = {"video_id": video["id"], "status": "running"}
        try:
            self.assertEqual(self.client.delete(f"/api/videos/{video['id']}").status_code, 409)
        finally:
            jobs.ANALYSIS_JOBS.pop("busy-job")


class CleanupTests(EventsTestBase):
    def make_file(self, name, age_days):
        path = settings.uploads_dir / name
        path.write_bytes(b"0" * 10)
        old = time.time() - age_days * 86400
        os.utime(path, (old, old))
        return path

    def test_dry_run_lists_without_deleting_and_real_run_deletes(self):
        temp = self.make_file("aaa-annotated-raw.mp4", 1)
        old_live = self.make_file("s1-live.mp4", 40)
        new_live = self.make_file("s2-live.mp4", 1)
        old_original = self.make_file("00000000-0000-0000-0000-000000000001.mp4", 40)
        (settings.uploads_dir / "notes.txt").write_text("keep")

        dry = self.client.post("/api/maintenance/cleanup", json={"older_than_days": 30}).json()
        self.assertTrue(dry["dry_run"])
        self.assertEqual(sorted(item["file"] for item in dry["files"]), sorted([temp.name, old_live.name]))
        self.assertTrue(temp.exists() and old_live.exists())

        real = self.client.post(
            "/api/maintenance/cleanup", json={"older_than_days": 30, "dry_run": False}
        ).json()
        self.assertFalse(real["dry_run"])
        self.assertFalse(temp.exists() or old_live.exists())
        self.assertTrue(new_live.exists() and old_original.exists())
        self.assertTrue((settings.uploads_dir / "notes.txt").exists())
        self.assertTrue(settings.database_path.exists())

        with_originals = self.client.post(
            "/api/maintenance/cleanup",
            json={"older_than_days": 30, "dry_run": False, "include_originals": True},
        ).json()
        self.assertEqual([item["file"] for item in with_originals["files"]], [old_original.name])


if __name__ == "__main__":
    unittest.main()
