"""vpxmedia: the media library at media.vpinplay.com, as an Online source that needs a key."""

from __future__ import annotations

import logging
import time
from typing import Any

from common.extensions.contract import Unavailable, may_fetch, why

from . import client, sync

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
    ctx.ui.action("forget_key", _Forget(ctx), icon="lock", tier="library")
    ctx.ui.action("set_key", _SetKey(held), icon="lock", tier="library")
    syncing = sync.Sync(ctx, held)
    ctx.ui.action("sync", _Review(held, syncing), icon="sync", tier="library")
    ctx.ui.needs({"needs_key": {"action": "set_key", "tone": "accent"}},
                 lambda: [] if held.key() else [{"kind": "needs_key", "count": 1,
                                                 "token": "no_key"}])
    ctx.sources.contribute(
        client.ID, "vpxmedia", sorted(client.KINDS),
        offers_all=held.offers_all, state=held.state,
        roles=["search", "sync"], hosts=sorted(client.HOSTS), limits=client.LIMIT,
        automatic=[["automatic", "get_media_for_new_games"]],
        sends=ctx.t("sends"), url=client.SITE)
    syncing.resume()


class _Held:
    """The key and what the last call to the service found out about it."""

    def __init__(self, ctx: Any) -> None:
        self._ctx = ctx
        self._refused = ""
        self._failed_at = 0.0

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

    def mark_refused(self) -> None:
        self._refused = self.key()

    def state(self) -> str:
        key = self.key()
        if not key or key == self._refused:
            return "needs_setup"
        if time.monotonic() - self._failed_at < UNREACHABLE_FOR and self._failed_at:
            return "unreachable"
        return "ready"

    def offers_all(self, who: dict) -> dict[str, list[dict[str, Any]]]:
        vps_id = str(who.get("vps_id") or "").strip()
        key = self.key()
        if not (vps_id and key and may_fetch()):
            return {}
        try:
            tables = client.search(key, vps_id)
        except client.KeyRefused:
            self._refused = key
            logger.warning("vpxmedia did not accept the key")
            return {}
        except Exception:
            self._failed_at = time.monotonic()
            raise
        self._failed_at = 0.0
        return client.offers_by_kind(
            tables, lambda number: self._ctx.t("alternate", count=number))


class _Test:
    def __init__(self, held: _Held) -> None:
        self._held = held

    def ask(self, step: str) -> dict:
        return {}

    def run(self, values: dict) -> str:
        key = self._held.key()
        if not key:
            return self._held._ctx.t("test.no_key")
        self._held.verify(key)
        return self._held._ctx.t("test.accepted")


class _Forget:
    def __init__(self, ctx: Any) -> None:
        self._ctx = ctx

    def ask(self, step: str) -> dict:
        return {}

    def run(self, values: dict) -> str:
        self._ctx.config.set("api_key", "")
        return self._ctx.t("forget.done")


class _SetKey:
    """The dialog the Needs You row opens: paste the key, and it is checked before it is kept."""

    def __init__(self, held: _Held) -> None:
        self._held = held

    def ask(self, step: str) -> dict:
        ctx = self._held._ctx
        return {"help": ctx.t("action.set_key.help"),
                "fields": [{"key": "api_key", "type": "secret",
                            "label": ctx.t("settings.api_key.label")}],
                "confirm": ctx.t("action.set_key.confirm")}

    def check(self, values: dict) -> dict:
        key = str(values.get("api_key") or "").strip()
        if not key:
            return {"ready": False, "reason": self._held._ctx.t("test.no_key")}
        try:
            self._held.verify(key)
        except (ValueError, Unavailable) as exc:
            return {"ready": False, "errors": {"api_key": why(exc)}}
        return {"ready": True}

    def run(self, values: dict) -> str:
        key = str(values.get("api_key") or "").strip()
        self._held.verify(key)
        self._held._ctx.config.set("api_key", key)
        return self._held._ctx.t("set_key.done")


class _Review:
    """Review on vpxmedia: the one button of Sync."""

    def __init__(self, held: _Held, syncing: sync.Sync) -> None:
        self._held = held
        self._sync = syncing

    def ask(self, step: str) -> dict:
        ctx = self._held._ctx
        if not self._held.key():
            return {"help": ctx.t("action.sync.description"), "ready": False,
                    "reason": ctx.t("test.no_key"), "confirm": ctx.t("action.sync.confirm")}
        return {"help": ctx.t("action.sync.description"), "confirm": ctx.t("action.sync.confirm")}

    def run(self, values: dict) -> dict:
        job = self._sync.start()
        return {"job_id": job.id}
