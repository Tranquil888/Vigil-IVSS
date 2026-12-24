"""Database handle. One writer thread, any number of readers."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional, Union

from sqlalchemy.engine import Engine

from .schema import create_schema, make_engine


class Database:
    def __init__(self, path: Union[str, Path]) -> None:
        self.path = Path(path)
        # Staged restores are applied explicitly by the app/server startup path
        # before any Database/Reader connection exists; CLI commands that open
        # a database while a server is running must never swap it underneath.
        self.restore_result: Optional[Dict[str, Any]] = None
        self.engine: Engine = make_engine(self.path)

    def create(self) -> "Database":
        create_schema(self.engine)
        return self

    def close(self) -> None:
        self.engine.dispose()
