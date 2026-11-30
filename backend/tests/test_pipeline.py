"""Test pipeline dùng chung bằng model YOLO giả lập (không cần ultralytics/torch)."""
import tempfile
import unittest
from pathlib import Path

import numpy as np

from backend.analysis import LiveTrafficAnalyzer, analyze_video
from backend.vision.pipeline import TrafficPipeline

NO_OPTIONAL_MODELS = ((None, None), (None, None), None)
WIDTH, HEIGHT = 320, 240


class FakeTensor:
    def __init__(self, values):
        self.values = values

    def int(self):
        return FakeTensor([[int(v) for v in row] if isinstance(row, list) else int(row) for row in self.values])

    def cpu(self):
        return self

    def tolist(self):
        return list(self.values)


class FakeBoxes:
    def __init__(self, rows):
        self.xyxy = FakeTensor([row["box"] for row in rows])
        self.id = FakeTensor([row["id"] for row in rows]) if rows else None
        self.cls = FakeTensor([row["cls"] for row in rows])
        self.conf = FakeTensor([0.9 for _ in rows])


class FakeResult:
    def __init__(self, rows):
        self.boxes = FakeBoxes(rows)


class FakeModel:
    """Trả về các box theo kịch bản: script[frame_index] = list box."""

    def __init__(self, script):
        self.script = script
        self.calls = 0

    def track(self, frame, **kwargs):
        rows = self.script[self.calls] if self.calls < len(self.script) else []
        self.calls += 1
        return [FakeResult(rows)]


def car_moving(track_id, start_y, step, frames, x=150):
    """Ô tô (class 2) đi theo trục y, mỗi khung `step` pixel."""
    return [
        [{"id": track_id, "cls": 2, "box": [x - 10, start_y + i * step - 10, x + 10, start_y + i * step + 10]}]
        for i in range(frames)
    ]


def make_frames(count, red_light=False):
    frames = []
    for _ in range(count):
        frame = np.zeros((HEIGHT, WIDTH, 3), dtype=np.uint8)
        if red_light:
            frame[0:24, 0:32] = (0, 0, 255)  # BGR đỏ trong vùng đèn
        frames.append(frame)
    return frames


RED_ROI = [0.0, 0.0, 0.1, 0.1]


def run_live(script, red_light=False, allowed="down"):
    pipeline = TrafficPipeline(
        allowed, 0.5, light_roi=RED_ROI if red_light else None, lane_zones=[],
        model=FakeModel(script), optional_models=NO_OPTIONAL_MODELS, device="cpu",
    )
    for frame in make_frames(len(script), red_light):
        pipeline.process_frame(frame)
    return pipeline


class PipelineTests(unittest.TestCase):
    def test_counts_line_crossing_once_per_track(self):
        pipeline = run_live(car_moving(1, 60, 10, 15))
        self.assertEqual(pipeline.total_tracks, 1)
        self.assertEqual(pipeline.total_crossed, 1)
        self.assertEqual(pipeline.crossings_by_class["car"], 1)
        self.assertEqual(pipeline.events, [])

    def test_red_light_only_for_allowed_direction(self):
        down = run_live(car_moving(1, 60, 10, 15), red_light=True, allowed="down")
        up = run_live(car_moving(2, 200, -10, 15), red_light=True, allowed="down")
        self.assertEqual([event["type"] for event in down.events], ["Vượt đèn đỏ"])
        self.assertEqual(up.total_crossed, 1)  # vẫn được đếm qua vạch
        self.assertEqual(up.events, [])  # nhưng không bị coi là vượt đèn đỏ

    def test_live_events_carry_wall_clock_timestamp(self):
        pipeline = run_live(car_moving(1, 60, 10, 15), red_light=True)
        self.assertIn("detected_ts", pipeline.events[0])

    def test_update_config_keeps_model_and_applies_new_rules(self):
        model = FakeModel(car_moving(1, 60, 10, 15))
        pipeline = LiveTrafficAnalyzer(
            "down", 0.5, lane_zones=[], model=model, optional_models=NO_OPTIONAL_MODELS, device="cpu",
        )
        pipeline.update_config("down", 0.5, light_roi=RED_ROI)
        self.assertIs(pipeline.model, model)
        for frame in make_frames(15, red_light=True):
            pipeline.process_frame(frame)
        self.assertEqual([event["type"] for event in pipeline.events], ["Vượt đèn đỏ"])

    def test_reset_tracking_offsets_new_track_ids(self):
        pipeline = run_live(car_moving(1, 60, 10, 5))
        pipeline.reset_tracking()
        pipeline.model = FakeModel(car_moving(1, 60, 10, 5))
        for frame in make_frames(5):
            pipeline.process_frame(frame)
        self.assertEqual(pipeline.total_tracks, 2)


class OfflineMatchesLiveTests(unittest.TestCase):
    def test_video_analysis_uses_the_same_pipeline_results(self):
        import cv2

        script = car_moving(1, 60, 10, 15)
        script = [rows + other for rows, other in zip(script, car_moving(2, 200, -10, 15, x=60))]
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.mp4"
            writer = cv2.VideoWriter(str(source), cv2.VideoWriter_fourcc(*"mp4v"), 10.0, (WIDTH, HEIGHT))
            for frame in make_frames(len(script), red_light=True):
                writer.write(frame)
            writer.release()
            output = Path(directory) / "out.mp4"
            progress = []
            result = analyze_video(
                source, output, "down", 0.5, progress.append,
                config={"direction_zones": [], "light_roi": RED_ROI, "lane_zones": []},
                model=FakeModel(script), optional_models=NO_OPTIONAL_MODELS,
            )
            self.assertTrue(output.is_file())
            self.assertFalse((Path(directory) / "out-raw.mp4").exists())

        live = run_live(script, red_light=True)
        self.assertEqual(result["vehicles_detected"], live.total_tracks)
        self.assertEqual(result["vehicles_crossed"], live.total_crossed)
        self.assertEqual(
            [(e["track_id"], e["type"]) for e in result["violation_candidates"]],
            [(e["track_id"], e["type"]) for e in live.events],
        )
        event = result["violation_candidates"][0]
        self.assertNotIn("detected_ts", event)  # video: thời gian theo vị trí trong video
        self.assertAlmostEqual(event["time_seconds"], event["frame"] / 10.0, places=2)
        self.assertEqual(result["processed_frames"], len(script))
        self.assertTrue(progress)

    def test_progress_exception_cancels_and_cleans_up(self):
        import cv2

        class Cancelled(Exception):
            pass

        def cancel(_):
            raise Cancelled()

        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.mp4"
            writer = cv2.VideoWriter(str(source), cv2.VideoWriter_fourcc(*"mp4v"), 10.0, (WIDTH, HEIGHT))
            for frame in make_frames(20):
                writer.write(frame)
            writer.release()
            output = Path(directory) / "out.mp4"
            with self.assertRaises(Cancelled):
                analyze_video(
                    source, output, "down", 0.5, cancel, config={"lane_zones": []},
                    model=FakeModel([]), optional_models=NO_OPTIONAL_MODELS,
                )
            self.assertFalse(output.exists())
            self.assertFalse((Path(directory) / "out-raw.mp4").exists())


if __name__ == "__main__":
    unittest.main()
