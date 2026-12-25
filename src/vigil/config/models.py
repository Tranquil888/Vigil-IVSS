"""Configuration model. Schema v2 is backwards compatible with v1 TOML files."""

from __future__ import annotations

import re
import time
import warnings
from typing import Any, Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# Pydantic warns that the TOML field name "schema" shadows a deprecated
# BaseModel method; the config field is intentional and part of the public
# file format, so keep import output clean.
warnings.filterwarnings(
    "ignore",
    message='Field name "schema".*',
    category=UserWarning,
    module=r"vigil\.config\.models",
)

SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
PROVIDER = re.compile(r"^[a-z0-9][a-z0-9_.:-]*$")
TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
DAYS = {
    "mon": 0,
    "tue": 1,
    "wed": 2,
    "thu": 3,
    "fri": 4,
    "sat": 5,
    "sun": 6,
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}


class Section(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


def _merge_dicts(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge_dicts(merged[key], value)
        else:
            merged[key] = value
    return merged


def _valid_days(value: str) -> bool:
    text = str(value or "").strip().lower()
    if not text:
        return False
    for part in [item.strip() for item in text.split(",") if item.strip()]:
        if part in ("*", "daily", "weekday", "weekdays", "weekend", "weekends"):
            continue
        if "-" in part:
            left, right = [item.strip() for item in part.split("-", 1)]
            if left not in DAYS or right not in DAYS:
                return False
            continue
        if part not in DAYS:
            return False
    return True


class AppConfig(Section):
    theme: Literal["system", "dark", "light"] = "dark"
    log_level: str = "INFO"
    start_minimized: bool = False


class ApiConfig(Section):
    enabled: bool = False
    listen: str = "127.0.0.1:8080"
    tls_cert: str = ""
    tls_key: str = ""
    setup_token: str = ""
    trust_proxy: bool = False
    max_body_bytes: int = Field(default=16 * 1024 * 1024, ge=1024, le=64 * 1024 * 1024)
    # Extra Host header names accepted when the listener is non-loopback.
    # Empty keeps the historical loopback behavior; non-loopback still rejects
    # unknown DNS names unless listed here (DNS-rebinding hardening).
    allowed_hosts: List[str] = Field(default_factory=list, max_length=64)

    @field_validator("allowed_hosts")
    @classmethod
    def allowed_hosts_are_hostnames(cls, values: List[str]) -> List[str]:
        cleaned: List[str] = []
        for value in values:
            text = str(value or "").strip().lower()
            if not text:
                continue
            if "://" in text or "/" in text or any(
                ord(char) < 32 or ord(char) == 127 for char in text
            ):
                raise ValueError(
                    "allowed_hosts entries must be bare hostnames or IPs without scheme/path"
                )
            if text not in cleaned:
                cleaned.append(text)
        return cleaned

    @field_validator("listen")
    @classmethod
    def listen_is_host_port(cls, value: str) -> str:
        text = str(value or "").strip()
        match = re.match(r"^(\[[0-9A-Fa-f:]+\]|[^:\s]+):(\d{1,5})$", text)
        if not match:
            raise ValueError("listen must be HOST:PORT (for example 127.0.0.1:8080)")
        port = int(match.group(2))
        if not 0 <= port <= 65535:
            raise ValueError("listen port must be between 0 and 65535")
        return text

    @model_validator(mode="after")
    def tls_pair_is_complete(self) -> "ApiConfig":
        if bool(self.tls_cert) != bool(self.tls_key):
            raise ValueError("tls_cert and tls_key must be set together")
        return self


class AuthConfig(Section):
    enabled: bool = True
    session_ttl_hours: float = Field(default=12.0, gt=0, le=24 * 30)
    lockout_threshold: int = Field(default=5, ge=1, le=100)
    lockout_seconds: float = Field(default=300.0, ge=0, le=86400)
    allow_loopback_setup: bool = True


class InferenceConfig(Section):
    device: str = Field(
        default="auto",
        pattern=r"^(auto|cpu|cuda(:\d+)?|openvino|directml|dml|coreml|rocm|xnnpack)$",
    )
    analysis_fps: float = Field(default=5.0, gt=0, le=60)
    queue_size: int = Field(default=4, ge=1, le=64)
    # A frame older than this is dropped instead of processed.
    max_frame_age_s: float = Field(default=2.0, gt=0)


class FaceConfig(Section):
    detector: Literal["dlib_cnn", "dlib_hog", "insightface", "none"] = "dlib_cnn"
    known_threshold: float = Field(default=0.28, gt=0, le=2)
    unknown_threshold: float = Field(default=0.38, gt=0, le=2)
    margin: float = Field(default=0.05, ge=0, le=1)
    min_votes: int = Field(default=2, ge=1, le=50)
    min_face_px: int = Field(default=48, ge=8, le=2048)
    min_face_px_embed: int = Field(default=64, ge=8, le=2048)
    best_k: int = Field(default=5, ge=1, le=50)
    uncertain_policy: Literal["review", "unknown", "ignore"] = "review"
    gallery_score: Literal["min", "top3_mean"] = "min"
    max_detect_side: int = Field(default=800, ge=160, le=4096)
    unknown_merge_window_s: float = Field(default=60.0, ge=0, le=3600)
    unknown_merge_threshold: float = Field(default=0.6, gt=0, le=2)
    track_iou: float = Field(default=0.3, ge=0, le=1)
    track_max_gap_s: float = Field(default=1.0, gt=0, le=60)
    min_tracklet_observations: int = Field(default=1, ge=1, le=100)
    models_dir: Optional[str] = None
    insightface_model: Literal["buffalo_s", "buffalo_l", "buffalo_sc"] = "buffalo_s"
    insightface_det_size: int = Field(default=640, ge=160, le=1280)
    insightface_det_thresh: float = Field(default=0.5, gt=0, lt=1)
    insightface_known_threshold: float = Field(default=1.00, gt=0, le=2)
    # 1.00 = cosine 0.50; 1.10 = cosine 0.395. Measured ChokePoint/local
    # calibration puts genuine pairs around 0.46-0.66 and impostors above 1.0.
    insightface_unknown_threshold: float = Field(default=1.10, gt=0, le=2)
    insightface_margin: float = Field(default=0.08, ge=0, le=1)
    insightface_unknown_merge_threshold: float = Field(default=0.90, gt=0, le=2)

    @model_validator(mode="after")
    def thresholds_must_leave_a_band(self) -> "FaceConfig":
        if self.unknown_threshold <= self.known_threshold:
            raise ValueError(
                "unknown_threshold must be greater than known_threshold "
                "so the uncertain band survives"
            )
        if self.insightface_unknown_threshold <= self.insightface_known_threshold:
            raise ValueError(
                "insightface_unknown_threshold must be greater than "
                "insightface_known_threshold so the uncertain band survives"
            )
        return self


class MotionConfig(Section):
    enabled: bool = True
    algorithm: Literal["mog2", "running_avg", "frame_diff"] = "mog2"
    sample_every: int = Field(default=2, ge=1, le=30)
    max_side: int = Field(default=320, ge=64, le=1920)
    threshold_pct: float = Field(default=2.0, ge=0, le=100)
    min_area_px: int = Field(default=150, ge=1)
    min_duration_frames: int = Field(default=3, ge=1, le=120)
    cooldown_s: float = Field(default=5.0, ge=0, le=600)
    suppress_global_pct: float = Field(default=50.0, ge=0, le=100)
    preroll_s: float = Field(default=2.0, ge=0, le=30)


class DisplayConfig(Section):
    grid_fps: float = Field(default=15.0, gt=0, le=60)
    single_fps: float = Field(default=30.0, gt=0, le=60)
    overlay_ttl_s: float = Field(default=1.0, gt=0, le=10)


class NotifyConfig(Section):
    desktop_enabled: bool = True
    sound_enabled: bool = False
    stranger_cooldown_s: float = Field(default=120.0, ge=0, le=86400)


class CaptureConfig(Section):
    stall_timeout_s: float = Field(default=10.0, gt=0)
    backoff_initial_s: float = Field(default=1.0, gt=0)
    backoff_max_s: float = Field(default=60.0, gt=0)
    backoff_jitter: float = Field(default=0.2, ge=0, le=1)
    offline_notify_after_s: float = Field(default=120.0, ge=0)
    open_timeout_ms: int = Field(default=5000, ge=100)
    # Capture buffers above 1 make the decoder hold stale frames.
    buffer_size: int = Field(default=1, ge=1, le=10)


class StorageConfig(Section):
    data_dir: Optional[str] = None
    event_retention_days: int = Field(default=90, ge=1)
    log_retention_days: int = Field(default=14, ge=1)
    snapshot_jpeg_quality: int = Field(default=90, ge=1, le=100)


class RecordConfig(Section):
    enabled: bool = False
    dir: str = ""
    cache_dir: str = ""
    segment_s: float = Field(default=10.0, ge=1, le=3600)
    codec: Literal["copy", "h264"] = "copy"
    audio: bool = False
    mode: Literal["off", "continuous", "motion", "event"] = "continuous"
    continuous_days: float = Field(default=3.0, ge=0, le=3650)
    motion_days: float = Field(default=14.0, ge=0, le=3650)
    event_days: float = Field(default=30.0, ge=0, le=3650)
    detection_days: float = Field(default=30.0, ge=0, le=3650)
    alert_days: float = Field(default=30.0, ge=0, le=3650)
    max_size_gb: float = Field(default=0.0, ge=0)
    min_free_gb: float = Field(default=10.0, ge=0)
    pre_capture_s: float = Field(default=5.0, ge=0, le=300)
    post_capture_s: float = Field(default=10.0, ge=0, le=300)
    cleanup_interval_s: float = Field(default=3600.0, ge=1, le=86400)
    rtsp_transport: Literal["tcp", "udp"] = "tcp"
    # Explicit path to an FFmpeg executable. Empty means autodetect: env
    # VIGIL_FFMPEG, a frozen bundle's ffmpeg, then PATH. Never shell-expanded.
    ffmpeg_bin: str = Field(default="", max_length=1024)

    @field_validator("ffmpeg_bin")
    @classmethod
    def ffmpeg_bin_is_a_literal_path(cls, value: str) -> str:
        text = str(value or "").strip()
        if any(ord(char) < 32 or ord(char) == 127 for char in text):
            raise ValueError("ffmpeg_bin must be a literal path without control characters")
        return text


class FaceHardwareConfig(Section):
    detect_provider: str = Field(default="auto", pattern=PROVIDER.pattern)
    embed_provider: str = Field(default="auto", pattern=PROVIDER.pattern)


class ObjectsHardwareConfig(Section):
    provider: str = Field(default="auto", pattern=PROVIDER.pattern)


class HardwareConfig(Section):
    decode: Literal[
        "auto", "none", "nvdec", "qsv", "vaapi", "d3d11va", "videotoolbox"
    ] = "auto"
    face: FaceHardwareConfig = Field(default_factory=FaceHardwareConfig)
    objects: ObjectsHardwareConfig = Field(default_factory=ObjectsHardwareConfig)


class DetectionConfig(Section):
    enabled: bool = False
    model: str = Field(
        default="nanodet_plus_m_1_5x_416", pattern=SLUG.pattern
    )
    model_path: str = ""
    objects: List[str] = Field(
        default_factory=lambda: ["person", "car", "truck", "bicycle"]
    )
    person_gate_faces: bool = False
    min_score: float = Field(default=0.5, ge=0, le=1)
    nms_iou: float = Field(default=0.45, ge=0, le=1)
    input_size: int = Field(default=416, ge=64, le=2048)
    event_cooldown_s: float = Field(default=5.0, ge=0, le=3600)

    @field_validator("objects")
    @classmethod
    def object_labels_are_slugs(cls, values: List[str]) -> List[str]:
        cleaned = []
        for value in values:
            label = str(value).strip().lower()
            if not SLUG.match(label):
                raise ValueError("object labels must be lowercase slugs")
            cleaned.append(label)
        return cleaned


class PrivacyConfig(Section):
    encrypt_embeddings: bool = False
    blur_export_default: bool = False


class RestreamConfig(Section):
    enabled: bool = False
    binary: str = ""
    api_port: int = Field(default=1984, ge=1, le=65535)
    rtsp_port: int = Field(default=8554, ge=1, le=65535)
    webrtc_port: int = Field(default=8555, ge=1, le=65535)
    # Optional public host/IP advertised for WebRTC ICE candidates when the
    # browser reaches Vigil through a LAN address or reverse proxy.
    public_host: str = Field(default="", max_length=255)

    @field_validator("public_host")
    @classmethod
    def public_host_is_literal(cls, value: str) -> str:
        text = str(value or "").strip()
        if "://" in text or "/" in text or any(ord(c) < 32 or ord(c) == 127 for c in text):
            raise ValueError("public_host must be a hostname or IP without scheme or path")
        return text


class LivenessConfig(Section):
    enabled: bool = False
    model: str = ""
    model_path: str = ""
    threshold: float = Field(default=0.5, ge=0, le=1)
    provider: str = Field(default="auto", pattern=PROVIDER.pattern)


class BackupConfig(Section):
    enabled: bool = False
    dir: str = ""
    interval_hours: float = Field(default=24.0, ge=0.1, le=24 * 30)
    keep: int = Field(default=7, ge=1, le=365)


class ChannelConfig(Section):
    id: str = Field(default="", max_length=64)
    type: Literal["smtp", "webhook", "mqtt", "ntfy", "telegram", "desktop"]
    enabled: bool = True
    events: List[str] = Field(default_factory=list)
    cameras: List[str] = Field(default_factory=list)
    persons: List[int] = Field(default_factory=list)
    roles: List[str] = Field(default_factory=list)
    zones: List[str] = Field(default_factory=list)
    watchlist_only: bool = False
    min_score: Optional[float] = Field(default=None, ge=0, le=2)
    cooldown_s: float = Field(default=0.0, ge=0, le=86400)
    quiet_hours: str = ""
    include_snapshot: bool = False
    url: str = ""
    method: str = "POST"
    secret: str = ""
    headers: Dict[str, str] = Field(default_factory=dict)
    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_to: List[str] = Field(default_factory=list)
    smtp_tls: bool = True
    smtp_starttls: bool = True
    mqtt_host: str = ""
    mqtt_port: int = Field(default=1883, ge=1, le=65535)
    mqtt_username: str = ""
    mqtt_password: str = ""
    mqtt_topic: str = "vigil/events"
    ha_discovery: bool = True
    ntfy_url: str = "https://ntfy.sh"
    ntfy_topic: str = ""
    ntfy_token: str = ""
    telegram_token: str = ""
    telegram_chat_id: str = ""
    timeout_s: float = Field(default=10.0, gt=0, le=120)
    retries: int = Field(default=2, ge=0, le=10)
    backoff_s: float = Field(default=0.5, ge=0, le=60)

    @field_validator("id")
    @classmethod
    def id_is_slug_or_empty(cls, value: str) -> str:
        text = str(value or "").strip()
        if text and not SLUG.match(text):
            raise ValueError("channel id must be a lowercase slug")
        return text


class NotificationsConfig(Section):
    channels: List[ChannelConfig] = Field(default_factory=list)

    @model_validator(mode="after")
    def explicit_channel_ids_are_unique(self) -> "NotificationsConfig":
        seen = set()
        for index, channel in enumerate(self.channels):
            if not channel.id:
                channel.id = "channel-%d" % (index + 1)
            if channel.id in seen:
                raise ValueError("duplicate notification channel id %r" % channel.id)
            seen.add(channel.id)
        return self


class StreamConfig(Section):
    name: str = Field(min_length=1, max_length=32)
    url: str = Field(min_length=1)

    @field_validator("name")
    @classmethod
    def name_is_slug(cls, value: str) -> str:
        if not SLUG.match(value):
            raise ValueError("stream name must be a lowercase slug")
        return value


class ZoneConfig(Section):
    name: str = Field(min_length=1, max_length=64)
    points: List[Tuple[float, float]] = Field(min_length=3)
    threshold_pct: Optional[float] = Field(default=None, ge=0, le=100)
    exclude: bool = False

    @field_validator("points")
    @classmethod
    def points_are_normalized(cls, points: List[Tuple[float, float]]):
        for x, y in points:
            if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
                raise ValueError("zone points must be in the 0..1 range")
        return points


class CameraConfig(Section):
    id: str
    name: str = Field(min_length=1, max_length=64)
    source: str = Field(min_length=1)
    enabled: bool = True
    analysis_stream: Literal["sub", "main", "third"] = "sub"
    record_stream: Literal["main", "sub", "third"] = "main"
    detect_stream: Optional[Literal["main", "sub", "third"]] = None
    live_stream: Literal["main", "sub", "third"] = "sub"
    rtsp_transport: Literal["tcp", "udp"] = "tcp"
    profile: Optional[str] = None
    snapshot_enabled: bool = True
    streams: List[StreamConfig] = Field(default_factory=list)
    motion: Optional[MotionConfig] = None
    face: Optional[FaceConfig] = None
    inference: Optional[InferenceConfig] = None
    notify: Optional[NotifyConfig] = None
    record: Optional[RecordConfig] = None
    detection: Optional[DetectionConfig] = None
    hardware: Optional[HardwareConfig] = None
    capture: Optional[CaptureConfig] = None
    display: Optional[DisplayConfig] = None
    storage: Optional[StorageConfig] = None
    zones: List[ZoneConfig] = Field(default_factory=list)

    @field_validator("id")
    @classmethod
    def id_is_a_slug(cls, value: str) -> str:
        if not SLUG.match(value):
            raise ValueError("camera id must match ^[a-z0-9][a-z0-9_-]*$")
        return value

    @field_validator("profile")
    @classmethod
    def profile_is_slug(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        if not SLUG.match(value):
            raise ValueError("profile must be a lowercase slug")
        return value

    @field_validator("streams")
    @classmethod
    def stream_names_are_unique(cls, streams: List[StreamConfig]):
        names = [item.name for item in streams]
        if len(names) != len(set(names)):
            raise ValueError("stream names must be unique per camera")
        return streams


class ScheduleConfig(Section):
    days: str = "*"
    start: str = "00:00"
    end: str = "23:59"
    profile: str = Field(min_length=1)
    camera: Optional[str] = None
    enabled: bool = True

    @field_validator("days")
    @classmethod
    def days_are_valid(cls, value: str) -> str:
        if not _valid_days(value):
            raise ValueError("days must be '*', day names, or ranges like mon-fri")
        return str(value).strip().lower()

    @field_validator("start", "end")
    @classmethod
    def time_is_valid(cls, value: str) -> str:
        if not TIME.match(str(value)):
            raise ValueError("time must be HH:MM (00:00-23:59)")
        return str(value)

    @field_validator("profile")
    @classmethod
    def profile_is_slug(cls, value: str) -> str:
        if not SLUG.match(value):
            raise ValueError("profile must be a lowercase slug")
        return value


class RuleConfig(Section):
    name: str = Field(min_length=1, max_length=128)
    camera: Optional[str] = None
    profile: Optional[str] = None
    schedule: Optional[str] = None
    when: List[str] = Field(default_factory=list)
    zone: Optional[str] = None
    actions: List[str] = Field(default_factory=list)
    kind: Optional[
        Literal["presence", "enter", "leave", "loiter", "line", "count"]
    ] = None
    loiter_s: float = Field(default=0.0, ge=0, le=86400)
    line: List[Tuple[float, float]] = Field(default_factory=list)
    count_min: int = Field(default=1, ge=1, le=10000)
    enabled: bool = True
    severity: str = "info"
    cooldown_s: float = Field(default=0.0, ge=0, le=86400)

    @field_validator("when", "actions")
    @classmethod
    def tokens_are_nonempty(cls, values: List[str]) -> List[str]:
        cleaned = [str(value).strip() for value in values if str(value).strip()]
        if len(cleaned) != len(values):
            raise ValueError("list entries must not be empty")
        return cleaned

    @field_validator("line")
    @classmethod
    def line_points_are_normalized(
        cls, points: List[Tuple[float, float]]
    ) -> List[Tuple[float, float]]:
        if points and len(points) != 2:
            raise ValueError("line rules need exactly two normalized points")
        for x, y in points:
            if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
                raise ValueError("line points must be in the 0..1 range")
        return points


class ProfileConfig(Section):
    app: Optional[Dict[str, Any]] = None
    api: Optional[Dict[str, Any]] = None
    auth: Optional[Dict[str, Any]] = None
    inference: Optional[Dict[str, Any]] = None
    face: Optional[Dict[str, Any]] = None
    motion: Optional[Dict[str, Any]] = None
    display: Optional[Dict[str, Any]] = None
    notify: Optional[Dict[str, Any]] = None
    capture: Optional[Dict[str, Any]] = None
    storage: Optional[Dict[str, Any]] = None
    record: Optional[Dict[str, Any]] = None
    hardware: Optional[Dict[str, Any]] = None
    detection: Optional[Dict[str, Any]] = None
    notifications: Optional[Dict[str, Any]] = None
    privacy: Optional[Dict[str, Any]] = None
    liveness: Optional[Dict[str, Any]] = None
    restream: Optional[Dict[str, Any]] = None
    backup: Optional[Dict[str, Any]] = None

    @model_validator(mode="after")
    def partial_sections_validate_against_defaults(self) -> "ProfileConfig":
        for name in self.model_fields:
            value = getattr(self, name)
            if value is None:
                continue
            model = _PROFILE_SECTION_MODELS.get(name)
            if model is None:
                continue
            base = model().model_dump(mode="python")
            try:
                model.model_validate(_merge_dicts(base, value))
            except Exception as err:
                raise ValueError("invalid override for %s: %s" % (name, err)) from err
        return self

    def sections(self) -> Dict[str, Dict[str, Any]]:
        return {
            name: dict(value)
            for name, value in self.model_dump(exclude_none=True).items()
            if isinstance(value, dict)
        }


class VigilConfig(Section):
    schema: int = Field(default=2, ge=1, le=2)
    include: List[str] = Field(default_factory=list)
    app: AppConfig = Field(default_factory=AppConfig)
    api: ApiConfig = Field(default_factory=ApiConfig)
    auth: AuthConfig = Field(default_factory=AuthConfig)
    inference: InferenceConfig = Field(default_factory=InferenceConfig)
    face: FaceConfig = Field(default_factory=FaceConfig)
    motion: MotionConfig = Field(default_factory=MotionConfig)
    display: DisplayConfig = Field(default_factory=DisplayConfig)
    notify: NotifyConfig = Field(default_factory=NotifyConfig)
    capture: CaptureConfig = Field(default_factory=CaptureConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)
    record: RecordConfig = Field(default_factory=RecordConfig)
    hardware: HardwareConfig = Field(default_factory=HardwareConfig)
    detection: DetectionConfig = Field(default_factory=DetectionConfig)
    notifications: NotificationsConfig = Field(default_factory=NotificationsConfig)
    privacy: PrivacyConfig = Field(default_factory=PrivacyConfig)
    liveness: LivenessConfig = Field(default_factory=LivenessConfig)
    restream: RestreamConfig = Field(default_factory=RestreamConfig)
    backup: BackupConfig = Field(default_factory=BackupConfig)
    cameras: List[CameraConfig] = Field(default_factory=list)
    profiles: Dict[str, ProfileConfig] = Field(default_factory=dict)
    schedules: Dict[str, ScheduleConfig] = Field(default_factory=dict)
    schedule: Dict[str, ScheduleConfig] = Field(default_factory=dict)
    rules: List[RuleConfig] = Field(default_factory=list)

    @model_validator(mode="after")
    def references_and_ids_are_valid(self) -> "VigilConfig":
        seen = set()
        for camera in self.cameras:
            if camera.id in seen:
                raise ValueError("camera id %r is used more than once" % camera.id)
            seen.add(camera.id)
        for name in list(self.profiles) + list(self.schedules) + list(self.schedule):
            if not SLUG.match(str(name)):
                raise ValueError("profile/schedule name %r must be a lowercase slug" % name)
        for camera in self.cameras:
            if camera.profile and camera.profile not in self.profiles:
                raise ValueError(
                    "camera %r references unknown profile %r"
                    % (camera.id, camera.profile)
                )
        all_schedules = list(self.schedules.items()) + list(self.schedule.items())
        for name, item in all_schedules:
            if item.profile not in self.profiles:
                raise ValueError(
                    "schedule %r references unknown profile %r"
                    % (name, item.profile)
                )
            if item.camera and item.camera not in seen:
                raise ValueError(
                    "schedule %r references unknown camera %r"
                    % (name, item.camera)
                )
        rule_names = set()
        for rule in self.rules:
            if rule.name in rule_names:
                raise ValueError("rule name %r is used more than once" % rule.name)
            rule_names.add(rule.name)
            if rule.camera and rule.camera not in seen:
                raise ValueError(
                    "rule %r references unknown camera %r" % (rule.name, rule.camera)
                )
            if rule.profile and rule.profile not in self.profiles:
                raise ValueError(
                    "rule %r references unknown profile %r" % (rule.name, rule.profile)
                )
            if rule.schedule and rule.schedule not in dict(all_schedules):
                raise ValueError(
                    "rule %r references unknown schedule %r"
                    % (rule.name, rule.schedule)
                )
        return self

    def camera(self, camera_id: str) -> CameraConfig:
        for camera in self.cameras:
            if camera.id == camera_id:
                return camera
        raise KeyError(camera_id)

    # -- profile / schedule resolution ---------------------------------

    def _all_schedules(self) -> Dict[str, ScheduleConfig]:
        combined: Dict[str, ScheduleConfig] = {}
        combined.update(self.schedules)
        combined.update(self.schedule)
        return combined

    def active_schedule(
        self, camera: CameraConfig, now: Optional[float] = None
    ) -> Optional[ScheduleConfig]:
        stamp = time.time() if now is None else float(now)
        local = time.localtime(stamp)
        weekday = int(local.tm_wday)
        minute_of_day = int(local.tm_hour) * 60 + int(local.tm_min)
        for name in sorted(self._all_schedules()):
            item = self._all_schedules()[name]
            if not item.enabled:
                continue
            if item.camera and item.camera != camera.id:
                continue
            if not _day_matches(item.days, weekday):
                continue
            start = _time_minutes(item.start)
            end = _time_minutes(item.end)
            if start <= end:
                active = start <= minute_of_day < end
            else:
                active = minute_of_day >= start or minute_of_day < end
            if active:
                return item
        return None

    def active_profile(
        self, camera: CameraConfig, now: Optional[float] = None
    ) -> Optional[str]:
        schedule = self.active_schedule(camera, now)
        if schedule is not None:
            return schedule.profile
        return camera.profile

    def _resolve(
        self,
        camera: CameraConfig,
        section: str,
        model_cls,
        now: Optional[float] = None,
    ):
        value = getattr(self, section)
        data = value.model_dump(mode="python")
        profile_names = []
        if camera.profile:
            profile_names.append(camera.profile)
        schedule = self.active_schedule(camera, now)
        if schedule is not None and schedule.profile not in profile_names:
            profile_names.append(schedule.profile)
        elif schedule is not None and camera.profile == schedule.profile:
            # Keep the order global < profile < camera < schedule so a
            # scheduled profile can reassert its settings after camera edits.
            profile_names = [schedule.profile]

        # base profile
        if camera.profile and camera.profile in self.profiles:
            profile = self.profiles[camera.profile]
            override = getattr(profile, section, None)
            if isinstance(override, dict):
                data = _merge_dicts(data, override)
        override_model = getattr(camera, section, None)
        if override_model is not None and section in _CAMERA_OVERRIDE_SECTIONS:
            data = _merge_dicts(
                data, override_model.model_dump(mode="python", exclude_unset=True)
            )
        if schedule is not None and schedule.profile in self.profiles:
            profile = self.profiles[schedule.profile]
            override = getattr(profile, section, None)
            if isinstance(override, dict):
                data = _merge_dicts(data, override)
        return model_cls.model_validate(data)

    def face_for(self, camera: CameraConfig, now: Optional[float] = None) -> FaceConfig:
        return self._resolve(camera, "face", FaceConfig, now)

    def motion_for(
        self, camera: CameraConfig, now: Optional[float] = None
    ) -> MotionConfig:
        return self._resolve(camera, "motion", MotionConfig, now)

    def inference_for(
        self, camera: CameraConfig, now: Optional[float] = None
    ) -> InferenceConfig:
        return self._resolve(camera, "inference", InferenceConfig, now)

    def notify_for(
        self, camera: CameraConfig, now: Optional[float] = None
    ) -> NotifyConfig:
        return self._resolve(camera, "notify", NotifyConfig, now)

    def record_for(
        self, camera: CameraConfig, now: Optional[float] = None
    ) -> RecordConfig:
        return self._resolve(camera, "record", RecordConfig, now)

    def detection_for(
        self, camera: CameraConfig, now: Optional[float] = None
    ) -> DetectionConfig:
        return self._resolve(camera, "detection", DetectionConfig, now)

    def hardware_for(
        self, camera: CameraConfig, now: Optional[float] = None
    ) -> HardwareConfig:
        return self._resolve(camera, "hardware", HardwareConfig, now)

    def capture_for(
        self, camera: CameraConfig, now: Optional[float] = None
    ) -> CaptureConfig:
        return self._resolve(camera, "capture", CaptureConfig, now)

    def display_for(
        self, camera: CameraConfig, now: Optional[float] = None
    ) -> DisplayConfig:
        return self._resolve(camera, "display", DisplayConfig, now)

    def storage_for(
        self, camera: CameraConfig, now: Optional[float] = None
    ) -> StorageConfig:
        return self._resolve(camera, "storage", StorageConfig, now)

    def stream_name(self, camera: CameraConfig, role: str) -> str:
        text = str(role or "").strip().lower()
        if text in ("analysis", "analyze", "detect", "detection"):
            return camera.detect_stream or camera.analysis_stream
        if text == "record":
            return camera.record_stream
        if text == "live":
            return camera.live_stream
        return text or camera.analysis_stream

    def stream_url(self, camera: CameraConfig, role: str = "analysis") -> str:
        name = self.stream_name(camera, role)
        for stream in camera.streams:
            if stream.name == name:
                return stream.url
        source = str(camera.source)
        if source.lower().startswith("onvif://"):
            return source
        return source.replace("{stream}", name).replace("{analysis_stream}", name)


_CAMERA_OVERRIDE_SECTIONS = frozenset(
    {
        "face",
        "motion",
        "inference",
        "notify",
        "record",
        "detection",
        "hardware",
        "capture",
        "display",
        "storage",
    }
)

_PROFILE_SECTION_MODELS = {
    "app": AppConfig,
    "api": ApiConfig,
    "auth": AuthConfig,
    "inference": InferenceConfig,
    "face": FaceConfig,
    "motion": MotionConfig,
    "display": DisplayConfig,
    "notify": NotifyConfig,
    "capture": CaptureConfig,
    "storage": StorageConfig,
    "record": RecordConfig,
    "hardware": HardwareConfig,
    "detection": DetectionConfig,
    "notifications": NotificationsConfig,
    "privacy": PrivacyConfig,
    "liveness": LivenessConfig,
    "restream": RestreamConfig,
    "backup": BackupConfig,
}


def _day_matches(spec: str, weekday: int) -> bool:
    text = str(spec or "*").strip().lower()
    for part in [item.strip() for item in text.split(",") if item.strip()]:
        if part in ("*", "daily"):
            return True
        if part in ("weekday", "weekdays"):
            if 0 <= weekday <= 4:
                return True
            continue
        if part in ("weekend", "weekends"):
            if weekday in (5, 6):
                return True
            continue
        if "-" in part:
            left, right = [item.strip() for item in part.split("-", 1)]
            start = DAYS.get(left)
            end = DAYS.get(right)
            if start is None or end is None:
                continue
            if start <= end:
                if start <= weekday <= end:
                    return True
            else:
                if weekday >= start or weekday <= end:
                    return True
            continue
        if DAYS.get(part) == weekday:
            return True
    return False


def _time_minutes(value: str) -> int:
    hour, minute = str(value).split(":", 1)
    return int(hour) * 60 + int(minute)
