"""Protects: (b) the source id `vpxmedia`, and that it stays off until a key is entered."""

from __future__ import annotations

import hashlib
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import extensions.vpxmedia as extension
from common import i18n
from common.extensions import reach
from common.extensions.context import RAIL_ICONS, ExtensionSources
from common.extensions.contract import ContractError
from common.online import sources
from tests.support.sources import only


class _Config:
    def __init__(self, key: str = "") -> None:
        self.values = {"api_key": key}

    def get(self, name: str, default: str = "") -> str:
        return self.values.get(name, default)

    def set(self, name: str, value: str) -> None:
        self.values[name] = value


class _Ui:
    def __init__(self) -> None:
        self.actions: dict[str, object] = {}
        self.sections: dict[str, dict] = {}
        self.needs_kinds: dict = {}
        self.fields: list = []
        self.check = None
        self.needs_read = None

    def needs(self, kinds, read) -> None:
        self.needs_kinds, self.needs_read = kinds, read

    def section(self, key, read, **kept) -> None:
        self.sections[key] = {"read": read, **kept}

    def settings(self, fields, check=None) -> None:
        self.fields, self.check = fields, check

    def link(self, key, url, **_) -> None:
        self.actions[f"link.{key}"] = url

    def action(self, key, dialog, icon="", **kept) -> None:
        assert not icon or icon in RAIL_ICONS, f"{key} uses {icon}, which the host refuses"
        self.actions[key] = dialog
        self.kept = {**getattr(self, "kept", {}), key: kept}


def _context(official: bool, name: str = "vpxmedia", key: str = "") -> SimpleNamespace:
    return SimpleNamespace(
        t=lambda key, **values: i18n.t(f"ext.vpxmedia.{key}", **values),
        config=_Config(key), ui=_Ui(),
        sources=ExtensionSources(name, ("games:read",), (reach.LIBRARY,), official=official))


def _status() -> str:
    source = sources.get("vpxmedia")
    assert source is not None
    return source.status()


class RegisterTests(unittest.TestCase):
    def test_the_official_extension_registers_under_the_kept_id(self) -> None:
        with only():
            extension.register(_context(official=True))
            source = sources.get("vpxmedia")
        assert source is not None
        self.assertEqual(source.name, "VPXMedia")
        self.assertEqual(source.roles, frozenset({"search", "fill", "sync"}))
        self.assertIn("wheel", source.kinds)
        self.assertNotIn("backglass", source.kinds)

    def test_a_copy_that_is_not_the_official_one_cannot_take_the_id(self) -> None:
        with only(), self.assertRaises(ContractError):
            extension.register(_context(official=False))

    def test_the_same_files_under_another_name_get_an_id_of_their_own(self) -> None:
        with only():
            extension.register(_context(official=True, name="a_copy"))
            self.assertIsNone(sources.get("vpxmedia"))
            self.assertIsNotNone(sources.get("a_copy.vpxmedia"))

    def test_it_waits_for_a_key_and_is_ready_once_it_has_one(self) -> None:
        with only():
            without = _context(official=True)
            extension.register(without)
            self.assertEqual(_status(), sources.NEEDS_KEY)
        with only():
            extension.register(_context(official=True, key="vpxm_abc"))
            self.assertEqual(_status(), sources.READY)


class NeedsTests(unittest.TestCase):
    def test_the_row_is_raised_until_a_key_is_held(self) -> None:
        for key, kinds in (("", ["needs_key"]), ("vpxm_abc", [])):
            with only():
                ctx = _context(official=True, key=key)
                extension.register(ctx)
            self.assertEqual([one["kind"] for one in ctx.ui.needs_read()], kinds)

    def test_both_rows_open_the_key_box(self) -> None:
        with only():
            ctx = _context(official=True)
            extension.register(ctx)
        for kind in ("needs_key", "refused"):
            self.assertEqual(ctx.ui.needs_kinds[kind]["setting"], "api_key")

    def test_a_refused_key_is_not_kept_by_the_box(self) -> None:
        with only():
            ctx = _context(official=True)
            extension.register(ctx)
        with patch.object(extension.client, "me", side_effect=extension.client.KeyRefused()), \
                self.assertRaises(ValueError):
            ctx.ui.check({"api_key": "vpxm_bad"})
        self.assertEqual(ctx.config.get("api_key"), "")

    def test_a_saved_key_the_site_turned_away_is_a_new_need_that_a_restart_keeps(self) -> None:
        refused = hashlib.sha256(b"vpxm_old").hexdigest()
        with only():
            ctx = _context(official=True, key="vpxm_old")
            ctx.config.set("refused", refused)
            extension.register(ctx)
            self.assertEqual(_status(), sources.NEEDS_KEY)
            self.assertEqual([one["kind"] for one in ctx.ui.needs_read()], ["refused"])

    def test_replacing_the_key_ends_the_refusal(self) -> None:
        with only():
            ctx = _context(official=True, key="vpxm_old")
            ctx.config.set("refused", hashlib.sha256(b"vpxm_old").hexdigest())
            extension.register(ctx)
            ctx.config.set("api_key", "vpxm_new")
            self.assertEqual(_status(), sources.READY)
            self.assertEqual(ctx.ui.needs_read(), [])

    def test_the_same_key_taken_again_ends_the_refusal(self) -> None:
        with only():
            ctx = _context(official=True, key="")
            ctx.config.set("refused", hashlib.sha256(b"vpxm_old").hexdigest())
            extension.register(ctx)
            with patch.object(extension.client, "me", return_value={}), \
                    patch.object(extension.threading.Thread, "start"):
                ctx.ui.check({"api_key": "vpxm_old"})
            self.assertEqual(ctx.config.get("refused"), "")
            ctx.config.set("api_key", "vpxm_old")
            self.assertEqual(_status(), sources.READY)


if __name__ == "__main__":
    unittest.main()
