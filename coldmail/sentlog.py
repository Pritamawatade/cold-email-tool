"""Append-only JSONL log of send attempts, used to avoid emailing the same address twice."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _iter_entries(path: Path) -> Iterator[dict[str, Any]]:
    if not path.is_file():
        return
    try:
        handle = path.open(encoding="utf-8", errors="replace")
    except OSError:
        return
    try:
        with handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(entry, dict):
                    yield entry
    except OSError:
        return


def load_entries(path: Path) -> list[dict[str, Any]]:
    return list(_iter_entries(path))


def sent_emails(path: Path) -> set[str]:
    """Lower-cased addresses that were sent successfully at least once."""
    return {
        str(entry.get("email", "")).strip().lower()
        for entry in _iter_entries(path)
        if str(entry.get("status", "")).strip().lower() == "sent" and entry.get("email")
    }


def append_entry(path: Path, entry: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {"timestamp": now_iso(), **entry}
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        handle.flush()
