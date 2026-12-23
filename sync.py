"""Sync: the library is listed on VPXMedia, the person reviews it there, and what they chose
comes back to be saved.

The listing is built and the plan written by core, which keeps a game marked Private out of
the listing and decides where a file may go. What this module owns is the conversation: send
the listing, wait for the person to choose, fetch the plan, hand it to core, report what was
done. The scan under way is kept in the extension's settings so a restart picks it up again.
"""

from __future__ import annotations

import json
import logging
import re
import socket
import threading
import time
from typing import Any

from common.extensions.contract import Unavailable, why

from . import client

logger = logging.getLogger("vpinfe.ext.vpxmedia.sync")

PENDING = "sync_pending"
KIND = "sync"
# Seconds between asks of VPXMedia while the person reviews, and how long a review is kept.
POLL = 5.0
SLOW_POLL = 30.0
SLOW_AFTER = 600.0
WAIT = 24 * 3600.0
# Seconds between tries while core is busy with other media work.
BUSY_POLL = 5.0
BUSY_TRIES = 120

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,39}")


def default_profile() -> str:
    """This device's name, as VPXMedia accepts a library name."""
    try:
        name = socket.gethostname().split(".")[0]
    except OSError:
        name = ""
    name = re.sub(r"[^A-Za-z0-9 ._-]", "", name).strip(" ._-")[:40]
    return name if NAME.fullmatch(name) else "VPinFE"


def valid_profile(name: str) -> bool:
    return bool(NAME.fullmatch(" ".join(str(name or "").split())))


