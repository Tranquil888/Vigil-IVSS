"""Inference worker: sampled frames in, one event per tracklet out.

The worker owns the tracker and every piece of tracklet state, so no other
thread reads or writes it. Frames arrive through a bounded queue that drops its
oldest item, so a slow inference pass can never slow capture or display down.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from ..config.models import CameraConfig, FaceConfig, VigilConfig
from ..core.records import (
    Decision,
    EventRecord,
    EventType,
    Frame,
    OverlayItem,
    Rect,
)
from ..storage.embeddings import to_blob
from .backend import MODEL_ID
from .thresholds import effective_face_config
from .decisions import (
    ObservationVote,
    TrackletDecision,
    decide_observation,
    decide_tracklet,
)
from .gallery import Gallery
from .objects import ObjectDetection, ObjectTracker, event_label_for, person_gate
from .quality import assess_quality
from .rules import RuleEngine
from .tracker import IouTracker, Track
from .unknowns import StrangerGrouper

log = logging.getLogger(__name__)

_EVENT_TYPES = {
    Decision.KNOWN: EventType.KNOWN_FACE,
    Decision.UNKNOWN: EventType.STRANGER,
    Decision.UNCERTAIN: EventType.UNCERTAIN_FACE,
}


class OverlayStore:
    """Last overlay set per camera, with a deadline. Read from the GUI thread."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: Dict[str, Tuple[List[OverlayItem], float]] = {}

    def put(
        self,
        camera_id: str,
        items: List[OverlayItem],
        ttl: Optional[float] = None,
        now: Optional[float] = None,
    ) -> None:
        ttl = 1.0 if ttl is None else float(ttl)
        now = time.monotonic() if now is None else float(now)
        expires_at = now + ttl
        stamped = []
        for item in items:
            item.expires_at = expires_at
            stamped.append(item)
        with self._lock:
            self._items[camera_id] = (stamped, expires_at)

    def get(self, camera_id: str, now: Optional[float] = None) -> List[OverlayItem]:
        now = time.monotonic() if now is None else float(now)
        with self._lock:
            entry = self._items.get(camera_id)
            if entry is None:
                return []
            items, expires_at = entry
            if now >= expires_at:
                del self._items[camera_id]
                return []
            return list(items)

    def clear(self, camera_id: Optional[str] = None) -> None:
        with self._lock:
            if camera_id is None:
                self._items.clear()
            else:
                self._items.pop(camera_id, None)


@dataclass
class _TrackState:
    camera_id: str
    track_id: int
    started_at: float
    last_wall: float
    first_captured: float
    last_captured: float
    rect: Rect
    observations: int = 0
    votes: List[ObservationVote] = field(default_factory=list)
    best_image: Any = None
    best_weight: float = 0.0
    embedding: Optional[np.ndarray] = None
    model_id: str = ""
    # Set when the backend can detect faces but cannot embed them. Such a
    # tracklet has no gallery evidence, so it is a stranger, not an ambiguous
    # match.
    detection_only: bool = False
    liveness_rejected: bool = False


