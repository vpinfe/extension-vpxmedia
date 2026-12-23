"""Protects: (a) a review waiting on VPXMedia survives a restart; only the chosen files go on."""

from __future__ import annotations

import json
import threading
import time
import unittest
from typing import Any
from unittest.mock import patch

import extensions.vpxmedia as extension
from common.extensions.contract import Unavailable
from common.online import sources
from extensions.vpxmedia import client, sync
from extensions.vpxmedia.tests.fake_service import KEY, Service, patched
from extensions.vpxmedia.tests.test_register import _context
from tests.support.sources import only

TOKEN = "a" * 32
PAYLOAD = {"format": 1, "profile": "Cab", "client": {"name": "vpinfe-vpxmedia", "version": "1.0"},
           "roots": [{"label": "tables"}],
           "tables": [{"folder": "Attack from Mars", "root": "tables", "vps_id": "abc123",
                       "media": [{"file": "(Wheel) Attack from Mars.png", "size": 3,
                                  "sha1": "ff"}]}]}
CHOSEN = [{"n": 1, "folder": "tables/Attack from Mars", "root": "tables",
           "table": "Attack from Mars", "action": "add", "type": "Wheel", "url": "x", "size": 3,
           "sha1": "ff", "name": "wheel.png", "replaces": []},
          {"n": 2, "folder": "tables/Attack from Mars", "root": "tables",
           "table": "Attack from Mars", "action": "replace", "type": "Logo", "url": "y",
           "size": 3, "sha1": "ee", "name": "logo.png", "replaces": ["logo.png"]}]


class _Job:
    def __init__(self) -> None:
        self.id = "vpxmedia.sync"
        self.halt = threading.Event()
        self.stopped = False
        self.items: list[dict] = []
        self.messages: list[str] = []

    def progress(self, current: int, total: int, message: str) -> None:
        self.messages.append(message)

    def add_item(self, type: str, name: str, **kept: Any) -> None:  # noqa: A002
        if type == "other" and not kept.get("link"):
            raise ValueError("an item of type other needs a link")
        self.items.append({"type": type, "name": name, **kept})


class _Jobs:
    """Runs a job on the calling thread, as `ctx.jobs.submit` would on its own."""

    def __init__(self) -> None:
        self.started: list[_Job] = []
        self.running: tuple[str, ...] = ()
        self.result: Any = None

    def active(self) -> tuple[str, ...]:
        return self.running

    def submit(self, kind: str, work: Any, **_: Any) -> _Job:
        job = _Job()
        self.started.append(job)
        self.result = work(job)
        return job


class _Games:
    def __init__(self) -> None:
        self.scans: list[tuple] = []
        self.applied: list[tuple] = []
        self.known = True
        self.result = {"items": [{"n": 1, "result": "ok"},
                                 {"n": 2, "result": "skipped", "error": "changed since"}],
                       "counts": {"ok": 1, "skipped": 1, "failed": 0}, "job": "undo-1"}
        self.busy = 0

    def sync_scan(self, kinds: Any, profile: str, client_: Any) -> dict:
        self.scans.append((dict(kinds), profile, dict(client_)))
        return {"token": TOKEN, "payload": PAYLOAD, "tables": 1, "left_out": [
            {"folder": "Big", "reason": "files"}], "bytes": 100}

    def sync_known(self, token: str) -> bool:
        return self.known and token == TOKEN

    def sync_apply(self, token: str, plan: Any, source: str) -> dict:
        if self.busy:
            self.busy -= 1
            raise type("JobBusyError", (RuntimeError,), {})()
        self.applied.append((token, list(plan), source))
        return self.result


def _waiting(ctx: Any, scan_id: str = "scan1") -> None:
    ctx.config.set(sync.PENDING, json.dumps({"scan_id": scan_id, "token": TOKEN,
                                             "review_url": "u", "started": time.time()}))


def _ready(key: str = KEY, games: _Games | None = None) -> tuple[Any, _Games, _Jobs]:
    ctx = _context(official=True, key=key)
    ctx.games, ctx.jobs = games or _Games(), _Jobs()
    return ctx, ctx.games, ctx.jobs


class SyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self.service = Service()
        self.service.items = CHOSEN
        patcher = patch.object(sync, "POLL", 0.0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _run(self, ctx: Any, selected: bool = True) -> None:
        with only(), patched(self.service):
            extension.register(ctx)
            self.service.status = "selected" if selected else "matched"
            ctx.ui.actions["sync"].run({})

    def test_what_core_listed_is_sent_unchanged_with_the_key_in_a_header(self) -> None:
        ctx, games, _ = _ready()
        self._run(ctx)
        url, payload, headers = self.service.posts[0]
        self.assertTrue(url.endswith("/api/v1/scans"))
        self.assertEqual(payload, PAYLOAD)
        self.assertEqual(headers["Authorization"], f"Bearer {KEY}")
        self.assertNotIn(KEY, url)

    def test_the_listing_is_asked_for_under_the_library_name_and_the_kinds_it_knows(self) -> None:
        ctx, games, _ = _ready()
        ctx.config.set("profile", "Home Cab")
        self._run(ctx)
        kinds, profile, who = games.scans[0]
        self.assertEqual(profile, "Home Cab")
        self.assertEqual(kinds["wheel"], "Wheel")
        self.assertEqual(kinds["flyer"], "GameInfo")
        self.assertEqual(who, {"name": "vpinfe-vpxmedia", "version": "1.0"})

    def test_the_chosen_plan_goes_to_core_and_what_came_of_it_to_the_site(self) -> None:
        ctx, games, _ = _ready()
        self._run(ctx)
        token, items, source = games.applied[0]
        self.assertEqual((token, items, source), (TOKEN, CHOSEN, "vpxmedia"))
        self.assertEqual(self.service.reports[0]["items"], games.result["items"])
        self.assertEqual(ctx.config.get(sync.PENDING), "")

    def test_the_report_is_made_once_after_the_whole_plan(self) -> None:
        ctx, games, _ = _ready()
        self._run(ctx)
        reports = [one for one in self.service.posts if one[0].endswith("/report")]
        self.assertEqual(len(reports), 1)
        self.assertEqual(len(games.applied), 1)

    def test_a_review_not_yet_sent_waits_and_is_kept_with_a_way_to_open_it(self) -> None:
        ctx, games, jobs = _ready()
        with only(), patched(self.service):
            extension.register(ctx)
            polls = []

            def stop_after_two(*_: Any) -> Any:
                polls.append(1)
                if len(polls) == 2:
                    jobs.started[0].halt.set()
                return {"scan_id": "scan1", "status": "matched"}

            with patch.object(client, "scan_state", stop_after_two):
                ctx.ui.actions["sync"].run({})
        job = jobs.started[0]
        self.assertIn(ctx.t("sync.waiting"), job.messages)
        opened = [one for one in job.items if one["name"] == ctx.t("sync.review")][0]
        self.assertEqual(opened["actions"][0]["link"], "https://media.vpinplay.com/review/scan1")
        self.assertEqual(games.applied, [])

    def test_a_table_core_left_out_is_named_in_the_job(self) -> None:
        ctx, _, jobs = _ready()
        self._run(ctx)
        left = [one for one in jobs.started[0].items if one["name"] == "Big"]
        self.assertEqual(left[0]["state"], "skipped")

    def test_a_waiting_review_is_picked_up_again_after_a_restart(self) -> None:
        ctx, games, jobs = _ready()
        self.service.scan = {"id": "scan1", "payload": PAYLOAD}
        _waiting(ctx)
        self.service.status = "selected"
        with only(), patched(self.service):
            extension.register(ctx)
        self.assertEqual(len(jobs.started), 1)
        self.assertEqual([one for one in self.service.posts if one[0].endswith("/scans")], [])
        self.assertEqual(games.scans, [])
        self.assertEqual(games.applied[0][1], CHOSEN)

    def test_a_review_core_no_longer_remembers_is_let_go_not_resumed(self) -> None:
        ctx, games, jobs = _ready()
        games.known = False
        _waiting(ctx)
        with only(), patched(self.service):
            extension.register(ctx)
        self.assertEqual(jobs.started, [])
        self.assertEqual(ctx.config.get(sync.PENDING), "")

    def test_nothing_resumes_without_a_key(self) -> None:
        ctx, _, jobs = _ready(key="")
        _waiting(ctx)
        with only(), patched(self.service):
            extension.register(ctx)
        self.assertEqual(jobs.started, [])

    def test_a_scan_the_site_has_let_go_of_clears_the_waiting_review(self) -> None:
        ctx, _, jobs = _ready()
        _waiting(ctx, "old")
        self.service.scan = {"id": "scan1", "payload": PAYLOAD}
        with only(), patched(self.service):
            extension.register(ctx)
        self.assertEqual(ctx.config.get(sync.PENDING), "")

    def test_stopping_the_wait_forgets_the_review_and_applies_nothing(self) -> None:
        ctx, games, jobs = _ready()
        with only(), patched(self.service):
            extension.register(ctx)
            real = jobs.submit

            def stopped(kind: str, work: Any, **kept: Any) -> _Job:
                def halting(job: _Job) -> Any:
                    job.halt.set()
                    return work(job)
                return real(kind, halting, **kept)

            jobs.submit = stopped  # type: ignore[method-assign]
            ctx.ui.actions["sync"].run({})
        self.assertEqual(games.applied, [])
        self.assertEqual(ctx.config.get(sync.PENDING), "")
        self.assertTrue(jobs.started[0].stopped)

    def test_a_core_busy_with_other_media_work_is_tried_again(self) -> None:
        ctx, games, _ = _ready()
        games.busy = 2
        with patch.object(sync, "BUSY_POLL", 0.0):
            self._run(ctx)
        self.assertEqual(len(games.applied), 1)

    def test_a_report_that_cannot_be_made_does_not_undo_the_saved_files(self) -> None:
        ctx, games, jobs = _ready()
        with patch.object(client, "report", side_effect=Unavailable("down")):
            self._run(ctx)
        self.assertEqual(len(games.applied), 1)
        self.assertEqual(jobs.result["updated"], 1)
        self.assertEqual(jobs.started[0].items[-1]["state"], "failed")
        self.assertEqual(ctx.config.get(sync.PENDING), "")

    def test_a_review_core_forgot_while_it_waited_is_sent_again_not_reused(self) -> None:
        ctx, games, _ = _ready()
        games.known = False
        with only(), patched(self.service):
            extension.register(ctx)
            _waiting(ctx, "old")
            self.service.status = "selected"
            ctx.ui.actions["sync"].run({})
        self.assertEqual([url.rsplit("/", 1)[-1] for url, _, _ in self.service.posts],
                         ["scans", "report"])
        self.assertEqual(self.service.posts[0][1], PAYLOAD)

    def test_a_dropped_connection_while_waiting_does_not_end_the_wait(self) -> None:
        ctx, games, _ = _ready()
        answers: list[Any] = [Unavailable("down"), {"status": "selected"}]

        def state(key: str, scan_id: str) -> dict:
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        with patch.object(client, "scan_state", side_effect=state):
            self._run(ctx)
        self.assertEqual(len(games.applied), 1)

    def test_a_plan_the_site_will_not_give_again_clears_the_waiting_review(self) -> None:
        ctx, games, _ = _ready()
        self.service.scan = {"id": "scan1", "payload": PAYLOAD}
        with only(), patched(self.service):
            extension.register(ctx)
            _waiting(ctx)
            self.service.status = "done"
            with self.assertRaises(client.Conflict):
                ctx.ui.actions["sync"].run({})
        self.assertEqual(ctx.config.get(sync.PENDING), "")
        self.assertEqual(games.applied, [])

    def test_stopping_while_core_is_busy_forgets_the_review_and_applies_nothing(self) -> None:
        ctx, games, jobs = _ready()
        games.busy = 5
        with only(), patched(self.service), patch.object(sync, "BUSY_POLL", 0.0):
            extension.register(ctx)
            self.service.status = "selected"
            real = jobs.submit

            def stopped(kind: str, work: Any, **kept: Any) -> _Job:
                def halting(job: _Job) -> Any:
                    job.halt.set()
                    return work(job)
                return real(kind, halting, **kept)

            jobs.submit = stopped  # type: ignore[method-assign]
            ctx.ui.actions["sync"].run({})
        self.assertEqual(games.applied, [])
        self.assertEqual(ctx.config.get(sync.PENDING), "")
        self.assertTrue(jobs.started[0].stopped)

    def test_a_refused_key_fails_the_job_and_reads_as_needing_setup(self) -> None:
        ctx, _, _ = _ready(key="vpxm_other")
        with only(), patched(self.service):
            extension.register(ctx)
            with self.assertRaises(Unavailable):
                ctx.ui.actions["sync"].run({})
            found = sources.get("vpxmedia")
            assert found is not None
            self.assertEqual(found.status(), sources.NEEDS_SETUP)

    def test_without_a_key_the_button_says_so_and_sends_nothing(self) -> None:
        ctx, games, jobs = _ready(key="")
        with only(), patched(self.service):
            extension.register(ctx)
            asked = ctx.ui.actions["sync"].ask("")
        self.assertFalse(asked["ready"])
        self.assertEqual(games.scans, [])
        self.assertEqual(self.service.posts, [])


class LibraryNameTests(unittest.TestCase):
    def test_the_device_name_is_a_name_vpxmedia_accepts(self) -> None:
        with patch.object(sync.socket, "gethostname", return_value="Cab's Mac.local"):
            self.assertEqual(sync.default_profile(), "Cabs Mac")
        with patch.object(sync.socket, "gethostname", return_value="..."):
            self.assertEqual(sync.default_profile(), "VPinFE")

    def test_a_name_the_site_would_refuse_is_refused_in_settings(self) -> None:
        ctx, _, _ = _ready()
        with only():
            extension.register(ctx)
        for refused in ("-leading", "x" * 41, "semi;colon"):
            with self.assertRaises(ValueError):
                ctx.ui.check({"profile": refused})
        ctx.ui.check({"profile": "Home Cab 2"})

    def test_pressing_the_button_again_follows_the_review_already_waiting(self) -> None:
        ctx, games, jobs = _ready()
        jobs.running = ("job-1",)
        with only():
            extension.register(ctx)
            answer = ctx.ui.actions["sync"].run({})
        self.assertEqual(answer, {"job_id": "job-1"})
        self.assertEqual(jobs.started, [])

    def test_the_line_beside_the_button_says_what_is_sent(self) -> None:
        ctx, _, _ = _ready()
        with only():
            extension.register(ctx)
        said = ctx.ui.actions["sync"].ask("")["help"]
        self.assertIn("not the files", said)


if __name__ == "__main__":
    unittest.main()
