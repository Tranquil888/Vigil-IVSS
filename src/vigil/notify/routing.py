"""Per-channel event filtering, quiet hours and rule gating."""

from __future__ import annotations

import datetime
from typing import Any, Dict, Iterable, Optional, Set

from ..core.records import EventType


def _parse_hhmm(value: Any) -> Optional[int]:
    try:
        hour_text, minute_text = str(value).strip().split(":", 1)
        hour = int(hour_text)
        minute = int(minute_text)
    except (TypeError, ValueError):
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour * 60 + minute


def _minute_of_day(now_local: Any) -> Optional[int]:
    if now_local is None:
        return None
    if isinstance(now_local, datetime.datetime):
        return now_local.hour * 60 + now_local.minute
    if isinstance(now_local, datetime.time):
        return now_local.hour * 60 + now_local.minute
    if isinstance(now_local, (int, float)):
        try:
            moment = datetime.datetime.fromtimestamp(float(now_local))
        except (ValueError, OSError, OverflowError):
            return None
        return moment.hour * 60 + moment.minute
    if isinstance(now_local, str):
        return _parse_hhmm(now_local)
    hour = getattr(now_local, "hour", None)
    minute = getattr(now_local, "minute", None)
    if isinstance(hour, int) and isinstance(minute, int):
        return hour * 60 + minute
    return None


def in_quiet_hours(spec: str, now_local: Any) -> bool:
    """Return True when now_local is inside the quiet-hours range.

    The range is "HH:MM-HH:MM". Ranges crossing midnight are supported. A
    malformed rule is ignored rather than silencing alerts.
    """
    if not spec:
        return False
    minute = _minute_of_day(now_local)
    if minute is None:
        return False
    for part in str(spec).split(","):
        piece = part.strip()
        if not piece or "-" not in piece:
            continue
        start_text, end_text = piece.split("-", 1)
        start = _parse_hhmm(start_text)
        end = _parse_hhmm(end_text)
        if start is None or end is None or start == end:
            continue
        if start < end:
            if start <= minute < end:
                return True
        elif minute >= start or minute < end:
            return True
    return False


def _now_local(now: Optional[Any]) -> Any:
    if now is None:
        return datetime.datetime.now()
    if isinstance(now, (int, float)):
        try:
            return datetime.datetime.fromtimestamp(float(now))
        except (ValueError, OSError, OverflowError):
            return datetime.datetime.now()
    return now


