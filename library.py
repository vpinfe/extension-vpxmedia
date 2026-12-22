"""The whole vpxmedia library as this process holds it: every table with its media, found by
the VPS id of a game."""

from __future__ import annotations

import time
from typing import Any

# How long the list stands before a refresh asks the service what changed.
REFRESH_AFTER = 24 * 60 * 60
# How long a failed ask waits before the next one.
RETRY_AFTER = 5 * 60


class Library:
    """The tables by folder, the ETag and cursor of the reply that last changed them, and
    when the service was last asked.  Held in memory only: a new process reads the whole list
    once."""

    def __init__(self) -> None:
        self.cursor = ""
        self.etag = ""
        self.read_at = 0.0
        self.not_before = 0.0
        self._tables: dict[str, dict] = {}
        self._ids: dict[str, list[str]] = {}

    def held(self) -> bool:
        return bool(self.read_at)

    def due(self, now: float | None = None) -> bool:
        """Whether the service is to be asked: never asked, or the list is a day old, and
        the wait it asked for has passed."""
        now = time.monotonic() if now is None else now
        return now >= self.not_before and (
            not self.held() or now - self.read_at >= REFRESH_AFTER)

    def wait(self, seconds: float) -> None:
        self.not_before = time.monotonic() + seconds

    def apply(self, body: dict, etag: str) -> bool:
        """Take a reply: `full` replaces the list, otherwise its tables replace the ones with
        their folders and `removed` drops the rest.  True when the list is not what it was."""
        before = self._tables
        listed = {str(one["folder"]): one for one in body.get("tables") or []
                  if isinstance(one, dict) and one.get("folder")}
        if body.get("full") or not self.held():
            now = listed
        else:
            now = {**before, **listed}
            for folder in body.get("removed") or []:
                now.pop(str(folder), None)
        self._tables = now
        self._ids = _by_id(now)
        self.cursor = str(body.get("cursor") or "")
        self.etag = etag
        self.read_at = time.monotonic()
        self.not_before = 0.0
        return now != before

    def unchanged(self) -> None:
        """The service said 304: the list stands, and is a day away from being asked again."""
        self.read_at = time.monotonic()
        self.not_before = 0.0

    def tables_for(self, vps_id: str) -> list[dict]:
        return [self._tables[folder] for folder in self._ids.get(vps_id, [])]


def _by_id(tables: dict[str, dict]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for folder, table in tables.items():
        also = table.get("also")
        ids: list[Any] = [table.get("vps_id"), *(also if isinstance(also, list) else [])]
        for one in dict.fromkeys(str(one) for one in ids if one):
            found.setdefault(one, []).append(folder)
    return found
