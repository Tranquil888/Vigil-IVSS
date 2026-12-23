"""Desktop notifications with a cooldown. Never blocks the inference thread."""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Dict, Optional, Tuple

from ..config.models import NotifyConfig
from ..core.records import EventRecord, EventType, NotificationRecord

log = logging.getLogger(__name__)

_WORTH_A_TOAST = frozenset({EventType.KNOWN_FACE, EventType.STRANGER})


class Notifier(threading.Thread):
    def __init__(
        self,
        bus=None,
        config: Optional[NotifyConfig] = None,
        toast_callback: Optional[Callable[[str, str], None]] = None,
        names: Optional[Dict[int, str]] = None,
        people_meta: Optional[Dict[int, dict]] = None,
        queue_size: int = 256,
        clock: Callable[[], float] = time.time,
    ) -> None:
        super().__init__(name="vigil-notifier", daemon=True)
        self._config = config or NotifyConfig()
        self._toast = toast_callback
        # Share the maps so a rename from the People page reaches notifications.
        self._names = names if names is not None else {}
        self._meta = people_meta if people_meta is not None else {}
        self._clock = clock
        self._queue = bus.subscribe(queue_size) if bus is not None else None
        self._bus = bus
        self._stop_event = threading.Event()
        self._last_shown: Dict[Tuple[str, str, Optional[int], Optional[int]], float] = {}
        self._last_prune = 0.0
        self.shown = 0
        self.suppressed = 0
        self.disabled = 0
        self.unavailable = 0
        self.errors = 0

    def handle(
        self, record: EventRecord, now: Optional[float] = None
    ) -> Optional[NotificationRecord]:
        if not isinstance(record, EventRecord):
            return None
        if record.type not in _WORTH_A_TOAST:
            return None
        now = self._clock() if now is None else float(now)
        self._prune_cooldowns(now)
        if record.type == EventType.KNOWN_FACE and record.person_id is not None:
            meta = self._meta.get(int(record.person_id)) or {}
            if not bool(meta.get("notify_enabled", True)):
                title, body = self._compose(record)
                notification = NotificationRecord(
                    event_id=None,
                    channel="desktop",
                    status="disabled",
                    reason="person_notify_off",
                    title=title,
                    body=body,
                )
                self.disabled += 1
                self._publish(notification)
                return notification
        title, body = self._compose(record)
        notification = NotificationRecord(
            event_id=None,
            channel="desktop",
            status="shown",
            title=title,
            body=body,
        )

        if self._toast is None:
            notification.status = "unavailable"
            notification.reason = "no_notification_channel"
            self.unavailable += 1
            self._publish(notification)
            return notification

        if not self._config.desktop_enabled:
            notification.status = "disabled"
            self.disabled += 1
        else:
            key = (
                record.camera_id,
                record.type,
                record.person_id,
                record.unknown_cluster_id,
            )
            last = self._last_shown.get(key)
            if last is not None and now - last < self._config.stranger_cooldown_s:
                notification.status = "suppressed"
                notification.reason = "cooldown"
                self.suppressed += 1
            else:
                self._last_shown[key] = now
                self.shown += 1
                self._show(notification)

        self._publish(notification)
        return notification

    def _prune_cooldowns(self, now: float) -> None:
        cooldown = float(self._config.stranger_cooldown_s)
        interval = max(60.0, cooldown)
        if now - self._last_prune < interval:
            return
        cutoff = now - cooldown
        if self._last_shown:
            self._last_shown = {
                key: timestamp
                for key, timestamp in self._last_shown.items()
                if timestamp > cutoff
            }
        self._last_prune = now

    def run(self) -> None:
        while True:
            record = self._queue.get(timeout=0.2) if self._queue is not None else None
            if record is None:
                if self._stop_event.is_set() or self._queue is None:
                    break
                continue
            try:
                self.handle(record)
            except Exception:
                self.errors += 1
                log.exception("notification failed", extra={"event": "notify.failed"})
        while self._queue is not None:
            record = self._queue.get(timeout=0)
            if record is None:
                break
            try:
                self.handle(record)
            except Exception:
                self.errors += 1
                log.exception("notification failed", extra={"event": "notify.failed"})

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        if self.is_alive() and threading.current_thread() is not self:
            self.join(timeout)
        if self.is_alive():
            log.warning(
                "notifier did not stop in time",
                extra={"event": "notify.stop_timeout"},
            )

    def stats(self) -> dict:
        return {
            "shown": self.shown,
            "suppressed": self.suppressed,
            "disabled": self.disabled,
            "unavailable": self.unavailable,
            "errors": self.errors,
            "queued": self._queue.qsize() if self._queue is not None else 0,
        }

    def set_toast_callback(self, callback: Optional[Callable[[str, str], None]]) -> None:
        self._toast = callback

    def set_config(self, config: NotifyConfig) -> None:
        self._config = config

    # -- internals -----------------------------------------------------

    def _compose(self, record: EventRecord) -> Tuple[str, str]:
        camera = self._camera_name(record.camera_id)
        if record.type == EventType.KNOWN_FACE and record.person_id is not None:
            person_id = int(record.person_id)
            meta = self._meta.get(person_id) or {}
            name = meta.get("name") or self._names.get(
                person_id, "Person %d" % person_id
            )
            alias = (meta.get("alias") or "").strip()
            role = str(meta.get("role") or "").strip().lower()
            role_alert = bool(meta.get("role_alert"))
            if "role_alert" not in meta:
                role_alert = role == "blocked"
            watchlist = bool(meta.get("watchlist")) or role_alert
            suffix = " (%s)" % alias if alias and alias.lower() != name.lower() else ""
            if watchlist:
                if role_alert:
                    label = str(meta.get("role_label") or "").strip()
                    if not label:
                        label = "Blocked" if role == "blocked" else "Alert"
                else:
                    label = "Watchlist"
                return (
                    "Vigil alert: %s" % name,
                    "%s alert: %s%s was recognised at %s."
                    % (label, name, suffix, camera),
                )
            return (
                "Vigil: %s" % name,
                "%s%s was recognised at %s." % (name, suffix, camera),
            )
        return "Vigil: unknown person", "Someone unknown was seen at %s." % camera

    @staticmethod
    def _camera_name(camera_id: str) -> str:
        return camera_id.replace("_", " ").replace("-", " ")

    def _show(self, notification: NotificationRecord) -> None:
        if self._toast is None:
            return
        try:
            self._toast(notification.title, notification.body)
        except Exception:
            self.errors += 1
            log.exception("tray toast failed", extra={"event": "notify.toast_failed"})

    def _publish(self, notification: NotificationRecord) -> None:
        if self._bus is not None:
            self._bus.publish(notification)
