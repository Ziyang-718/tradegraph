"""Thin wrapper around the embedded Relate database.

TradeGraph keeps everything (parties, sanctions, ownership links, trade flows,
inquiries and the embedding vectors) in ONE single-file Relate store:
data/tradegraph.rl. A single file is easy to commit, copy, hand to an agent
over MCP, and inspect with the Relate CLI.
"""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import relate

from . import config


def connect(path: Path | str | None = None, read_only: bool = False) -> relate.Connection:
    store = Path(path or config.STORE_PATH)
    if read_only and not store.exists():
        raise SystemExit(f"Store {store} not found. Run `python -m tradegraph build` first.")
    return relate.connect(str(store), read_only=read_only)


@contextmanager
def session(path: Path | str | None = None, read_only: bool = True) -> Iterator[relate.Connection]:
    db = connect(path, read_only=read_only)
    try:
        yield db
    finally:
        db.close()


def rows(db: relate.Connection, query: str, params: dict[str, Any] | None = None) -> list[dict]:
    """Run a Cypher query and return plain dict rows."""
    return db.execute(query, params or {}).data()


def batched(db: relate.Connection, query: str, items: list[dict], size: int = 2000,
            label: str = "") -> None:
    """UNWIND `items` into `query` (which must use `$rows`) in batches."""
    for start in range(0, len(items), size):
        db.execute(query, {"rows": items[start:start + size]})
    if label:
        print(f"  {label}: {len(items)}")
