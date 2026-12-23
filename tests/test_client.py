"""Protects: (b) the files VPXMedia offers, their kinds and their checks, and a library list
that is read once and kept current from what VPXMedia says changed."""

from __future__ import annotations

import time
import unittest
from types import SimpleNamespace

import requests

import extensions.vpxmedia as extension
from common import i18n
from common.extensions.contract import Unavailable
from common.online import sources
from extensions.vpxmedia import client
from extensions.vpxmedia.tests.fake_service import KEY, Service, entry, patched


def _held(key: str = KEY) -> extension._Held:
    config = {"api_key": key}
    return extension._Held(SimpleNamespace(
        config=SimpleNamespace(get=lambda name, default="": config.get(name, default),
                               set=config.__setitem__), t=lambda name, **values: i18n.t(
            f"ext.vpxmedia.{name}", **values)))


def _later(held: extension._Held, seconds: float = 24 * 60 * 60 + 1) -> None:
    held._list.read_at -= seconds


def _wheel(folder: str, vps_id: str, sha: str, also: list | None = None) -> dict:
    return {"folder": folder, "name": folder, "vps_id": vps_id, "also": also or [],
            "media": {"Wheel": [entry(f"{folder}.png", "image", main=True, sha1=sha)]}}


class OffersTests(unittest.TestCase):
    def test_each_type_is_offered_as_the_kind_its_file_is(self) -> None:
        service = Service()
        with patched(service):
            found = _held().offers_all({"vps_id": "abc123"})
        self.assertEqual(sorted(found), ["flyer", "topper", "topper_video", "wheel"])
        self.assertNotIn("other", found)

    def test_the_main_file_comes_first_and_the_rest_are_numbered_alternates(self) -> None:
        with patched(Service()):
            wheels = _held().offers_all({"vps_id": "abc123"})["wheel"]
        self.assertEqual([one["main"] for one in wheels], [True, False, False])
        self.assertEqual([one["label"] for one in wheels], ["", "Alternate 1", "Alternate 2"])

    def test_a_file_is_checked_by_the_size_and_sha1_the_service_lists(self) -> None:
        with patched(Service()):
            offer = _held().offers_all({"vps_id": "abc123"})["flyer"][0]
        self.assertEqual((offer["hash_algorithm"], offer["hash"], offer["bytes"]),
                         ("sha1", "sha-info.png", 10))
        self.assertEqual(offer["version"], offer["hash"])
        self.assertTrue(offer["url"].startswith("https://media.vpinplay.com/media/"))

    def test_a_files_page_is_the_games_page_on_the_site(self) -> None:
        with patched(Service()):
            offer = _held().offers_all({"vps_id": "abc123"})["flyer"][0]
        self.assertEqual(offer["page"], "https://media.vpinplay.com/#abc123")

    def test_the_key_travels_in_a_header_and_never_in_the_address(self) -> None:
        service = Service()
        with patched(service):
            _held().offers_all({"vps_id": "abc123"})
        url, headers = service.calls[0]
        self.assertNotIn(KEY, url)
        self.assertEqual(headers["Authorization"], f"Bearer {KEY}")
        self.assertTrue(headers["User-Agent"])

    def test_a_game_with_no_match_has_nothing_offered(self) -> None:
        with patched(Service()):
            self.assertEqual(_held().offers_all({"vps_id": "zzz"}), {})

    def test_a_game_is_matched_by_any_vps_id_the_library_gives_its_table(self) -> None:
        with patched(Service()):
            held = _held()
            self.assertEqual(held.offers_all({"vps_id": "abc999"}),
                             held.offers_all({"vps_id": "abc123"}))
            self.assertTrue(held.offers_all({"vps_id": "abc999"}))

    def test_nothing_is_asked_without_a_key_or_a_vps_id(self) -> None:
        service = Service()
        with patched(service):
            self.assertEqual(_held(key="").offers_all({"vps_id": "abc123"}), {})
            self.assertEqual(_held().offers_all({"vps_id": ""}), {})
        self.assertEqual(service.calls, [])

    def test_a_row_missing_what_a_check_needs_is_left_out(self) -> None:
        broken = [{"folder": "x", "name": "x", "vps_id": "abc123", "media": {
            "Wheel": [{"name": "a.png", "kind": "image", "main": True, "url": "u"},
                      {"name": "b.png", "kind": "image", "main": True, "url": "https://x/b",
                       "sha1": "s", "size": -1}]}}]
        with patched(Service(tables=broken)):
            self.assertEqual(_held().offers_all({"vps_id": "abc123"}), {})


