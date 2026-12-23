"""VPXMedia: the media library at media.vpinplay.com, as an Online source that needs a key."""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from datetime import UTC, datetime
from typing import Any

from common.extensions.contract import Unavailable, may_fetch, why

from . import client, sync
from .library import RETRY_AFTER, Library

logger = logging.getLogger("vpinfe.ext.vpxmedia")

# How long a failed reach counts against the source, so the sources list does not claim it
# is ready while the service is down.
UNREACHABLE_FOR = 60.0

# A sync that took files in this long before the last check is dated on its own line.
EARLIER = 60.0


def register(ctx: Any) -> None:
    held = _Held(ctx)
    syncing = sync.Sync(ctx, held)
    held.syncing = syncing
    media = _Media(ctx, held, syncing)

    def check(values: dict) -> None:
        key = str(values.get("api_key") or "").strip()
        if key:
            held.verify(key)

    ctx.ui.settings([{"key": "api_key", "type": "secret", "link": "get_key",
                      "shown": lambda: not held.usable()}], check=check)
    ctx.ui.link("get_key", client.SITE)
    ctx.ui.action("first_list", _FirstList(ctx, syncing, opens=True), icon="upload",
                  hidden=True, tier="library")
    ctx.ui.action("schedule_list", _FirstList(ctx, syncing), icon="upload",
                  hidden=True, tier="library")
    ctx.ui.action("undo", _Undo(ctx, syncing), icon="history", hidden=True, tier="library")
    ctx.ui.section("media", media.read, save=media.save, acts=media.acts, fills="",
                   tier="library")
    needs = {"needs_key": {"setting": "api_key", "tone": "accent"},
             "refused": {"setting": "api_key", "tone": "accent"}}
    ctx.ui.needs(needs, held.needs)
    ctx.sources.contribute(
        client.ID, "VPXMedia", sorted(client.KINDS),
        offers_all=held.offers_all, state=held.state,
        refresh=held.refresh, roles=["search", "fill", "sync"], hosts=sorted(client.HOSTS),
        automatic=[["automatic", "get_media_for_new_games"]],
        sends=ctx.t("sends"), url=client.SITE, key_setting="api_key", reason=held.reason)


class _Held:
    """The key and what the last call to the service found out about it."""

    def __init__(self, ctx: Any) -> None:
        self._ctx = ctx
        self.syncing: sync.Sync | None = None
        self._failed_at = 0.0
        self._list = Library()
        self._turn = threading.Lock()
        self.reading: threading.Thread | None = None

    def key(self) -> str:
        return str(self._ctx.config.get("api_key") or "").strip()

    def _mark(self, key: str) -> str:
        return hashlib.sha256(key.strip().encode("utf-8")).hexdigest()

    def refused(self) -> bool:
        """The saved key is one the service turned away. Kept on disk, so a restart does not
        forget it, and it ends by itself when the key is replaced."""
        key = self.key()
        return bool(key) and str(self._ctx.config.get("refused") or "") == self._mark(key)

    def usable(self) -> bool:
        return bool(self.key()) and not self.refused()

    def verify(self, key: str) -> None:
        """Raise the line a person reads when the service does not take `key`."""
        try:
            client.me(key)
        except client.KeyRefused:
            raise ValueError(self._ctx.t(
                "error.refused_kept" if self.usable() else "error.refused")) from None
        except Exception:
            raise Unavailable(self._ctx.t("error.unreachable")) from None
        self._failed_at = 0.0
        if str(self._ctx.config.get("refused") or "") == self._mark(key):
            self._ctx.config.set("refused", "")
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
        if self.key():
            self._ctx.config.set("refused", self._mark(self.key()))

    def state(self) -> str:
        if not self.usable():
            return "needs_key"
        if time.monotonic() - self._failed_at < UNREACHABLE_FOR and self._failed_at:
            return "unreachable"
        return "ready"

    def reason(self) -> str:
        return self._ctx.t("reason.refused") if self.refused() else self._ctx.t("reason.no_key")

    def needs(self) -> list[dict[str, Any]]:
        if not self.key():
            return [{"kind": "needs_key", "count": 1, "token": "no_key"}]
        if self.refused():
            return [{"kind": "refused", "count": 1, "token": self._mark(self.key())[:12]}]
        return []

    def refresh(self, config: object = None) -> bool:
        """Read the list when none is held or the one held is a day old, for core to call.
        True when the list changed.  A refused key, a wait the service asked for and a failed
        read keep what is held and raise nothing."""
        key = self.key()
        if self.syncing is not None:
            self.syncing.scheduled()
        if not self.usable() or not may_fetch() or not self._list.due():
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
        if not (vps_id and key) or self.refused():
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
                if self.refused():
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
            if key == self.key():
                self.mark_refused()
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


