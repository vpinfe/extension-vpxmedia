"""Protects: (b) the files vpxmedia offers, their kinds and their checks, as its API lists them."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

import extensions.vpxmedia as extension
from common import i18n
from common.extensions.contract import Unavailable
from extensions.vpxmedia import client
from extensions.vpxmedia.tests.fake_service import KEY, Service, patched


def _held(key: str = KEY) -> extension._Held:
    config = {"api_key": key}
    return extension._Held(SimpleNamespace(
        config=SimpleNamespace(get=config.get), t=lambda name, **values: i18n.t(
            f"ext.vpxmedia.{name}", **values)))


class SearchTests(unittest.TestCase):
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


class UnreachableTests(unittest.TestCase):
    def test_a_connection_that_fails_marks_the_source_unreachable(self) -> None:
        held = _held()

        def down(url: str, **_: object) -> None:
            raise ConnectionError("no route")

        with patched(down), self.assertRaises(ConnectionError):
            held.offers_all({"vps_id": "abc123"})
        self.assertEqual(held.state(), "unreachable")


class KeyTests(unittest.TestCase):
    def test_a_refused_key_says_so_and_leaves_the_source_waiting(self) -> None:
        held = _held(key="vpxm_wrong")
        with patched(Service()):
            self.assertEqual(held.offers_all({"vps_id": "abc123"}), {})
            self.assertEqual(held.state(), "needs_setup")

    def test_checking_a_refused_key_gives_the_line_a_person_reads(self) -> None:
        with patched(Service()), self.assertRaises(ValueError) as caught:
            _held().verify("vpxm_wrong")
        self.assertEqual(str(caught.exception),
                         "vpxmedia didn't accept this key.  Check it, or get a new one.")

    def test_a_service_that_does_not_answer_gives_the_line_for_no_answer(self) -> None:
        def down(url, **_):
            raise Unavailable("down")

        with patched(down), self.assertRaises(Unavailable) as caught:
            _held().verify(KEY)
        self.assertEqual(str(caught.exception),
                         "Couldn't reach vpxmedia.  Check this device's internet connection.")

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
