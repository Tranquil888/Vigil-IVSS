"""Class-aware object tracker behavior."""

from __future__ import annotations

from vigil.analysis.objects import ObjectDetection, ObjectTrack, ObjectTracker


def test_object_tracker_assigns_stable_ids_and_closes_tracks():
    tracker = ObjectTracker(iou_threshold=0.3, max_gap_s=1.0)
    first = tracker.update(
        "front", [ObjectDetection("person", 0.9, (10, 10, 50, 80))], 100.0
    )
    assert len(first) == 1 and first[0].id == 1 and first[0].observations == 1
    second = tracker.update(
        "front", [ObjectDetection("person", 0.8, (14, 10, 50, 80))], 100.5
    )
    assert second[0].id == 1
    assert second[0].observations == 2
    assert second[0].first_seen == 100.0 and second[0].last_seen == 100.5
    # After the max gap the old track closes; a returning object gets a fresh id.
    closed = tracker.close_stale("front", 102.0)
    assert [track.id for track in closed] == [1]
    assert isinstance(closed[0], ObjectTrack)
    again = tracker.update(
        "front", [ObjectDetection("person", 0.9, (14, 10, 50, 80))], 102.0
    )
    assert again[0].id == 2
    # Camera ids are isolated.
    back = tracker.update(
        "back", [ObjectDetection("person", 0.9, (10, 10, 50, 80))], 102.0
    )
    assert back[0].id == 3


def test_object_tracker_does_not_merge_overlapping_classes():
    tracker = ObjectTracker(iou_threshold=0.2, max_gap_s=5.0)
    person = tracker.update(
        "front", [ObjectDetection("person", 0.9, (10, 10, 50, 80))], 1.0
    )
    car = tracker.update(
        "front",
        [
            ObjectDetection("person", 0.8, (12, 10, 50, 80)),
            ObjectDetection("car", 0.9, (10, 10, 50, 80)),
        ],
        1.5,
    )
    assert car[0].id == person[0].id == 1
    assert car[1].id == 2 and car[1].label == "car"
    assert tracker.active_count("front") == 2
    assert tracker.close_all("front")[0].id in (1, 2)
    assert tracker.active_count() == 0
