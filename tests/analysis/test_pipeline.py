import numpy as np

from vigil.analysis.gallery import Gallery
from vigil.analysis.pipeline import InferenceWorker, OverlayStore
from vigil.analysis.unknowns import StrangerGrouper
from vigil.config.models import FaceConfig, VigilConfig
from vigil.core.records import Frame, OverlayItem
from tests.support import FakeBackend, unit


class RecordingBus:
    def __init__(self):
        self.records = []

    def publish(self, record):
        self.records.append(record)


class NoEmbedBackend(FakeBackend):
    can_embed = False

    def embed(self, image, rect):
        raise AssertionError("embed must not be called when recognition is unavailable")


class NoSnapshots:
    def save(self, image, camera_id, when=None):
        return {
            "path": "snapshot.jpg",
            "sha256": "0" * 64,
            "width": 80,
            "height": 80,
            "created_at": when or 0.0,
        }


def make_worker(backend, gallery=None, camera_id="front", **face_overrides):
    face = FaceConfig(**face_overrides)
    config = VigilConfig()
    config.face = face
    bus = RecordingBus()
    worker = InferenceWorker(
        queue=None,
        config=config,
        backend=backend,
        gallery=gallery or Gallery(),
        grouper=StrangerGrouper(
            window_s=face.unknown_merge_window_s,
            threshold=face.unknown_merge_threshold,
        ),
        bus=bus,
        snapshot_store=NoSnapshots(),
        overlays=OverlayStore(),
        names={1: "Ann", 2: "Bob"},
    )
    return worker, bus


def frame(index, captured_at, image=None, camera_id="front"):
    if image is None:
        image = np.random.randint(0, 255, (120, 120, 3), dtype=np.uint8)
    return Frame(camera_id, index, captured_at, captured_at, image, 120, 120)


def test_known_face_produces_one_event_per_tracklet():
    gallery = Gallery()
    gallery.add(1, unit([1, 0, 0]))
    worker, bus = make_worker(FakeBackend(vector=[1, 0, 0]), gallery=gallery)

    events = []
    for index in range(3):
        events += worker.process(frame(index, 0.0 + index * 0.2))
    assert events == []

    # A long gap closes the tracklet and emits its single decision.
    events = worker.process(frame(9, 5.0))
    assert len(events) == 1
    assert events[0].type == "known_face"
    assert events[0].person_id == 1
    assert events[0].detail["tracklet"]["n_obs"] == 3


def test_small_face_is_tracked_but_not_embedded():
    backend = FakeBackend(vector=[1, 0, 0], rects=[(10, 10, 50, 50)])
    worker, bus = make_worker(backend)
    events = []
    for index in range(2):
        events += worker.process(frame(index, 0.0 + index * 0.2))
    events += worker.process(frame(9, 5.0))

    assert backend.embed_calls == 0
    assert len(events) == 1
    assert events[0].type == "uncertain_face"


def test_detection_below_min_face_px_is_ignored():
    backend = FakeBackend(vector=[1, 0, 0], rects=[(10, 10, 30, 30)])
    worker, bus = make_worker(backend, min_face_px=48, min_face_px_embed=8)

    worker.process(frame(0, 0.0))
    assert worker.overlays.get("front", now=0.5) == []
    events = worker.process(frame(9, 5.0))

    assert backend.embed_calls == 0
    assert events == []


def test_detection_at_min_face_px_is_tracked():
    backend = FakeBackend(vector=[1, 0, 0], rects=[(10, 10, 48, 48)])
    worker, _bus = make_worker(backend, min_face_px=48, min_face_px_embed=8)

    worker.process(frame(0, 0.0))
    events = worker.process(frame(9, 5.0))

    assert backend.embed_calls >= 1
    assert len(events) == 1


def test_detection_without_embeddings_is_a_stranger():
    worker, bus = make_worker(NoEmbedBackend())

    assert worker.process(frame(0, 0.0)) == []
    events = worker.process(frame(9, 5.0))

    assert len(events) == 1
    assert events[0].type == "stranger"
    assert events[0].detail["tracklet"]["decision"] == "unknown"


