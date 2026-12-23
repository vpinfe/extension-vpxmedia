"""The VPXMedia web service: the key check and the whole-library list, as its published API
describes."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from urllib.parse import quote

from common.extensions.contract import Unavailable, get_response, post_response, why

ID = "vpxmedia"
HOST = "media.vpinplay.com"
SITE = f"https://{HOST}"
API = f"{SITE}/api/v1"
HOSTS = frozenset({HOST})
# What a wait the service asks for may be at most, so a bad header cannot park the list for days.
LONGEST_WAIT = 24 * 60 * 60
# The wait taken where the service says to wait and gives no time.
UNSAID_WAIT = 10 * 60
AGENT = "vpinfe-vpxmedia/1.0"
SEND_TIMEOUT = 120
VERSION = "1.0"

# VPXMedia type -> the file's own `kind` -> VPinFE kind. A type or a kind not listed is not
# offered.
TYPES: dict[str, dict[str, str]] = {
    "Wheel": {"image": "wheel"},
    "Logo": {"image": "logo"},
    "Audio": {"audio": "audio"},
    "AudioLaunch": {"audio": "audio_launch"},
    "Topper": {"image": "topper", "video": "topper_video"},
    "Loading": {"image": "loading_image", "video": "loading"},
    "RealDMD": {"image": "real_dmd", "video": "real_dmd_video"},
    "RealColorDMD": {"image": "real_dmd_color", "video": "real_dmd_color_video"},
    "GameInfo": {"image": "flyer"},
    "GameHelp": {"image": "instruction_card"},
}
KINDS = frozenset(kind for named in TYPES.values() for kind in named.values())


class KeyRefused(Exception):  # noqa: N818
    """The service answered 401: the key is wrong, replaced or disabled."""


class Gone(Unavailable):
    """The service no longer has what was asked for: a scan it has let go of."""


class Conflict(Unavailable):
    """The scan is in a state that cannot give this: no plan yet, or already pulled."""


class Building(Unavailable):
    """The service asked for the list to be tried again later: it is building it (503) or the
    account asked too often (429).  `wait` is the seconds it named."""

    def __init__(self, message: str, wait: float) -> None:
        super().__init__(message)
        self.wait = wait


def _ask(call: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """`call`, with a failure to reach the service worded as that service's own: the host's
    line for it names no one, and the person is told it could not be reached, not by whom."""
    try:
        return call(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001 - requests raises a family of them
        raise Unavailable(why(exc, at=SITE)) from None


def _headers(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key.strip()}", "User-Agent": AGENT}


def _read(response: Any) -> Any:
    try:
        if response.status_code == 401:
            raise KeyRefused()
        if response.status_code in (404, 410):
            raise Gone(_said(response))
        if response.status_code == 409:
            raise Conflict(_said(response))
        if response.status_code >= 400:
            raise Unavailable(_said(response))
        return response.json()
    except ValueError as exc:
        raise Unavailable(why(exc)) from None
    finally:
        response.close()


def _answer(key: str, path: str) -> Any:
    """The JSON of one call. Raises KeyRefused on a 401 and Unavailable where the service
    gave nothing readable; a wait it asks for raises core's HostQuietError."""
    return _read(_ask(get_response, f"{API}{path}", headers=_headers(key)))


def _send(key: str, path: str, payload: Any) -> Any:
    """`_answer` for a POST with a JSON body."""
    return _read(_ask(post_response, f"{API}{path}", payload, headers=_headers(key),
                      timeout=SEND_TIMEOUT))


def _said(response: Any) -> str:
    try:
        return str(response.json().get("error") or response.status_code)
    except (ValueError, AttributeError):
        return str(response.status_code)


def me(key: str) -> dict:
    """Who the key belongs to. Raises KeyRefused where the service does not accept it."""
    return _answer(key, "/me")