class InferenceWorker(threading.Thread):
    def __init__(
        self,
        queue=None,
        config: Optional[VigilConfig] = None,
        backend=None,
        gallery: Optional[Gallery] = None,
        grouper: Optional[StrangerGrouper] = None,
        bus=None,
        snapshot_store=None,
        overlays: Optional[OverlayStore] = None,
        cameras: Optional[List[CameraConfig]] = None,
        names: Optional[Dict[int, str]] = None,
        clock=time.monotonic,
        object_detector=None,
        rule_engine: Optional[RuleEngine] = None,
        liveness_checker=None,
        cipher=None,
    ) -> None:
        super().__init__(name="vigil-inference", daemon=True)
        self._queue = queue
        self._config = config or VigilConfig()
        self._backend = backend
        self._object_detector = object_detector
        self._liveness_checker = liveness_checker
        self._cipher = cipher
        self._rule_engine = (
            rule_engine if rule_engine is not None else RuleEngine(self._config)
        )
        self._object_last: Dict[Tuple[str, str], float] = {}
        self._face = effective_face_config(self._config.face, self._model_id())
        self._gallery = gallery or Gallery()
        self._grouper = grouper or StrangerGrouper(
            self._face.unknown_merge_window_s,
            self._face.unknown_merge_threshold,
        )
        self._grouper.configure(
            self._face.unknown_merge_window_s,
            self._face.unknown_merge_threshold,
        )
        self._bus = bus
        self._snapshots = snapshot_store
        self._overlays = overlays or OverlayStore()
        self._cameras = {camera.id: camera for camera in (cameras or [])}
        # Share the map so a rename from the People page reaches live labels.
        self._names = names if names is not None else {}
        self._clock = clock
        self._trackers: Dict[str, IouTracker] = {}
        self._states: Dict[Tuple[str, int], _TrackState] = {}
        self._object_tracker = ObjectTracker(iou_threshold=0.3, max_gap_s=1.0)
        self._object_track_last: Dict[Tuple[str, str, int], float] = {}
        self._stop_event = threading.Event()
        self._finalised = False
        self._lock = threading.Lock()
        self._process_lock = threading.RLock()
        self._reset_lock = threading.Lock()
        self._reset_cameras: List[str] = []
        self._counters = {
            "frames": 0,
            "stale_frames": 0,
            "faces": 0,
            "events": 0,
            "errors": 0,
        }

    # -- public --------------------------------------------------------

    @property
    def overlays(self) -> OverlayStore:
        return self._overlays

    def process(self, frame: Frame) -> List[EventRecord]:
        """Handle one sampled frame. Returns the events this frame closed."""
        with self._process_lock:
            return self._process(frame)

    def _process(self, frame: Frame) -> List[EventRecord]:
        self._counters["frames"] += 1
        if frame.image is None:
            return []
        face_cfg = self._face_config_for(frame.camera_id, frame.wall_time)
        tracker = self._tracker(frame.camera_id, face_cfg)
        now = float(frame.captured_at)

        # Close stale tracklets before matching, so a long gap can never be
        # bridged by a detection that happens to sit on the same rectangle.
        events: List[EventRecord] = []
        for track in tracker.close_stale(now):
            state = self._states.pop((frame.camera_id, track.id), None)
            if state is not None:
                self._finalise(state, events)

        detection_config = self._detection_config_for(frame.camera_id)
        objects: List[ObjectDetection] = []
        if (
            detection_config is not None
            and detection_config.enabled
            and self._object_detector is not None
            and getattr(self._object_detector, "available", False)
        ):
            try:
                objects = list(self._object_detector.detect(frame.image) or [])
            except Exception:
                self._counters["errors"] += 1
                log.exception(
                    "object detection failed",
                    extra={"event": "objects.detect_failed"},
                )
                objects = []
        events.extend(self._object_events(frame, objects, detection_config))

        detections = self._detect(
            frame, objects, detection_config, face_cfg
        )
        self._counters["faces"] += len(detections)
        tracks = tracker.update(detections, now)

        items: List[OverlayItem] = []
        for obj in objects:
            items.append(
                OverlayItem(
                    camera_id=frame.camera_id,
                    rect=obj.rect,
                    label=obj.label,
                    kind=event_label_for(obj.label),
                    expires_at=0.0,
                )
            )
        track_states = [
            (track, self._state_for(frame, track)) for track in tracks
        ]
        votes = self._observe_many(frame, track_states, face_cfg)
        faces_for_rules = []
        for (track, state), vote in zip(track_states, votes):
            label, kind = self._label(vote, state)
            if vote is not None:
                face_kinds = {
                    Decision.KNOWN: ("known_face", "known"),
                    Decision.UNKNOWN: ("stranger", "unknown"),
                    Decision.UNCERTAIN: ("uncertain_face", "uncertain"),
                }.get(vote.decision, ())
                if face_kinds:
                    faces_for_rules.append(
                        {
                            "kind": face_kinds[0],
                            "aliases": list(face_kinds),
                            "rect": track.rect,
                            "score": vote.distance,
                        }
                    )
            items.append(
                OverlayItem(
                    camera_id=frame.camera_id,
                    rect=track.rect,
                    label=label,
                    kind=kind,
                    expires_at=0.0,
                )
            )
        events.extend(self._rule_events(frame, objects, detection_config, faces_for_rules))

        self._overlays.put(
            frame.camera_id,
            items,
            ttl=self._config.display.overlay_ttl_s,
            now=now,
        )
        self._publish(events)
        return events

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        if self._queue is not None:
            self._queue.close()
        if self.is_alive() and threading.current_thread() is not self:
            self.join(timeout)
        self._drain_camera_resets()
        self._finalise_all()

    def set_backend(self, backend) -> None:
        with self._process_lock:
            old_model = self._model_id()
            self._backend = backend
            self._config_face_refresh(old_model)

    def activate_backend(
        self,
        backend,
        vectors: Dict[int, np.ndarray],
        thresholds: Optional[Dict[int, float]] = None,
        config: Optional[VigilConfig] = None,
    ) -> int:
        """Atomically switch backend, gallery and thresholds on the worker.

        Open tracklets are finalized under the old backend/model first, then
        the worker state is cleared before any frame can use the new model.
        The caller closes the old backend after this returns.
        """
        with self._process_lock:
            events: List[EventRecord] = []
            for state in list(self._states.values()):
                self._finalise(state, events)
            self._states.clear()
            for tracker in self._trackers.values():
                tracker.close_all()
            self._trackers.clear()
            self._grouper.clear()
            self._object_last.clear()
            if hasattr(self._rule_engine, "reset"):
                self._rule_engine.reset()
            if config is not None:
                self._config = config
            self._backend = backend
            self._face = effective_face_config(self._config.face, self._model_id())
            self._gallery.replace(vectors or {}, thresholds=thresholds)
            self._grouper.configure(
                self._face.unknown_merge_window_s,
                self._face.unknown_merge_threshold,
            )
            self._publish(events)
            return len(events)

    def _config_face_refresh(self, old_model: Optional[str] = None) -> None:
        self._face = effective_face_config(self._config.face, self._model_id())
        self._grouper.configure(
            self._face.unknown_merge_window_s,
            self._face.unknown_merge_threshold,
        )
        if old_model is not None and old_model != self._model_id():
            self._grouper.clear()

    def clear_grouper(self) -> None:
        with self._process_lock:
            self._grouper.clear()

    def _model_id(self) -> str:
        return str(getattr(self._backend, "model_id", MODEL_ID) or MODEL_ID)

    def request_camera_reset(self, camera_id: str) -> None:
        """Close this camera's tracklets on the worker thread.

        A reconnect means the old frames are gone, so a track that happens to
        land on the same pixels afterwards must not inherit the old votes.
        """
        with self._reset_lock:
            if camera_id not in self._reset_cameras:
                self._reset_cameras.append(camera_id)

    def _drain_camera_resets(self) -> None:
        with self._process_lock:
            with self._reset_lock:
                pending = list(self._reset_cameras)
                self._reset_cameras = []
            if not pending:
                return
            events: List[EventRecord] = []
            for camera_id in pending:
                for key in [key for key in self._states if key[0] == camera_id]:
                    state = self._states.pop(key)
                    self._finalise(state, events)
                if camera_id in self._trackers:
                    # Dropping the tracker also drops its id counter, so the next
                    # tracklet starts fresh instead of reusing an old id.
                    self._trackers.pop(camera_id, None)
                    log.debug(
                        "tracklets closed after reconnect",
                        extra={"event": "inference.reset", "camera_id": camera_id},
                    )
                for key in [key for key in self._object_last if key[0] == camera_id]:
                    self._object_last.pop(key, None)
                if hasattr(self._rule_engine, "reset"):
                    self._rule_engine.reset(camera_id)
            self._publish(events)

    def reconfigure(self, config: VigilConfig) -> None:
        """Adopt live config edits. Existing tracklets keep their state."""
        with self._process_lock:
            self._config = config
            self._face = effective_face_config(config.face, self._model_id())
            self._cameras = {camera.id: camera for camera in config.cameras}
            # Keep the live clusters. Replacing the grouper would restart its id
            # counter and collide with cluster rows already in the database.
            self._grouper.configure(
                self._face.unknown_merge_window_s,
                self._face.unknown_merge_threshold,
            )
            for tracker in self._trackers.values():
                tracker.iou_threshold = float(self._face.track_iou)
                tracker.max_gap_s = float(self._face.track_max_gap_s)
            if hasattr(self._rule_engine, "reconfigure"):
                self._rule_engine.reconfigure(config)

    def stats(self) -> dict:
        stats = dict(self._counters)
        stats["tracks_active"] = len(self._states)
        stats["queued"] = self._queue.qsize() if self._queue is not None else 0
        stats["dropped"] = (
            getattr(self._queue, "dropped", 0) if self._queue is not None else 0
        )
        stats["backend"] = getattr(
            getattr(self._backend, "status", None), "detector", "none"
        )
        return stats

    def run(self) -> None:
        while True:
            frame = self._queue.get(timeout=0.2) if self._queue is not None else None
            if frame is None:
                # After a stop request, drain whatever is already queued before
                # finalising, so a shutdown does not silently drop a tracklet.
                if self._stop_event.is_set() or self._queue is None:
                    break
                continue
            # A reconnect request must land before the next frame is matched.
            self._drain_camera_resets()
            age = self._clock() - frame.captured_at
            if age > self._config.inference.max_frame_age_s:
                self._counters["stale_frames"] += 1
                continue
            try:
                self.process(frame)
            except Exception:
                self._counters["errors"] += 1
                log.exception("inference failed", extra={"event": "inference.failed"})
        self._drain_camera_resets()
        self._finalise_all()

    # -- internals -----------------------------------------------------

    def _face_config_for(self, camera_id: str, when: Optional[float] = None):
        try:
            camera = self._config.camera(camera_id)
            return self._config.face_for(camera, when)
        except Exception:
            return self._face

    def _tracker(self, camera_id: str, face_cfg=None) -> IouTracker:
        cfg = face_cfg or self._face
        tracker = self._trackers.get(camera_id)
        if tracker is None:
            tracker = IouTracker(
                iou_threshold=cfg.track_iou,
                max_gap_s=cfg.track_max_gap_s,
            )
            self._trackers[camera_id] = tracker
        else:
            tracker.iou_threshold = float(cfg.track_iou)
            tracker.max_gap_s = float(cfg.track_max_gap_s)
        return tracker

    def _detection_config_for(self, camera_id: str):
        try:
            camera = self._config.camera(camera_id)
        except Exception:
            return self._config.detection
        try:
            return self._config.detection_for(camera)
        except Exception:
            return self._config.detection

    def _object_events(
        self, frame: Frame, objects: List[ObjectDetection], detection_config
    ) -> List[EventRecord]:
        if not detection_config or not detection_config.enabled or not objects:
            return []
        wall = float(frame.wall_time)
        cooldown = float(getattr(detection_config, "event_cooldown_s", 5.0))
        self._object_tracker.iou_threshold = float(
            getattr(self._face, "track_iou", 0.3)
        )
        self._object_tracker.max_gap_s = max(
            1.0, float(getattr(self._face, "track_max_gap_s", 1.0))
        )
        self._object_tracker.close_stale(frame.camera_id, wall)
        tracks = self._object_tracker.update(frame.camera_id, objects, wall)
        grouped: Dict[str, List[Tuple[ObjectDetection, Any]]] = {}
        for obj, track in zip(objects, tracks):
            grouped.setdefault(event_label_for(obj.label), []).append((obj, track))
        events: List[EventRecord] = []
        stale_cutoff = wall - max(1.0, float(cooldown) * 4.0)
        if len(self._object_track_last) > 4096:
            self._object_track_last = {
                key: value
                for key, value in self._object_track_last.items()
                if value >= stale_cutoff
            }
        for event_type, found in grouped.items():
            active = []
            for obj, track in found:
                key = (frame.camera_id, event_type, int(track.id))
                last = self._object_track_last.get(key)
                if last is not None and wall - last < cooldown:
                    continue
                active.append((obj, track))
            if not active:
                continue
            for _obj, track in active:
                self._object_track_last[
                    (frame.camera_id, event_type, int(track.id))
                ] = wall
            best_obj, best_track = max(active, key=lambda pair: pair[0].score)
            events.append(
                EventRecord(
                    camera_id=frame.camera_id,
                    type=event_type,
                    ts_start=wall,
                    ts_end=wall,
                    score=float(best_obj.score),
                    detail={
                        "label": best_obj.label,
                        "count": len(active),
                        "object_track_id": int(best_track.id),
                        "track_first_seen": float(best_track.first_seen),
                        "track_last_seen": float(best_track.last_seen),
                        "track_new": bool(best_track.observations == 1),
                        "objects": [
                            {
                                "label": item.label,
                                "score": round(float(item.score), 3),
                                "rect": list(item.rect),
                                "object_track_id": int(track.id),
                                "first_seen": float(track.first_seen),
                                "last_seen": float(track.last_seen),
                            }
                            for item, track in active[:20]
                        ],
                    },
                )
            )
        return events

    def _rule_events(
        self,
        frame: Frame,
        objects: List[ObjectDetection],
        detection_config,
        faces=None,
    ) -> List[EventRecord]:
        if self._rule_engine is None:
            return []
        height, width = frame.image.shape[:2] if getattr(frame, "image", None) is not None else (0, 0)
        try:
            fired = self._rule_engine.evaluate(
                frame.camera_id,
                float(frame.wall_time),
                objects,
                image_size=(width, height) if width and height else None,
                faces=faces or (),
            )
        except Exception:
            self._counters["errors"] += 1
            log.exception("rules evaluation failed", extra={"event": "rules.failed"})
            return []
        return [item.to_record() for item in fired]

    def set_object_detector(self, detector) -> None:
        with self._process_lock:
            self._object_detector = detector

    def set_liveness_checker(self, checker) -> None:
        with self._process_lock:
            self._liveness_checker = checker

    def _detect(
        self,
        frame: Frame,
        objects: Optional[List[ObjectDetection]] = None,
        detection_config=None,
        face_cfg=None,
    ) -> List[Rect]:
        face_cfg = face_cfg or self._face
        if getattr(face_cfg, "detector", "") == "none":
            return []
        if self._backend is None:
            return []
        if not getattr(getattr(self._backend, "status", None), "available", False):
            return []
        try:
            rects = list(self._backend.detect(frame.image))
        except Exception:
            self._counters["errors"] += 1
            log.exception("face detection failed", extra={"event": "face.detect_failed"})
            return []
        config = detection_config or self._detection_config_for(frame.camera_id)
        if (
            config is not None
            and getattr(config, "enabled", False)
            and getattr(config, "person_gate_faces", False)
            and self._object_detector is not None
            and getattr(self._object_detector, "available", False)
        ):
            rects = person_gate(rects, objects or [], labels=("person",))
        minimum = int(face_cfg.min_face_px)
        return [
            rect
            for rect in rects
            if min(int(rect[2]), int(rect[3])) >= minimum
        ]

    def _state_for(self, frame: Frame, track: Track) -> _TrackState:
        key = (frame.camera_id, track.id)
        state = self._states.get(key)
        if state is None:
            state = _TrackState(
                camera_id=frame.camera_id,
                track_id=track.id,
                started_at=float(frame.wall_time),
                last_wall=float(frame.wall_time),
                first_captured=float(frame.captured_at),
                last_captured=float(frame.captured_at),
                rect=track.rect,
                model_id=self._model_id(),
            )
            self._states[key] = state
        state.rect = track.rect
        state.last_wall = float(frame.wall_time)
        state.last_captured = float(frame.captured_at)
        state.observations += 1
        return state

    def _observe(
        self, frame: Frame, state: _TrackState, track: Track
    ) -> Optional[ObservationVote]:
        return self._observe_many(frame, [(track, state)])[0]

    def _observe_many(
        self,
        frame: Frame,
        track_states: List[Tuple[Track, _TrackState]],
        face_cfg=None,
    ) -> List[Optional[ObservationVote]]:
        face_cfg = face_cfg or self._face
        votes: List[Optional[ObservationVote]] = [None] * len(track_states)
        candidates = []
        for index, (track, state) in enumerate(track_states):
            if self._backend is None or not getattr(self._backend, "can_embed", False):
                state.detection_only = True
                continue
            try:
                _x, _y, _w, _h = [int(value) for value in track.rect[:4]]
            except Exception:
                continue
            if min(_w, _h) < face_cfg.min_face_px_embed:
                continue
            quality = assess_quality(frame.image, track.rect, face_cfg)
            if quality.face_px < face_cfg.min_face_px_embed:
                continue
            if (
                self._liveness_checker is not None
                and getattr(self._liveness_checker, "available", False)
            ):
                try:
                    liveness = self._liveness_checker.check(frame.image, track.rect)
                except Exception:
                    liveness = None
                if liveness is not None and getattr(liveness, "live", None) is False:
                    state.liveness_rejected = True
                    continue
            candidates.append((index, track, state, quality))
        if not candidates:
            return votes

        embeddings: List[Optional[np.ndarray]] = [None] * len(candidates)
        batch = getattr(self._backend, "embed_batch", None)
        if callable(batch):
            try:
                raw = batch(
                    frame.image, [track.rect for _index, track, _state, _q in candidates]
                )
                if raw is not None:
                    values = list(raw)
                    for position in range(min(len(values), len(embeddings))):
                        embeddings[position] = values[position]
            except Exception:
                self._counters["errors"] += 1
                log.exception(
                    "face batch embedding failed",
                    extra={"event": "face.embed_failed"},
                )
                for position, (_index, track, _state, _quality) in enumerate(candidates):
                    try:
                        embeddings[position] = self._backend.embed(
                            frame.image, track.rect
                        )
                    except Exception:
                        embeddings[position] = None
        else:
            for position, (_index, track, _state, _quality) in enumerate(candidates):
                try:
                    embeddings[position] = self._backend.embed(frame.image, track.rect)
                except Exception:
                    self._counters["errors"] += 1
                    log.exception(
                        "face embedding failed",
                        extra={"event": "face.embed_failed"},
                    )
                    embeddings[position] = None

        for (index, _track, state, quality), embedding in zip(candidates, embeddings):
            if embedding is None:
                continue
            vote = self._record_embedding(
                frame, state, quality, embedding, face_cfg
            )
            votes[index] = vote
        return votes

    def _record_embedding(
        self, frame: Frame, state: _TrackState, quality, embedding, face_cfg=None
    ) -> ObservationVote:
        cfg = face_cfg or self._face
        scores = self._gallery.score(embedding, cfg.gallery_score)
        vote = decide_observation(scores, cfg)
        weight = float(quality.face_px * quality.face_px) * max(
            0.0, float(quality.score)
        )
        vote.weight = max(weight, 1e-6)
        state.votes.append(vote)
        state.votes.sort(key=lambda item: item.weight, reverse=True)
        del state.votes[cfg.best_k :]
        if weight > state.best_weight:
            state.best_weight = weight
            state.best_image = frame.image
            state.embedding = np.asarray(embedding, dtype=np.float32)
        return vote

    def _label(
        self, vote: Optional[ObservationVote], state: _TrackState
    ) -> Tuple[str, str]:
        if vote is None:
            if state.liveness_rejected:
                return "Check liveness", Decision.UNCERTAIN
            if state.detection_only:
                return "Unknown", Decision.UNKNOWN
            return "Face", Decision.UNCERTAIN
        if vote.decision == Decision.KNOWN and vote.person_id is not None:
            name = self._names.get(vote.person_id, "Person %d" % vote.person_id)
            return name, Decision.KNOWN
        if vote.decision == Decision.UNKNOWN:
            return "Unknown", Decision.UNKNOWN
        return "Check", Decision.UNCERTAIN

    def _finalise_all(self) -> None:
        with self._process_lock:
            with self._lock:
                if self._finalised:
                    return
                self._finalised = True
            events: List[EventRecord] = []
            for state in list(self._states.values()):
                self._finalise(state, events)
            self._states.clear()
            for tracker in self._trackers.values():
                tracker.close_all()
            self._publish(events)

    def _finalise(self, state: _TrackState, events: List[EventRecord]) -> None:
        face_cfg = self._face_config_for(state.camera_id, state.last_wall)
        if state.observations < face_cfg.min_tracklet_observations:
            return
        if state.liveness_rejected and not state.votes:
            # Never turn a spoof-rejected face into a known/stranger event or
            # enroll it into review queues.
            return
        if state.detection_only and not state.votes:
            decision = TrackletDecision(Decision.UNKNOWN)
        else:
            decision = decide_tracklet(state.votes, face_cfg)
        event_type = _EVENT_TYPES.get(decision.decision)
        if event_type is None:
            return

        started_at = state.started_at
        ended_at = max(state.started_at, state.last_wall)
        detail: Dict[str, Any] = {
            "tracklet": {
                "camera_id": state.camera_id,
                "started_at": started_at,
                "ended_at": ended_at,
                "decision": decision.decision,
                "person_id": decision.person_id,
                "agg_score": decision.score,
                "n_obs": state.observations,
            }
        }

        record = EventRecord(
            camera_id=state.camera_id,
            type=event_type,
            ts_start=started_at,
            ts_end=ended_at,
            person_id=decision.person_id,
            score=decision.score,
            dedupe_key="%s:%s:%d:%.3f"
            % (state.camera_id, event_type, state.track_id, started_at),
            detail=detail,
        )

        if decision.decision == Decision.UNKNOWN and state.embedding is not None:
            assignment = self._grouper.assign(
                state.camera_id, state.embedding, ended_at
            )
            record.unknown_cluster_id = assignment.id
            # All tracklets in one visit share a key, so the writer keeps a
            # single event row and extends its end time instead of adding one
            # row per tracklet.
            record.dedupe_key = "stranger:%s:%d:%.3f" % (
                state.camera_id,
                assignment.id,
                assignment.first_seen,
            )
            if assignment.is_new:
                centroid_blob = to_blob(assignment.centroid)
                if self._cipher is not None:
                    centroid_blob = self._cipher.encrypt(centroid_blob)
                detail["unknown_cluster"] = {
                    "first_seen": assignment.first_seen,
                    "last_seen": assignment.last_seen,
                    "n_visits": assignment.n_visits,
                    "centroid": centroid_blob,
                    "model_id": state.model_id or self._model_id(),
                }

        if event_type in (EventType.KNOWN_FACE, EventType.STRANGER):
            self._attach_snapshot(record, state)

        self._counters["events"] += 1
        events.append(record)

    def _attach_snapshot(self, record: EventRecord, state: _TrackState) -> None:
        if self._snapshots is None or state.best_image is None:
            return
        camera = self._cameras.get(state.camera_id)
        if camera is not None and not camera.snapshot_enabled:
            return
        try:
            record.detail["snapshot"] = self._snapshots.save(
                state.best_image, state.camera_id, when=state.last_wall
            )
        except Exception:
            self._counters["errors"] += 1
            log.exception(
                "snapshot save failed",
                extra={"event": "snapshot.save_failed", "camera_id": state.camera_id},
            )

    def _publish(self, events: List[EventRecord]) -> None:
        if self._bus is None:
            return
        for record in events:
            self._bus.publish(record)
