"""Protects: (a) a list nobody has answered is left alone; only what was chosen is downloaded."""

from __future__ import annotations

import hashlib
import json
import threading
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
    def __init__(self, title: str, by: str) -> None:
        self.id = "job-1"
        self.title, self.by = title, by
        self.state = "running"
        self.error = ""
        self.result: Any = None
        self.halt = threading.Event()
        self.stopped = False
        self.items: list[dict] = []
        self.messages: list[str] = []
        self.pct = 0
        self.message = ""

    def progress(self, current: int, total: int, message: str) -> None:
        self.messages.append(message)

    def add_item(self, type: str, name: str, **kept: Any) -> None:  # noqa: A002
        self.items.append({"type": type, "name": name, **kept})


class _Games:
    """What core answers, with the jobs run on the calling thread as `sync_job` would."""

    def __init__(self) -> None:
        self.scans: list[tuple] = []
        self.applied: list[tuple] = []
        self.jobs: list[_Job] = []
        self.unsent = 0
        self.busy = 0
        self.undone: list[str] = []
        self.counts = {"games": 1, "added": 1, "replaced": 1, "skipped": 1, "failed": 0}
        self.reply = {"items": [{"n": 1, "result": "ok"},
                                {"n": 2, "result": "skipped", "error": "changed since"}],
                      "counts": {"ok": 1, "skipped": 1, "failed": 0}, "job": "undo-1"}

    def sync_scan(self, kinds: Any, profile: str, client_: Any) -> dict:
        self.scans.append((dict(kinds), profile, dict(client_)))
        return {"token": TOKEN, "payload": PAYLOAD, "tables": 1, "left_out": [
            {"folder": "Big", "reason": "files"}], "bytes": 100}

    def sync_unsent(self, token: str) -> int:
        return self.unsent

    def sync_job(self, work: Any, *, title: str = "", started_by: str = "person") -> _Job:
        job = _Job(title, started_by)
        self.jobs.append(job)
        try:
            work(job)
            job.state = "done"
        except Exception as exc:  # noqa: BLE001 - what a job does with a failure
            job.state, job.error = "failed", str(exc)
        return job

    def sync_apply(self, token: str, plan: Any, source: str) -> dict:
        if self.busy:
            self.busy -= 1
            raise type("JobBusyError", (RuntimeError,), {})()
        self.applied.append((token, list(plan), source))
        self.jobs[-1].result = dict(self.counts, skipped=1, failed=0)
        return self.reply

    def sync_undoable(self, job_id: str) -> bool:
        return job_id not in self.undone

    def sync_undo(self, job_id: str) -> None:
        self.undone.append(job_id)


def _ready(key: str = KEY) -> tuple[Any, _Games]:
    ctx = _context(official=True, key=key)
    ctx.games = _Games()
    return ctx, ctx.games