class _FirstList:
    """The first list sent to VPXMedia: what it holds is shown, and it goes on the person's
    word."""

    def __init__(self, ctx: Any, syncing: sync.Sync, opens: bool = False) -> None:
        self._ctx = ctx
        self._sync = syncing
        self._opens = opens

    def ask(self, step: str) -> dict:
        about = {"title": self._ctx.t("first_list.title"), "help": self._ctx.t("sync.sends"),
                 "confirm": self._ctx.t("first_list.confirm"),
                 "failed": self._ctx.t("failed.send")}
        try:
            return {**about, "summary": self._sync.summary()}
        except Exception as exc:  # noqa: BLE001 - what core refuses to list is said as it is
            return {**about, "ready": False, "reason": why(exc)}

    def run(self, values: dict) -> dict:
        self._sync.send()
        said: dict[str, Any] = {"message": self._ctx.t("sync.listed")}
        url = str((self._sync.held() or {}).get("review_url") or "")
        if self._opens and url:
            said["url"] = url
        return said


class _Undo:
    """Undo the last sync, after asking."""

    def __init__(self, ctx: Any, syncing: sync.Sync) -> None:
        self._ctx = ctx
        self._sync = syncing

    def ask(self, step: str) -> dict:
        t = self._ctx.t
        return {"title": t("undo.ask"), "help": t("undo.says"), "confirm": t("sync.undo"),
                "failed": t("failed.undo")}

    def run(self, values: dict) -> str:
        done = self._ctx.games.sync_undo(str(self._sync.got().get("job") or ""))
        left = int((done or {}).get("left") or 0)
        self._sync.undone()
        t = self._ctx.t
        return t("undo.done_left", count=left) if left else t("undo.done")


def _stamp(at: Any) -> str:
    return datetime.fromtimestamp(float(at), UTC).isoformat()