class TheListTests(unittest.TestCase):
    def test_every_game_is_answered_from_one_read_of_the_list(self) -> None:
        service = Service(tables=[_wheel("a", "id1", "s1"), _wheel("b", "id2", "s2")])
        held = _held()
        with patched(service):
            for vps_id in ("id1", "id2", "id1", "none"):
                held.offers_all({"vps_id": vps_id})
        self.assertEqual(len(service.lists()), 1)
        url, headers = service.lists()[0]
        self.assertIn("type=", url)
        self.assertNotIn("since", url)
        self.assertEqual(headers["Accept-Encoding"], "gzip")

    def test_a_list_read_a_moment_ago_is_not_read_again(self) -> None:
        service = Service()
        held = _held()
        with patched(service):
            held.offers_all({"vps_id": "abc123"})
            self.assertFalse(held.refresh(None))
        self.assertEqual(len(service.lists()), 1)

    def test_a_day_later_it_asks_what_changed_and_a_304_changes_nothing(self) -> None:
        service = Service()
        held = _held()
        with patched(service):
            held.offers_all({"vps_id": "abc123"})
            _later(held)
            self.assertFalse(held.refresh(None))
        url, headers = service.lists()[1]
        self.assertIn("since=c1", url)
        self.assertEqual(headers["If-None-Match"], '"c1"')
        self.assertFalse(held._list.due())

    def test_a_changed_table_replaces_its_media_and_a_removed_one_is_dropped(self) -> None:
        service = Service(tables=[_wheel("a", "id1", "s1"), _wheel("b", "id2", "s2")])
        held = _held()
        with patched(service):
            held.offers_all({"vps_id": "id1"})
            service.put(_wheel("a", "id1", "s1b"))
            service.drop("b")
            _later(held)
            self.assertTrue(held.refresh(None))
            self.assertEqual(held.offers_all({"vps_id": "id1"})["wheel"][0]["hash"], "s1b")
            self.assertEqual(held.offers_all({"vps_id": "id2"}), {})
        self.assertEqual(len(service.lists()), 2)

    def test_a_table_new_to_the_library_is_found_after_the_next_read(self) -> None:
        service = Service()
        held = _held()
        with patched(service):
            self.assertEqual(held.offers_all({"vps_id": "new1"}), {})
            service.put(_wheel("n", "new1", "sn"))
            _later(held)
            self.assertTrue(held.refresh(None))
            self.assertTrue(held.offers_all({"vps_id": "new1"}))

    def test_an_accepted_key_reads_the_list_at_once(self) -> None:
        service = Service()
        held = _held(key="")
        with patched(service):
            held.verify(KEY)
            assert held.reading is not None
            held.reading.join(5)
            self.assertTrue(held._list.held())
        self.assertEqual(len(service.lists()), 1)

    def test_a_full_reply_replaces_what_was_held(self) -> None:
        service = Service(tables=[_wheel("a", "id1", "s1"), _wheel("b", "id2", "s2")])
        held = _held()
        with patched(service):
            held.offers_all({"vps_id": "id1"})
            service.drop("b")
            service.rebuilt = True
            _later(held)
            self.assertTrue(held.refresh(None))
            self.assertEqual(held.offers_all({"vps_id": "id2"}), {})
            self.assertTrue(held.offers_all({"vps_id": "id1"}))

    def test_a_cached_only_ask_answers_from_the_list_and_never_reads_it(self) -> None:
        service = Service()
        held = _held()
        with patched(service), sources.cached_only():
            self.assertEqual(held.offers_all({"vps_id": "abc123"}), {})
            self.assertFalse(held.refresh(None))
        self.assertEqual(service.calls, [])
        with patched(service):
            held.offers_all({"vps_id": "abc123"})
        with patched(service), sources.cached_only():
            self.assertTrue(held.offers_all({"vps_id": "abc123"}))
        self.assertEqual(len(service.lists()), 1)