class _Case(unittest.TestCase):
    def setUp(self) -> None:
        self.service = Service()
        self.service.items = CHOSEN
        for name, value in (("BUSY_POLL", 0.0),):
            patcher = patch.object(sync, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _register(self, ctx: Any) -> sync.Sync:
        extension.register(ctx)
        return ctx.ui.actions["first_list"]._sync

    def _held(self, ctx: Any, status: str = "matched") -> None:
        """A list already sent, which the site still holds in `status`."""
        self.service.scan = {"id": "scan1", "payload": PAYLOAD}
        self.service.status = status
        ctx.config.set(sync.LIST, json.dumps({"scan_id": "scan1", "token": TOKEN,
                                              "review_url": "https://site/review/scan1",
                                              "sent": 1.0, "left": 0, "job": "job-0"}))


class ListTests(_Case):
    def test_what_core_listed_is_sent_unchanged_with_the_key_in_a_header(self) -> None:
        ctx, _ = _ready()
        with only(), patched(self.service):
            self._register(ctx).send()
        url, payload, headers = self.service.posts[0]
        self.assertTrue(url.endswith("/api/v1/scans"))
        self.assertEqual(payload, PAYLOAD)
        self.assertEqual(headers["Authorization"], f"Bearer {KEY}")
        self.assertNotIn(KEY, url)

    def test_the_listing_is_asked_for_under_the_library_name_and_the_kinds_it_knows(self) -> None:
        ctx, games = _ready()
        ctx.config.set("profile", "Home Cab")
        with only(), patched(self.service):
            self._register(ctx).send()
        kinds, profile, who = games.scans[0]
        self.assertEqual(profile, "Home Cab")
        self.assertEqual(kinds["wheel"], "Wheel")
        self.assertEqual(kinds["flyer"], "GameInfo")
        self.assertEqual(who, {"name": "vpinfe-vpxmedia", "version": "1.0"})

    def test_a_table_core_left_out_is_named_in_the_job(self) -> None:
        ctx, games = _ready()
        with only(), patched(self.service):
            self._register(ctx).send()
        item = games.jobs[0].items[0]
        self.assertEqual((item["name"], item["state"]), ("Big", "skipped"))
        self.assertIn("200", item["note"])

    def test_the_list_is_kept_with_the_address_to_choose_on(self) -> None:
        ctx, _ = _ready()
        with only(), patched(self.service):
            held = self._register(ctx).send()
        assert held is not None
        self.assertEqual(held["scan_id"], "scan1")
        self.assertTrue(held["review_url"].endswith("/review/scan1"))

    def test_sending_the_list_is_not_a_sync_and_leaves_last_sync_alone(self) -> None:
        ctx, _ = _ready()
        with only(), patched(self.service):
            syncing = self._register(ctx)
            syncing.send()
        self.assertEqual(syncing.last(), {})

    def test_the_first_list_shows_what_it_holds_before_it_goes(self) -> None:
        ctx, games = _ready()
        with only(), patched(self.service):
            extension.register(ctx)
            asked = ctx.ui.actions["first_list"].ask("")
        self.assertEqual(self.service.posts, [])
        rows = dict(asked["summary"])
        self.assertEqual(rows["Games"], "1")
        self.assertEqual(rows["Not sent"], "1 game")


class SyncTests(_Case):
    def _sync(self, ctx: Any, by: str = "person") -> Any:
        with only(), patched(self.service):
            return self._register(ctx).start(by)

    def test_a_list_nobody_has_answered_is_left_alone(self) -> None:
        ctx, games = _ready()
        self._held(ctx, "matched")
        self._sync(ctx)
        self.assertEqual(games.applied, [])
        self.assertEqual(self.service.posts, [])
        self.assertEqual(json.loads(ctx.config.get(sync.LAST))["state"], "waiting")
        self.assertEqual(json.loads(ctx.config.get(sync.LIST))["scan_id"], "scan1")

    def test_the_site_is_asked_once_and_never_polled(self) -> None:
        ctx, _ = _ready()
        self._held(ctx, "matched")
        self._sync(ctx)
        asked = [url for url, _ in self.service.calls if "/scans/" in url]
        self.assertEqual(len(asked), 1)

    def test_what_was_chosen_is_downloaded_once_reported_and_then_the_list_goes(self) -> None:
        ctx, games = _ready()
        self._held(ctx, "selected")
        self._sync(ctx)
        self.assertEqual(len(games.applied), 1)
        token, plan, source = games.applied[0]
        self.assertEqual((token, source, plan), (TOKEN, "vpxmedia", CHOSEN))
        self.assertEqual(len(self.service.reports), 1)
        self.assertEqual(len(self.service.posts) - 1, 1)
        got = json.loads(ctx.config.get(sync.GOT))
        self.assertEqual((got["added"], got["replaced"], got["job"]), (1, 1, "undo-1"))
        self.assertEqual(json.loads(ctx.config.get(sync.LAST))["state"], "done")

    def test_a_report_that_cannot_be_made_does_not_undo_the_saved_files(self) -> None:
        ctx, games = _ready()
        self._held(ctx, "selected")
        with patch.object(client, "report", side_effect=Unavailable("down")):
            self._sync(ctx)
        self.assertEqual(len(games.applied), 1)
        self.assertEqual(games.jobs[0].state, "done")

    def test_a_core_busy_with_other_media_work_is_tried_again(self) -> None:
        ctx, games = _ready()
        games.busy = 2
        self._held(ctx, "selected")
        self._sync(ctx)
        self.assertEqual(len(games.applied), 1)

    def test_stopping_while_core_is_busy_applies_nothing(self) -> None:
        ctx, games = _ready()
        games.busy = 5
        self._held(ctx, "selected")
        with patch.object(sync, "BUSY_POLL", 0.0), \
                patch.object(_Job, "progress", lambda self, *a: self.halt.set()):
            self._sync(ctx)
        self.assertEqual(games.applied, [])

    def test_a_list_the_site_has_let_go_of_is_sent_again_on_the_schedule(self) -> None:
        ctx, games = _ready()
        self._held(ctx, "matched")
        self.service.scan = {}
        self._sync(ctx, "schedule")
        self.assertEqual(len(self.service.posts), 1)
        self.assertEqual(json.loads(ctx.config.get(sync.LIST))["scan_id"], "scan1")
        self.assertEqual(json.loads(ctx.config.get(sync.LAST))["state"], "listed")

    def test_the_status_says_gone_for_a_list_the_site_no_longer_has(self) -> None:
        ctx, _ = _ready()
        self._held(ctx, "matched")
        self.service.scan = {}
        with only(), patched(self.service):
            syncing = self._register(ctx)
            self.assertEqual(syncing.status(KEY, syncing.held()), sync.GONE)
        self.assertIsNone(syncing.held())

    def test_the_same_failure_on_the_schedule_is_listed_once(self) -> None:
        ctx, games = _ready()
        self._held(ctx, "matched")
        with patch.object(client, "scan_state", side_effect=Unavailable("down")), only():
            syncing = self._register(ctx)
            first, second, third = (syncing.start(by) for by in ("schedule", "schedule", "person"))
        self.assertEqual((first.state, second.state, third.state), ("failed", "done", "failed"))

    def test_a_refused_key_is_asked_once_and_the_schedule_stops(self) -> None:
        ctx, games = _ready(key="vpxm_other")
        ctx.config.set(sync.EVERY, "hourly")
        self._held(ctx, "selected")
        with only(), patched(self.service):
            syncing = self._register(ctx)
            self.assertTrue(syncing.scheduled())
            self.assertFalse(syncing.scheduled())
            found = sources.get("vpxmedia")
            assert found is not None
            self.assertEqual(found.status(), sources.NEEDS_KEY)
        self.assertEqual(len(games.jobs), 1)
        self.assertEqual(games.jobs[0].state, "failed")
        asked = [url for url, sent in self.service.calls
                 if sent.get("Authorization") != f"Bearer {KEY}"]
        self.assertEqual(len(asked), 1)

    def test_without_a_key_nothing_is_sent_or_started(self) -> None:
        ctx, games = _ready(key="")
        ctx.config.set(sync.EVERY, "hourly")
        with only(), patched(self.service):
            self.assertFalse(self._register(ctx).scheduled())
        self.assertEqual((games.jobs, self.service.posts, self.service.calls), ([], [], []))


class ScheduleTests(_Case):
    def _due(self, every: str, ago: float) -> bool:
        ctx, _ = _ready()
        ctx.config.set(sync.EVERY, every)
        ctx.config.set(sync.LAST, json.dumps({"at": 1000.0 - ago, "state": "done"}))
        with only():
            return self._register(ctx).due(1000.0)

    def test_hourly_is_due_on_every_wake(self) -> None:
        self.assertTrue(self._due("hourly", 0))

    def test_never_is_never_due(self) -> None:
        self.assertFalse(self._due("never", 10**9))

    def test_a_day_a_week_and_a_month_of_28_days_wait_for_their_turn(self) -> None:
        day = 24 * 3600
        for every, days in (("daily", 1), ("weekly", 7), ("monthly", 28)):
            self.assertFalse(self._due(every, days * day - 2 * sync.SLACK), every)
            self.assertTrue(self._due(every, days * day - sync.SLACK / 2), every)

    def test_a_schedule_with_no_list_sent_is_refused(self) -> None:
        ctx, _ = _ready()
        with only():
            syncing = self._register(ctx)
            with self.assertRaises(ValueError):
                syncing.choose("daily")
            syncing.choose("never")
        self._held(ctx)
        syncing.choose("daily")
        self.assertEqual(syncing.every(), "daily")

    def test_a_choice_that_is_not_one_of_the_five_is_refused(self) -> None:
        ctx, _ = _ready()
        with only(), self.assertRaises(ValueError):
            self._register(ctx).choose("yearly")


class MediaSectionTests(_Case):
    def _media(self, ctx: Any) -> Any:
        with only(), patched(self.service):
            extension.register(ctx)
        return ctx.ui.sections["media"]

    def test_there_is_nothing_to_say_without_a_key(self) -> None:
        ctx, _ = _ready(key="")
        self.assertIsNone(self._media(ctx)["read"]())

    def test_the_section_takes_the_fill_line_and_a_sync_group(self) -> None:
        ctx, _ = _ready()
        section = self._media(ctx)
        self.assertEqual(section["fills"], "")
        read = section["read"]()
        group = read["groups"][0]
        self.assertEqual([one["key"] for one in group["fields"]], ["sync_every", "profile"])
        self.assertEqual(group["facts"][0]["value"], "Never")
        self.assertEqual(group["facts"][0]["act"]["key"], "sync_now")
        self.assertEqual(group["facts"][0]["act"]["icon"], "sync")
        self.assertEqual([one["key"] for one in read["actions"]], ["choose"])
        self.assertTrue(read["actions"][0]["out"])

    def test_a_refused_key_offers_to_enter_one_and_that_opens_the_setting(self) -> None:
        ctx, _ = _ready()
        section = self._media(ctx)
        self.assertEqual(section["acts"]["enter_key"](), {"setting": "api_key"})

    def test_a_refused_key_is_said_in_the_section_before_any_sync_failed(self) -> None:
        ctx, _ = _ready(key="vpxm_old")
        ctx.config.set("refused", hashlib.sha256(b"vpxm_old").hexdigest())
        lines = self._media(ctx)["read"]()["groups"][0]["facts"][0]["lines"]
        self.assertEqual(lines[0]["act"]["key"], "enter_key")
        self.assertEqual(lines[1]["text"], "VPXMedia didn't accept this key")

    def test_choose_with_no_list_sent_opens_the_first_list_dialog(self) -> None:
        ctx, _ = _ready()
        with only(), patched(self.service):
            self.assertEqual(self._media(ctx)["acts"]["choose"](), {"action": "first_list"})

    def test_choose_with_a_list_sent_opens_the_site(self) -> None:
        ctx, _ = _ready()
        self._held(ctx)
        self.assertEqual(self._media(ctx)["acts"]["choose"](),
                         {"url": "https://site/review/scan1"})

    def test_choose_opens_the_site_as_it_is_even_while_games_wait_to_be_added(self) -> None:
        ctx, games = _ready()
        games.unsent = 5
        self._held(ctx)
        section = self._media(ctx)
        self.assertEqual(section["read"]()["actions"][0]["url"], "https://site/review/scan1")
        self.assertEqual(section["acts"]["choose"](), {"url": "https://site/review/scan1"})
        self.assertEqual(self.service.posts, [])

    def test_a_line_adds_the_new_games_and_only_while_there_are_some(self) -> None:
        ctx, games = _ready()
        self._held(ctx)
        self.assertEqual([one["key"] for one in self._media(ctx)["read"]()["actions"]],
                         ["choose"])

        ctx, games = _ready()
        games.unsent = 5
        self._held(ctx)
        line = self._media(ctx)["read"]()["actions"][1]
        self.assertEqual(line["key"], "add_new")
        self.assertEqual(line["label"], "Add 5 New Games to VPXMedia")
        self.assertNotIn("url", line)

    def test_pressing_the_line_sends_the_list_again_and_says_how_many_were_added(self) -> None:
        ctx, games = _ready()
        games.unsent = 5
        self._held(ctx)
        ctx.config.set(sync.LAST, json.dumps({"at": 5.0, "state": "done"}))
        before = ctx.config.get(sync.LAST)
        with only(), patched(self.service):
            said = self._media(ctx)["acts"]["add_new"]()
        self.assertEqual(said, {"message": "5 games added to VPXMedia"})
        self.assertEqual(ctx.config.get(sync.LAST), before)
        self.assertTrue(self.service.posts)

    def test_the_line_asks_for_a_sync_first_when_choices_are_already_sent(self) -> None:
        ctx, games = _ready()
        games.unsent = 5
        self._held(ctx, "selected")
        with only(), patched(self.service):
            said = self._media(ctx)["acts"]["add_new"]()
        self.assertEqual(said["message"], "Games not added yet")
        self.assertEqual(said["then"], {"label": "Sync Now", "act": "sync_now"})
        self.assertFalse(self.service.posts)

    def test_the_line_asks_before_sending_when_the_site_has_dropped_the_list(self) -> None:
        ctx, games = _ready()
        games.unsent = 5
        self._held(ctx)
        self.service.scan = {}
        with only(), patched(self.service):
            said = self._media(ctx)["acts"]["add_new"]()
        self.assertEqual(said, {"action": "first_list"})
        self.assertFalse(self.service.posts)

    def test_the_first_list_opens_the_site_for_choose_and_not_for_a_schedule(self) -> None:
        ctx, _ = _ready()
        with only(), patched(self.service):
            extension.register(ctx)
            for_choose = ctx.ui.actions["first_list"].run({})
            for_schedule = ctx.ui.actions["schedule_list"].run({})
        self.assertTrue(for_choose["url"].endswith("/review/scan1"))
        self.assertNotIn("url", for_schedule)

    def test_the_schedule_opens_the_first_list_dialog_only_while_no_list_is_sent(self) -> None:
        ctx, _ = _ready()
        section = self._media(ctx)
        first = section["read"]()["groups"][0]["fields"][0]
        self.assertEqual(first["opens"], "schedule_list")
        self._held(ctx)
        self.assertNotIn("opens", section["read"]()["groups"][0]["fields"][0])

    def test_the_key_help_and_link_are_shown_only_with_no_key_or_a_refused_one(self) -> None:
        for key, refused, shown in (("", False, True), (KEY, False, False), (KEY, True, True)):
            ctx, _ = _ready(key)
            if refused:
                ctx.config.set("refused", hashlib.sha256(KEY.encode()).hexdigest())
            extension.register(ctx)
            self.assertEqual(bool(ctx.ui.fields[0]["shown"]()), shown, (key, refused))

    def test_sync_now_with_nothing_sent_yet_says_so(self) -> None:
        ctx, games = _ready()
        self._held(ctx, "matched")
        with only(), patched(self.service):
            said = self._media(ctx)["acts"]["sync_now"]()
        self.assertEqual(said["message"], "Nothing to download yet")
        self.assertEqual(games.jobs, [])

    def test_sync_now_that_cannot_reach_the_site_is_kept_as_a_failed_last_sync(self) -> None:
        ctx, games = _ready()
        self._held(ctx, "selected")
        with only(), patched(self.service):
            section = self._media(ctx)
            with patch.object(client, "scan_state", side_effect=Unavailable("down")):
                with self.assertRaises(Unavailable):
                    section["acts"]["sync_now"]()
            lines = section["read"]()["groups"][0]["facts"][0]["lines"]
        self.assertIn("Failed", [one["text"] for one in lines])
        self.assertEqual(games.jobs, [])

    def test_sync_now_with_no_list_opens_the_first_list_dialog(self) -> None:
        ctx, _ = _ready()
        with only(), patched(self.service):
            self.assertEqual(self._media(ctx)["acts"]["sync_now"](), {"action": "first_list"})

    def test_sync_now_after_choosing_downloads_and_the_section_offers_undo(self) -> None:
        ctx, games = _ready()
        self._held(ctx, "selected")
        with only(), patched(self.service):
            section = self._media(ctx)
            section["acts"]["sync_now"]()
            lines = section["read"]()["groups"][0]["facts"][0]["lines"]
        got = next(one for one in lines if one["text"] == "1 added, 1 replaced")
        self.assertEqual(got["act"]["key"], "undo")
        left = next(one for one in lines if one["text"] == "1 pick not saved")
        self.assertEqual(left["job"], "undo-1")
        self.assertEqual(section["acts"]["undo"](), {"action": "undo"})
        asked = ctx.ui.actions["undo"].ask("")
        self.assertEqual((asked["title"], asked["confirm"]), ("Undo this?", "Undo"))
        self.assertEqual(ctx.ui.actions["undo"].run({}), "Undone")
        self.assertEqual(games.undone, ["undo-1"])
        with only(), patched(self.service):
            after = section["read"]()["groups"][0]["facts"][0].get("lines") or []
        self.assertFalse([one for one in after if one["text"] == "1 added, 1 replaced"])

    def test_undo_says_how_many_files_it_left_as_they_were_when_some_had_changed(self) -> None:
        ctx, games = _ready()
        self._held(ctx, "selected")
        with only(), patched(self.service):
            section = self._media(ctx)
            section["acts"]["sync_now"]()
        with patch.object(games, "sync_undo", return_value={"put_back": 3, "left": 2}):
            said = ctx.ui.actions["undo"].run({})
        self.assertIn("2 files", said)
        self.assertIn("left as they are", said)

    def test_a_library_name_the_site_would_refuse_is_refused(self) -> None:
        ctx, _ = _ready()
        section = self._media(ctx)
        for refused in ("-leading", "x" * 41, "semi;colon"):
            with self.assertRaises(ValueError):
                section["save"]({"profile": refused})
        section["save"]({"profile": "Home Cab 2"})
        self.assertEqual(ctx.config.get("profile"), "Home Cab 2")

    def test_a_key_the_site_turned_away_is_said_by_the_act(self) -> None:
        ctx, _ = _ready(key="vpxm_other")
        self._held(ctx, "selected")
        with only(), patched(self.service), self.assertRaises(Unavailable):
            self._media(ctx)["acts"]["sync_now"]()


class LibraryNameTests(unittest.TestCase):
    def test_the_device_name_is_a_name_vpxmedia_accepts(self) -> None:
        with patch.object(sync.socket, "gethostname", return_value="Cab's Mac.local"):
            self.assertEqual(sync.default_profile(), "Cabs Mac")
        with patch.object(sync.socket, "gethostname", return_value="..."):
            self.assertEqual(sync.default_profile(), "VPinFE")


if __name__ == "__main__":
    unittest.main()
