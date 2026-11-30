"""Test phát hiện đi ngược chiều: tham số điều chỉnh, debug, ảnh bằng chứng, tính độc lập."""
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

from backend import main
from backend.config import settings
from backend.schemas import AnalysisRequest
from backend.vision.pipeline import TrafficPipeline, bytetrack_config
from backend.vision.rules import DirectionRuleTracker, validate_direction_settings

from .test_pipeline import NO_OPTIONAL_MODELS, FakeModel, RED_ROI, car_moving, make_frames

ZONE = {
    "id": "lane-a",
    "name": "Làn A",
    "polygon": [[0.05, 0.05], [0.95, 0.05], [0.95, 0.95], [0.05, 0.95]],
    "direction_start": [0.5, 0.2],
    "direction_end": [0.5, 0.8],  # chiều cho phép: đi xuống
}


def run_states(tracker, track_id, points):
    return [tracker.update(track_id, point, frame)[0] for frame, point in enumerate(points)]


class DirectionSettingsTests(unittest.TestCase):
    def test_defaults_and_partial_override(self):
        self.assertEqual(validate_direction_settings(None)["confirm_frames"], 6)
        merged = validate_direction_settings({"angle_threshold": 150, "confirm_frames": 4.0})
        self.assertEqual((merged["angle_threshold"], merged["confirm_frames"], merged["confidence"]), (150.0, 4, 0.25))

    def test_out_of_range_and_unknown_fields_are_rejected(self):
        for bad in ({"confidence": 0}, {"angle_threshold": 80}, {"confirm_frames": 1}, {"min_distance": 50},
                    {"confidence": "0.3"}, {"speed": 3}):
            with self.assertRaises(ValueError, msg=bad):
                validate_direction_settings(bad)

    def test_analysis_request_validates_settings(self):
        request = AnalysisRequest(direction_settings={"confirm_frames": 8}, debug=True)
        self.assertEqual(request.direction_settings["confirm_frames"], 8)
        self.assertTrue(request.debug)
        with self.assertRaises(ValueError):
            AnalysisRequest(direction_settings={"angle_threshold": 10})

    def test_tracker_config_follows_confidence(self):
        path, low = bytetrack_config(0.3)
        content = Path(path).read_text(encoding="utf-8")
        self.assertIn("track_high_thresh: 0.3", content)
        self.assertIn("fuse_score: False", content)
        self.assertLessEqual(low, 0.1)
        self.assertNotEqual(path, bytetrack_config(0.5)[0])


class DirectionDebugTests(unittest.TestCase):
    def test_confirm_frames_is_configurable(self):
        up = [(100, 180 - frame * 6) for frame in range(20)]
        fast = run_states(DirectionRuleTracker([ZONE], 200, 200, {"confirm_frames": 3}), 1, up)
        slow = run_states(DirectionRuleTracker([ZONE], 200, 200, {"confirm_frames": 12}), 1, up)
        self.assertEqual(fast.index("violation"), 3)
        self.assertEqual(slow.index("violation"), 12)

    def test_angle_threshold_is_configurable(self):
        # Đi chéo lên: lệch khoảng 135 độ so với chiều cho phép (đi xuống).
        diagonal = [(40 + frame * 6, 180 - frame * 6) for frame in range(20)]
        loose = DirectionRuleTracker([ZONE], 200, 200, {"angle_threshold": 120})
        strict = DirectionRuleTracker([ZONE], 200, 200, {"angle_threshold": 160})
        self.assertIn("violation", run_states(loose, 1, diagonal))
        self.assertNotIn("violation", run_states(strict, 1, diagonal))
        info = strict.debug(1)
        self.assertEqual(info["reason"], "ambiguous_angle")
        self.assertAlmostEqual(info["angle"], 135.0, delta=1.0)

    def test_min_distance_blocks_short_wrong_way_motion(self):
        slow_up = [(100, 180 - frame * 2) for frame in range(8)]  # 14px ngược chiều
        tracker = DirectionRuleTracker([ZONE], 200, 200, {"min_distance": 10})  # cần >= 28px
        self.assertNotIn("violation", run_states(tracker, 1, slow_up))
        info = tracker.debug(1)
        self.assertEqual(info["reason"], "distance_short")
        self.assertGreaterEqual(info["wrong_frames"], tracker.confirm_frames)
        self.assertLess(info["displacement"], info["min_distance"])

    def test_debug_explains_unconfirmed_tracks(self):
        tracker = DirectionRuleTracker([ZONE], 200, 200)
        run_states(tracker, 1, [(100, 180 - frame * 6) for frame in range(4)])
        info = tracker.debug(1)
        self.assertEqual((info["reason"], info["wrong_frames"], info["confirm_frames"]), ("confirming", 3, 6))
        self.assertAlmostEqual(info["angle"], 180.0, delta=0.5)
        self.assertAlmostEqual(info["cosine"], -1.0, delta=0.01)
        self.assertEqual(info["vector"], [0.0, -6.0])
        tracker.update(2, (2, 2), 0)
        self.assertEqual(tracker.debug(2)["reason"], "outside_roi")
        run_states(tracker, 3, [(100, 20 + frame * 6) for frame in range(6)])
        self.assertEqual(tracker.debug(3)["reason"], "direction_ok")

    def test_jittery_small_vehicle_is_still_confirmed(self):
        # Xe máy nhỏ: tâm box rung ±2px quanh quỹ đạo ngược chiều.
        jitter = [0, 2, -2, 1, -1, 2, 0, -2, 1, 0, 2, -1]
        points = [(100 + jitter[frame], 180 - frame * 7) for frame in range(12)]
        self.assertIn("violation", run_states(DirectionRuleTracker([ZONE], 200, 200), 1, points))


