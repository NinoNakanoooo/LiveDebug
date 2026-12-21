"""Offline contract tests for the opt-in, direct probe-rs SWD driver."""

import os
import struct
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from live_debug import probes
from live_debug.backend import ReadRegion


class TestNativeProbeRouting(unittest.TestCase):
    def test_native_is_explicit_and_local_only(self):
        with patch.dict(os.environ, LIVEDEBUG_PROBE_RS=""):
            self.assertIsInstance(probes.create_probe_backend("probe_rs"), probes.ProbeRsBackend)
        with patch.dict(os.environ, LIVEDEBUG_PROBE_RS="native"):
            for target in ("", "0483:3748", "0483:3748:12345678", "0d28:0204:abc", "770096002231"):
                be = probes.create_probe_backend("probe-rs", probe_target=target)
                self.assertIsInstance(be, probes.NativeProbeRsBackend)
                self.assertEqual(be.probe_target, target)
            for target in ("localhost:3333", "[::1]:3333", "127.0.0.1:1337", ":3333", "3333"):
                be = probes.create_probe_backend("probe_rs", probe_target=target)
                self.assertIsInstance(be, probes.ProbeRsBackend)
            for pid in ("stlink", "cmsis_dap"):
                router = probes.create_probe_backend(pid)
                self.assertIsInstance(router._candidates[-1], probes.ProbeRsBackend)

    def test_missing_feature_never_retries_via_gdb(self):
        for core in (None, SimpleNamespace()):
            with patch.object(probes, "native_core", core):
                be = probes.NativeProbeRsBackend("STM32F407IG", 4000, "")
                with self.assertRaisesRegex(RuntimeError, "LIVEDEBUG_PROBE_RS"):
                    be.connect()
                self.assertFalse(be.connected)

    @unittest.skipUnless(hasattr(probes.native_core, "ProbeRsSession"), "Rust probe-rs feature not built")
    def test_invalid_selector_or_target_fails_before_usb_scan(self):
        factory = probes.native_core.ProbeRsSession
        with self.assertRaisesRegex(ValueError, "VID:PID"):
            factory(["STM32F407IGTx"], "bad:selector", 4000)
        with self.assertRaisesRegex(ValueError, "INVALID_TARGET"):
            factory(["INVALID_TARGET"], "", 4000)


class TestNativeProbeSession(unittest.TestCase):
    def setUp(self):
        self.session = Mock(info="Mock SWD")
        self.session.is_halted.return_value = False
        self.factory = Mock(return_value=self.session)
        core = patch.object(probes, "native_core", SimpleNamespace(ProbeRsSession=self.factory))
        core.start()
        self.addCleanup(core.stop)
        self.backend = probes.NativeProbeRsBackend("STM32F407IG", 4000, "0483:3748")
        self.addCleanup(self.backend.disconnect)

    def test_one_native_call_per_batch_and_no_failed_read_retry(self):
        be = self.backend
        be.connect()
        self.factory.assert_called_once_with(probes.resolve_probe_rs_chip("STM32F407IG"), "0483:3748", 4000)
        self.assertEqual(be.probe_info, "Mock SWD")
        self.session.reset.assert_not_called()
        regions = [ReadRegion(0x40000001, 1), ReadRegion(0x20000000, 4), ReadRegion(0x40000001, 1)]
        self.session.read_regions.return_value = [b"A", b"data", b"B"]
        self.assertEqual(be.read_regions(regions), {id(r): b for r, b in zip(regions, (b"A", b"data", b"B"))})
        self.session.read_regions.assert_called_once_with([(r.addr, r.size) for r in regions])
        self.session.read_regions.return_value = [b"test"]
        self.assertEqual(be.read(0x20000000, 4), b"test")
        be.write(0x40000002, b"ab")
        self.session.write.assert_called_once_with(0x40000002, b"ab")
        for error in (OSError("SWD read error"), OverflowError("bad address")):
            self.session.read_regions.side_effect = error
            with self.assertRaises(OSError):
                be.read_regions(regions)
        self.assertEqual(self.session.read_regions.call_count, 4)
        self.factory.assert_called_once()

    def test_reset_run_halt_and_idempotent_close(self):
        be = self.backend
        be.connect(mode="download")
        self.session.reset.assert_called_once_with(False)
        self.session.halt.return_value = 0x8001000
        self.assertEqual(be.halt_core(), (True, "PC=0x08001000"))
        self.assertTrue(be.resume_core())
        self.session.run.assert_called_once()
        self.session.reset.return_value = 0x8001234
        self.assertEqual(be.reset_core(halt=True), (True, "PC=0x08001234"))
        self.session.reset.assert_called_with(True)
        be.disconnect()
        be.disconnect()
        self.session.close.assert_called_once()
        self.assertFalse(be.connected)
        with self.assertRaises(ConnectionError):
            be.read(0, 4)

    def test_failed_reset_releases_session(self):
        self.session.reset.side_effect = OSError("reset failed")
        with self.assertRaisesRegex(OSError, "reset failed"):
            self.backend.connect(mode="download")
        self.assertFalse(self.backend.connected)
        self.session.close.assert_called_once()

    def test_fault_snapshot_resumes_only_previously_running_healthy_core(self):
        be = self.backend
        be.connect()
        self.session.halt.return_value = 0x8001000
        # CoreDebug register transfer status, DCRDR and SCB memory.
        scb = bytearray(64)

        def read_spans(spans):
            mem = {0xE000EDF0: struct.pack("<I", 3 << 16), 0xE000ED00: bytes(scb)}
            return [mem.get(addr, bytes(size)) for addr, size in spans]

        self.session.read_regions.side_effect = read_spans
        self.assertTrue(be.read_fault_context()["auto_resumed"])
        self.session.is_halted.return_value = True
        self.assertFalse(be.read_fault_context()["auto_resumed"])
        self.session.is_halted.return_value = False
        struct.pack_into("<I", scb, 0x2C, 1 << 30)
        self.assertTrue(be.read_fault_context()["now_halted"])
        self.session.run.assert_called_once()
