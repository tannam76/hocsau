"""Test tự tìm vùng đèn đỏ bằng khung hình tổng hợp (không cần YOLO)."""
import unittest

import cv2
import numpy as np

from backend.vision.light_locator import locate_light_roi
from backend.vision.rules import red_signal_active

LIGHT = (300, 40, 330, 130)  # hộp cột đèn dọc 30x90: bóng đỏ trên, vàng giữa, xanh dưới


def frame(state):
    image = np.full((360, 640, 3), 90, dtype=np.uint8)
    x1, y1, x2, y2 = LIGHT
    cv2.rectangle(image, (x1, y1), (x2, y2), (20, 20, 20), -1)
    centers = {"red": 55, "green": 115}
    colors = {"red": (0, 0, 255), "green": (0, 220, 0)}
    if state in centers:
        cv2.circle(image, ((x1 + x2) // 2, centers[state]), 11, colors[state], -1)
    return image


def boxes(count, jitter=1):
    return [[[LIGHT[0] + i % 2 * jitter, LIGHT[1], LIGHT[2], LIGHT[3] + i % 2 * jitter, 0.8]] for i in range(count)]


class LocateLightRoiTests(unittest.TestCase):
    def test_roi_hugs_the_red_bulb_and_follows_the_signal(self):
        states = ["green"] * 6 + ["red"] * 6 + ["green"] * 4
        frames = [frame(state) for state in states]
        found = locate_light_roi(frames, boxes(len(frames)), cv2, np)
        self.assertTrue(found["red_seen"])
        self.assertEqual(found["red_frames"], 6)
        x1, y1, x2, y2 = found["light_roi"]
        # Ô nằm gọn trong nửa trên của cột đèn, quanh bóng đỏ (tâm 315,55; bán kính 11).
        self.assertTrue(300 / 640 <= x1 < 315 / 640 < x2 <= 331 / 640)
        self.assertTrue(40 / 360 <= y1 < 55 / 360 < y2 <= 72 / 360)
        self.assertEqual([red_signal_active(image, found["light_roi"], cv2) for image in frames], [s == "red" for s in states])

    def test_no_red_phase_falls_back_to_top_bulb(self):
        frames = [frame("green") for _ in range(8)]
        found = locate_light_roi(frames, boxes(8), cv2, np)
        self.assertFalse(found["red_seen"])
        self.assertAlmostEqual(found["light_roi"][3], (40 + 30) / 360, delta=0.01)
        self.assertEqual(found["red_frames"], 0)

    def test_sporadic_or_tiny_detections_are_not_a_traffic_light(self):
        frames = [frame("red") for _ in range(8)]
        sporadic = [[[100, 100, 130, 190, 0.5]]] + [[] for _ in range(7)]
        self.assertIsNone(locate_light_roi(frames, sporadic, cv2, np))
        tiny = [[[100, 100, 106, 112, 0.5]] for _ in range(8)]
        self.assertIsNone(locate_light_roi(frames, tiny, cv2, np))
        self.assertIsNone(locate_light_roi(frames, [[] for _ in range(8)], cv2, np))

    def test_largest_stable_light_is_preferred_over_a_far_one(self):
        frames = [frame("red") for _ in range(8)]
        far = [500, 60, 512, 90, 0.9]
        both = [[far, row[0]] for row in boxes(8)]
        found = locate_light_roi(frames, both, cv2, np)
        self.assertLess(found["box"][0], 0.6)  # chọn cột đèn lớn ở x≈300, không phải đèn xa ở x≈500
