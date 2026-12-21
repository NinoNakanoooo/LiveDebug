"""Unit tests for JLinkBackend connection modes."""

from __future__ import annotations

import sys
import types
import unittest
from unittest.mock import MagicMock

from live_debug.backend import JLinkBackend


def _make_fake_pylink(halted_after_reset: bool = False):
    fake_jlink = MagicMock()
    fake_jlink.serial_number = 123456
    fake_jlink.hardware_version = "10.00"
    fake_jlink.halted.return_value = halted_after_reset

    mod = types.ModuleType("pylink")
    mod.JLink = MagicMock(return_value=fake_jlink)
    enums = types.SimpleNamespace(
        JLinkInterfaces=types.SimpleNamespace(SWD="SWD", JTAG="JTAG")
    )
    mod.enums = enums
    return mod, fake_jlink


class TestJLinkBackendModes(unittest.TestCase):
    def test_download_mode_resets_without_halt(self) -> None:
        fake_mod, fake_jlink = _make_fake_pylink(halted_after_reset=False)
        old = sys.modules.get("pylink")
        sys.modules["pylink"] = fake_mod
        try:
            backend = JLinkBackend(device="STM32F407IG", speed_khz=4000, tif="SWD")
            self.assertTrue(backend.connect(mode="download"))
            fake_jlink.reset.assert_called_once_with(halt=False)
            fake_jlink.restart.assert_not_called()
            self.assertTrue(backend.connected)
        finally:
            if old is None:
                sys.modules.pop("pylink", None)
            else:
                sys.modules["pylink"] = old

    def test_download_mode_restarts_if_still_halted(self) -> None:
        fake_mod, fake_jlink = _make_fake_pylink(halted_after_reset=True)
        old = sys.modules.get("pylink")
        sys.modules["pylink"] = fake_mod
        try:
            backend = JLinkBackend(device="STM32F407IG", speed_khz=4000, tif="SWD")
            self.assertTrue(backend.connect(mode="download"))
            fake_jlink.reset.assert_called_once_with(halt=False)
            fake_jlink.restart.assert_called_once_with()
        finally:
            if old is None:
                sys.modules.pop("pylink", None)
            else:
                sys.modules["pylink"] = old

    def test_attach_mode_does_not_reset(self) -> None:
        fake_mod, fake_jlink = _make_fake_pylink(halted_after_reset=False)
        old = sys.modules.get("pylink")
        sys.modules["pylink"] = fake_mod
        try:
            backend = JLinkBackend(device="STM32F407IG", speed_khz=4000, tif="SWD")
            self.assertTrue(backend.connect(mode="attach"))
            fake_jlink.reset.assert_not_called()
            fake_jlink.restart.assert_not_called()
            self.assertTrue(backend.connected)
        finally:
            if old is None:
                sys.modules.pop("pylink", None)
            else:
                sys.modules["pylink"] = old


if __name__ == "__main__":
    unittest.main()
