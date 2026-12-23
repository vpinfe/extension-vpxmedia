"""Sync: the library is listed on VPXMedia, the person chooses files there and presses Send to
cabinet, and the next sync downloads what they chose.

The listing is built and the plan written by core, which keeps a game marked Private out of
the listing and decides where a file may go. What this module owns is the conversation: send
the listing, ask once whether it has been answered, fetch the plan, hand it to core, report
what was done, and send the current list again. Nothing waits on the site: a list that has not
been answered is left alone and asked about again at the next sync.
"""

from __future__ import annotations

import json
import logging
import re
import socket
import time
from typing import Any

from common.extensions.contract import Unavailable, why

from . import client

logger = logging.getLogger("vpinfe.ext.vpxmedia.sync")

LIST = "sync_list"
LAST = "sync_last"
GOT = "sync_got"
EVERY = "sync_every"
# Seconds a schedule waits after a sync before it is due; the hourly wake lands a little
# early or late, so each is due a few minutes before it is whole.
SLACK = 300.0
EVERIES: dict[str, float] = {"never": 0.0, "hourly": 0.0, "daily": 24 * 3600.0,
                             "weekly": 7 * 24 * 3600.0, "monthly": 28 * 24 * 3600.0}
# Seconds between tries while core is busy with other media work.
BUSY_POLL = 5.0
BUSY_TRIES = 120
# Seconds the count of games not on the site is kept before core is asked again.
UNSENT_FOR = 60.0

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,39}")

