"""Test cho các lỗi P0 đã sửa. Chỉ dùng analysis/storage nên chạy được khi chưa cài FastAPI."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from backend.analysis import crossing_matches_direction, is_no_helmet_class
from backend.storage import SQLiteStorage


class RedLightDirectionTests(unittest.TestCase):
    def test_only_crossings_in_allowed_direction_count(self):
        # allowed "down"/"right": sign = 1, đi từ phía -1 sang phía 1.
        self.assertTrue(crossing_matches_direction(-1, 1, 1))
        self.assertFalse(crossing_matches_direction(1, -1, 1))
        # allowed "up"/"left": sign = -1.
        self.assertTrue(crossing_matches_direction(1, -1, -1))
        self.assertFalse(crossing_matches_direction(-1, 1, -1))


class HelmetClassNameTests(unittest.TestCase):
    def test_no_helmet_variants_are_recognised_consistently(self):
        for name in ("no helmet", "No_Helmet", "without-helmet", "NoHelmet", "WithoutHelmet"):
            self.assertTrue(is_no_helmet_class(name), name)
        for name in ("helmet", "person", "motorcycle"):
            self.assertFalse(is_no_helmet_class(name), name)


class StorageFixTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temporary_directory.name) / "p0.sqlite3"
        self.storage = SQLiteStorage(self.database_path)
        self.storage.initialize()

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_progress_update_keeps_output_path_and_result(self):
        self.storage.save_analysis_job(
            "job-1", "video-1", "queued", progress=0, output_path="/tmp/out.mp4"
        )
        self.storage.save_analysis_job("job-1", "video-1", "running", progress=40)
        job = self.storage.load_analysis_job("job-1")
        self.assertEqual(job["status"], "running")
        self.assertEqual(job["progress"], 40)
        self.assertEqual(job["output_path"], "/tmp/out.mp4")

        self.storage.save_analysis_job(
            "job-1", "video-1", "completed", progress=100, result={"vehicles_crossed": 3}
        )
        self.storage.save_analysis_job("job-1", "video-1", "completed", progress=100)
        job = self.storage.load_analysis_job("job-1")
        self.assertEqual(job["result"], {"vehicles_crossed": 3})
        self.assertEqual(job["output_path"], "/tmp/out.mp4")

    def test_live_event_uses_real_detection_time_and_is_loadable(self):
        detected_ts = datetime(2026, 11, 29, 8, 30, 15).timestamp()
        self.storage.save_live_events(
            "camera-01",
            "Webcam · camera-01",
            [{
                "track_id": 3,
                "vehicle": "Ô tô",
                "type": "Vượt đèn đỏ",
                "frame": 120,
                "time_seconds": 6.5,
                "detected_ts": detected_ts,
            }],
            video_path="/tmp/session-live.mp4",
            session_id="session",
        )
        events = self.storage.load_live_events()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["detected_at"], "2026-11-29T08:30:15")
        self.assertEqual(events[0]["time_seconds"], 6.5)
        loaded = self.storage.load_live_event(events[0]["event_key"])
        self.assertEqual(loaded["video_path"], "/tmp/session-live.mp4")
        self.assertIsNone(self.storage.load_live_event("missing"))

    def test_schema_initialisation_runs_once_per_database(self):
        storage = SQLiteStorage(self.database_path)
        with patch.object(SQLiteStorage, "initialize", wraps=storage.initialize) as initialize:
            for _ in range(5):
                storage.load_analysis_runs()
                storage.load_live_events()
        self.assertLessEqual(initialize.call_count, 1)

    def test_recreated_database_file_is_initialised_again(self):
        self.storage.load_live_events()
        self.database_path.unlink()
        for suffix in ("-wal", "-shm"):
            Path(f"{self.database_path}{suffix}").unlink(missing_ok=True)
        self.assertEqual(self.storage.load_live_events(), [])
        with closing(sqlite3.connect(self.database_path)) as connection:
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master")}
        self.assertIn("live_events", tables)


if __name__ == "__main__":
    unittest.main()