def test_detection_only_overlay_says_unknown():
    worker, _bus = make_worker(NoEmbedBackend())
    worker.process(frame(0, 0.0))

    items = worker.overlays.get("front", now=0.5)
    assert [item.label for item in items] == ["Unknown"]
    assert [item.kind for item in items] == ["unknown"]


def test_empty_gallery_with_working_recognition_is_a_stranger():
    worker, _bus = make_worker(FakeBackend(vector=[0, 1, 0]), gallery=Gallery())

    assert worker.process(frame(0, 0.0)) == []
    events = worker.process(frame(9, 5.0))

    assert len(events) == 1
    assert events[0].type == "stranger"


def test_unknown_visits_group_into_one_cluster():
    backend = FakeBackend(vector=[0, 1, 0])
    worker, bus = make_worker(backend, gallery=Gallery())
    worker.process(frame(0, 0.0))
    first = worker.process(frame(1, 2.0))

    worker.process(frame(2, 3.0))
    second = worker.process(frame(3, 5.0))

    assert first[0].type == "stranger"
    assert second[0].type == "stranger"
    assert first[0].detail["unknown_cluster"]["n_visits"] == 1
    assert first[0].unknown_cluster_id == second[0].unknown_cluster_id


def test_reconfigure_keeps_the_live_grouper():
    worker, _bus = make_worker(FakeBackend())
    grouper = worker._grouper

    worker._config.face.unknown_merge_window_s = 120.0
    worker._config.face.unknown_merge_threshold = 0.5
    worker.reconfigure(worker._config)

    assert worker._grouper is grouper
    assert grouper.window_s == 120.0
    assert grouper.threshold == 0.5


def test_overlay_ttl_expires():
    overlays = OverlayStore()
    overlays.put("front", [OverlayItem("front", (0, 0, 10, 10), "Ann", "known", 0)], ttl=1.0, now=100.0)
    assert overlays.get("front", now=100.5)
    assert overlays.get("front", now=102.0) == []


def test_stop_finalises_open_tracklets():
    gallery = Gallery()
    gallery.add(1, unit([1, 0, 0]))
    worker, bus = make_worker(FakeBackend(vector=[1, 0, 0]), gallery=gallery)
    worker.process(frame(0, 0.0))
    worker.process(frame(1, 0.2))
    worker.stop()
    assert len(bus.records) == 1
    assert bus.records[0].type == "known_face"


def test_a_reconnect_closes_only_that_cameras_tracklets():
    gallery = Gallery()
    gallery.add(1, unit([1, 0, 0]))
    worker, bus = make_worker(FakeBackend(vector=[1, 0, 0]), gallery=gallery)

    for index in range(3):
        worker.process(frame(index, index * 0.2, camera_id="front"))
        worker.process(frame(index, index * 0.2, camera_id="back"))

    worker.request_camera_reset("front")
    worker._drain_camera_resets()

    assert [record.camera_id for record in bus.records] == ["front"]
    assert not [key for key in worker._states if key[0] == "front"]
    assert [key for key in worker._states if key[0] == "back"]


class InsightFaceFakeBackend(FakeBackend):
    model_id = "insightface_buffalo_s"


def gallery_with_distance(distance):
    vector = np.array([0.75, float(np.sqrt(1.0 - 0.75 * 0.75)), 0.0], dtype=np.float32)
    gallery = Gallery()
    gallery.add(1, vector)
    return gallery


def test_insightface_backend_uses_its_calibrated_thresholds():
    face_gallery = gallery_with_distance(0.707)
    worker, _bus = make_worker(
        InsightFaceFakeBackend(vector=[1, 0, 0]), gallery=face_gallery
    )
    assert worker._face.known_threshold == 1.0
    assert worker._face.unknown_threshold == 1.10
    assert worker._face.margin == 0.08
    assert worker._grouper.threshold == 0.90

    events = []
    for index in range(2):
        events += worker.process(frame(index, index * 0.2))
    events += worker.process(frame(9, 5.0))
    assert len(events) == 1
    assert events[0].type == "known_face"
    assert events[0].person_id == 1