SENT = "sent"
WAITING = "waiting"
GONE = "gone"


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
        self.job: Any = None
        self._unsent: tuple[str, float, int] = ("", 0.0, 0)

    # -- what is kept ----------------------------------------------------------------

    def _load(self, name: str) -> dict:
        try:
            held = json.loads(self._ctx.config.get(name) or "null")
        except ValueError:
            return {}
        return held if isinstance(held, dict) else {}

    def _store(self, name: str, held: dict | None) -> None:
        self._ctx.config.set(name, json.dumps(held) if held else "")

    def profile(self) -> str:
        return " ".join(str(self._ctx.config.get("profile") or "").split()) or default_profile()

    def every(self) -> str:
        said = str(self._ctx.config.get(EVERY) or "")
        return said if said in EVERIES else "never"

    def held(self) -> dict | None:
        """The list the site was last sent, if it is still the one to ask about."""
        held = self._load(LIST)
        return held if held.get("scan_id") else None

    def last(self) -> dict:
        return self._load(LAST)

    def got(self) -> dict:
        return self._load(GOT)

    def undone(self) -> None:
        """Forget what the last sync added and replaced, so the page stops claiming it."""
        self._store(GOT, None)

    def choose(self, every: str) -> None:
        """Keep how often to sync. Raises ValueError for a choice with no list sent yet:
        the first list goes by hand, where the person sees what it holds."""
        if every not in EVERIES:
            raise ValueError(self._ctx.t("error.every"))
        if every != "never" and self.held() is None:
            raise ValueError(self._ctx.t("error.first_list"))
        self._ctx.config.set(EVERY, every)

    # -- the list ----------------------------------------------------------------------

    def listing(self) -> dict:
        """What core would send about this library, built and not sent."""
        return self._ctx.games.sync_scan(
            client.SYNC_TYPES, self.profile(), {"name": client.AGENT.split("/")[0],
                                                "version": client.VERSION})

    def summary(self) -> list[list[str]]:
        """What sending the list tells the site, as the rows a person reads before it goes."""
        listed = self.listing()
        media = sum(len(one.get("media") or []) for one in listed["payload"]["tables"])
        rows = [[self._ctx.t("sync.row.games"), str(listed["tables"])],
                [self._ctx.t("sync.row.media"), str(media)]]
        if listed["left_out"]:
            rows.append([self._ctx.t("sync.row.left"), self._ctx.t(
                "sync.row.left_value", count=len(listed["left_out"]))])
        return rows

    def unsent(self) -> int:
        """How many games the library holds that the list on the site does not carry."""
        held = self.held()
        if held is None:
            return 0
        token = str(held.get("token") or "")
        seen, at, count = self._unsent
        if seen == token and time.monotonic() - at < UNSENT_FOR:
            return count
        try:
            count = int(self._ctx.games.sync_unsent(token))
        except Exception:  # noqa: BLE001 - a count that cannot be had reads as none
            logger.debug("VPXMedia could not count the games it has not been sent", exc_info=True)
            count = 0
        self._unsent = (token, time.monotonic(), count)
        return count

    def refuse(self, reason: str) -> None:
        """A try made by hand that the site turned away, kept as the last sync."""
        self._remember("failed", reason=reason, refused=True)

    def unreached(self, reason: str) -> None:
        """A try made by hand that could not ask the site, kept as the last sync."""
        self._remember("failed", reason=reason)

    def nothing(self) -> None:
        """A try made by hand that found nothing sent yet, kept as the last sync."""
        self._remember(WAITING)

    def forget_count(self) -> None:
        self._unsent = ("", 0.0, 0)

    def _send(self, job: Any, key: str) -> dict:
        job.progress(0, 0, self._ctx.t("sync.sending"))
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
                "review_url": str(opened.get("review_url") or ""), "sent": time.time(),
                "left": len(found["left_out"]), "job": job.id}
        if not held["scan_id"]:
            raise Unavailable(self._ctx.t("error.unreachable"))
        self._store(LIST, held)
        self.forget_count()
        return held

    def add_games(self) -> dict | None:
        return self.send()

    def send(self, by: str = "person") -> dict | None:
        """Send the list now, as a sync of its own so Jobs says which games were left out,
        and answer what was kept.  A send is not a sync, so Last sync and the schedule stay
        as they were.  Raises what stopped it."""
        before = self.last()
        try:
            started = self.start(by, send_only=True)
            while started.state == "running":
                time.sleep(0.2)
            if started.error:
                raise Unavailable(str(started.error))
            return self.held()
        finally:
            self._store(LAST, before)

    # -- asking the site -----------------------------------------------------------------

    def status(self, key: str, held: dict | None) -> str:
        """Whether the person has sent their choices from the site: `SENT`, `WAITING`, or
        `GONE` where there is no list or the site has let it go. One question, no waiting."""
        if held is None:
            return GONE
        try:
            asked = client.scan_state(key, str(held["scan_id"]))
        except client.Gone:
            self._store(LIST, None)
            return GONE
        return SENT if str(asked.get("status") or "") == "selected" else WAITING

    # -- the job -----------------------------------------------------------------------

    def start(self, by: str = "person", *, checked: str = "", send_only: bool = False) -> Any:
        """The job. Raises what `ctx.games.sync_job` does where media work is running."""
        self.job = self._ctx.games.sync_job(
            lambda job: self._work(job, by, checked, send_only),
            title=self._ctx.t("sync.title"), started_by=by)
        return self.job

    def _remember(self, state: str, **more: Any) -> None:
        self._store(LAST, {"at": time.time(), "state": state, **more})

    def _work(self, job: Any, by: str, checked: str, send_only: bool) -> None:
        key = self._key.key()
        if not key:
            raise Unavailable(self._ctx.t("error.no_key"))
        before = self.last()
        self._store(LAST, {**before, "at": time.time()})
        try:
            self._sync(job, key, checked, send_only)
        except client.KeyRefused:
            self._key.mark_refused()
            self._failed(job, by, before, self._ctx.t("error.refused"), refused=True)
        except Exception as exc:  # noqa: BLE001 - what failed is said as the sync's reason
            self._failed(job, by, before, why(exc))

    def _failed(self, job: Any, by: str, before: dict, reason: str,
                refused: bool = False) -> None:
        """Say how this try failed. The same reason again, from the schedule, is not a
        failure worth a line in Jobs: the first one is, until a sync gets through."""
        again = before.get("state") == "failed" and before.get("reason") == reason
        keep = {"job": before.get("job", "")} if again else {"job": job.id}
        self._remember("failed", reason=reason, refused=refused, **keep)
        if again and by == "schedule":
            return
        raise Unavailable(reason)

    def _sync(self, job: Any, key: str, checked: str, send_only: bool) -> None:
        held = self.held()
        if send_only:
            self._send(job, key)
            self._remember("listed", job=job.id)
            return
        job.progress(0, 0, self._ctx.t("sync.checking"))
        status = checked or self.status(key, held)
        if status == WAITING:
            self._remember(WAITING)
            return
        if status == SENT and held is not None:
            try:
                done = self._download(job, key, held)
            except client.Conflict:
                self._remember(WAITING)
                return
            if done is None:
                self._remember("stopped", job=job.id)
                job.stopped = True
                return
        try:
            self._send(job, key)
        except client.KeyRefused:
            raise
        except Exception as exc:  # noqa: BLE001 - what was chosen is saved; no list goes out
            if status != SENT:
                raise
            logger.warning("VPXMedia could not be sent the list again: %s", why(exc))
        self._remember("done" if status == SENT else "listed", job=job.id)

    def _download(self, job: Any, key: str, held: dict) -> dict | None:
        """Apply what was chosen, report it, and let go of the list that carried it. None
        where Stop came while core was busy. Raises Conflict where nothing is ready yet."""
        chosen = client.plan(key, str(held["scan_id"]))
        items = [one for one in (chosen.get("items") or []) if isinstance(one, dict)]
        done = self._apply(job, str(held["token"]), items)
        if done is None:
            return None
        self._store(LIST, None)
        result = job.result if isinstance(job.result, dict) else {}
        self._store(GOT, {"job": str(done.get("job") or job.id), "at": time.time(),
                          "games": int(result.get("games") or 0),
                          "added": int(result.get("added") or 0),
                          "replaced": int(result.get("replaced") or 0),
                          "unsaved": int(result.get("skipped") or 0)
                          + int(result.get("failed") or 0)})
        try:
            client.report(key, str(held["scan_id"]), done["items"])
        except Exception as exc:  # noqa: BLE001 - the files are saved; say the report is not
            logger.warning("VPXMedia could not be told what was saved: %s", why(exc))
        return done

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

    # -- the schedule ----------------------------------------------------------------------

    def due(self, now: float | None = None) -> bool:
        every = self.every()
        if every == "never":
            return False
        gap = EVERIES[every]
        if not gap:
            return True
        at = float(self.last().get("at") or 0.0)
        return (now if now is not None else time.time()) - at >= gap - SLACK

    def scheduled(self) -> bool:
        """Start a sync if one is due and the key is held. True when one was started."""
        if not self._key.usable() or not self.due():
            return False
        if self.job is not None and self.job.state == "running":
            return False
        try:
            self.start("schedule")
        except Exception:  # noqa: BLE001 - other media work in hand: the next wake asks again
            logger.debug("VPXMedia could not sync on its schedule", exc_info=True)
            return False
        return True
