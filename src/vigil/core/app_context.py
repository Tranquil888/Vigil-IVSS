"""Composition root. Builds the workers, then shuts them down in one order."""

from __future__ import annotations

import hashlib
import logging
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

# Fail before OpenCV allocates pixels for a compressed decompression bomb.
os.environ.setdefault("OPENCV_IO_MAX_IMAGE_PIXELS", str(50_000_000))

import cv2
import numpy as np
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from ..analysis.backend import MODEL_ID, create_backend
from ..analysis.detection import crop_face, detect_faces
from ..analysis.gallery import Gallery
from ..analysis.liveness import LivenessChecker
from ..analysis.objects import ObjectDetector
from ..analysis.pipeline import InferenceWorker, OverlayStore
from ..analysis.rules import RuleEngine
from ..analysis.unknowns import StrangerGrouper
from ..model_manager import resolve_object_model_path
from ..config.models import VigilConfig
from ..secrets import (
    SecretStore,
    clear_unresolved_channel_secrets,
    resolve_camera_sources,
    unresolved_channel_secrets,
)
from .bus import EventBus
from ..notify.notifier import Notifier
from ..paths import (
    cache_dir,
    data_dir,
    db_path,
    log_dir,
    models_for,
    people_dir,
    recordings_dir,
    snapshots_dir,
)
from ..telemetry.logging_setup import prune_old_logs
from ..permissions import private_dir, private_file
from ..storage.audit import AuditStore
from ..storage.auth import AuthStore
from ..storage.clusters import ClusterStore
from ..storage.crypto import EmbeddingCipher
from ..storage.db import Database
from ..storage.embeddings import EmbeddingStore
from ..storage.people import PeopleStore
from ..storage.reader import Reader
from ..storage.recordings import RecordingStore, StorageManager
from ..storage.roles import RoleStore
from ..storage.schema import camera as camera_table
from ..storage.snapshots import SnapshotStore
from ..storage.writer import DBWriterThread
from ..video.clips import ClipService
from ..video.manager import CameraManager
from ..video.recording import RecordingManager
from ..video.restream import Go2RtcManager
from ..video.source import FrameSource
from ..backup import BackupScheduler

log = logging.getLogger(__name__)

MAX_PHOTO_BYTES = 32 * 1024 * 1024
MAX_PHOTO_PIXELS = 50_000_000
MAX_PHOTO_SIDE = 12_000
ALLOWED_PHOTO_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".bmp", ".webp"})


def _backend_signature(config: VigilConfig, data_path: Path):
    return (
        config.face.detector,
        config.inference.device,
        config.face.max_detect_side,
        config.face.insightface_model,
        config.face.insightface_det_size,
        config.face.insightface_det_thresh,
        str(models_for(config, data_path)),
    )


def _detection_signature(config: VigilConfig, data_path: Path):
    return (
        config.detection.model_dump(mode="json"),
        config.hardware.objects.provider,
        str(models_for(config, data_path)),
    )


def _make_object_detector(config: VigilConfig, data_path: Path):
    model_path = resolve_object_model_path(config, models_for(config, data_path))
    return ObjectDetector(
        config.detection,
        model_path,
        provider=config.hardware.objects.provider,
    )


def _recording_signature(config: VigilConfig, data_path: Path):
    return (
        str(recordings_dir(config, data_path)),
        str(cache_dir(config, data_path)),
        str(config.capture.open_timeout_ms),
        tuple(
            (
                camera.id,
                bool(camera.enabled),
                camera.source,
                repr(config.record_for(camera).model_dump(mode="json")),
            )
            for camera in config.cameras
        ),
    )


def _restream_signature(config: VigilConfig, data_path: Path):
    return (
        repr(config.restream.model_dump(mode="json")),
        str(recordings_dir(config, data_path)),
        tuple(
            (camera.id, camera.enabled, camera.source, camera.live_stream)
            for camera in config.cameras
        ),
    )


def _liveness_signature(config: VigilConfig, data_path: Path):
    return (
        config.liveness.model_dump(mode="json"),
        str(models_for(config, data_path)),
    )


def _make_liveness_checker(config: VigilConfig, data_path: Path):
    model_path = None
    if config.liveness.model_path:
        model_path = Path(config.liveness.model_path).expanduser()
    elif config.liveness.model:
        model_path = models_for(config, data_path) / (
            "%s.onnx" % config.liveness.model
        )
    return LivenessChecker(config.liveness, model_path)