class WaitTests(unittest.TestCase):
    def test_a_list_the_service_is_building_is_not_an_answer_and_is_not_asked_again_early(
            self) -> None:
        service = Service()
        service.busy = (503, "120")
        held = _held()
        with patched(service):
            with self.assertRaises(Unavailable):
                held.offers_all({"vps_id": "abc123"})
            with self.assertRaises(Unavailable):
                held.offers_all({"vps_id": "abc123"})
            self.assertEqual(held.state(), "ready")
        self.assertEqual(len(service.lists()), 1)
        self.assertGreater(held._list.not_before - time.monotonic(), 100)

    def test_a_wait_after_the_list_is_held_keeps_the_list_and_flags_nothing(self) -> None:
        service = Service()
        held = _held()
        with patched(service):
            held.offers_all({"vps_id": "abc123"})
            service.busy = (429, "60")
            _later(held)
            self.assertFalse(held.refresh(None))
            self.assertTrue(held.offers_all({"vps_id": "abc123"}))
            self.assertEqual(held.state(), "ready")

    def test_a_failed_read_is_tried_again_only_after_a_pause(self) -> None:
        held = _held()

        def down(url: str, **_: object) -> None:
            raise ConnectionError("no route")

        with patched(down), self.assertRaises(Unavailable):
            held.offers_all({"vps_id": "abc123"})
        self.assertEqual(held.state(), "unreachable")
        service = Service()
        with patched(service), self.assertRaises(Unavailable):
            held.offers_all({"vps_id": "abc123"})
        self.assertEqual(service.calls, [])


class UnreachableTests(unittest.TestCase):
    def test_a_site_that_cannot_be_reached_is_named_by_its_name_not_its_address(self) -> None:
        def down(url: str, **_: object) -> None:
            raise requests.ConnectionError("no route")

        with patched(down), self.assertRaises(Unavailable) as caught:
            client.me(KEY)
        self.assertIn(client.NAME, str(caught.exception))
        self.assertNotIn(client.HOST, str(caught.exception))


class KeyTests(unittest.TestCase):
    def test_a_refused_key_says_so_and_leaves_the_source_waiting(self) -> None:
        held = _held(key="vpxm_wrong")
        service = Service()
        with patched(service):
            self.assertEqual(held.offers_all({"vps_id": "abc123"}), {})
            self.assertEqual(held.offers_all({"vps_id": "abc123"}), {})
            self.assertEqual(held.state(), "needs_key")
        self.assertEqual(len(service.lists()), 1)

    def test_checking_a_refused_key_gives_the_line_a_person_reads(self) -> None:
        with patched(Service()), self.assertRaises(ValueError) as caught:
            _held(key="").verify("vpxm_wrong")
        self.assertEqual(str(caught.exception),
                         "VPXMedia didn't accept this key")

    def test_a_refused_replacement_says_the_saved_key_still_works(self) -> None:
        with patched(Service()), self.assertRaises(ValueError) as caught:
            _held().verify("vpxm_wrong")
        self.assertEqual(str(caught.exception),
                         "VPXMedia didn't accept this key.  The saved one still works.")

    def test_a_service_that_does_not_answer_gives_the_line_for_no_answer(self) -> None:
        def down(url, **_):
            raise Unavailable("down")

        with patched(down), self.assertRaises(Unavailable) as caught:
            _held().verify(KEY)
        self.assertEqual(str(caught.exception),
                         "Couldn't reach VPXMedia.  Check this device's internet connection.")

    def test_a_good_key_is_accepted(self) -> None:
        with patched(Service()):
            _held().verify(KEY)

    def test_the_types_it_maps_are_the_kinds_it_declares(self) -> None:
        self.assertEqual(client.KINDS, {
            "wheel", "logo", "audio", "audio_launch", "topper", "topper_video", "loading",
            "loading_image", "real_dmd", "real_dmd_color", "real_dmd_video",
            "real_dmd_color_video", "flyer", "instruction_card"})


if __name__ == "__main__":
    unittest.main()