class _Media:
    """The Media section: choose files on VPXMedia, and when VPinFE fetches them."""

    def __init__(self, ctx: Any, held: _Held, syncing: sync.Sync) -> None:
        self._ctx = ctx
        self._held = held
        self._sync = syncing
        self.acts = {"choose": self._choose, "add_new": self._add_new,
                     "sync_now": self._sync_now, "undo": self._undo,
                     "enter_key": self._enter_key}

    def _running(self) -> Any:
        job = self._sync.job
        return job if job is not None and job.state == "running" else None

    def read(self) -> dict | None:
        if not self._held.key():
            return None
        running = self._running()
        t = self._ctx.t
        actions = [{"key": "choose", "label": t("choose.button"),
                    "description": t("choose.replaces"), "icon": "fact_check", "out": True,
                    "url": self._site()}]
        unsent = self._sync.unsent()
        if unsent:
            actions.append({"key": "add_new", "label": t("add_new.label", count=unsent),
                            "description": t("add_new.help"), "icon": "playlist_add"})
        return {"actions": actions,
                "busy": running is not None,
                "groups": [{"title": self._ctx.t("sync.heading"),
                            "fields": self._fields(),
                            "facts": [self._last_fact(running)]}]}

    def _site(self) -> str:
        """The address Choose opens, so the page can draw a plain link: a browser opens a tab
        from the click itself, not from an answer."""
        return str((self._sync.held() or {}).get("review_url") or "")

    def _fields(self) -> list[dict]:
        t = self._ctx.t
        every: dict[str, Any] = {
            "key": "sync_every", "type": "select", "label": t("sync.every.label"),
            "help": t("sync.every.help"), "value": self._sync.every(),
            "choices": [[one, t(f"sync.every.{one}")] for one in sync.EVERIES]}
        if self._sync.held() is None:
            every["opens"] = "schedule_list"
        return [every,
                {"key": "profile", "type": "string", "label": t("sync.profile.label"),
                 "value": self._sync.profile()}]

    def _last_fact(self, running: Any) -> dict:
        t = self._ctx.t
        last, got = self._sync.last(), self._sync.got()
        fact: dict[str, Any] = {"label": t("sync.last"), "kind": "text", "value": t("sync.never"),
                                "act": {"key": "sync_now", "label": t("sync.now"),
                                        "icon": "sync"}}
        lines: list[dict] = []
        if running is not None:
            fact["value"] = ""
            lines.append({"kind": "link", "text": running.message or t("sync.checking"),
                          "job": running.id})
            if running.pct:
                lines.append({"kind": "bar", "text": "", "value": running.pct / 100})
        else:
            if last.get("at"):
                fact.update(kind="ago", value=_stamp(last["at"]))
            refused = self._held.refused()
            if last.get("state") == "failed" or refused:
                reason = str(last.get("reason") or "") if not refused else t("error.refused")
                chip: dict[str, Any] = {"kind": "chip", "text": t("sync.failed"),
                                        "tier": "bad", "reason": ""}
                if refused:
                    chip["act"] = {"key": "enter_key", "label": t("sync.enter_key"),
                                   "icon": "lock"}
                lines.append(chip)
                if reason:
                    lines.append({"kind": "text", "text": reason})
            held = self._sync.held() or {}
            if held.get("left") and held.get("job"):
                lines.append({"kind": "link", "job": str(held["job"]),
                              "text": t("sync.skipped", count=int(held["left"]))})
            earlier = _stamp(got["at"]) if got.get("at") and abs(
                float(got["at"]) - float(last.get("at") or 0)) > EARLIER else ""
            if int(got.get("unsaved") or 0):
                lines.append({"kind": "link", "job": str(got["job"]), "when": earlier,
                              "text": t("sync.unsaved", count=int(got["unsaved"]))})
            if int(got.get("added") or 0) or int(got.get("replaced") or 0):
                line: dict[str, Any] = {
                    "kind": "link", "job": str(got["job"]), "when": earlier,
                    "text": t("sync.got", added=int(got["added"]),
                              replaced=int(got["replaced"]))}
                if self._ctx.games.sync_undoable(str(got["job"])):
                    line["act"] = {"key": "undo", "label": t("sync.undo"), "icon": "undo"}
                lines.append(line)
        if lines:
            fact["lines"] = lines
        return fact

    def save(self, values: dict) -> None:
        name = " ".join(str(values.get("profile") or "").split())
        if "profile" in values and name and not sync.valid_profile(name):
            raise ValueError(self._ctx.t("error.profile"))
        if "sync_every" in values:
            self._sync.choose(str(values["sync_every"]))
        if "profile" in values:
            self._ctx.config.set("profile", name)

    def _enter_key(self) -> dict:
        return {"setting": "api_key"}

    def _need_key(self) -> None:
        if not self._held.usable():
            raise Unavailable(self._held.reason())

    def _choose(self) -> dict:
        self._need_key()
        url = self._site()
        return {"url": url} if url else {"action": "first_list"}

    def _add_new(self) -> dict | None:
        """Send the list again with the new games, unless choices already sent from the site
        wait to be downloaded: a sync does that first, so the new list does not drop them."""
        self._need_key()
        count = self._sync.unsent()
        status = self._status()
        if status == sync.GONE:
            return {"action": "first_list"}
        if status == sync.SENT:
            t = self._ctx.t
            return {"message": t("add_new.waiting"), "caption": t("add_new.waiting_help"),
                    "then": {"label": t("sync.now"), "act": "sync_now"}}
        self._sync.add_games()
        return {"message": self._ctx.t("add_new.done", count=count)}

    def _status(self) -> str:
        try:
            return self._sync.status(self._held.key(), self._sync.held())
        except client.KeyRefused:
            self._held.mark_refused()
            self._sync.refuse(self._ctx.t("error.refused"))
            raise Unavailable(self._held.reason()) from None

    def _sync_now(self) -> dict | None:
        self._need_key()
        if self._running() is not None:
            return None
        try:
            status = self._status()
        except Exception as exc:  # noqa: BLE001 - what failed is said as the sync's reason
            if not self._held.refused():
                self._sync.unreached(why(exc))
            raise
        t = self._ctx.t
        if status == sync.GONE:
            return {"action": "first_list"}
        if status == sync.WAITING:
            self._sync.nothing()
            return {"message": t("sync.nothing_sent"), "caption": t("sync.press_send"),
                    "then": {"label": t("choose.button"), "act": "choose"}}
        self._sync.start("person", checked=sync.SENT)
        return None

    def _undo(self) -> dict:
        return {"action": "undo"}