def test_insightface_reconfigure_keeps_effective_thresholds_in_sync():
    worker, _bus = make_worker(InsightFaceFakeBackend(vector=[1, 0, 0]))
    worker._config.face.insightface_known_threshold = 0.90
    worker._config.face.insightface_unknown_threshold = 1.05
    worker._config.face.insightface_margin = 0.07
    worker._config.face.insightface_unknown_merge_threshold = 0.85
    worker.reconfigure(worker._config)
    assert worker._face.known_threshold == 0.90
    assert worker._face.unknown_threshold == 1.05
    assert worker._face.margin == 0.07
    assert worker._grouper.threshold == 0.85


def test_insightface_unknown_cluster_records_its_model_id():
    worker, bus = make_worker(InsightFaceFakeBackend(vector=[0, 1, 0]))
    worker.process(frame(0, 0.0))
    events = worker.process(frame(9, 5.0))
    assert len(events) == 1
    assert events[0].detail["unknown_cluster"]["model_id"] == "insightface_buffalo_s"


def test_activate_backend_serializes_with_frame_processing(monkeypatch):
    import threading
    import time

    class BlockingBackend(FakeBackend):
        model_id = "dlib_resnet_v1"

        def __init__(self):
            super().__init__(vector=[1, 0, 0])
            self.started = threading.Event()
            self.release = threading.Event()

        def detect(self, image):
            self.started.set()
            self.release.wait(2.0)
            return super().detect(image)

    class NewBackend(FakeBackend):
        model_id = "insightface_buffalo_s"

        def __init__(self):
            super().__init__(vector=[0, 1, 0])

    old_backend = BlockingBackend()
    gallery = Gallery()
    gallery.add(1, unit([1, 0, 0]))
    worker, bus = make_worker(old_backend, gallery=gallery)
    frame_image = np.zeros((120, 120, 3), dtype=np.uint8)
    result = {}

    def run_frame():
        result["events"] = worker.process(frame(0, 1.0, image=frame_image))

    worker_thread = threading.Thread(target=run_frame)
    worker_thread.start()
    assert old_backend.started.wait(1.0)

    new_backend = NewBackend()
    activated = threading.Event()

    def activate():
        worker.activate_backend(
            new_backend,
            {2: unit([0, 1, 0])},
            thresholds={2: 0.99},
            config=worker._config,
        )
        activated.set()

    switch_thread = threading.Thread(target=activate)
    switch_thread.start()
    time.sleep(0.05)
    assert not activated.is_set()
    assert worker._backend is old_backend
    assert 1 in worker._gallery.person_ids()
    assert 2 not in worker._gallery.person_ids()

    old_backend.release.set()
    worker_thread.join(2.0)
    switch_thread.join(2.0)

    assert activated.is_set()
    assert worker._backend is new_backend
    assert worker._gallery.person_ids() == [2]
    assert worker._states == {}
    assert worker._trackers == {}
    assert worker._face.known_threshold == 1.0


def test_activate_backend_finalizes_old_tracklets_with_old_model_id():
    class OldBackend(FakeBackend):
        model_id = "dlib_resnet_v1"

        def __init__(self):
            super().__init__(vector=[0, 1, 0])

    class NewBackend(FakeBackend):
        model_id = "insightface_buffalo_s"

        def __init__(self):
            super().__init__(vector=[0, 1, 0])

    worker, bus = make_worker(OldBackend(), gallery=Gallery())
    worker.process(frame(0, 1.0))
    worker.activate_backend(
        NewBackend(), {}, thresholds={}, config=worker._config
    )
    assert len(bus.records) == 1
    assert bus.records[0].detail["unknown_cluster"]["model_id"] == "dlib_resnet_v1"
