"""Built-in and operator-defined roles for people."""

from __future__ import annotations

import hashlib
import re
import time
import unicodedata
from typing import Any, Dict, List, Optional

from sqlalchemy import delete, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from .schema import person, role

ROLE_SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
MAX_LABEL_LENGTH = 64

DEFAULT_ROLES = (
    {"slug": "resident", "label": "Resident", "alert": False, "builtin": True},
    {"slug": "visitor", "label": "Visitor", "alert": False, "builtin": True},
    {"slug": "staff", "label": "Staff", "alert": False, "builtin": True},
    {"slug": "blocked", "label": "Blocked", "alert": True, "builtin": True},
)
BUILTIN_SLUGS = frozenset(item["slug"] for item in DEFAULT_ROLES)


def _clean_label(label: Any) -> str:
    value = " ".join(str(label or "").split())
    if not value:
        raise ValueError("A role needs a label.")
    if len(value) > MAX_LABEL_LENGTH:
        raise ValueError(
            "Role labels must be %d characters or fewer." % MAX_LABEL_LENGTH
        )
    return value


def slugify_role(label: Any) -> str:
    raw = str(label or "").strip()
    if not raw:
        raise ValueError("A role needs a label.")
    normalized = unicodedata.normalize("NFKD", raw)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
    value = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower())
    value = value.strip("-")[:32].strip("-")
    if value:
        return value
    digest = hashlib.sha256(raw.casefold().encode("utf-8")).hexdigest()[:8]
    return "role-" + digest


def normalize_role_slug(role: Any) -> str:
    value = str(role or "").strip().lower()
    if not value:
        return "resident"
    if not ROLE_SLUG.match(value):
        raise ValueError(
            "Role ids use lowercase letters, digits, '_' and '-' (max 32)."
        )
    return value


def _custom_row(row) -> Dict[str, Any]:
    mapping = row._mapping if hasattr(row, "_mapping") else row
    return {
        "slug": str(mapping["slug"]),
        "label": str(mapping["label"]),
        "alert": bool(mapping["alert"]),
        "builtin": False,
    }


class RoleStore:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def list(self) -> List[Dict[str, Any]]:
        roles = [dict(item) for item in DEFAULT_ROLES]
        with self.engine.connect() as conn:
            rows = conn.execute(
                select(role).order_by(role.c.created_at, role.c.slug)
            ).all()
        roles.extend(_custom_row(row) for row in rows)
        return roles

    def get(self, slug: str) -> Optional[Dict[str, Any]]:
        value = str(slug or "").strip().lower()
        for item in DEFAULT_ROLES:
            if item["slug"] == value:
                return dict(item)
        with self.engine.connect() as conn:
            row = conn.execute(
                select(role).where(role.c.slug == value).limit(1)
            ).first()
        return _custom_row(row) if row is not None else None

    def exists(self, slug: str) -> bool:
        return self.get(slug) is not None

    def require(self, slug: str) -> Dict[str, Any]:
        found = self.get(slug)
        if found is None:
            raise ValueError("Unknown role: %s" % str(slug or ""))
        return found

    def add(
        self,
        label: Any,
        slug: Optional[str] = None,
        alert: bool = False,
    ) -> Dict[str, Any]:
        clean = _clean_label(label)
        if slug is None or not str(slug).strip():
            value = slugify_role(clean)
        else:
            value = str(slug).strip().lower()
        if not ROLE_SLUG.match(value):
            raise ValueError(
                "Role ids use lowercase letters, digits, '_' and '-' (max 32)."
            )
        if value in BUILTIN_SLUGS:
            raise ValueError("'%s' is a built-in role." % value)
        if self.exists(value):
            raise ValueError("A role with id '%s' already exists." % value)
        try:
            with self.engine.begin() as conn:
                conn.execute(
                    role.insert().values(
                        slug=value,
                        label=clean,
                        alert=1 if alert else 0,
                        created_at=time.time(),
                    )
                )
        except IntegrityError as err:
            raise ValueError(
                "A role with id '%s' already exists." % value
            ) from err
        return {
            "slug": value,
            "label": clean,
            "alert": bool(alert),
            "builtin": False,
        }

    def update(
        self,
        slug: str,
        label: Any = None,
        alert: Optional[bool] = None,
    ) -> Dict[str, Any]:
        value = str(slug or "").strip().lower()
        if value in BUILTIN_SLUGS:
            raise ValueError("Built-in roles cannot be changed.")
        existing = self.get(value)
        if existing is None:
            raise ValueError("Role '%s' does not exist." % value)
        values: Dict[str, Any] = {}
        if label is not None:
            values["label"] = _clean_label(label)
        if alert is not None:
            values["alert"] = 1 if alert else 0
        if values:
            with self.engine.begin() as conn:
                conn.execute(
                    update(role).where(role.c.slug == value).values(**values)
                )
        return self.require(value)

    def delete(self, slug: str) -> Dict[str, Any]:
        value = str(slug or "").strip().lower()
        if value in BUILTIN_SLUGS:
            raise ValueError("Built-in roles cannot be removed.")
        if self.get(value) is None:
            raise ValueError("Role '%s' does not exist." % value)
        now = time.time()
        with self.engine.begin() as conn:
            result = conn.execute(
                update(person)
                .where(person.c.role == value)
                .values(role="resident", updated_at=now)
            )
            conn.execute(delete(role).where(role.c.slug == value))
        return {"slug": value, "reassigned": int(result.rowcount or 0)}
