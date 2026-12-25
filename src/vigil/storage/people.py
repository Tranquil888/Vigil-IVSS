"""Person records edited from the GUI. Same database, short transactions."""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from sqlalchemy import delete, func, select
from sqlalchemy.engine import Engine

from .roles import RoleStore, normalize_role_slug
from .schema import person, person_image

ROLES = ("resident", "visitor", "staff", "blocked")
_UNSET = object()


def normalize_role(role: Optional[str]) -> str:
    return normalize_role_slug(role)


class PeopleStore:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self._roles = RoleStore(engine)

    def _require_role(self, role: Optional[str]) -> str:
        value = normalize_role(role)
        if not self._roles.exists(value):
            raise ValueError("Unknown role: %s" % value)
        return value

    def role_for(self, person_id: int) -> Optional[str]:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(person.c.role).where(person.c.id == int(person_id))
            ).first()
        return str(row[0]) if row is not None else None

    def add(
        self,
        name: str,
        notes: Optional[str] = None,
        enabled: bool = True,
        *,
        alias: Optional[str] = None,
        role: str = "resident",
        notify_enabled: bool = True,
        watchlist: bool = False,
        threshold_override: Optional[float] = None,
        avatar_path: Optional[str] = None,
    ) -> int:
        role_value = self._require_role(role)
        now = time.time()
        with self.engine.begin() as conn:
            result = conn.execute(
                person.insert().values(
                    name=name,
                    notes=notes,
                    enabled=1 if enabled else 0,
                    alias=alias or None,
                    role=role_value,
                    notify_enabled=1 if notify_enabled else 0,
                    watchlist=1 if watchlist else 0,
                    threshold_override=threshold_override,
                    avatar_path=avatar_path,
                    created_at=now,
                    updated_at=now,
                )
            )
            return int(result.inserted_primary_key[0])

    def update(
        self,
        person_id: int,
        name: str,
        notes: Optional[str] = None,
        enabled: bool = True,
        *,
        alias: Any = _UNSET,
        role: Any = _UNSET,
        notify_enabled: Any = _UNSET,
        watchlist: Any = _UNSET,
        threshold_override: Any = _UNSET,
        avatar_path: Any = _UNSET,
    ) -> None:
        values: Dict[str, Any] = {
            "name": name,
            "notes": notes,
            "enabled": 1 if enabled else 0,
            "updated_at": time.time(),
        }
        if alias is not _UNSET:
            values["alias"] = (str(alias).strip() or None) if alias is not None else None
        if role is not _UNSET:
            values["role"] = self._require_role(role)
        if notify_enabled is not _UNSET:
            values["notify_enabled"] = 1 if notify_enabled else 0
        if watchlist is not _UNSET:
            values["watchlist"] = 1 if watchlist else 0
        if threshold_override is not _UNSET:
            values["threshold_override"] = (
                float(threshold_override)
                if threshold_override is not None
                else None
            )
        if avatar_path is not _UNSET:
            values["avatar_path"] = avatar_path or None
        with self.engine.begin() as conn:
            conn.execute(
                person.update().where(person.c.id == person_id).values(**values)
            )

    def set_avatar(self, person_id: int, avatar_path: Optional[str]) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                person.update()
                .where(person.c.id == person_id)
                .values(avatar_path=avatar_path or None, updated_at=time.time())
            )

    def delete(self, person_id: int) -> None:
        with self.engine.begin() as conn:
            conn.execute(delete(person).where(person.c.id == person_id))

    def add_image(
        self,
        person_id: int,
        path: str,
        sha256: str,
        quality: float = 0.0,
    ) -> int:
        with self.engine.begin() as conn:
            result = conn.execute(
                person_image.insert().values(
                    person_id=person_id,
                    path=path,
                    sha256=sha256,
                    quality=float(quality),
                    added_at=time.time(),
                )
            )
            return int(result.inserted_primary_key[0])

    def count_images(self, person_id: int) -> int:
        with self.engine.connect() as conn:
            return int(
                conn.execute(
                    select(func.count())
                    .select_from(person_image)
                    .where(person_image.c.person_id == person_id)
                ).scalar()
                or 0
            )

    def images(self, person_id: int) -> List[Dict[str, Any]]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(person_image)
                .where(person_image.c.person_id == person_id)
                .order_by(person_image.c.added_at)
            )
            return [dict(row._mapping) for row in rows]

    def all_images(self) -> List[Dict[str, Any]]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(person_image).order_by(person_image.c.person_id, person_image.c.added_at)
            )
            return [dict(row._mapping) for row in rows]

    def delete_image(self, person_id: int, image_id: int) -> Optional[Dict[str, Any]]:
        with self.engine.begin() as conn:
            row = conn.execute(
                select(person_image).where(
                    person_image.c.id == int(image_id),
                    person_image.c.person_id == int(person_id),
                )
            ).first()
            if row is None:
                return None
            conn.execute(
                delete(person_image).where(person_image.c.id == int(image_id))
            )
            return dict(row._mapping)

    def find_image(self, person_id: int, sha256: str) -> Optional[Dict[str, Any]]:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(person_image)
                .where(
                    person_image.c.person_id == person_id,
                    person_image.c.sha256 == sha256,
                )
                .limit(1)
            ).first()
            return dict(row._mapping) if row is not None else None
