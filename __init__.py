"""VPXMedia: the media library at media.vpinplay.com, as an Online source that needs a key."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from common.extensions.contract import Unavailable, may_fetch, why

from . import client, sync
from .library import RETRY_AFTER, Library

logger = logging.getLogger("vpinfe.ext.vpxmedia")

# How long a failed reach counts against the source, so the sources list does not claim it
# is ready while the service is down.
UNREACHABLE_FOR = 60.0


def register(ctx: Any) -> None:
    held = _Held(ctx)

    def check(values: dict) -> None:
        key = str(values.get("api_key") or "").strip()
        if key:
            held.verify(key)

    def check_settings(values: dict) -> None:
        check(values)
        name = " ".join(str(values.get("profile") or "").split())
        if name and not sync.valid_profile(name):
            raise ValueError(ctx.t("error.profile"))

    ctx.ui.settings([{"key": "api_key", "type": "secret"},
                     {"key": "profile", "type": "string", "default": sync.default_profile()}],
                    check=check_settings)
    ctx.ui.link("get_key", client.SITE)
    ctx.ui.action("test", _Test(held), icon="wifi", tier="library")
    ctx.ui.action("set_key", _SetKey(held), icon="lock", tier="library")
    syncing = sync.Sync(ctx, held)
    ctx.ui.action("sync", _Review(held, syncing), icon="sync", tier="library")
    ctx.ui.needs({"needs_key": {"action": "set_key", "tone": "accent"}},
                 lambda: [] if held.key() else [{"kind": "needs_key", "count": 1,
                                                 "token": "no_key"}])
    ctx.sources.contribute(
        client.ID, "VPXMedia", sorted(client.KINDS),
        offers_all=held.offers_all, state=held.state,
        refresh=held.refresh, roles=["search", "fill", "sync"], hosts=sorted(client.HOSTS),
        automatic=[["automatic", "get_media_for_new_games"]],
        sends=ctx.t("sends"), url=client.SITE)
    syncing.resume()


class _Held:
    """The key and what the last call to the service found out about it."""

    def __init__(self, ctx: Any) -> None:
        self._ctx = ctx
        self._refused = ""
        self._failed_at = 0.0
        self._list = Library()
        self._turn = threading.Lock()
        self.reading: threading.Thread | None = None

    def key(self) -> str:
        return str(self._ctx.config.get("api_key") or "").strip()

    def verify(self, key: str) -> None:
        """Raise the line a person reads when the service does not take `key`."""
        try:
            client.me(key)
        except client.KeyRefused:
            self._refused = key.strip()
            raise ValueError(self._ctx.t("error.refused")) from None
        except Exception:
            raise Unavailable(self._ctx.t("error.unreachable")) from None
        self._refused = ""
        self._failed_at = 0.0
        self._read_soon(key)

    def _read_soon(self, key: str) -> None:
        """Read the list now that a key is accepted, so what it holds is counted before the
        next hourly wake.  The key is passed in because the setting may not be saved yet."""
        def read() -> None:
            try:
                if self._list.due():
                    self._read(key)
            except Exception:  # noqa: BLE001 - the hourly refresh asks again
                logger.debug("VPXMedia could not be read yet", exc_info=True)

        self.reading = threading.Thread(target=read, name="vpxmedia-list", daemon=True)
        self.reading.start()

    def mark_refused(self) -> None:
        self._refused = self.key()

    def state(self) -> str:
        key = self.key()
        if not key or key == self._refused:
            return "needs_setup"
        if time.monotonic() - self._failed_at < UNREACHABLE_FOR and self._failed_at:
            return "unreachable"
        return "ready"

    def refresh(self, config: object = None) -> bool:
        """Read the list when none is held or the one held is a day old, for core to call.
        True when the list changed.  A refused key, a wait the service asked for and a failed
        read keep what is held and raise nothing."""
        key = self.key()
        if not key or key == self._refused or not may_fetch() or not self._list.due():
            return False
        try:
            return self._read(key)
        except Exception:  # noqa: BLE001 - a failed read keeps the list and is tried again
            logger.debug("VPXMedia could not be read; will try again", exc_info=True)
            return False

    def offers_all(self, who: dict) -> dict[str, list[dict[str, Any]]]:
        """What the list holds for the game's VPS entry, by kind.  Answers from what is
        held, and reads the list once if none is and the ask may fetch.  Raises Unavailable
        where the list is wanted and cannot be had, so that reads as unasked, not as nothing."""
        vps_id = str(who.get("vps_id") or "").strip()
        key = self.key()
        if not (vps_id and key) or key == self._refused:
            return {}
        if not self._list.held():
            if not may_fetch():
                return {}
            try:
                if self._list.due():
                    self._read(key)
            except Unavailable:
                pass
            if not self._list.held():
                if key == self._refused:
                    return {}
                raise Unavailable(self._ctx.t("error.unreachable"))
        return client.offers_by_kind(
            self._list.tables_for(vps_id),
            lambda number: self._ctx.t("alternate", count=number))

    def _read(self, key: str) -> bool:
        with self._turn:
            return self._read_held(key)

    def _read_held(self, key: str) -> bool:
        try:
            got = client.library(key, self._list.cursor, self._list.etag)
        except client.KeyRefused:
            self._refused = key
            logger.warning("VPXMedia did not accept the key")
            raise Unavailable(self._ctx.t("error.refused")) from None
        except client.Building as exc:
            self._list.wait(exc.wait)
            logger.info("VPXMedia asked for %.0f seconds before the list is asked for again",
                        exc.wait)
            raise
        except Exception:
            self._failed_at = time.monotonic()
            self._list.wait(RETRY_AFTER)
            raise
        self._failed_at = 0.0
        if got is None:
            self._list.unchanged()
            return False
        return self._list.apply(*got)


class _Test:
    def __init__(self, held: _Held) -> None:
        self._held = held

    def ask(self, step: str) -> dict:
        return {}

    def run(self, values: dict) -> str | dict:
        key = self._held.key()
        if not key:
            return {"ok": False, "reason": self._held._ctx.t("test.no_key")}
        try:
            self._held.verify(key)
        except (ValueError, Unavailable) as exc:
            return {"ok": False, "reason": why(exc)}
        return self._held._ctx.t("test.accepted")


class _SetKey:
    """The dialog the Needs You row opens: paste the key, and it is checked before it is kept."""

    def __init__(self, held: _Held) -> None:
        self._held = held

    def ask(self, step: str) -> dict:
        ctx = self._held._ctx
        return {"help": ctx.t("action.set_key.help"), "live": True,
                "ready": False, "reason": self._nothing_typed(),
                "fields": [{"key": "api_key", "type": "secret", "setting": "api_key",
                            "set": bool(self._held.key()),
                            "label": ctx.t("settings.api_key.label")}],
                "confirm": ctx.t("action.set_key.confirm")}

    def _nothing_typed(self) -> str:
        ctx = self._held._ctx
        return ctx.t("set_key.paste_new") if self._held.key() else ctx.t("test.no_key")

    def check(self, values: dict) -> dict:
        key = str(values.get("api_key") or "").strip()
        if not key:
            return {"ready": False, "reason": self._nothing_typed()}
        return {"ready": True}

    def run(self, values: dict) -> str:
        key = str(values.get("api_key") or "").strip()
        if not key:
            raise ValueError(self._nothing_typed())
        self._held.verify(key)
        self._held._ctx.config.set("api_key", key)
        return self._held._ctx.t("set_key.done")


class _Review:
    """Review on VPXMedia: the one button of Sync."""

    def __init__(self, held: _Held, syncing: sync.Sync) -> None:
        self._held = held
        self._sync = syncing

    def ask(self, step: str) -> dict:
        ctx = self._held._ctx
        about = {"help": ctx.t("sync.sends"), "confirm": ctx.t("action.sync.confirm")}
        if not self._held.key():
            return {**about, "ready": False, "reason": ctx.t("test.no_key")}
        try:
            listed = self._sync.listing()
        except Exception as exc:  # noqa: BLE001 - what core refuses to list is said as it is
            return {**about, "ready": False, "reason": why(exc)}
        media = sum(len(one.get("media") or []) for one in listed["payload"]["tables"])
        rows = [[ctx.t("sync.row.games"), str(listed["tables"])],
                [ctx.t("sync.row.media"), str(media)]]
        if listed["left_out"]:
            rows.append([ctx.t("sync.row.left"), str(len(listed["left_out"]))])
        return {**about, "summary": rows}

    def run(self, values: dict) -> dict:
        waiting = self._held._ctx.jobs.active()
        if waiting:
            return {"job_id": waiting[0]}
        job = self._sync.start()
        return {"job_id": job.id}
