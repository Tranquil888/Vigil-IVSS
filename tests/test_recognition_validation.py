import numpy as np
import pytest

from tools import recognition_validation as rv


class _CountingBackend:
    def __init__(self, hits=()):
        self.hits = set(hits)
        self.calls = []

    def detect(self, image):
        self.calls.append(image.shape)
        index = len(self.calls) - 1
        return [(1, 1, 8, 8)] if index in self.hits else []


def test_synthetic_non_face_patches_cover_patterns_and_shapes():
    patches = rv.synthetic_non_face_patches(count=30, seed=3)
    assert len(patches) == 30
    assert all(patch.ndim == 3 and patch.dtype == np.uint8 for patch in patches)
    assert all(patch.shape[0] == patch.shape[1] for patch in patches)
    shapes = {patch.shape[0] for patch in patches}
    assert len(shapes) >= 3
    again = rv.synthetic_non_face_patches(count=30, seed=3)
    assert all(np.array_equal(first, second) for first, second in zip(patches, again))


def test_sample_background_crops_avoid_face_boxes():
    height, width = 200, 240
    x = np.arange(width, dtype=np.uint16)[None, :] + np.zeros(
        (height, 1), dtype=np.uint16
    )
    y = np.arange(height, dtype=np.uint16)[:, None] + np.zeros(
        (1, width), dtype=np.uint16
    )
    frame = np.dstack(
        [x, y, (x + y) % 255]
    ).astype(np.uint8)
    boxes = [(0, 0, 64, 64), (150, 120, 90, 80)]
    crops = rv.sample_background_crops([(frame, boxes)], count=12, seed=9)
    assert len(crops) == 12
    for crop in crops:
        top, left = int(crop[0, 0, 1]), int(crop[0, 0, 0])
        crop_rect = (left, top, crop.shape[1], crop.shape[0])
        assert not any(rv._intersects(crop_rect, box) for box in boxes)


def test_summarize_patch_detections_reports_rates_and_upper_bound():
    backend = _CountingBackend(hits={1})
    summary = rv.summarize_patch_detections(
        backend, [np.zeros((80, 80, 3), dtype=np.uint8) for _ in range(10)]
    )
    assert summary["patches"] == 10
    assert summary["false_positives"] == 1
    assert summary["false_positive_rate"] == 0.1
    assert 0.1 < summary["upper_95"] < 0.5


def test_summarize_classifications_known_and_unknown_rates():
    rows = (
        [
            {"expected": "known", "outcome": "known", "correct_id": True}
            for _ in range(18)
        ]
        + [
            {"expected": "known", "outcome": "known", "correct_id": False}
            for _ in range(1)
        ]
        + [
            {"expected": "known", "outcome": "uncertain", "correct_id": False}
            for _ in range(1)
        ]
        + [
            {"expected": "unknown", "outcome": "unknown", "correct_id": False}
            for _ in range(17)
        ]
        + [
            {"expected": "unknown", "outcome": "uncertain", "correct_id": False}
            for _ in range(2)
        ]
        + [
            {"expected": "unknown", "outcome": "known", "correct_id": False}
            for _ in range(1)
        ]
    )
    summary = rv.summarize_classifications(rows)
    known = summary["known"]
    assert known["total"] == 20
    assert known["correct_known"] == 18
    assert known["wrong_identity_known"] == 1
    assert known["uncertain"] == 1
    assert known["as_unknown"] == 0
    assert known["not_known_rate"] == 0.05
    assert known["as_unknown_upper_95"] == pytest.approx(0.1611, abs=0.0002)
    unknown = summary["unknown"]
    assert unknown["total"] == 20
    assert unknown["correct_unknown"] == 17
    assert unknown["uncertain"] == 2
    assert unknown["as_known"] == 1
    assert unknown["as_known_rate"] == 0.05
    assert unknown["as_known_upper_95"] > 0.05


def test_wilson_upper_bound_handles_zero_and_empty():
    assert rv.wilson_upper(0, 0) is None
    assert rv.wilson_upper(0, 100) == pytest.approx(0.037, abs=0.0002)
    assert rv.wilson_upper(5, 5) == 1.0


def test_simulate_stream_capacity_matches_service_limit():
    service = [100.0] * 20
    at_limit = rv.simulate_stream_capacity(
        service, streams=2, analysis_fps=5.0, queue_size=4, duration_s=10.0
    )
    assert at_limit["arrivals"] == 100
    assert at_limit["dropped"] == 0
    assert at_limit["drop_rate"] == 0.0
    assert at_limit["utilization"] == pytest.approx(1.0, abs=0.01)

    overloaded = rv.simulate_stream_capacity(
        service, streams=4, analysis_fps=5.0, queue_size=4, duration_s=10.0
    )
    assert overloaded["arrivals"] == 200
    assert overloaded["dropped"] > 0
    assert overloaded["drop_rate"] > 0.0


def test_stream_capacity_report_marks_sustainable_stream_counts():
    report = rv.stream_capacity_report(
        [100.0] * 20,
        analysis_fps=5.0,
        queue_size=4,
        duration_s=10.0,
        max_streams=8,
    )
    assert report["mean_capacity_streams"] == 2
    assert report["p95_capacity_streams"] == 2
    assert report["max_zero_drop_streams"] == 2
    assert report["max_1pct_drop_streams"] == 2
    assert len(report["rows"]) == 4
    assert report["rows"][0]["streams"] == 2
    assert report["rows"][-1]["streams"] == 8