class Sync:
    def __init__(self, ctx: Any, key: Any) -> None:
        self._ctx = ctx
        self._key = key
        self._lock = threading.Lock()

    def profile(self) -> str:
        return " ".join(str(self._ctx.config.get("profile") or "").split()) or default_profile()

    def pending(self) -> dict | None:
        try:
            held = json.loads(self._ctx.config.get(PENDING) or "null")
        except ValueError:
            return None
        return held if isinstance(held, dict) and held.get("scan_id") else None

    def listing(self) -> dict:
        """What core would send about this library, built and not sent."""
        return self._ctx.games.sync_scan(
            client.SYNC_TYPES, self.profile(), {"name": client.AGENT.split("/")[0],
                                                "version": client.VERSION})

    def _keep(self, held: dict | None) -> None:
        self._ctx.config.set(PENDING, json.dumps(held) if held else "")

    def start(self, started_by: str = "person") -> Any:
        """The job. Raises what `ctx.jobs.submit` does where one is already running."""
        return self._ctx.jobs.submit(KIND, self._work, stoppable=True,
                                     title=self._ctx.t("sync.title"), started_by=started_by)

    def resume(self) -> None:
        """Pick a review up again after a restart, if one was waiting and the key is still
        held. A scan core no longer remembers cannot be applied, so it is let go."""
        held = self.pending()
        if held is None or not self._key.key():
            return
        try:
            known = self._ctx.games.sync_known(str(held.get("token") or ""))
        except Exception:  # noqa: BLE001 - a start-up that fails must not take the extension out
            logger.warning("VPXMedia could not check the waiting review", exc_info=True)
            return
        if not known:
            self._keep(None)
            return
        try:
            self.start()
        except Exception:  # noqa: BLE001
            logger.warning("VPXMedia could not pick the waiting review up", exc_info=True)

    # -- the job -------------------------------------------------------------------

    def _work(self, job: Any) -> dict:
        key = self._key.key()
        if not key:
            raise Unavailable(self._ctx.t("test.no_key"))
        held = self._waiting(key) or self._send(job, key)
        review = str(held.get("review_url") or "")
        job.add_item("other", self._ctx.t("sync.review"), link=review,
                     actions=[{"label": self._ctx.t("sync.open"), "link": review}])
        try:
            waited = self._wait(job, key, held)
            if not waited:
                self._keep(None)
                job.stopped = True
                return {"stopped": True}
            return self._finish(job, key, held)
        except client.KeyRefused:
            self._key.mark_refused()
            raise Unavailable(self._ctx.t("error.refused")) from None
        except (client.Gone, client.Conflict):
            self._keep(None)
            raise

    def _waiting(self, key: str) -> dict | None:
        """The review kept from before, if it can still be carried on: core remembers its
        scan and the site has not let it go or run out its day."""
        held = self.pending()
        if held is None:
            return None
        try:
            if not self._ctx.games.sync_known(str(held.get("token") or "")):
                self._keep(None)
                return None
            if time.time() - float(held.get("started") or 0) > WAIT:
                if str(client.scan_state(key, str(held["scan_id"])).get("status")) \
                        not in ("selected", "done"):
                    self._keep(None)
                    return None
        except client.Gone:
            self._keep(None)
            return None
        except client.KeyRefused:
            self._key.mark_refused()
            raise Unavailable(self._ctx.t("error.refused")) from None
        except Unavailable:
            pass
        return held

    def _send(self, job: Any, key: str) -> dict:
        job.progress(0, 0, self._ctx.t("sync.listing"))
        found = self.listing()
        for one in found["left_out"]:
            job.add_item("table", one["folder"], state="skipped",
                         note=self._ctx.t(f"sync.left_out.{one['reason']}"),
                         section=self._ctx.t("sync.section.left"))
        try:
            opened = client.open_scan(key, found["payload"])
        except client.KeyRefused:
            self._key.mark_refused()
            raise Unavailable(self._ctx.t("error.refused")) from None
        held = {"scan_id": str(opened.get("scan_id") or ""), "token": found["token"],
                "review_url": str(opened.get("review_url") or ""), "started": time.time()}
        if not held["scan_id"]:
            raise Unavailable(self._ctx.t("error.unreachable"))
        self._keep(held)
        return held

    def _wait(self, job: Any, key: str, held: dict) -> bool:
        """True once the person has sent their choice, False if the job was stopped or the
        review ran out of time. A failed ask is tried again: the review can outlast a
        dropped connection."""
        began = time.time()
        deadline = float(held.get("started") or began) + WAIT
        while True:
            job.progress(0, 0, self._ctx.t("sync.waiting"))
            try:
                state = str(client.scan_state(key, str(held["scan_id"])).get("status") or "")
            except (client.KeyRefused, client.Gone):
                raise
            except Unavailable:
                state = ""
            if state in ("selected", "done"):
                return True
            if job.halt.is_set() or time.time() > deadline:
                return False
            job.halt.wait(POLL if time.time() - began < SLOW_AFTER else SLOW_POLL)
            if job.halt.is_set():
                return False

    def _finish(self, job: Any, key: str, held: dict) -> dict:
        job.progress(0, 0, self._ctx.t("sync.saving"))
        chosen = client.plan(key, str(held["scan_id"]))
        items = [one for one in (chosen.get("items") or []) if isinstance(one, dict)]
        done = self._apply(job, str(held["token"]), items)
        if done is None:
            self._keep(None)
            job.stopped = True
            return {"stopped": True}
        try:
            client.report(key, str(held["scan_id"]), done["items"])
        except Exception as exc:  # noqa: BLE001 - the files are saved; say the report is not
            review = str(held.get("review_url") or "")
            job.add_item("other", "VPXMedia", state="failed", error=why(exc), link=review,
                         section=self._ctx.t("sync.section.report"))
        self._keep(None)
        counts = done["counts"]
        return {"updated": counts.get("ok", 0), "skipped": counts.get("skipped", 0),
                "failed": counts.get("failed", 0), "undo": done.get("job", "")}

    def _apply(self, job: Any, token: str, items: list[dict]) -> dict | None:
        """What core did with the plan, or None where Stop came while it was busy."""
        for attempt in range(BUSY_TRIES):
            try:
                return self._ctx.games.sync_apply(token, items, client.ID)
            except Exception as exc:  # noqa: BLE001
                if type(exc).__name__ != "JobBusyError" or attempt == BUSY_TRIES - 1:
                    raise
                job.progress(0, 0, self._ctx.t("sync.busy"))
                if job.halt.wait(BUSY_POLL):
                    return None
        raise AssertionError("unreachable")