def wrong_way_pipeline(line="down", position=0.5, light_roi=None, red=False, **kwargs):
    script = car_moving(1, 200, -8, 20)  # đi lên, ngược với ZONE
    pipeline = TrafficPipeline(
        line, position, direction_zones=[ZONE], light_roi=light_roi, lane_zones=[],
        model=FakeModel(script), optional_models=NO_OPTIONAL_MODELS, device="cpu", **kwargs,
    )
    outputs = [pipeline.process_frame(frame) for frame in make_frames(len(script), red)]
    return pipeline, outputs


class WrongWayPipelineTests(unittest.TestCase):
    def test_wrong_way_is_independent_of_counting_line_and_light_roi(self):
        results = []
        for line, position, light_roi, red in (
            ("down", 0.5, None, False),
            ("up", 0.2, None, False),
            ("right", 0.9, None, False),   # xe không bao giờ chạm vạch đếm
            ("left", 0.1, RED_ROI, True),  # có vùng đèn và đèn đang đỏ
            ("down", 0.9, RED_ROI, False),
        ):
            pipeline, _ = wrong_way_pipeline(line, position, light_roi, red)
            wrong = [event for event in pipeline.events if event["type"] == "Đi ngược chiều"]
            results.append([(event["track_id"], event["frame"], event["zone"]) for event in wrong])
        self.assertEqual(len(results[0]), 1)
        self.assertTrue(all(result == results[0] for result in results), results)

    def test_violation_draws_red_box_saves_evidence_and_lists_event(self):
        with tempfile.TemporaryDirectory() as directory:
            pipeline, outputs = wrong_way_pipeline(evidence_dir=Path(directory) / "evidence", video_fps=10.0)
            event = pipeline.events[0]
            self.assertEqual(event["type"], "Đi ngược chiều")
            self.assertGreaterEqual(event["angle"], 135)
            self.assertEqual(event["wrong_frames"], 6)
            evidence = Path(event["evidence_image"])
            self.assertTrue(evidence.is_file())
            self.assertGreater(evidence.stat().st_size, 0)
            # Khung hình tại thời điểm vi phạm: cạnh box được vẽ màu đỏ (BGR 40,70,235).
            frame, metrics = outputs[event["frame"]]
            x1, y1, x2, y2 = event["box"]
            self.assertEqual(tuple(int(v) for v in frame[(y1 + y2) // 2, x1]), (40, 70, 235))
            self.assertEqual(metrics["detections"][0]["direction_state"], "violation")
            self.assertEqual(pipeline.summary()["wrong_way_vehicles"], 1)

    def test_correct_direction_creates_no_event_and_reports_reason(self):
        script = car_moving(1, 40, 8, 20)
        pipeline = TrafficPipeline(
            "down", 0.5, direction_zones=[ZONE], lane_zones=[], model=FakeModel(script),
            optional_models=NO_OPTIONAL_MODELS, device="cpu", debug=True,
        )
        for frame in make_frames(len(script)):
            _, metrics = pipeline.process_frame(frame)
        self.assertEqual(pipeline.events, [])
        debug = pipeline.summary()["direction_debug"]
        self.assertEqual([(item["track_id"], item["reason"]) for item in debug], [(1, "direction_ok")])
        self.assertEqual(metrics["detections"][0]["direction_debug"]["reason"], "direction_ok")

    def test_frame_sized_box_is_not_a_vehicle(self):
        script = [[{"id": 5, "cls": 5, "box": [10, 10, 310, 230]}] for _ in range(5)]
        pipeline = TrafficPipeline(
            "down", 0.5, lane_zones=[], model=FakeModel(script), optional_models=NO_OPTIONAL_MODELS, device="cpu",
        )
        for frame in make_frames(5):
            pipeline.process_frame(frame)
        self.assertEqual(pipeline.total_tracks, 0)

    def test_settings_reach_detector_and_tracker(self):
        calls = []

        class RecordingModel(FakeModel):
            def track(self, frame, **kwargs):
                calls.append(kwargs)
                return super().track(frame, **kwargs)

        pipeline = TrafficPipeline(
            "down", 0.5, direction_zones=[ZONE], lane_zones=[], model=RecordingModel(car_moving(1, 200, -8, 6)),
            optional_models=NO_OPTIONAL_MODELS, device="cpu",
            direction_settings={"confidence": 0.4, "confirm_frames": 4}, image_size=960,
        )
        for frame in make_frames(6):
            pipeline.process_frame(frame)
        self.assertEqual(calls[0]["imgsz"], 960)
        self.assertEqual(calls[0]["tracker"], bytetrack_config(0.4)[0])
        self.assertEqual(pipeline.events[0]["frame"], 4)


class ApiTestBase(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.previous = (settings.database_path, settings.uploads_dir)
        root = Path(self.temporary_directory.name)
        settings.database_path = root / "trafficmind-test.sqlite3"
        settings.uploads_dir = root
        main.initialize_storage()
        self.client = TestClient(main.app)

    def tearDown(self):
        settings.database_path, settings.uploads_dir = self.previous
        self.temporary_directory.cleanup()



class WrongWayApiTests(ApiTestBase):
    def test_camera_config_keeps_direction_settings(self):
        body = {"camera_id": "camera-a", "direction_zones": [ZONE],
                "direction_settings": {"confirm_frames": 9, "angle_threshold": 140}}
        self.assertEqual(self.client.put("/api/camera/config", json=body).status_code, 200)
        # Giao diện cũ không gửi direction_settings: giữ nguyên giá trị đã lưu.
        self.client.put("/api/camera/config", json={"camera_id": "camera-a", "direction_zones": [ZONE]})
        loaded = self.client.get("/api/camera/config", params={"camera_id": "camera-a"}).json()
        self.assertEqual(loaded["direction_settings"]["confirm_frames"], 9)
        self.assertEqual(loaded["direction_settings"]["angle_threshold"], 140.0)
        bad = self.client.put("/api/camera/config", json={**body, "direction_settings": {"confirm_frames": 0}})
        self.assertEqual(bad.status_code, 422)

    def test_event_evidence_image_is_served_without_leaking_its_path(self):
        root = Path(self.temporary_directory.name)
        evidence = root / "evidence" / "job-1" / "wrong-way-track3-frame12.jpg"
        evidence.parent.mkdir(parents=True)
        evidence.write_bytes(b"\xff\xd8\xff\xd9")
        outside = Path(tempfile.gettempdir()) / "trafficmind-outside-evidence.jpg"
        outside.write_bytes(b"\xff\xd8\xff\xd9")
        self.addCleanup(outside.unlink, missing_ok=True)

        def candidate(track_id, path):
            return {"track_id": track_id, "vehicle": "Xe máy", "type": "Đi ngược chiều", "frame": 12,
                    "time_seconds": 1.2, "zone": "lane-a", "angle": 170.0, "evidence_image": str(path)}

        result = {"direction_zones": [ZONE], "violation_candidates": [candidate(3, evidence), candidate(4, outside)]}
        main.get_storage().save_analysis_run("job-1", "video-1", "clip.mp4", datetime.now().isoformat(), result)
        served, blocked = sorted(self.client.get("/api/events").json()["items"], key=lambda item: item["event_id"])
        self.assertNotIn("evidence_image", served["details"])
        self.assertEqual(served["details"]["angle"], 170.0)
        response = self.client.get(served["evidence_url"])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "image/jpeg")
        # File nằm ngoài thư mục uploads không bao giờ được phục vụ.
        self.assertIsNone(blocked["evidence_url"])
        self.assertEqual(self.client.get(f"/api/events/{blocked['event_id']}/evidence").status_code, 404)


if __name__ == "__main__":
    unittest.main()


class LiveConfigUpdateTests(ApiTestBase):
    """Lưu cấu hình camera phải tới được phiên Screen Capture đang chạy."""

    def test_saving_config_bumps_revision_and_reconfigures_running_analyzer(self):
        from backend.services.live import apply_saved_camera_config, camera_config_revision

        script = car_moving(1, 200, -8, 20)  # đi lên
        analyzer = TrafficPipeline(
            "down", 0.5, direction_zones=[], lane_zones=[], model=FakeModel(script),
            optional_models=NO_OPTIONAL_MODELS, device="cpu",
        )
        frames = make_frames(len(script))
        for frame in frames[:5]:
            analyzer.process_frame(frame)
        self.assertEqual(analyzer.events, [])  # chưa có ROI nên chưa xét ngược chiều

        before = camera_config_revision("camera-live")
        body = {"camera_id": "camera-live", "direction_zones": [ZONE], "direction_settings": {"confirm_frames": 4}}
        self.assertEqual(self.client.put("/api/camera/config", json=body).status_code, 200)
        self.assertEqual(camera_config_revision("camera-live"), before + 1)
        self.assertEqual(camera_config_revision("camera-other"), 0)

        apply_saved_camera_config(analyzer, "camera-live", "down", 0.5)
        self.assertEqual(analyzer.direction_zones[0]["id"], "lane-a")
        self.assertEqual(analyzer.direction_settings["confirm_frames"], 4)
        for frame in frames[5:]:
            analyzer.process_frame(frame)
        self.assertEqual([event["type"] for event in analyzer.events], ["Đi ngược chiều"])


class VideoZonesAreNotInheritedTests(ApiTestBase):
    """Video tải lên chỉ dùng vùng gửi kèm request, không lấy ROI/làn/vùng đèn đã lưu của camera."""

    LANE = {"name": "Làn xe máy", "polygon": [[0.1, 0.1], [0.5, 0.1], [0.5, 0.9]], "allowed_classes": ["motorcycle"]}

    def run_job(self, **request_fields):
        from unittest.mock import patch

        from backend.services import jobs

        captured = {}

        def fake_analyze(source, output, direction, line, progress, config=None):
            captured.update(config)
            return {"violation_candidates": [], "direction_zones": config["direction_zones"]}

        self.client.put("/api/camera/config", json={
            "camera_id": "camera-01", "direction_zones": [ZONE], "lane_zones": [self.LANE],
            "light_roi": [0.4, 0.05, 0.48, 0.15],
        })
        with patch.object(jobs, "analyze_video", fake_analyze):
            jobs.run_analysis_job("job-x", "video-x", Path("clip.mp4"), AnalysisRequest(**request_fields))
        self.assertEqual(jobs.ANALYSIS_JOBS.pop("job-x")["status"], "completed")
        return captured

    def test_new_video_starts_without_saved_zones(self):
        config = self.run_job(use_saved_config=False, direction_zones=[], lane_zones=[], light_roi=None)
        self.assertEqual(config["direction_zones"], [])
        self.assertEqual(config["lane_zones"], [])
        self.assertNotIn("light_roi", config)

    def test_zones_drawn_for_this_video_are_used_as_sent(self):
        other = {**ZONE, "id": "video-zone"}
        config = self.run_job(use_saved_config=False, direction_zones=[other], lane_zones=[self.LANE])
        self.assertEqual([zone["id"] for zone in config["direction_zones"]], ["video-zone"])
        self.assertEqual(config["lane_zones"], [self.LANE])

    def test_legacy_requests_still_fall_back_to_saved_camera_config(self):
        config = self.run_job()
        self.assertEqual([zone["id"] for zone in config["direction_zones"]], ["lane-a"])
        self.assertEqual(config["lane_zones"], [self.LANE])
        self.assertEqual(config["light_roi"], [0.4, 0.05, 0.48, 0.15])


class LaneRuleTests(unittest.TestCase):
    """Đi sai làn: cần ở sai làn liên tục vài khung; nhiễu một hai khung không tạo vi phạm."""

    LANE = {"name": "Làn xe máy", "polygon": [[0.3, 0.0], [0.7, 0.0], [0.7, 1.0], [0.3, 1.0]],
            "allowed_classes": ["motorcycle"]}

    def events(self, script):
        pipeline = TrafficPipeline(
            "down", 0.5, lane_zones=[self.LANE], model=FakeModel(script),
            optional_models=NO_OPTIONAL_MODELS, device="cpu",
        )
        for frame in make_frames(len(script)):
            pipeline.process_frame(frame)
        return [(event["type"], event["track_id"], event["lane"]) for event in pipeline.events]

    def test_car_staying_in_motorcycle_lane_is_flagged_once(self):
        self.assertEqual(self.events(car_moving(1, 40, 6, 20)), [("Đi sai làn", 1, "Làn xe máy")])

    def test_allowed_class_and_vehicles_outside_lane_are_not_flagged(self):
        motorcycle = [[{**row, "cls": 3} for row in rows] for rows in car_moving(2, 40, 6, 20)]
        self.assertEqual(self.events(motorcycle), [])
        self.assertEqual(self.events(car_moving(3, 40, 6, 20, x=40)), [])

    def test_brief_misclassification_or_touch_does_not_create_violation(self):
        # Xe máy trong làn xe máy, bị nhận nhầm thành ô tô đúng 3 khung rời rạc.
        script = [[{**row, "cls": 2 if index in (4, 9, 10) else 3} for row in rows]
                  for index, rows in enumerate(car_moving(4, 40, 6, 20))]
        self.assertEqual(self.events(script), [])


class VehicleCountTests(unittest.TestCase):
    def test_each_track_counts_once_by_majority_class_and_flicker_is_ignored(self):
        frames = 20
        script = []
        for index in range(frames):
            rows = [
                {"id": 1, "cls": 2, "box": [20, 20, 60, 60]},                          # ô tô
                {"id": 2, "cls": 7 if index in (3, 4) else 5, "box": [100, 20, 180, 90]},  # xe buýt, 2 khung bị nhận là xe tải
                {"id": 3, "cls": 3, "box": [200, 100, 220, 130]},                      # xe máy
            ]
            if index < 4:
                rows.append({"id": 9, "cls": 7, "box": [250, 150, 300, 200]})          # nhận diện chập chờn 4 khung
            script.append(rows)
        pipeline = TrafficPipeline(
            "down", 0.9, lane_zones=[], model=FakeModel(script), optional_models=NO_OPTIONAL_MODELS, device="cpu",
        )
        for frame in make_frames(frames):
            pipeline.process_frame(frame)
        summary = pipeline.summary()
        self.assertEqual(summary["vehicles_by_class"], {"car": 1, "motorcycle": 1, "bus": 1, "truck": 0})
        self.assertEqual(summary["vehicles_counted"], 3)
        self.assertEqual(summary["vehicles_detected"], 4)


class RedLightLineTests(unittest.TestCase):
    """Vạch đếm / đèn đỏ: xe dừng rung trên vạch không tính; tùy chọn áp dụng cả hai chiều."""

    def run_script(self, script, **kwargs):
        pipeline = TrafficPipeline(
            "down", 0.5, light_roi=RED_ROI, lane_zones=[], model=FakeModel(script),
            optional_models=NO_OPTIONAL_MODELS, device="cpu", **kwargs,
        )
        for frame in make_frames(len(script), red_light=True):
            pipeline.process_frame(frame)
        return pipeline

    def test_vehicle_waiting_on_the_line_is_not_a_crossing(self):
        # Xe dừng với tâm ngay trên vạch (y=120), rung ±4px trong 30 khung.
        script = [[{"id": 1, "cls": 3, "box": [140, 110 + (4 if i % 2 else -4), 160, 130 + (4 if i % 2 else -4)]}]
                  for i in range(30)]
        pipeline = self.run_script(script, red_light_both_directions=True)
        self.assertEqual(pipeline.total_crossed, 0)
        self.assertEqual(pipeline.events, [])

    def test_opposite_direction_only_counts_when_both_directions_enabled(self):
        going_up = car_moving(2, 200, -10, 15)
        self.assertEqual(self.run_script(going_up).events, [])
        both = self.run_script(car_moving(2, 200, -10, 15), red_light_both_directions=True)
        self.assertEqual([(event["type"], event["track_id"]) for event in both.events], [("Vượt đèn đỏ", 2)])
        self.assertTrue(AnalysisRequest(red_light_both_directions=True).red_light_both_directions)
        self.assertFalse(AnalysisRequest().red_light_both_directions)
