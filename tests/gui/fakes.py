"""Small stand-ins for AppContext, used only by the GUI tests."""

from __future__ import annotations

import time

from vigil.analysis.pipeline import OverlayStore
from vigil.config.models import CameraConfig, VigilConfig
from vigil.core.queues import LatestFrame
from vigil.storage.roles import DEFAULT_ROLES, ROLE_SLUG, slugify_role
from vigil.video.state import CameraState


class FakeStatus:
    available = True
    cuda = False
    detector = "dlib_hog"
    reason = "test"


class FakeManager:
    def __init__(self, camera_ids=("front",)):
        self.camera_ids = list(camera_ids)
        self._queues = {camera_id: LatestFrame() for camera_id in self.camera_ids}

    def display_queue(self, camera_id):
        return self._queues[camera_id]

    def state(self, camera_id):
        return CameraState.STREAMING


class FakeRoleStore:
    def __init__(self, people_store=None):
        self._custom = []
        self.people_store = people_store

    def list(self):
        return [dict(item) for item in DEFAULT_ROLES] + [
            dict(item) for item in self._custom
        ]

    def get(self, slug):
        value = str(slug or "").strip().lower()
        for item in self.list():
            if item["slug"] == value:
                return item
        return None

    def exists(self, slug):
        return self.get(slug) is not None

    def add(self, label, slug=None, alert=False):
        clean = " ".join(str(label or "").split())
        if not clean:
            raise ValueError("A role needs a label.")
        if len(clean) > 64:
            raise ValueError("Role labels must be 64 characters or fewer.")
        value = (
            str(slug).strip().lower()
            if slug is not None and str(slug).strip()
            else slugify_role(clean)
        )
        if not ROLE_SLUG.match(value):
            raise ValueError(
                "Role ids use lowercase letters, digits, '_' and '-' (max 32)."
            )
        if self.exists(value):
            raise ValueError("A role with id '%s' already exists." % value)
        role = {
            "slug": value,
            "label": clean,
            "alert": bool(alert),
            "builtin": False,
        }
        self._custom.append(role)
        return dict(role)

    def update(self, slug, label=None, alert=None):
        value = str(slug or "").strip().lower()
        for item in DEFAULT_ROLES:
            if item["slug"] == value:
                raise ValueError("Built-in roles cannot be changed.")
        target = None
        for item in self._custom:
            if item["slug"] == value:
                target = item
                break
        if target is None:
            raise ValueError("Role '%s' does not exist." % slug)
        if label is not None:
            clean = " ".join(str(label or "").split())
            if not clean:
                raise ValueError("A role needs a label.")
            target["label"] = clean
        if alert is not None:
            target["alert"] = bool(alert)
        return dict(target)

    def delete(self, slug):
        role = self.get(slug)
        if role is None:
            raise ValueError("Role '%s' does not exist." % slug)
        if role["builtin"]:
            raise ValueError("Built-in roles cannot be removed.")
        reassigned = 0
        if self.people_store is not None:
            for row in self.people_store._rows.values():
                if row.get("role") == role["slug"]:
                    row["role"] = "resident"
                    reassigned += 1
        self._custom = [
            item for item in self._custom if item["slug"] != role["slug"]
        ]
        return {"slug": role["slug"], "reassigned": reassigned}


