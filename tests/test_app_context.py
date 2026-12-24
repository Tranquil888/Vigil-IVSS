import time
from pathlib import Path

import cv2
import numpy as np
import pytest
from sqlalchemy import select

from tests.support import FakeBackend
from vigil.analysis.backend import MODEL_ID
from vigil.config.loader import save_config
from vigil.config.models import (
    CameraConfig,
    InferenceConfig,
    MotionConfig,
    VigilConfig,
)
from vigil.core.app_context import AppContext
from vigil.storage.schema import camera as camera_table
from vigil.video.source import FakeSource


def build_config():
    return VigilConfig(
        cameras=[
            CameraConfig(id="front", name="Front door", source="fake"),
        ],
        motion=MotionConfig(enabled=False),
        inference=InferenceConfig(analysis_fps=20.0),
    )


def noisy_frame(index):
    rng = np.random.default_rng(index)
    return rng.integers(0, 255, (128, 128, 3), dtype=np.uint8)


def wait_for(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def test_start_and_shutdown_join_every_thread(tmp_path):
    context = AppContext(
        build_config(),
        data_path=tmp_path,
        source_factory=lambda camera: FakeSource(
            read_delay=0.01, frame_factory=noisy_frame
        ),
        backend=FakeBackend(),
    )

    context.start()
    time.sleep(0.4)
    context.shutdown(timeout=5.0)

    for thread in context._threads():
        assert not thread.is_alive(), "%s is still running" % thread.name
    assert (tmp_path / "vigil.db").exists()


def test_shutdown_writes_the_final_tracklet(tmp_path):
    context = AppContext(
        build_config(),
        data_path=tmp_path,
        source_factory=lambda camera: FakeSource(
            read_delay=0.01, frame_factory=noisy_frame
        ),
        backend=FakeBackend(),
    )

    context.start()
    time.sleep(0.4)
    context.shutdown(timeout=5.0)

    events = context.reader.events()
    assert events, "the open tracklet should be closed and written on shutdown"
    assert events[0]["camera_id"] == "front"
    assert events[0]["type"] in ("stranger", "uncertain_face", "known_face")


def test_shutdown_is_idempotent(tmp_path):
    context = AppContext(
        build_config(),
        data_path=tmp_path,
        source_factory=lambda camera: FakeSource(
            read_delay=0.01, frame_factory=noisy_frame
        ),
        backend=FakeBackend(),
    )

    context.start()
    context.shutdown(timeout=2.0)
    context.shutdown(timeout=2.0)

    assert not context.db_writer.is_alive()


def write_photo(path):
    image = np.full((160, 160, 3), 90, dtype=np.uint8)
    cv2.imwrite(str(path), image)
    return path


def test_photo_import_stores_the_photo_without_recognition_models(tmp_path):
    backend = FakeBackend()
    backend.can_embed = False
    context = AppContext(build_config(), data_path=tmp_path, backend=backend)
    try:
        person_id = context.people_store.add("Ann")
        ok, message = context.add_person_photo(
            person_id, write_photo(tmp_path / "ann.jpg")
        )

        assert ok, message
        assert "saved" in message.lower()
        assert context.people_store.count_images(person_id) == 1
        assert context.embeddings.count() == 0
        assert list((tmp_path / "people").glob("person-*"))
    finally:
        context.shutdown(timeout=1.0)


def test_rebuild_embeddings_fills_vectors_for_stored_photos(tmp_path):
    backend = FakeBackend(vector=[1, 0, 0])
    backend.can_embed = False
    context = AppContext(build_config(), data_path=tmp_path, backend=backend)
    try:
        person_id = context.people_store.add("Ann")
        assert context.add_person_photo(person_id, write_photo(tmp_path / "ann.jpg"))[0]

        backend.can_embed = True
        result = context.rebuild_embeddings()

        assert result["embedded"] == 1
        assert result["failed"] == 0
        assert result["people"] == 1
        assert context.embeddings.count() == 1
        assert context.gallery.person_ids() == [person_id]
    finally:
        context.shutdown(timeout=1.0)


def test_importing_the_same_photo_twice_keeps_one_copy(tmp_path):
    backend = FakeBackend(vector=[1, 0, 0])
    context = AppContext(build_config(), data_path=tmp_path, backend=backend)
    try:
        person_id = context.people_store.add("Ann")
        photo = write_photo(tmp_path / "ann.jpg")

        assert context.add_person_photo(person_id, photo)[0]
        ok, message = context.add_person_photo(person_id, photo)

        assert ok, message
        assert "already" in message.lower()
        assert context.people_store.count_images(person_id) == 1
        assert context.embeddings.count() == 1
    finally:
        context.shutdown(timeout=1.0)


def test_apply_config_adds_a_camera_without_a_restart(tmp_path):
    config = build_config()
    config.cameras.append(
        CameraConfig(id="rear", name="Rear door", source="fake", enabled=False)
    )
    context = AppContext(config, data_path=tmp_path, backend=FakeBackend())
    try:
        assert context.manager.camera_ids == ["front"]

        config.camera("rear").enabled = True
        summary = context.apply_config()

        assert summary["cameras_rebuilt"] is True
        assert summary["cameras"] == 2
        assert context.manager.camera_ids == ["front", "rear"]
    finally:
        context.shutdown(timeout=1.0)


def test_apply_config_starts_the_first_camera_enabled_after_start(tmp_path):
    config = build_config()
    config.cameras[0].enabled = False
    context = AppContext(
        config,
        data_path=tmp_path,
        source_factory=lambda camera: FakeSource(
            read_delay=0.01, frame_factory=noisy_frame
        ),
        backend=FakeBackend(),
    )
    try:
        context.start()
        assert context.manager.camera_ids == []

        config.cameras[0].enabled = True
        summary = context.apply_config()

        assert summary["cameras"] == 1
        assert wait_for(
            lambda: context.manager._supervisors[0].is_alive()
            and context.manager.display_queue("front").generation > 0
        )
    finally:
        context.shutdown(timeout=2.0)


def test_apply_config_rebuilds_when_the_global_motion_section_changes(tmp_path):
    context = AppContext(build_config(), data_path=tmp_path, backend=FakeBackend())
    try:
        context.config.motion.threshold_pct = 4.5
        summary = context.apply_config()

        assert summary["cameras_rebuilt"] is True
        assert context.config.motion.threshold_pct == 4.5
    finally:
        context.shutdown(timeout=1.0)


def test_apply_config_updates_fps_and_queue_size_in_place(tmp_path):
    context = AppContext(build_config(), data_path=tmp_path, backend=FakeBackend())
    try:
        context.config.inference.analysis_fps = 12.0
        context.config.inference.queue_size = 8
        summary = context.apply_config()

        assert summary["cameras_rebuilt"] is False
        assert context.manager.inference_queue.maxsize == 8
        assert context.manager._supervisors[0]._sampler.interval == 1.0 / 12.0
        assert context.inference.stats()["backend"] == "fake"
    finally:
        context.shutdown(timeout=1.0)


def test_apply_config_refreshes_supervisor_inference_section(tmp_path):
    from vigil.config.models import InferenceConfig

    context = AppContext(build_config(), data_path=tmp_path, backend=FakeBackend())
    try:
        context.config.inference = InferenceConfig(
            analysis_fps=12.0, queue_size=8, max_frame_age_s=1.5
        )
        summary = context.apply_config()

        assert summary["cameras_rebuilt"] is False
        supervisor = context.manager._supervisors[0]
        assert supervisor.inference_config.max_frame_age_s == 1.5
        assert supervisor._sampler.interval == 1.0 / 12.0
    finally:
        context.shutdown(timeout=1.0)


def test_apply_config_pushes_face_thresholds_into_the_worker(tmp_path):
    context = AppContext(build_config(), data_path=tmp_path, backend=FakeBackend())
    try:
        context.config.face.track_iou = 0.5
        context.config.face.unknown_threshold = 0.6
        context.config.face.known_threshold = 0.45
        context.apply_config()

        assert context.inference._face.known_threshold == 0.45
        assert context.inference._face.unknown_threshold == 0.6
        assert context.inference._face.track_iou == 0.5
    finally:
        context.shutdown(timeout=1.0)


def test_inference_and_notifier_share_the_live_name_map(tmp_path):
    context = AppContext(build_config(), data_path=tmp_path, backend=FakeBackend())
    try:
        assert context.inference._names is context.names
        assert context.notifier._names is context.names

        context.remember_person(7, "Ann")

        assert context.inference._names[7] == "Ann"
        assert context.notifier._names[7] == "Ann"
    finally:
        context.shutdown(timeout=1.0)


def test_reload_config_reads_the_file_and_applies(tmp_path):
    config = build_config()
    path = tmp_path / "config.toml"
    save_config(path, config)
    context = AppContext(config, data_path=tmp_path, backend=FakeBackend())
    try:
        edited = config.model_copy(deep=True)
        edited.inference.analysis_fps = 9.0
        edited.cameras.append(
            CameraConfig(id="rear", name="Rear door", source="fake")
        )
        save_config(path, edited)

        summary = context.reload_config(path)

        assert summary["cameras_rebuilt"] is True
        assert summary["cameras"] == 2
        assert context.config.inference.analysis_fps == 9.0
        assert context.manager.camera_ids == ["front", "rear"]
        assert context.manager._supervisors[0]._sampler.interval == 1.0 / 9.0
    finally:
        context.shutdown(timeout=1.0)


def test_reload_config_rejects_missing_vault_secret_without_mutating(tmp_path):
    from vigil.config.loader import ConfigError

    config = build_config()
    path = tmp_path / "config.toml"
    save_config(path, config)
    context = AppContext(config, data_path=tmp_path, backend=FakeBackend())
    try:
        path.write_text(
            '[[cameras]]\n'
            'id = "front"\n'
            'name = "Front door"\n'
            'source = "vault"\n',
            encoding="utf-8",
        )

        with pytest.raises(ConfigError) as err:
            context.reload_config(path)

        assert "front" in str(err.value)
        assert context.config.cameras[0].source == "fake"
        assert context.config.inference.analysis_fps == 20.0
    finally:
        context.shutdown(timeout=1.0)


def test_default_backend_uses_the_context_data_path_for_models(tmp_path):
    context = AppContext(build_config(), data_path=tmp_path)
    try:
        assert context.backend.models_dir == tmp_path / "models"
    finally:
        context.shutdown(timeout=1.0)


def test_explicit_models_dir_wins_over_the_data_path(tmp_path):
    config = build_config()
    config.face.models_dir = str(tmp_path / "custom-models")
    context = AppContext(config, data_path=tmp_path)
    try:
        assert context.backend.models_dir == tmp_path / "custom-models"
    finally:
        context.shutdown(timeout=1.0)


def test_start_seeds_the_camera_table(tmp_path):
    context = AppContext(
        build_config(),
        data_path=tmp_path,
        backend=FakeBackend(),
    )

    try:
        with context.database.engine.connect() as conn:
            rows = [dict(row._mapping) for row in conn.execute(select(camera_table))]
        assert [row["id"] for row in rows] == ["front"]
        assert rows[0]["name"] == "Front door"
    finally:
        context.shutdown(timeout=1.0)


def test_context_resolves_a_vault_camera_source(tmp_path):
    from vigil.secrets import VAULT_SOURCE, SecretStore

    rtsp = "rtsp://operator:s3cret@10.0.0.5/stream"
    store = SecretStore(tmp_path)
    store.set("front", rtsp)
    config = build_config()
    config.cameras[0].source = VAULT_SOURCE

    seen = []
    context = AppContext(
        config,
        data_path=tmp_path,
        source_factory=lambda camera: seen.append(camera.source) or FakeSource(),
        backend=FakeBackend(),
    )
    try:
        assert context.config.cameras[0].source == rtsp
        context.start()
        assert seen and seen[0] == rtsp
    finally:
        context.shutdown(timeout=3.0)


def test_person_photo_import_creates_a_square_face_avatar(tmp_path):
    context = AppContext(build_config(), data_path=tmp_path, backend=FakeBackend())
    try:
        person_id = context.people_store.add("Ann")
        photo = write_photo(tmp_path / "ann.jpg")

        ok, message = context.add_person_photo(person_id, photo)

        assert ok, message
        person = context.reader.person(person_id)
        assert person["avatar_path"]
        avatar = tmp_path / "people" / ("avatar-person-%d.jpg" % person_id)
        assert avatar.exists()
        assert avatar.stat().st_size > 0
        assert Path(person["avatar_path"]) == avatar
        assert context.people_store.count_images(person_id) == 1
    finally:
        context.shutdown(timeout=1.0)


def test_deleting_a_person_removes_photo_and_avatar_files(tmp_path):
    context = AppContext(build_config(), data_path=tmp_path, backend=FakeBackend())
    try:
        person_id = context.people_store.add("Ann")
        photo = write_photo(tmp_path / "ann.jpg")
        assert context.add_person_photo(person_id, photo)[0]
        avatar = Path(context.reader.person(person_id)["avatar_path"])
        stored_photo = Path(context.people_store.images(person_id)[0]["path"])
        assert avatar.is_file() and stored_photo.is_file()

        context.delete_person(person_id)

        assert context.reader.person(person_id) is None
        assert context.people_store.images(person_id) == []
        assert not avatar.exists()
        assert not stored_photo.exists()
        assert person_id not in context.names
    finally:
        context.shutdown(timeout=1.0)


def test_photo_import_rejects_oversized_image_dimensions(tmp_path):
    context = AppContext(build_config(), data_path=tmp_path, backend=FakeBackend())
    try:
        person_id = context.people_store.add("Ann")
        photo = tmp_path / "wide.png"
        cv2.imwrite(
            str(photo), np.zeros((2, 12001, 3), dtype=np.uint8)
        )

        ok, message = context.add_person_photo(person_id, photo)

        assert not ok
        assert "large" in message.lower() or "dimensions" in message.lower()
        assert context.people_store.count_images(person_id) == 0
    finally:
        context.shutdown(timeout=1.0)


def test_photo_import_rejects_oversized_file(tmp_path, monkeypatch):
    import vigil.core.app_context as app_context

    monkeypatch.setattr(app_context, "MAX_PHOTO_BYTES", 100)
    context = AppContext(build_config(), data_path=tmp_path, backend=FakeBackend())
    try:
        person_id = context.people_store.add("Ann")
        photo = write_photo(tmp_path / "ann.jpg")

        ok, message = context.add_person_photo(person_id, photo)

        assert not ok
        assert "large" in message.lower()
        assert context.people_store.count_images(person_id) == 0
    finally:
        context.shutdown(timeout=1.0)


def test_photo_import_normalizes_unknown_suffix(tmp_path):
    context = AppContext(build_config(), data_path=tmp_path, backend=FakeBackend())
    try:
        person_id = context.people_store.add("Ann")
        source = write_photo(tmp_path / "original.jpg")
        renamed = tmp_path / "photo.bin"
        source.rename(renamed)

        ok, message = context.add_person_photo(person_id, renamed)

        assert ok, message
        stored = context.people_store.images(person_id)[0]["path"]
        assert stored.endswith(".jpg")
    finally:
        context.shutdown(timeout=1.0)


def test_person_metadata_round_trips_through_the_store_and_gallery(tmp_path):
    context = AppContext(build_config(), data_path=tmp_path, backend=FakeBackend())
    try:
        person_id = context.people_store.add("Ann")
        context.people_store.update(
            person_id,
            "Ann",
            "Family",
            True,
            alias="Annie",
            role="resident",
            notify_enabled=False,
            watchlist=True,
            threshold_override=0.22,
        )
        context.add_person_photo(person_id, write_photo(tmp_path / "ann.jpg"))
        context.remember_person(
            person_id,
            "Ann",
            dict(
                context.reader.person(person_id),
                notify_enabled=False,
                watchlist=True,
            ),
        )

        person = context.reader.person(person_id)
        assert person["alias"] == "Annie"
        assert person["role"] == "resident"
        assert person["notify_enabled"] == 0
        assert person["watchlist"] == 1
        assert person["threshold_override"] == 0.22
        assert context.people_meta[person_id]["watchlist"] is True
        assert context.gallery.score(
            np.asarray([1.0, 0.0, 0.0], dtype=np.float32)
        )[0].threshold == 0.22
    finally:
        context.shutdown(timeout=1.0)


def test_custom_role_and_alert_flag_flow_into_people_meta(tmp_path):
    context = AppContext(build_config(), data_path=tmp_path, backend=FakeBackend())
    try:
        role = context.roles.add("Night Escort", alert=True)
        person_id = context.people_store.add("Ann", role=role["slug"])
        context.refresh_people_state()

        meta = context.people_meta[person_id]
        assert meta["role"] == "night-escort"
        assert meta["role_label"] == "Night Escort"
        assert meta["role_alert"] is True

        context.roles.update("night-escort", alert=False)
        context.refresh_people_state()
        assert context.people_meta[person_id]["role_alert"] is False

        context.roles.delete("night-escort")
        context.refresh_people_state()
        assert context.reader.person(person_id)["role"] == "resident"
        assert context.people_meta[person_id]["role_label"] == "Resident"
    finally:
        context.shutdown(timeout=1.0)


def test_person_photos_with_small_faces_are_imported_after_upscaling(tmp_path):
    class UpscaleOnlyBackend(FakeBackend):
        def detect(self, image):
            self.detect_calls += 1
            if image.shape[0] >= 160 and image.shape[1] >= 160:
                return [(40, 40, 60, 60)]
            return []

    backend = UpscaleOnlyBackend(vector=[1, 0, 0])
    context = AppContext(build_config(), data_path=tmp_path, backend=backend)
    try:
        person_id = context.people_store.add("Ann")
        image = np.full((90, 90, 3), 110, dtype=np.uint8)
        photo = tmp_path / "small.jpg"
        cv2.imwrite(str(photo), image)

        ok, message = context.add_person_photo(person_id, photo)

        assert ok, message
        assert context.people_store.count_images(person_id) == 1
        assert context.embeddings.count(MODEL_ID) == 1
        assert backend.detect_calls >= 2
        assert context.reader.person(person_id)["avatar_path"]
    finally:
        context.shutdown(timeout=1.0)


def test_apply_config_updates_log_level_and_prunes_old_logs(tmp_path):
    import logging
    import os

    from vigil.telemetry.logging_setup import LOGGER_NAME

    context = AppContext(build_config(), data_path=tmp_path, backend=FakeBackend())
    logger = logging.getLogger(LOGGER_NAME)
    previous = logger.level
    try:
        log_dir = tmp_path / "logs"
        log_dir.mkdir()
        old_log = log_dir / "old.log"
        old_log.write_text("old", encoding="utf-8")
        old_time = time.time() - 5 * 86400.0
        os.utime(old_log, (old_time, old_time))

        context.config.app.log_level = "DEBUG"
        context.config.storage.log_retention_days = 1
        context.apply_config()

        assert logger.level == logging.DEBUG
        assert not old_log.exists()
    finally:
        logger.setLevel(previous)
        context.shutdown(timeout=1.0)


def test_apply_config_resets_inference_tracklets_when_cameras_rebuild(tmp_path):
    config = build_config()
    config.cameras.append(
        CameraConfig(id="rear", name="Rear door", source="fake", enabled=False)
    )
    context = AppContext(config, data_path=tmp_path, backend=FakeBackend())
    try:
        reset = []
        context.inference.request_camera_reset = (
            lambda camera_id: reset.append(
                (camera_id, context.manager.inference_queue.qsize())
            )
        )
        context.manager.inference_queue.put(object())

        config.cameras[0].source = "fake://changed"
        context.apply_config()

        assert ("front", 0) in reset
        assert context.manager.inference_queue.qsize() == 0
    finally:
        context.shutdown(timeout=1.0)


class ModelFakeBackend(FakeBackend):
    def __init__(self, model_id, vector=None, close_log=None):
        super().__init__(vector=vector)
        self.model_id = model_id
        self.closed = False
        self.close_log = close_log

    def close(self):
        self.closed = True
        if self.close_log is not None:
            self.close_log.append(self.model_id)


def test_embeddings_are_stored_under_the_active_backend_model_id(tmp_path):
    backend = ModelFakeBackend("insightface_buffalo_s")
    context = AppContext(build_config(), data_path=tmp_path, backend=backend)
    try:
        person_id = context.people_store.add("Ann")
        photo = write_photo(tmp_path / "ann.jpg")
        ok, message = context.add_person_photo(person_id, photo)
        assert ok, message
        assert context.embeddings.count("insightface_buffalo_s") == 1
        assert context.embeddings.count(MODEL_ID) == 0
        assert 1 in context.gallery.person_ids()
    finally:
        context.shutdown(timeout=1.0)


def test_applying_insightface_config_rebuilds_backend_and_reloads_gallery(
    tmp_path, monkeypatch
):
    import vigil.core.app_context as app_context_module

    created = []
    closed = []

    def factory(face, models_dir, device="auto"):
        model_id = (
            "insightface_%s" % face.insightface_model
            if face.detector == "insightface"
            else MODEL_ID
        )
        backend = ModelFakeBackend(model_id, close_log=closed)
        created.append((face.detector, model_id, backend))
        return backend

    monkeypatch.setattr(app_context_module, "create_backend", factory)
    config = build_config()
    context = AppContext(config, data_path=tmp_path)
    try:
        old_backend = context.backend
        assert old_backend.model_id == MODEL_ID
        assert created[0][0] == "dlib_cnn"

        person_id = context.people_store.add("Ann")
        assert context.add_person_photo(
            person_id, write_photo(tmp_path / "ann.jpg")
        )[0]
        assert context.embeddings.count(MODEL_ID) == 1

        config.face.detector = "insightface"
        summary = context.apply_config()

        assert summary["backend_rebuilt"] is True
        assert old_backend.closed is True
        new_backend = context.backend
        assert new_backend.model_id == "insightface_buffalo_s"
        assert context.inference._backend is new_backend
        assert context.inference._face.known_threshold == 1.0
        assert context.inference._states == {}
        assert context.inference._trackers == {}
        assert context.gallery.person_ids() == []
        assert context.embeddings.count(MODEL_ID) == 1

        assert context.add_person_photo(
            person_id, write_photo(tmp_path / "ann2.jpg")
        )[0]
        assert context.embeddings.count("insightface_buffalo_s") == 1
        assert context.gallery.person_ids() == [person_id]
    finally:
        context.shutdown(timeout=1.0)


def test_backend_signature_tracks_insightface_model_and_detector_settings():
    from vigil.core.app_context import _backend_signature

    config = build_config()
    config.face.detector = "insightface"
    base = _backend_signature(config, Path("data"))
    config.face.insightface_model = "buffalo_l"
    assert _backend_signature(config, Path("data")) != base
    config.face.insightface_model = "buffalo_s"
    config.face.insightface_det_size = 320
    assert _backend_signature(config, Path("data")) != base
    config.face.insightface_det_size = 640
    config.face.insightface_det_thresh = 0.6
    assert _backend_signature(config, Path("data")) != base


def test_backend_will_rebuild_tracks_prepared_backend_signature(tmp_path, monkeypatch):
    import vigil.core.app_context as app_context_module

    class Backend:
        def __init__(self, face, models_dir, device="auto"):
            self.models_dir = models_dir
            self.model_id = (
                "insightface_%s" % face.insightface_model
                if face.detector == "insightface"
                else MODEL_ID
            )
            self.status = __import__(
                "vigil.analysis.backend", fromlist=["BackendStatus"]
            ).BackendStatus(True, False, "fake", "fake")
            self.can_embed = True

    monkeypatch.setattr(app_context_module, "create_backend", Backend)
    config = build_config()
    context = AppContext(config, data_path=tmp_path)
    try:
        assert context.backend_will_rebuild() is False
        config.face.detector = "insightface"
        assert context.backend_will_rebuild() is True
        context.apply_config()
        assert context.backend_will_rebuild() is False
    finally:
        context.shutdown(timeout=1.0)