class AppContext:
    """Everything the GUI may read, plus the threads the app must join."""

    def __init__(
        self,
        config: VigilConfig,
        data_path: Optional[Path] = None,
        source_factory: Optional[Callable[[object], FrameSource]] = None,
        backend=None,
        bus: Optional[EventBus] = None,
        gallery: Optional[Gallery] = None,
        toast_callback: Optional[Callable[[str, str], None]] = None,
        clock: Callable[[], float] = time.monotonic,
        config_path: Optional[Path] = None,
    ) -> None:
        self.config = config
        self.config_path = Path(config_path) if config_path is not None else None
        self.data_path = Path(data_path) if data_path is not None else data_dir(config)
        private_dir(self.data_path)
        self._clock = clock
        self._started = False
        self._shutdown_done = False
        self.web = None
        self._web_signature = None
        self._web_timer = None

        self.secrets = SecretStore(self.data_path)
        try:
            resolved = resolve_camera_sources(config, self.secrets)
            if resolved:
                log.info(
                    "camera secrets loaded",
                    extra={"event": "secrets.loaded", "detail": resolved},
                )
            missing_channel = clear_unresolved_channel_secrets(config)
            if missing_channel:
                log.error(
                    "notification channel secrets are missing and will be disabled: %s"
                    % ", ".join(missing_channel),
                    extra={"event": "secrets.missing_channel"},
                )
        except Exception:
            log.exception("camera secrets could not be read")

        self.database = Database(db_path(config, self.data_path)).create()
        self.reader = Reader(self.database.path)
        self.auth_store = AuthStore(self.database.engine, secret_store=self.secrets)
        self.audit_store = AuditStore(self.database.engine)
        self.cluster_store = ClusterStore(self.database.engine)
        self.roles = RoleStore(self.database.engine)
        self.bus = bus if bus is not None else EventBus()
        self.db_writer = DBWriterThread(
            self.bus,
            self.database.path,
            retention_days=config.storage.event_retention_days,
        )

        self._seed_cameras()

        people = self.reader.people()
        self.names: Dict[int, str] = {}
        self.people_meta: Dict[int, dict] = {}
        self._sync_people_state(people)
        cipher = None
        if config.privacy.encrypt_embeddings:
            try:
                cipher = EmbeddingCipher(self.secrets)
            except Exception:
                log.exception(
                    "embedding encryption could not be initialized",
                    extra={"event": "privacy.embedding_cipher_failed"},
                )
        self.embeddings = EmbeddingStore(self.database.engine, cipher=cipher)
        self.cluster_store.cipher = cipher
        self.people_store = PeopleStore(self.database.engine)

        self._injected_backend = backend is not None
        self._backend_signature = _backend_signature(config, self.data_path)
        if backend is not None:
            self.backend = backend
        else:
            self.backend = create_backend(
                config.face,
                models_for(config, self.data_path),
                device=config.inference.device,
            )
        self.status = self.backend.status
        if gallery is not None:
            self.gallery = gallery
        else:
            self.gallery = Gallery(
                self.embeddings.gallery(self.model_id),
                thresholds=self._gallery_thresholds(people),
            )
        log.info(
            "face backend selected: %s model=%s cuda=%s cudnn=%s %s"
            % (
                self.status.detector,
                getattr(self.status, "model", ""),
                self.status.cuda,
                getattr(self.status, "cudnn", False),
                self.status.reason,
            ),
            extra={"event": "face.backend"},
        )

        self.snapshots = SnapshotStore(
            snapshots_dir(config, self.data_path),
            jpeg_quality=config.storage.snapshot_jpeg_quality,
        )
        self.manager = CameraManager(
            config,
            bus=self.bus,
            source_factory=source_factory,
            on_camera_reset=self._reset_camera_state,
        )
        self.overlays = OverlayStore()
        grouper = StrangerGrouper(
            config.face.unknown_merge_window_s,
            config.face.unknown_merge_threshold,
        )
        try:
            grouper.seed_next_id(self.reader.max_unknown_cluster_id() + 1)
        except Exception:
            log.exception("could not seed unknown cluster ids")
        self.object_detector = _make_object_detector(config, self.data_path)
        self._detection_signature = _detection_signature(config, self.data_path)
        self.liveness_checker = _make_liveness_checker(config, self.data_path)
        self._liveness_signature = _liveness_signature(config, self.data_path)
        self.inference = InferenceWorker(
            queue=self.manager.inference_queue,
            config=config,
            backend=self.backend,
            gallery=self.gallery,
            grouper=grouper,
            bus=self.bus,
            snapshot_store=self.snapshots,
            overlays=self.overlays,
            cameras=config.cameras,
            names=self.names,
            clock=clock,
            object_detector=self.object_detector,
            rule_engine=RuleEngine(config),
            liveness_checker=self.liveness_checker,
            cipher=cipher,
        )
        link_base = ""
        if config.api.enabled:
            scheme = "https" if config.api.tls_cert else "http"
            link_base = "%s://%s" % (scheme, config.api.listen)
        self.notifier = Notifier(
            bus=self.bus,
            config=config.notify,
            toast_callback=toast_callback,
            names=self.names,
            people_meta=self.people_meta,
            channels=config.notifications.channels,
            rules=config.rules,
            link_base=link_base,
        )
        self.recording_store = RecordingStore(self.database.engine)
        self.recordings = RecordingManager(
            config,
            self.data_path,
            store=self.recording_store,
            bus=self.bus,
        )
        self._recording_signature = _recording_signature(config, self.data_path)
        self.storage_manager = StorageManager(
            self.recording_store,
            recordings_dir(config, self.data_path),
            config,
            bus=self.bus,
        )
        redaction_factory = None
        if not self._injected_backend:
            redaction_factory = lambda: create_backend(
                self.config.face,
                models_for(self.config, self.data_path),
                device=self.config.inference.device,
            )
        self.clips = ClipService(
            self.recording_store,
            recordings_dir(config, self.data_path),
            ffmpeg_bin=config.record.ffmpeg_bin or None,
            blur_backend=self.backend,
            blur_backend_factory=redaction_factory,
        )
        self.restream = Go2RtcManager(config, self.data_path)
        self._restream_signature = _restream_signature(config, self.data_path)
        self.backup_scheduler = BackupScheduler(config, self.data_path)
        self._manager_signature = self.manager.runtime_signature()

    # -- lifecycle -----------------------------------------------------

    @property
    def model_id(self) -> str:
        """Embedding model id of the active backend."""
        return str(getattr(self.backend, "model_id", MODEL_ID) or MODEL_ID)

    def backend_will_rebuild(self) -> bool:
        """True when applying the current config would reload the backend."""
        if self._injected_backend:
            return False
        return _backend_signature(self.config, self.data_path) != self._backend_signature

    def reload_config(self, path: Path) -> dict:
        """Read the TOML file again and apply it to the shared config object.

        Sections are replaced wholesale so interdependent validation happens
        once, on the freshly loaded model, not field by field.
        """
        from ..config.loader import ConfigError, load_config

        fresh = load_config(Path(path))
        try:
            resolve_camera_sources(fresh, self.secrets)
        except Exception as err:
            log.exception("camera secrets could not be read on reload")
            raise ConfigError("camera secrets could not be read: %s" % err) from err
        missing_channel = unresolved_channel_secrets(fresh)
        if missing_channel:
            raise ConfigError(
                "no stored notification secret for: %s"
                % ", ".join(missing_channel)
            )
        missing = [
            camera.id for camera in fresh.cameras if camera.source == "vault"
        ]
        if missing:
            raise ConfigError(
                "no stored secret for camera(s): %s" % ", ".join(missing)
            )
        for name in (
            "app",
            "api",
            "auth",
            "inference",
            "face",
            "motion",
            "display",
            "notify",
            "capture",
            "storage",
            "record",
            "hardware",
            "detection",
            "notifications",
            "privacy",
            "liveness",
            "restream",
            "backup",
        ):
            setattr(self.config, name, getattr(fresh, name))
        self.config.include = fresh.include
        self.config.cameras = fresh.cameras
        self.config.profiles = fresh.profiles
        self.config.schedules = fresh.schedules
        self.config.schedule = fresh.schedule
        self.config.rules = fresh.rules
        # Section objects were replaced, so existing supervisors and motion
        # workers hold stale references. Force one rebuild.
        self._manager_signature = None
        return self.apply_config()

    def apply_config(self) -> dict:
        """Push live edits from the shared config into the running workers.

        Called by the GUI after a save. It rebuilds only what the changed
        values require, so editing a face threshold does not interrupt capture.
        """
        summary = {
            "cameras": len(self.manager.camera_ids),
            "cameras_rebuilt": False,
            "backend_rebuilt": False,
        }

        old_camera_ids = set(self.manager.camera_ids)
        signature = self.manager.runtime_signature()
        if signature != self._manager_signature:
            def reset_tracklets() -> None:
                for camera_id in sorted(
                    old_camera_ids | set(self.manager.camera_ids)
                ):
                    self.inference.request_camera_reset(camera_id)

            self.manager.reconfigure(self.config, before_start=reset_tracklets)
            self._manager_signature = self.manager.runtime_signature()
            self.overlays.clear()
            summary["cameras"] = len(self.manager.camera_ids)
            summary["cameras_rebuilt"] = True
        else:
            self.manager.inference_queue.resize(self.config.inference.queue_size)
            self.manager.apply_inference_config(self.config.inference)

        if not self._injected_backend:
            signature = _backend_signature(self.config, self.data_path)
            if signature != self._backend_signature:
                old_backend = self.backend
                new_backend = create_backend(
                    self.config.face,
                    models_for(self.config, self.data_path),
                    device=self.config.inference.device,
                )
                new_model_id = str(
                    getattr(new_backend, "model_id", MODEL_ID) or MODEL_ID
                )
                rows = self.reader.people()
                vectors = self.embeddings.gallery(new_model_id)
                thresholds = self._gallery_thresholds(rows)
                self._backend_signature = signature
                self.inference.activate_backend(
                    new_backend,
                    vectors,
                    thresholds=thresholds,
                    config=self.config,
                )
                self.backend = new_backend
                self.status = new_backend.status
                if hasattr(self, "clips"):
                    self.clips.blur_backend = new_backend
                    self.clips.close()
                self._sync_people_state(rows)
                close = getattr(old_backend, "close", None)
                if callable(close):
                    try:
                        close()
                    except Exception:
                        log.exception("old face backend close failed")
                summary["backend_rebuilt"] = True

        detection_signature = _detection_signature(self.config, self.data_path)
        if detection_signature != self._detection_signature:
            self.object_detector = _make_object_detector(self.config, self.data_path)
            self.inference.set_object_detector(self.object_detector)
            self._detection_signature = detection_signature
        liveness_signature = _liveness_signature(self.config, self.data_path)
        if liveness_signature != self._liveness_signature:
            self.liveness_checker = _make_liveness_checker(self.config, self.data_path)
            self.inference.set_liveness_checker(self.liveness_checker)
            self._liveness_signature = liveness_signature
        self.inference.reconfigure(self.config)
        self.notifier.set_config(self.config.notify)
        self.notifier.set_channels(
            self.config.notifications.channels,
            self.config.rules,
        )
        self.notifier.set_link_base(
            ("%s://%s" % ("https" if self.config.api.tls_cert else "http", self.config.api.listen))
            if self.config.api.enabled
            else ""
        )
        self.snapshots.jpeg_quality = int(self.config.storage.snapshot_jpeg_quality)
        self.db_writer.set_retention_days(self.config.storage.event_retention_days)
        root = recordings_dir(self.config, self.data_path)
        recording_signature = _recording_signature(self.config, self.data_path)
        if recording_signature != self._recording_signature:
            self.recordings.reconfigure(self.config)
            self._recording_signature = recording_signature
        else:
            self.recordings.config = self.config
        self.storage_manager.reconfigure(self.config, root=root)
        self.clips.root = root
        self.clips._ffmpeg_bin = self.config.record.ffmpeg_bin or None
        restream_signature = _restream_signature(self.config, self.data_path)
        if restream_signature != self._restream_signature:
            self.restream.reconfigure(self.config)
            self._restream_signature = restream_signature
        self.backup_scheduler.reconfigure(self.config)
        if (
            self._started
            and self.config.backup.enabled
            and not self.backup_scheduler.is_alive()
        ):
            self.backup_scheduler.start()
        # A live config edit can enable recording after startup. StorageManager
        # threads cannot restart, so only start it when it has never run.
        if (
            self._started
            and self.config.record.enabled
            and self.storage_manager.ident is None
        ):
            self.storage_manager.start()
        web_signature = self._api_signature()
        if (
            self._started
            and (web_signature != self._web_signature or (self.config.api.enabled and self.web is None))
        ):
            self._schedule_web_reconfigure()
        logging.getLogger("vigil").setLevel(
            getattr(logging, str(self.config.app.log_level).upper(), logging.INFO)
        )
        try:
            prune_old_logs(
                log_dir(self.config, self.data_path),
                self.config.storage.log_retention_days,
            )
        except Exception:
            log.exception("log retention prune failed")
        return summary

    def start(self) -> "AppContext":
        if self._started:
            return self
        self._started = True
        try:
            self.db_writer.start()
            self.notifier.start()
            self.inference.start()
            self.manager.start_all()
            self.recordings.start()
            if self.config.record.enabled:
                self.storage_manager.start()
            if self.config.restream.enabled:
                self.restream.start()
            if self.config.backup.enabled:
                self.backup_scheduler.start()
            self._start_web()
        except Exception:
            log.exception("startup failed", extra={"event": "app.start_failed"})
            self.shutdown()
            raise
        return self

    def shutdown(self, timeout: float = 5.0) -> None:
        if self._shutdown_done:
            return
        self._shutdown_done = True
        deadline = time.monotonic() + float(timeout)

        def left() -> float:
            return max(0.05, deadline - time.monotonic())

        steps = [
            ("web", self._stop_web),
            ("restream", self.restream.stop),
            ("backup", self.backup_scheduler.stop),
            ("camera", self.manager.stop_all),
            ("inference", self.inference.stop),
            ("notifier", self.notifier.stop),
            ("recordings", self.recordings.stop),
            ("storage", self.storage_manager.stop),
            ("clips", lambda _timeout: self.clips.close()),
            ("database", self.db_writer.stop),
        ]
        for name, stop in steps:
            try:
                stop(left())
            except Exception:
                log.exception(
                    "shutdown step failed",
                    extra={"event": "app.shutdown_failed", "detail": name},
                )

        self.bus.close()
        self.overlays.clear()
        close_backend = getattr(self.backend, "close", None)
        if callable(close_backend):
            try:
                close_backend()
            except Exception:
                log.exception("face backend close failed")
        self.reader.close()
        self.database.close()

    def _api_signature(self):
        return (
            bool(self.config.api.enabled),
            str(self.config.api.listen),
            str(self.config.api.tls_cert),
            str(self.config.api.tls_key),
        )

    def _start_web(self) -> None:
        if not self.config.api.enabled:
            self.web = None
            self._web_signature = self._api_signature()
            return
        from ..web import WebServer

        try:
            server = WebServer(
                self,
                self.config,
                config_path=self.config_path,
            )
            server.start()
            self.web = server
            self._web_signature = self._api_signature()
            log.info(
                "web server listening",
                extra={"event": "web.started", "detail": {"url": server.url}},
            )
        except Exception:
            self.web = None
            self._web_signature = None
            log.exception("web server failed to start", extra={"event": "web.start_failed"})

    def _stop_web(self, timeout: float = 5.0) -> None:
        if self._web_timer is not None:
            try:
                self._web_timer.cancel()
            except Exception:
                pass
            self._web_timer = None
        server = self.web
        self.web = None
        if server is not None:
            try:
                server.stop(timeout=timeout)
            except Exception:
                log.exception("web server stop failed")

    def _reconfigure_web(self) -> None:
        self._stop_web()
        if self._started and not self._shutdown_done and self.config.api.enabled:
            self._start_web()

    def _schedule_web_reconfigure(self) -> None:
        if self._web_timer is not None:
            return
        timer = threading.Timer(0.25, self._reconfigure_web)
        timer.daemon = True
        self._web_timer = timer
        timer.start()

    def web_url(self) -> Optional[str]:
        return self.web.url if self.web is not None else None

    def set_toast_callback(
        self, callback: Optional[Callable[[str, str], None]]
    ) -> None:
        self.notifier.set_toast_callback(callback)

    def rebuild_gallery(self) -> int:
        rows = self.reader.people()
        vectors = self.embeddings.gallery(self.model_id)
        self.gallery.replace(vectors, thresholds=self._gallery_thresholds(rows))
        self._sync_people_state(rows)
        return len(vectors)

    def refresh_people_state(self) -> int:
        """Reload names, metadata, and role flags after a people/role edit."""
        rows = self.reader.people()
        self._sync_people_state(rows)
        return len(rows)

    def _role_info(self, role, role_map: Optional[Dict[str, dict]] = None) -> dict:
        value = str(role or "resident").strip().lower() or "resident"
        if role_map is not None:
            found = role_map.get(value)
        else:
            found = self.roles.get(value)
        if found is not None:
            return found
        return {
            "slug": value,
            "label": "Blocked" if value == "blocked" else value,
            "alert": value == "blocked",
            "builtin": False,
        }

    def _person_meta(self, row, role_map: Optional[Dict[str, dict]] = None) -> dict:
        role = self._role_info(row.get("role"), role_map)
        return {
            "id": int(row["id"]),
            "name": row.get("name") or "",
            "alias": row.get("alias"),
            "role": role["slug"],
            "role_label": role["label"],
            "role_alert": bool(role["alert"]),
            "enabled": bool(row.get("enabled", 1)),
            "notify_enabled": bool(row.get("notify_enabled", 1)),
            "watchlist": bool(row.get("watchlist", 0)),
            "threshold_override": row.get("threshold_override"),
            "avatar_path": row.get("avatar_path"),
        }

    def _sync_people_state(self, rows) -> None:
        names: Dict[int, str] = {}
        meta: Dict[int, dict] = {}
        try:
            role_map = {
                str(item["slug"]): item for item in self.roles.list()
            }
        except Exception:
            role_map = None
        for row in rows:
            person_id = int(row["id"])
            names[person_id] = row.get("name") or ""
            meta[person_id] = self._person_meta(row, role_map)
        # Mutate in place: inference and notifier share these dictionaries.
        self.names.clear()
        self.names.update(names)
        self.people_meta.clear()
        self.people_meta.update(meta)

    @staticmethod
    def _gallery_thresholds(rows) -> Dict[int, float]:
        thresholds: Dict[int, float] = {}
        for row in rows:
            if not row.get("enabled", 1):
                continue
            value = row.get("threshold_override")
            if value is not None:
                thresholds[int(row["id"])] = float(value)
        return thresholds

    def _reset_camera_state(self, camera_id: str) -> None:
        """Close this camera's tracklets after a reconnect."""
        inference = getattr(self, "inference", None)
        if inference is not None:
            inference.request_camera_reset(camera_id)

    def forget_camera_secret(self, camera_id: str) -> None:
        try:
            self.secrets.delete(camera_id)
        except Exception:
            log.exception("camera secret could not be removed")

    def remember_person(
        self, person_id: int, name: Optional[str], meta: Optional[dict] = None
    ) -> None:
        """Keep the shared name and metadata maps in step with people edits."""
        pid = int(person_id)
        if name is None:
            self.names.pop(pid, None)
            self.people_meta.pop(pid, None)
            return
        self.names[pid] = name
        if meta is None:
            entry = self.people_meta.setdefault(
                pid,
                {
                    "id": pid,
                    "name": name,
                    "alias": None,
                    "role": "resident",
                    "enabled": True,
                    "notify_enabled": True,
                    "watchlist": False,
                    "threshold_override": None,
                    "avatar_path": None,
                },
            )
            entry["name"] = name
        else:
            entry = dict(meta)
            entry["id"] = pid
            entry["name"] = name
            self.people_meta[pid] = entry
        role = self._role_info(entry.get("role"))
        entry["role"] = role["slug"]
        entry["role_label"] = role["label"]
        entry["role_alert"] = bool(role["alert"])

    def _read_photo(self, path: Path) -> Tuple[np.ndarray, bytes]:
        source = Path(path)
        try:
            if not source.is_file():
                raise ValueError("That file could not be read as an image.")
            if source.stat().st_size > MAX_PHOTO_BYTES:
                raise ValueError("Photo file is too large.")
            payload = source.read_bytes()
        except OSError as err:
            raise ValueError(
                "That file could not be read as an image: %s" % err
            ) from err
        if len(payload) > MAX_PHOTO_BYTES:
            raise ValueError("Photo file is too large.")
        image = cv2.imdecode(
            np.frombuffer(payload, dtype=np.uint8), cv2.IMREAD_COLOR
        )
        if image is None:
            raise ValueError("That file could not be read as an image.")
        height, width = image.shape[:2]
        if (
            max(width, height) > MAX_PHOTO_SIDE
            or width * height > MAX_PHOTO_PIXELS
        ):
            raise ValueError(
                "Photo dimensions are too large (%dx%d)." % (width, height)
            )
        return image, payload

    def _save_person_avatar(self, person_id: int, image, rect) -> Optional[Path]:
        """Crop the largest face into the person's square avatar on disk."""
        temporary = None
        try:
            crop = crop_face(image, rect, size=192)
            if crop is None:
                return None
            directory = people_dir(self.config, self.data_path)
            private_dir(directory)
            target = directory / ("avatar-person-%d.jpg" % int(person_id))
            ok, encoded = cv2.imencode(
                ".jpg", crop, [int(cv2.IMWRITE_JPEG_QUALITY), 90]
            )
            if not ok:
                return None
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=target.name + ".", suffix=".tmp", dir=str(directory)
            )
            temporary = Path(temporary_name)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(encoded.tobytes())
                handle.flush()
                os.fsync(handle.fileno())
            private_file(temporary, 0o600)
            temporary.replace(target)
            temporary = None
            self.people_store.set_avatar(person_id, str(target))
            entry = self.people_meta.get(int(person_id))
            if entry is not None:
                entry["avatar_path"] = str(target)
            return target
        except Exception:
            log.exception(
                "avatar save failed",
                extra={"event": "people.avatar_failed", "person_id": person_id},
            )
            return None
        finally:
            if temporary is not None:
                try:
                    temporary.unlink()
                except OSError:
                    pass

    def delete_person(self, person_id: int) -> None:
        """Delete a person, their biometric photos/avatar, and cached metadata."""
        pid = int(person_id)
        directory = people_dir(self.config, self.data_path)
        paths = []
        person = self.reader.person(pid)
        if person and person.get("avatar_path"):
            paths.append(person["avatar_path"])
        for row in self.people_store.images(pid):
            if row.get("path"):
                paths.append(row["path"])
        try:
            resolved_dir = directory.resolve()
        except OSError as err:
            raise RuntimeError(
                "could not resolve the people directory: %s" % err
            ) from err
        targets = []
        for raw in paths:
            target = Path(str(raw))
            try:
                if target.parent.resolve() != resolved_dir:
                    continue
            except OSError:
                continue
            if target.is_symlink() or target.is_file():
                targets.append(target)
        failures = []
        for target in targets:
            try:
                if target.is_symlink() or target.is_file():
                    target.unlink()
            except OSError as err:
                failures.append("%s: %s" % (target, err))
        if failures:
            raise RuntimeError(
                "could not remove stored person file(s): %s"
                % "; ".join(failures)
            )
        self.people_store.delete(pid)
        self.names.pop(pid, None)
        self.people_meta.pop(pid, None)
        self.gallery.remove_person(pid)

    def delete_person_data(
        self,
        person_id: int,
        *,
        delete_events: bool = False,
        delete_snapshots: bool = False,
    ) -> dict:
        """Delete a person and optionally their events/snapshots (DSR)."""
        pid = int(person_id)
        snapshot_paths = []
        deleted_events = 0
        if delete_events:
            from sqlalchemy import delete, select, update

            from ..storage.schema import event as event_table
            from ..storage.schema import snapshot as snapshot_table

            engine = self.database.engine
            with engine.begin() as conn:
                snapshot_ids = [
                    int(row[0])
                    for row in conn.execute(
                        select(event_table.c.snapshot_id).where(
                            event_table.c.person_id == pid,
                            event_table.c.snapshot_id.is_not(None),
                        )
                    ).all()
                ]
                result = conn.execute(
                    delete(event_table).where(event_table.c.person_id == pid)
                )
                deleted_events = int(result.rowcount or 0)
                conn.execute(
                    update(event_table)
                    .where(event_table.c.person_id == pid)
                    .values(person_id=None)
                )
                if delete_snapshots and snapshot_ids:
                    remaining = {
                        int(row[0])
                        for row in conn.execute(
                            select(event_table.c.snapshot_id).where(
                                event_table.c.snapshot_id.in_(snapshot_ids)
                            )
                        ).all()
                    }
                    removable = [sid for sid in snapshot_ids if sid not in remaining]
                    if removable:
                        snapshot_paths = [
                            str(row[0])
                            for row in conn.execute(
                                select(snapshot_table.c.path).where(
                                    snapshot_table.c.id.in_(removable)
                                )
                            ).all()
                        ]
                        conn.execute(
                            delete(snapshot_table).where(
                                snapshot_table.c.id.in_(removable)
                            )
                        )
        self.delete_person(pid)
        self.rebuild_gallery()
        snap_root = snapshots_dir(self.config, self.data_path)
        for raw in snapshot_paths:
            try:
                path = Path(str(raw))
                root = snap_root.resolve()
                resolved = path.resolve()
                resolved.relative_to(root)
                if resolved.is_file():
                    resolved.unlink()
            except (OSError, ValueError):
                continue
        return {
            "id": pid,
            "deleted": True,
            "deleted_events": deleted_events,
            "snapshot_paths": snapshot_paths,
        }

    def add_person_photo(self, person_id: int, path: Path) -> Tuple[bool, str]:
        """Store a face photo even when the models are not installed yet.

        The photo is the durable asset. The embedding is derived data, so a
        later ``rebuild_embeddings`` can fill it in without asking the operator
        to import the photo again.
        """
        try:
            image, payload = self._read_photo(Path(path))
        except ValueError as err:
            return False, str(err)

        can_embed = bool(getattr(self.backend, "can_embed", False))
        status = getattr(self.backend, "status", None)
        backend_ready = self.backend is not None and bool(
            getattr(status, "available", True)
        )
        rects = []
        detection_error = None
        if backend_ready:
            try:
                rects = detect_faces(self.backend, image)
            except Exception as err:
                detection_error = err
        largest = max(rects, key=lambda rect: int(rect[2]) * int(rect[3])) if rects else None

        vector = None
        if can_embed:
            if detection_error is not None:
                return False, "Face detection failed: %s" % detection_error
            if largest is None:
                return False, "No face was found in that photo."
            try:
                vector = self.backend.embed(image, largest)
            except Exception as err:
                return False, "The face could not be embedded: %s" % err
            if vector is None:
                return False, "The recognition model returned no embedding."

        digest = hashlib.sha256(payload).hexdigest()
        model_id = self.model_id
        existing = self.people_store.find_image(person_id, digest)
        if existing is not None:
            if (
                vector is not None
                and not self.embeddings.has_image(int(existing["id"]), model_id)
            ):
                self.embeddings.add(person_id, int(existing["id"]), model_id, vector)
                self.rebuild_gallery()
                return True, "That photo was already on file. The embedding was added."
            if largest is not None:
                person = (
                    self.reader.person(person_id)
                    if hasattr(self.reader, "person")
                    else None
                )
                if person is not None and not person.get("avatar_path"):
                    self._save_person_avatar(person_id, image, largest)
            return True, "That photo is already on file for this person."

        directory = people_dir(self.config, self.data_path)
        private_dir(directory)
        suffix = Path(path).suffix.lower()
        if suffix not in ALLOWED_PHOTO_SUFFIXES:
            suffix = ".jpg"
        target = directory / ("person-%d-%s%s" % (person_id, digest[:12], suffix))
        target.write_bytes(payload)
        private_file(target, 0o600)
        quality = float(largest[2] * largest[3]) if largest is not None else 0.0
        image_id = self.people_store.add_image(
            person_id, str(target), digest, quality=quality
        )
        if largest is not None:
            self._save_person_avatar(person_id, image, largest)
        if vector is None:
            return (
                True,
                "Photo saved. Recognition is unavailable, so it will be embedded "
                "when the models are installed and you rebuild embeddings.",
            )
        self.embeddings.add(person_id, image_id, model_id, vector)
        self.rebuild_gallery()
        return True, "Photo added and the gallery was rebuilt."

    def rebuild_embeddings(self) -> dict:
        """Embed every stored photo that has no vector for the current model."""
        result = {
            "embedded": 0,
            "already": 0,
            "failed": 0,
            "people": 0,
            "reason": "",
        }
        if not getattr(self.backend, "can_embed", False):
            result["reason"] = (
                "The recognition model is not available, so no embeddings were added."
            )
            return result

        indexed = self.embeddings.image_ids(self.model_id)
        avatar_missing: Dict[int, bool] = {}
        try:
            for person in self.reader.people():
                avatar_missing[int(person["id"])] = not bool(
                    person.get("avatar_path")
                )
        except Exception:
            pass
        attempted_avatar = set()

        for row in self.people_store.all_images():
            image_id = int(row["id"])
            person_id = int(row["person_id"])
            need_embed = image_id not in indexed
            need_avatar = bool(avatar_missing.get(person_id)) and (
                person_id not in attempted_avatar
            )
            if not need_embed and not need_avatar:
                result["already"] += 1
                continue
            try:
                try:
                    image, _payload = self._read_photo(Path(row["path"]))
                except ValueError:
                    if need_embed:
                        result["failed"] += 1
                    else:
                        result["already"] += 1
                    continue
                rects = detect_faces(self.backend, image)
                largest = (
                    max(rects, key=lambda rect: int(rect[2]) * int(rect[3]))
                    if rects
                    else None
                )
                if need_avatar and largest is not None:
                    self._save_person_avatar(person_id, image, largest)
                    attempted_avatar.add(person_id)
                    avatar_missing[person_id] = False
                if not need_embed:
                    result["already"] += 1
                    continue
                if largest is None:
                    result["failed"] += 1
                    continue
                vector = self.backend.embed(image, largest)
                if vector is None:
                    result["failed"] += 1
                    continue
                self.embeddings.add(person_id, image_id, self.model_id, vector)
                result["embedded"] += 1
            except Exception:
                result["failed"] += 1
                log.exception(
                    "embedding rebuild failed",
                    extra={
                        "event": "people.rebuild_failed",
                        "detail": str(row.get("path", "")),
                    },
                )
        result["people"] = self.rebuild_gallery()
        return result

    def stats(self) -> dict:
        return {
            "inference": self.inference.stats(),
            "notifier": self.notifier.stats(),
            "database": self.db_writer.stats(),
            "cameras": self.manager.stats(),
            "recordings": self.recordings.stats(),
            "storage": self.storage_manager.stats(),
            "restream": self.restream.status(),
            "backup": self.backup_scheduler.status(),
            "web": {
                "enabled": bool(self.config.api.enabled),
                "url": self.web_url(),
                "error": getattr(self.web, "error", None) if self.web is not None else None,
            },
            "threads": [
                {"name": thread.name, "alive": thread.is_alive()}
                for thread in self._threads()
            ],
        }

    def _threads(self) -> List[threading.Thread]:
        threads = [self.db_writer, self.notifier, self.inference]
        threads.extend(getattr(self.manager, "_supervisors", []))
        threads.extend(getattr(self.manager, "_motion_workers", []))
        threads.extend(getattr(self.recordings, "_recorders", []))
        if getattr(self.storage_manager, "ident", None) is not None:
            threads.append(self.storage_manager)
        if self.web is not None:
            threads.append(self.web)
        return threads

    def _seed_cameras(self) -> None:
        now = time.time()
        with self.database.engine.begin() as conn:
            for camera in self.config.cameras:
                conn.execute(
                    sqlite_insert(camera_table)
                    .values(id=camera.id, name=camera.name, created_at=now)
                    .on_conflict_do_nothing(index_elements=["id"])
                )
