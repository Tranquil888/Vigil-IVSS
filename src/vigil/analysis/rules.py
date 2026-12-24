"""Zone, line, loiter and count rules over normalized detections."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from ..config.models import RuleConfig, VigilConfig, ZoneConfig
from .objects import ObjectDetection, event_label_for

Point = Tuple[float, float]
NormalizedRect = Tuple[float, float, float, float]


@dataclass
class RuleEvent:
    rule: str
    camera_id: str
    kind: str
    ts: float
    severity: str = "info"
    actions: List[str] = field(default_factory=list)
    zone: Optional[str] = None
    detail: Dict[str, Any] = field(default_factory=dict)

    def to_record(self):
        from ..core.records import EventRecord

        payload = dict(self.detail)
        payload.update(
            {
                "rule": self.rule,
                "kind": self.kind,
                "severity": self.severity,
                "actions": list(self.actions),
            }
        )
        return EventRecord(
            camera_id=self.camera_id,
            type="rule",
            ts_start=self.ts,
            ts_end=self.ts,
            zone=self.zone,
            detail=payload,
        )


def _point_in_polygon(point: Point, polygon: Sequence[Point]) -> bool:
    x, y = point
    inside = False
    count = len(polygon)
    if count < 3:
        return False
    j = count - 1
    for i in range(count):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        # Boundary-safe ray casting.
        intersects = ((yi > y) != (yj > y)) and (
            x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi
        )
        if intersects:
            inside = not inside
        j = i
    return inside


def _orientation(a: Point, b: Point, c: Point) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _on_segment(a: Point, b: Point, c: Point) -> bool:
    return (
        min(a[0], b[0]) - 1e-12 <= c[0] <= max(a[0], b[0]) + 1e-12
        and min(a[1], b[1]) - 1e-12 <= c[1] <= max(a[1], b[1]) + 1e-12
    )


def segments_intersect(a: Point, b: Point, c: Point, d: Point) -> bool:
    o1 = _orientation(a, b, c)
    o2 = _orientation(a, b, d)
    o3 = _orientation(c, d, a)
    o4 = _orientation(c, d, b)
    if (o1 > 0) != (o2 > 0) and (o3 > 0) != (o4 > 0):
        return True
    if abs(o1) < 1e-12 and _on_segment(a, b, c):
        return True
    if abs(o2) < 1e-12 and _on_segment(a, b, d):
        return True
    if abs(o3) < 1e-12 and _on_segment(c, d, a):
        return True
    if abs(o4) < 1e-12 and _on_segment(c, d, b):
        return True
    return False


class RuleEngine:
    def __init__(self, config_or_rules, zones: Optional[Dict[str, List[ZoneConfig]]] = None) -> None:
        if isinstance(config_or_rules, VigilConfig) or hasattr(config_or_rules, "rules"):
            config = config_or_rules
            self._config = config
            self.rules: List[RuleConfig] = list(config.rules)
            self._zones: Dict[str, List[ZoneConfig]] = {
                camera.id: list(camera.zones) for camera in config.cameras
            }
        else:
            self._config = None
            self.rules = list(config_or_rules or [])
            self._zones = {
                str(key): list(value or []) for key, value in (zones or {}).items()
            }
        self._inside: Dict[Tuple[str, str], bool] = {}
        self._loiter_start: Dict[Tuple[str, str], float] = {}
        self._loiter_fired: Dict[Tuple[str, str], bool] = {}
        self._count_active: Dict[Tuple[str, str], bool] = {}
        self._previous: Dict[Tuple[str, str], List[Point]] = {}
        self._last_fired: Dict[Tuple[str, str], float] = {}

    def reset(self, camera_id: Optional[str] = None) -> None:
        stores = (
            self._inside,
            self._loiter_start,
            self._loiter_fired,
            self._count_active,
            self._previous,
            self._last_fired,
        )
        if camera_id is None:
            for store in stores:
                store.clear()
            return
        for store in stores:
            for key in [item for item in store if item[0] == camera_id]:
                store.pop(key, None)

    def reconfigure(self, config: VigilConfig) -> None:
        self._config = config
        self.rules = list(config.rules)
        self._zones = {camera.id: list(camera.zones) for camera in config.cameras}

    @staticmethod
    def _normalize_rect(rect, image_size) -> Optional[NormalizedRect]:
        try:
            x, y, w, h = [float(value) for value in rect[:4]]
        except Exception:
            return None
        if max(abs(x), abs(y), abs(w), abs(h)) > 1.5:
            if not image_size:
                return None
            width, height = float(image_size[0]), float(image_size[1])
            if width <= 0 or height <= 0:
                return None
            x, y, w, h = x / width, y / height, w / width, h / height
        if w <= 0 or h <= 0:
            return None
        return (x, y, w, h)

    @staticmethod
    def _center(rect: NormalizedRect) -> Point:
        return (rect[0] + rect[2] / 2.0, rect[1] + rect[3] / 2.0)

    def _detections(
        self, detections: Iterable[Any], image_size
    ) -> List[Dict[str, Any]]:
        result = []
        for item in detections or ():
            if isinstance(item, ObjectDetection):
                label = item.label
                rect = item.rect
                score = item.score
            elif isinstance(item, dict):
                label = str(item.get("label") or "")
                rect = item.get("rect")
                score = float(item.get("score") or 0.0)
            else:
                label = str(getattr(item, "label", ""))
                rect = getattr(item, "rect", None)
                score = float(getattr(item, "score", 0.0) or 0.0)
            normalized = self._normalize_rect(rect, image_size)
            if normalized is None:
                continue
            result.append(
                {
                    "label": label.lower(),
                    "event_label": event_label_for(label),
                    "rect": normalized,
                    "center": self._center(normalized),
                    "score": score,
                }
            )
        return result

    @staticmethod
    def _aliases(item: Dict[str, Any]) -> set:
        aliases = {item["label"], item["event_label"]}
        if item["event_label"] == "object":
            aliases.add("object")
        aliases.update(str(value).lower() for value in item.get("aliases", ()) or ())
        return aliases

    def _zone_for(self, camera_id: str, name: str) -> Optional[ZoneConfig]:
        for zone in self._zones.get(camera_id, []):
            if zone.name == name:
                return zone
        return None

    def evaluate(
        self,
        camera_id: str,
        now: float,
        detections: Iterable[Any] = (),
        image_size: Optional[Tuple[int, int]] = None,
        faces: Iterable[Dict[str, Any]] = (),
    ) -> List[RuleEvent]:
        now = float(now)
        items = self._detections(detections, image_size)
        for face in faces or ():
            normalized = self._normalize_rect(face.get("rect"), image_size)
            if normalized is None:
                continue
            kind = str(face.get("kind") or face.get("decision") or "face").lower()
            items.append(
                {
                    "label": kind,
                    "event_label": kind,
                    "aliases": [
                        str(value).lower()
                        for value in (face.get("aliases") or ())
                    ],
                    "rect": normalized,
                    "center": self._center(normalized),
                    "score": float(face.get("score") or 0.0),
                }
            )
        fired: List[RuleEvent] = []
        for rule in self.rules:
            if not rule.enabled:
                continue
            if rule.camera and rule.camera != camera_id:
                continue
            if self._config is not None:
                try:
                    camera = self._config.camera(camera_id)
                except Exception:
                    camera = None
                if camera is not None:
                    if rule.profile and self._config.active_profile(camera, now) != rule.profile:
                        continue
                    if rule.schedule:
                        active = self._config.active_schedule(camera, now)
                        schedules = self._config._all_schedules()
                        named = schedules.get(rule.schedule)
                        if active is None or named is None or active is not named:
                            continue
            zone = None
            polygon: Optional[List[Point]] = None
            if rule.zone:
                zone = self._zone_for(camera_id, rule.zone)
                if zone is None:
                    continue
                polygon = [(float(x), float(y)) for x, y in zone.points]
            candidate_items = items
            if polygon is not None:
                candidate_items = [
                    item
                    for item in items
                    if _point_in_polygon(item["center"], polygon)
                    and not bool(getattr(zone, "exclude", False))
                ]
            when = {str(token).lower() for token in rule.when if str(token).strip()}
            if when:
                present = set()
                for item in candidate_items:
                    present.update(self._aliases(item))
                if not when.issubset(present):
                    matched = []
                else:
                    matched = [
                        item
                        for item in candidate_items
                        if self._aliases(item) & when
                    ]
            else:
                matched = list(candidate_items)
            kind = rule.kind
            if kind is None:
                if rule.line:
                    kind = "line"
                elif rule.loiter_s > 0:
                    kind = "loiter"
                elif rule.count_min > 1:
                    kind = "count"
                elif rule.zone:
                    kind = "enter"
                else:
                    kind = "presence"
            key = (camera_id, rule.name)
            previous_inside = self._inside.get(key, False)
            inside = bool(matched)
            should_fire = False
            detail: Dict[str, Any] = {
                "labels": sorted({item["label"] for item in matched}),
                "count": len(matched),
            }
            if kind == "enter":
                should_fire = inside and not previous_inside
            elif kind == "leave":
                should_fire = previous_inside and not inside
            elif kind == "presence":
                should_fire = inside and not previous_inside
            elif kind == "count":
                count_active = len(matched) >= max(1, int(rule.count_min))
                should_fire = count_active and not self._count_active.get(key, False)
                self._count_active[key] = count_active
            elif kind == "loiter":
                if inside:
                    started = self._loiter_start.get(key)
                    if started is None:
                        started = now
                        self._loiter_start[key] = started
                    detail["loiter_s"] = now - started
                    threshold_met = (now - started) >= max(0.0, float(rule.loiter_s))
                    should_fire = threshold_met and not self._loiter_fired.get(key, False)
                    if should_fire:
                        self._loiter_fired[key] = True
                else:
                    self._loiter_start.pop(key, None)
                    self._loiter_fired.pop(key, None)
            elif kind == "line" and rule.line:
                line = [(float(x), float(y)) for x, y in rule.line]
                current = [item["center"] for item in matched]
                previous = self._previous.get(key, [])
                if len(line) == 2 and previous and current:
                    used = set()
                    for point in current:
                        best_index = None
                        best_distance = None
                        for index, old in enumerate(previous):
                            if index in used:
                                continue
                            distance = (old[0] - point[0]) ** 2 + (old[1] - point[1]) ** 2
                            if best_distance is None or distance < best_distance:
                                best_distance = distance
                                best_index = index
                        if best_index is not None and best_distance is not None and best_distance <= 0.25:
                            used.add(best_index)
                            if segments_intersect(
                                previous[best_index], point, line[0], line[1]
                            ):
                                should_fire = True
                                detail["line"] = "crossed"
                                break
                self._previous[key] = current
            self._inside[key] = inside
            if should_fire:
                last = self._last_fired.get(key)
                if (
                    last is not None
                    and rule.cooldown_s > 0
                    and now - last < float(rule.cooldown_s)
                ):
                    should_fire = False
                else:
                    self._last_fired[key] = now
            if should_fire:
                fired.append(
                    RuleEvent(
                        rule=rule.name,
                        camera_id=camera_id,
                        kind=kind,
                        ts=now,
                        severity=rule.severity,
                        actions=list(rule.actions),
                        zone=rule.zone,
                        detail=detail,
                    )
                )
        return fired