class FakePeopleStore:
    def __init__(self, roles=None):
        self._rows = {
            1: {
                "id": 1,
                "name": "Ann",
                "notes": "",
                "enabled": 1,
                "alias": None,
                "role": "resident",
                "notify_enabled": 1,
                "watchlist": 0,
                "threshold_override": None,
                "avatar_path": None,
            }
        }
        self._next = 2
        self.images = {}
        self.roles = roles

    def rows(self):
        return [dict(row) for row in self._rows.values()]

    def role_for(self, person_id):
        row = self._rows.get(int(person_id))
        return row.get("role") if row else None

    def add(
        self,
        name,
        notes=None,
        enabled=True,
        *,
        alias=None,
        role="resident",
        notify_enabled=True,
        watchlist=False,
        threshold_override=None,
        avatar_path=None,
    ):
        if self.roles is not None and not self.roles.exists(role):
            raise ValueError("Unknown role: %s" % role)
        person_id = self._next
        self._next += 1
        self._rows[person_id] = {
            "id": person_id,
            "name": name,
            "notes": notes or "",
            "enabled": 1 if enabled else 0,
            "alias": alias,
            "role": role,
            "notify_enabled": 1 if notify_enabled else 0,
            "watchlist": 1 if watchlist else 0,
            "threshold_override": threshold_override,
            "avatar_path": avatar_path,
        }
        return person_id

    def update(
        self,
        person_id,
        name,
        notes=None,
        enabled=True,
        *,
        alias=None,
        role="resident",
        notify_enabled=True,
        watchlist=False,
        threshold_override=None,
        avatar_path=None,
    ):
        if self.roles is not None and not self.roles.exists(role):
            raise ValueError("Unknown role: %s" % role)
        self._rows[person_id] = {
            "id": person_id,
            "name": name,
            "notes": notes or "",
            "enabled": 1 if enabled else 0,
            "alias": alias,
            "role": role,
            "notify_enabled": 1 if notify_enabled else 0,
            "watchlist": 1 if watchlist else 0,
            "threshold_override": threshold_override,
            "avatar_path": avatar_path,
        }

    def set_avatar(self, person_id, avatar_path):
        if person_id in self._rows:
            self._rows[person_id]["avatar_path"] = avatar_path

    def delete(self, person_id):
        self._rows.pop(person_id, None)

    def count_images(self, person_id):
        return len(self.images.get(person_id, []))


class FakeReader:
    def __init__(self, store):
        self.store = store
        self._events = [
            {
                "id": 1,
                "ts_start": time.time() - 30,
                "ts_end": time.time() - 29,
                "camera_id": "front",
                "type": "stranger",
                "person_id": None,
                "unknown_cluster_id": 3,
                "score": 0.72,
                "snapshot_id": None,
            }
        ]

    def people(self):
        return self.store.rows()

    def events(
        self,
        limit=200,
        camera_id=None,
        event_type=None,
        since=None,
        alerts_only=False,
        alert_person_ids=None,
    ):
        rows = self._events
        if camera_id:
            rows = [row for row in rows if row["camera_id"] == camera_id]
        if event_type:
            rows = [row for row in rows if row["type"] == event_type]
        if since is not None:
            rows = [row for row in rows if row["ts_start"] >= since]
        if alerts_only:
            alert_ids = {int(value) for value in (alert_person_ids or [])}
            rows = [
                row
                for row in rows
                if row["type"] in ("stranger", "uncertain_face")
                or (
                    row["type"] == "known_face"
                    and row.get("person_id") is not None
                    and int(row["person_id"]) in alert_ids
                )
            ]
        return rows[:limit]

    def person_images(self, person_id):
        return self.store.images.get(person_id, [])

    def snapshots(self, limit=50):
        return []


class FakeContext:
    def __init__(self, config=None):
        self.config = config or VigilConfig(
            cameras=[CameraConfig(id="front", name="Front door", source="0")]
        )
        self.roles = FakeRoleStore()
        self.people_store = FakePeopleStore(self.roles)
        self.roles.people_store = self.people_store
        self.reader = FakeReader(self.people_store)
        self.manager = FakeManager()
        self.overlays = OverlayStore()
        self.status = FakeStatus()
        self.names = {1: "Ann"}
        self.people_meta = {
            1: {
                "id": 1,
                "name": "Ann",
                "role": "resident",
                "role_label": "Resident",
                "role_alert": False,
                "watchlist": False,
                "notify_enabled": True,
            }
        }
        self.toast_callback = None

    def refresh_people_state(self):
        for row in self.people_store.rows():
            role = self.roles.get(row.get("role")) or {}
            entry = self.people_meta.setdefault(
                int(row["id"]),
                {"id": int(row["id"]), "name": row.get("name") or ""},
            )
            entry["name"] = row.get("name") or ""
            entry["role"] = row.get("role") or "resident"
            entry["role_label"] = role.get("label") or entry["role"]
            entry["role_alert"] = bool(role.get("alert"))
            entry["watchlist"] = bool(row.get("watchlist"))
            entry["notify_enabled"] = bool(row.get("notify_enabled", 1))
        return len(self.people_meta)

    def set_toast_callback(self, callback):
        self.toast_callback = callback

    def rebuild_gallery(self):
        return len(self.people_store.rows())

    def rebuild_embeddings(self):
        return {
            "embedded": 0,
            "already": 0,
            "failed": 0,
            "people": len(self.people_store.rows()),
            "reason": "",
        }

    def add_person_photo(self, person_id, path):
        return True, "Photo added."
