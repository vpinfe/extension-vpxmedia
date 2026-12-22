"""A stand-in for the vpxmedia service that answers as its published API describes (spec 1.6)."""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs, urlsplit

KEY = "vpxm_test_key"
FILES = "https://media.vpinplay.com/media"


def entry(name: str, kind: str, *, main: bool = False, sha1: str = "", size: int = 10) -> dict:
    return {"name": name, "alt": "", "main": main, "kind": kind, "size": size,
            "sha1": sha1 or f"sha-{name}", "url": f"{FILES}/{name}"}


TABLES = [{"folder": "Attack from Mars (Bally 1995)", "name": "Attack from Mars",
           "vps_id": "abc123", "also": ["abc999"], "media": {
               "Wheel": [entry("wheel.png", "image", main=True), entry("wheel2.png", "image"),
                         entry("wheel3.png", "image")],
               "Topper": [entry("topper.png", "image", main=True),
                          entry("topper.mp4", "video")],
               "GameInfo": [entry("info.png", "image", main=True)],
               "Other": [entry("misc.zip", "other", main=True)]}}]


class Reply:
    def __init__(self, status: int, body: dict, headers: dict | None = None) -> None:
        self.status_code, self.body, self.headers = status, body, headers or {}
        self.closed = False

    def json(self) -> dict:
        return self.body

    def close(self) -> None:
        self.closed = True


class Service:
    """Records every call so a test can say what was sent and where.  `library` keeps the
    tables by folder; `put` and `drop` change them as the service would, each moving the
    cursor, and `busy` answers the list with that status and a Retry-After."""

    def __init__(self, key: str = KEY, tables: list | None = None) -> None:
        self.key = key
        self.calls: list[tuple[str, dict]] = []
        self.posts: list[tuple[str, Any, dict]] = []
        self.scan: dict[str, Any] = {}
        self.status = "matched"
        self.items: list[dict] = []
        self.reports: list[dict] = []
        self.library: dict[str, dict] = {}
        self.version = 1
        self._log: list[tuple[int, str, dict | None]] = []
        self.busy: tuple[int, str] | None = None
        self.rebuilt = False
        for one in TABLES if tables is None else tables:
            self.library[str(one["folder"])] = one

    def put(self, table: dict) -> None:
        self.version += 1
        self.library[str(table["folder"])] = table
        self._log.append((self.version, str(table["folder"]), table))

    def drop(self, folder: str) -> None:
        self.version += 1
        self.library.pop(folder, None)
        self._log.append((self.version, folder, None))

    def lists(self) -> list[tuple[str, dict]]:
        return [call for call in self.calls if "/api/v1/library" in call[0]]

    def __call__(self, url: str, *, timeout: int = 15, headers: dict | None = None) -> Reply:
        sent = dict(headers or {})
        self.calls.append((url, sent))
        if sent.get("Authorization") != f"Bearer {self.key}":
            return Reply(401, {"error": "invalid key"})
        parts = urlsplit(url)
        if parts.path == "/api/v1/me":
            return Reply(200, {"user": "someone", "role": "member", "server_version": "1",
                               "spec_version": "1.6", "formats": [], "standard_types": []})
        if parts.path.startswith("/api/v1/scans/"):
            return self._scan(parts.path.split("/")[4:])
        if parts.path != "/api/v1/library":
            return Reply(404, {"error": "not found"})
        if self.busy:
            status, wait = self.busy
            return Reply(status, {"error": "building"}, {"Retry-After": wait})
        etag = f'"c{self.version}"'
        if sent.get("If-None-Match") == etag:
            return Reply(304, {}, {"ETag": etag})
        since = parse_qs(parts.query).get("since", [""])[0]
        known = since[1:].isdigit() and since.startswith("c") and not self.rebuilt
        if not known:
            return Reply(200, {"cursor": f"c{self.version}", "full": True,
                               "tables": list(self.library.values()), "removed": []},
                         {"ETag": etag})
        after = int(since[1:])
        changed = {folder: table for number, folder, table in self._log if number > after}
        return Reply(200, {"cursor": f"c{self.version}", "full": False,
                           "tables": [one for one in changed.values() if one],
                           "removed": [folder for folder, one in changed.items() if not one]},
                     {"ETag": etag})


    def post(self, url: str, payload: Any = None, *, timeout: int = 15,
             headers: dict | None = None) -> Reply:
        """`POST /scans` and `POST /scans/<id>/report`, as spec 1.5 has them."""
        sent = dict(headers or {})
        self.posts.append((url, payload, sent))
        if sent.get("Authorization") != f"Bearer {self.key}":
            return Reply(401, {"error": "invalid key"})
        parts = urlsplit(url).path.split("/")[3:]
        if parts == ["scans"]:
            if not (payload.get("format") == 1 and payload.get("profile")
                    and payload.get("tables")):
                return Reply(400, {"error": "bad scan"})
            self.scan = {"id": "scan1", "payload": payload}
            return Reply(200, {"scan_id": "scan1", "status": "matched",
                               "profile": payload["profile"], "other_client": False,
                               "summary": {},
                               "review_url": "https://media.vpinplay.com/review/scan1"})
        if len(parts) == 3 and parts[2] == "report":
            self.reports.append(payload)
            self.status = "done"
            return Reply(200, {"scan_id": parts[1], "status": "done", "counts": {}})
        return Reply(404, {"error": "no such call"})

    def _scan(self, parts: list[str]) -> Reply:
        if not self.scan or parts[0] != self.scan["id"]:
            return Reply(404, {"error": "no such scan"})
        if len(parts) == 1:
            return Reply(200, {"scan_id": parts[0], "status": self.status})
        if parts[1] == "plan":
            if self.status != "selected":
                return Reply(409, {"error": "not sent yet"})
            return Reply(200, {"scan_id": parts[0], "time": "now", "items": self.items,
                               "skipped": []})
        return Reply(404, {"error": "no such call"})


def patched(service: Any) -> Any:
    from contextlib import ExitStack, contextmanager
    from unittest.mock import patch

    @contextmanager
    def both() -> Any:
        with ExitStack() as stack:
            stack.enter_context(patch("extensions.vpxmedia.client.get_response", service))
            if hasattr(service, "post"):
                stack.enter_context(patch("extensions.vpxmedia.client.post_response", service.post))
            yield service

    return both()