def library(key: str, cursor: str = "", etag: str = "") -> tuple[dict, str] | None:
    """The whole list, or with `cursor` what changed since the reply that gave it, and the
    reply's ETag.  None where the service answers 304: nothing changed.  Raises KeyRefused on
    a 401, Building where it asks for a wait, and Unavailable where it gave nothing readable."""
    from urllib.parse import quote

    path = f"{API}/library?type={','.join(TYPES)}"
    if cursor:
        path += f"&since={quote(cursor, safe='')}"
    headers = {**_headers(key), "Accept-Encoding": "gzip"}
    if etag:
        headers["If-None-Match"] = etag
    response = _ask(get_response, path, headers=headers)
    try:
        if response.status_code == 304:
            return None
        if response.status_code == 401:
            raise KeyRefused()
        if response.status_code in (429, 503):
            raise Building(_said(response), _waited(response))
        if response.status_code >= 400:
            raise Unavailable(_said(response))
        body = response.json()
        if not (isinstance(body, dict) and isinstance(body.get("tables"), list)):
            raise Unavailable(str(response.status_code))
        return body, str(response.headers.get("ETag") or "")
    except ValueError as exc:
        raise Unavailable(why(exc)) from None
    finally:
        response.close()


def _waited(response: Any) -> float:
    try:
        said = float(response.headers.get("Retry-After"))
    except (TypeError, ValueError):
        return UNSAID_WAIT
    return min(max(said, 1.0), LONGEST_WAIT)


def offers_by_kind(tables: list[dict], alternate: Callable[[int], str]
                   ) -> dict[str, list[dict[str, Any]]]:
    """What the tables list, as offers by VPinFE kind. The first main file of a kind is its
    main offer; every other file of it is an alternate, labeled by `alternate(n)`, numbered
    in the order listed."""
    found: dict[str, list[dict[str, Any]]] = {}
    for table in tables:
        media = table.get("media")
        if not isinstance(media, dict):
            continue
        vps_id = str(table.get("vps_id") or "")
        page = f"{SITE}/#{quote(vps_id, safe='')}" if vps_id else ""
        for named, files in media.items():
            if not isinstance(files, list):
                continue
            for one in files:
                kind = TYPES.get(named, {}).get(str(one.get("kind")) if isinstance(one, dict)
                                                else "")
                offer = _offer(one) if kind else None
                if kind and offer:
                    held = found.setdefault(kind, [])
                    main = bool(one.get("main")) and not any(row["main"] for row in held)
                    offer["main"] = main
                    others = sum(not row["main"] for row in held)
                    offer["label"] = "" if main else alternate(others + 1)
                    offer["page"] = page
                    held.append(offer)
    return found


def _offer(one: dict) -> dict[str, Any] | None:
    url, digest, length = one.get("url"), one.get("sha1"), one.get("size")
    if not (isinstance(url, str) and url and isinstance(digest, str) and digest
            and isinstance(length, int) and not isinstance(length, bool) and length >= 0):
        return None
    name = one.get("name")
    return {"url": url, "name": name if isinstance(name, str) else "", "bytes": length,
            "hash": digest, "hash_algorithm": "sha1", "version": digest}


# VPinFE kind -> the type VPXMedia knows it by, for what Sync lists.
SYNC_TYPES: dict[str, str] = {kind: named for named, files in TYPES.items()
                              for kind in files.values()}


def open_scan(key: str, payload: dict) -> dict:
    """Send a listing. Answers `{scan_id, status, review_url, ...}`."""
    return _send(key, "/scans", payload)


def scan_state(key: str, scan_id: str) -> dict:
    return _answer(key, f"/scans/{_part(scan_id)}")


def plan(key: str, scan_id: str) -> dict:
    return _answer(key, f"/scans/{_part(scan_id)}/plan")


def report(key: str, scan_id: str, items: list[dict]) -> dict:
    return _send(key, f"/scans/{_part(scan_id)}/report", {"items": items})


def _part(value: str) -> str:
    from urllib.parse import quote

    return quote(str(value), safe="")
