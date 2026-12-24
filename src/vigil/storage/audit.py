"""Append-only audit trail for security and compliance relevant actions."""

from __future__ import annotations

import json
import time
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.engine import Engine

from .schema import audit_log


class AuditStore:
    def __init__(self, engine: Engine, clock: Callable[[], float] = time.time) -> None:
        self.engine = engine
        self._clock = clock

    def record(
        self,
        action: str,
        target: str = "",
        detail: Optional[Any] = None,
        *,
        username: Optional[str] = None,
        user_id: Optional[int] = None,
        ip: Optional[str] = None,
    ) -> int:
        label = str(action or "").strip()
        if not label:
            raise ValueError("audit action is required")
        encoded = None
        if detail is not None:
            encoded = json.dumps(detail, default=str, separators=(",", ":"))
        with self.engine.begin() as conn:
            result = conn.execute(
                audit_log.insert().values(
                    ts=float(self._clock()),
                    user_id=(int(user_id) if user_id is not None else None),
                    username=(str(username)[:64] if username else None),
                    action=label[:64],
                    target=str(target or "")[:255],
                    detail=encoded,
                    ip=(str(ip)[:64] if ip else None),
                )
            )
            return int(result.inserted_primary_key[0])

    @staticmethod
    def _row(row) -> Dict[str, Any]:
        item = dict(row._mapping)
        detail = item.get("detail")
        if detail:
            try:
                item["detail"] = json.loads(detail)
            except (ValueError, TypeError):
                item["detail"] = detail
        else:
            item["detail"] = None
        return item

    def list(
        self,
        limit: int = 200,
        *,
        action: Optional[str] = None,
        since: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        stmt = select(audit_log).order_by(
            audit_log.c.ts.desc(), audit_log.c.id.desc()
        )
        if action:
            stmt = stmt.where(audit_log.c.action == str(action))
        if since is not None:
            stmt = stmt.where(audit_log.c.ts >= float(since))
        stmt = stmt.limit(max(1, min(1000, int(limit))))
        with self.engine.connect() as conn:
            return [self._row(row) for row in conn.execute(stmt)]

    def count(self) -> int:
        with self.engine.connect() as conn:
            return int(
                conn.execute(select(func.count()).select_from(audit_log)).scalar()
                or 0
            )
