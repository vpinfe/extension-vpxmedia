"""A stand-in for the vpxmedia service that answers as its published API describes (spec 1.5)."""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs, urlsplit

KEY = "vpxm_test_key"
FILES = "https://media.vpinplay.com/media"


def entry(name: str, kind: str, *, main: bool = False, sha1: str = "", size: int = 10) -> dict:
    return {"name": name, "alt": "", "main": main, "kind": kind, "size": size,
            "sha1": sha1 or f"sha-{name}", "url": f"{FILES}/{name}"}


TABLES = [{"folder": "Attack from Mars (Bally 1995)", "name": "Attack from Mars",
           "vps_id": "abc123", "media": {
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
    """Records every call so a test can say what was sent and where."""

    def __init__(self, key: str = KEY, tables: list | None = None) -> None:
        self.key, self.tables = key, TABLES if tables is None else tables
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, url: str, *, timeout: int = 15, headers: dict | None = None) -> Reply:
        sent = dict(headers or {})
        self.calls.append((url, sent))
        if sent.get("Authorization") != f"Bearer {self.key}":
            return Reply(401, {"error": "invalid key"})
        parts = urlsplit(url)
        if parts.path == "/api/v1/me":
            return Reply(200, {"user": "someone", "role": "member", "server_version": "1",
                               "spec_version": "1.5", "formats": [], "standard_types": []})
        found = parse_qs(parts.query).get("vps_id", [""])[0]
        match = [one for one in self.tables if one["vps_id"] == found]
        return Reply(200, {"tables": match, "more": False})


def patched(service: Any) -> Any:
    from unittest.mock import patch

    return patch("extensions.vpxmedia.client.get_response", service)