def _token_values(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        text = value.strip().lower()
        if text:
            yield text
    elif isinstance(value, dict):
        for key in ("label", "class", "name", "type", "object", "value"):
            if key in value:
                for token in _token_values(value.get(key)):
                    yield token
    elif isinstance(value, (list, tuple, set)):
        for item in value:
            for token in _token_values(item):
                yield token


def _record_tokens(record, meta: Dict[str, Any]) -> Set[str]:
    tokens: Set[str] = set()
    event_type = str(record.type or "").strip().lower()
    if event_type:
        tokens.add(event_type)
        tokens.add(event_type.replace("_", " "))

    if event_type in (
        EventType.KNOWN_FACE,
        EventType.STRANGER,
        EventType.UNCERTAIN_FACE,
    ):
        tokens.update({"person", "face"})
    if event_type == EventType.KNOWN_FACE:
        tokens.update({"known", "known_face", "known face"})
    elif event_type == EventType.STRANGER:
        tokens.update({"stranger", "unknown", "unknown_person", "unknown person"})
    elif event_type == EventType.UNCERTAIN_FACE:
        tokens.update({"uncertain", "uncertain_face", "unknown"})
    elif event_type in (EventType.CAMERA_OFFLINE, EventType.CAMERA_ONLINE):
        tokens.update({"camera", event_type})

    role = str(meta.get("role") or "").strip().lower()
    if role:
        tokens.add(role)
        tokens.add("role:%s" % role)
    role_alert = bool(meta.get("role_alert"))
    if "role_alert" not in meta:
        role_alert = role == "blocked"
    if role_alert:
        tokens.update({"role_alert", "alert"})
    if meta.get("watchlist"):
        tokens.add("watchlist")

    detail = record.detail if isinstance(record.detail, dict) else {}
    for key in (
        "objects",
        "labels",
        "classes",
        "object",
        "object_type",
        "label",
        "class",
    ):
        for token in _token_values(detail.get(key)):
            tokens.add(token)
            if token in ("car", "truck", "bus", "bicycle", "motorcycle", "vehicle"):
                tokens.add("vehicle")
    if "person" in tokens:
        tokens.add("person")
    return tokens


def _rule_targets_channel(rule, channel) -> bool:
    channel_id = str(getattr(channel, "id", "") or "").strip().lower()
    channel_type = str(getattr(channel, "type", "") or "").strip().lower()
    for action in getattr(rule, "actions", None) or []:
        text = str(action).strip()
        if not text.lower().startswith("notify:"):
            continue
        target = text.split(":", 1)[1].strip().lower()
        if not target:
            continue
        if channel_id and target == channel_id:
            return True
        if channel_type and target == channel_type:
            return True
    return False


def _rule_matches(rule, record, meta: Dict[str, Any]) -> bool:
    if not bool(getattr(rule, "enabled", True)):
        return False
    camera = str(getattr(rule, "camera", "") or "").strip()
    if camera and camera != "*" and camera != record.camera_id:
        return False
    zone = str(getattr(rule, "zone", "") or "").strip()
    if zone and zone != "*":
        if record.zone is None or str(record.zone).strip().lower() != zone.lower():
            return False
    when = [
        str(token).strip().lower()
        for token in (getattr(rule, "when", None) or [])
        if str(token).strip()
    ]
    if not when:
        return True
    tokens = _record_tokens(record, meta)
    return all(token in tokens for token in when)


def channel_matches(
    channel,
    record,
    meta: Optional[Dict[str, Any]] = None,
    rules: Iterable[Any] = (),
    now: Optional[Any] = None,
) -> bool:
    """Decide whether a record may be delivered to one channel."""
    if not bool(getattr(channel, "enabled", True)):
        return False
    meta = meta if isinstance(meta, dict) else {}

    events = [
        str(value).strip().lower()
        for value in (getattr(channel, "events", None) or [])
        if str(value).strip()
    ]
    if events and "*" not in events:
        event_type = str(record.type or "").strip().lower()
        if event_type not in events:
            return False

    cameras = [
        str(value).strip()
        for value in (getattr(channel, "cameras", None) or [])
        if str(value).strip()
    ]
    if cameras and "*" not in cameras and str(record.camera_id) not in cameras:
        return False

    persons = list(getattr(channel, "persons", None) or [])
    if persons:
        if record.person_id is None:
            return False
        try:
            person_id = int(record.person_id)
            allowed = {int(value) for value in persons}
        except (TypeError, ValueError):
            return False
        if person_id not in allowed:
            return False

    roles = [
        str(value).strip().lower()
        for value in (getattr(channel, "roles", None) or [])
        if str(value).strip()
    ]
    role = str(meta.get("role") or "").strip().lower()
    if roles and (not role or role not in roles):
        return False

    zones = [
        str(value).strip().lower()
        for value in (getattr(channel, "zones", None) or [])
        if str(value).strip()
    ]
    if zones:
        zone = str(record.zone or "").strip().lower()
        if not zone or zone not in zones:
            return False

    role_alert = bool(meta.get("role_alert"))
    if "role_alert" not in meta:
        role_alert = role == "blocked"
    if bool(getattr(channel, "watchlist_only", False)):
        watchlist = bool(meta.get("watchlist")) or role_alert
        if not watchlist:
            return False

    min_score = getattr(channel, "min_score", None)
    if min_score is not None and record.score is not None:
        try:
            if float(record.score) < float(min_score):
                return False
        except (TypeError, ValueError):
            pass

    quiet_hours = str(getattr(channel, "quiet_hours", "") or "").strip()
    if quiet_hours and in_quiet_hours(quiet_hours, _now_local(now)):
        return False

    relevant = []
    for rule in rules or ():
        if not bool(getattr(rule, "enabled", True)):
            continue
        if _rule_targets_channel(rule, channel):
            relevant.append(rule)
    if relevant:
        return any(_rule_matches(rule, record, meta) for rule in relevant)
    return True
