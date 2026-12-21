"""Differential coverage for the optional Rust pixel-bucket reducer."""

import unittest
from unittest.mock import patch

import numpy as np

from live_debug import core
from live_debug.backend import Var


def _watch(times, values):
    item = core.WatchItem(Var("signal", 0x20000000, 8, "f64", 1))
    item._t_buf, item._y_buf = times, values
    item._len = item._cap = len(times)
    return item


def _reference(*args):
    with patch.object(core, "native_core", None):
        return core.decimate_watch_item(*args)


class TestWaveDispatch(unittest.TestCase):
    def test_fallback_for_unusual_array_layouts_and_small_windows(self):
        ts = np.arange(1600, dtype=np.float64)
        item = _watch(ts, ts.astype(np.float32))
        expected = _reference(item, 0, 1600, 200, "折线")
        with patch.object(core, "native_core") as native:
            native.wave_envelope.side_effect = TypeError("expected float64")
            points = core.decimate_watch_item(item, 0, 1600, 200, "折线")
            np.testing.assert_array_equal(points[1], expected[1])
            # Zoomed-in windows use exact raw samples without any reduction.
            zoomed = core.decimate_watch_item(item, 2, 3, 200, "折线")
            np.testing.assert_array_equal(zoomed[0], [1, 2, 3, 4])
            native.wave_envelope.assert_called_once()


@unittest.skipUnless(core.native_core is not None, "optional livedebug-native not installed")
class TestNativeWave(unittest.TestCase):
    def compare(self, item, lo, hi, width):
        for style in ("阶跃", "折线", "散点"):
            args = (item, lo, hi, width, style)
            with self.subTest(style=style, width=width):
                expected = _reference(*args)
                # Prevent any accidental NumPy fallback from masking a bug.
                with patch.object(np, "flatnonzero", side_effect=AssertionError("unexpected fallback")):
                    points = core.decimate_watch_item(*args)
                for actual, ref in zip(points[:4], expected[:4]):
                    np.testing.assert_array_equal(actual, ref)
                self.assertEqual(points[4:], expected[4:])
                if style == "折线":
                    self.assertIs(points[1], points[2])
                    self.assertIs(points[1], points[3])

    def test_duplicate_times_extrema_order_nan_and_clipping(self):
        # Equal extrema, positive and negative spikes, multiple NaNs in a
        # bucket, and samples just outside the viewport.
        ts = np.repeat(np.arange(501, dtype=np.float64), 6)
        ys = np.tile([1.0, -4.0, 9.0, 9.0, -4.0, 1.0], 501)
        ys[60:66] = 4.0
        ys[350:355] = [np.nan, -100, 100, np.nan, 2]
        ys[72:74] = [np.inf, -np.inf]
        self.compare(_watch(ts, ys), 4, 488, 256)
        self.compare(_watch(ts, ys), 0, 500, 1024)
        self.compare(_watch(ts * 0.0, ys), 0, 0, 0)

    def test_strided_archive_and_mixed_history(self):
        item = _watch(np.empty(0), np.empty(0))
        item._arch = [(i, -i, i + 10.0, i / 2) for i in range(1024)]
        self.compare(item, 0, 1023, 200)
        item = _watch(np.arange(1024, 2048, dtype=np.float64), np.ones(1024))
        item._arch = [(i, -i, i + 10.0, i / 2) for i in range(1024)]
        self.compare(item, 7, 1777, 251)

    def test_pyramid_with_partial_blocks_and_jitter(self):
        rng = np.random.default_rng(42)
        n = 100_001
        ts = np.cumsum(rng.random(n))
        ys = rng.standard_normal(n)
        ys[n // 2] = 1e9
        self.compare(_watch(ts, ys), ts[17], ts[-19], 389)

    def test_reject_invalid_inputs(self):
        reduce = core.native_core.wave_envelope
        a = np.arange(32, dtype=np.float64)
        with self.assertRaises(ValueError):
            reduce(a, a, a[:-1], a, (0, 1, 12), False)
        with self.assertRaises(ValueError):
            reduce(a, a, a, a, (0, 1, 0), True)
        unaligned = np.ndarray(a.shape, dtype=np.float64, buffer=bytearray(a.nbytes + 1), offset=1)
        with self.assertRaises(ValueError):
            reduce(a, unaligned, a, a, (0, 1, 12), True)


@unittest.skipUnless(
    core.native_core is not None and hasattr(core.native_core, "wave_raster"),
    "optional livedebug-native rasterizer not installed",
)
class TestNativeRaster(unittest.TestCase):
    W, H = 64, 40

    def _batches(self, t, ys):
        # (r, g, b, t, min, max, last) — every style consumes the last array.
        return [(0, self.H, [(255, 128, 0, t, ys, ys, ys)], 10.0, self.H / 10.0, 0.0)]

    def _call(self, buf, style, threads, batches=None):
        if batches is None:
            t = np.linspace(0.0, 10.0, 50)
            batches = self._batches(t, 5.0 + 3.0 * np.sin(t * 2.0))
        return core.native_core.wave_raster(
            buf, self.W, self.H, 1.0, 1.0, style, 2.0, 0.0, self.W / 10.0, batches, threads,
        )

    def test_threads_are_bit_identical_and_clear_stale_pixels(self):
        for style in (0, 1, 2):
            with self.subTest(style=style):
                ref = np.zeros((self.H, self.W, 4), dtype=np.uint8)
                self._call(ref, style, 1)
                self.assertGreater(int(ref[..., 3].sum()), 0)
                self.assertTrue(np.any(ref[..., 3] == 255))
                # Premultiplied invariant: no colour channel may exceed alpha.
                self.assertTrue(np.all(ref[..., :3] <= ref[..., 3:4]))
                for threads in (2, 4):
                    buf = np.full((self.H, self.W, 4), 255, dtype=np.uint8)
                    self._call(buf, style, threads)
                    np.testing.assert_array_equal(buf, ref)

    def test_rejects_bad_buffer_and_lengths(self):
        buf = np.zeros((self.H, self.W, 4), dtype=np.uint8)
        with self.assertRaises(ValueError):
            core.native_core.wave_raster(
                buf, 0, self.H, 1.0, 1.0, 1, 1.0, 0.0, 1.0, self._batches(np.arange(4.0), np.arange(4.0)), 1,
            )
        t = np.arange(4.0)
        bad_len = [(0, self.H, [(1, 2, 3, t, t, t, np.arange(3.0))], 10.0, self.H / 10.0, 0.0)]
        with self.assertRaises(ValueError):
            self._call(buf, 1, 1, bad_len)
        bad_step = [(0, self.H, [(1, 2, 3, t, np.arange(3.0), t, t)], 10.0, self.H / 10.0, 0.0)]
        with self.assertRaises(ValueError):
            self._call(buf, 0, 1, bad_step)
        wrong_shape = np.zeros((self.H, self.W, 3), dtype=np.uint8)
        with self.assertRaises(ValueError):
            self._call(wrong_shape, 1, 1)

    def test_canvas_renderer_prefers_native_raster(self):
        from PySide6.QtWidgets import QApplication

        from live_debug.qt_wave import _GLWaveRenderer

        QApplication.instance() or QApplication([])
        renderer = _GLWaveRenderer()
        try:
            t = np.linspace(0.0, 10.0, 64)
            ys = 5.0 + 2.0 * np.sin(t)
            batches = [(0, 40, [("sig", "sig", "#ff8800", t, ys, ys, ys)], 10.0, 4.0, 0.0)]

            def render(threads):
                renderer._raster_threads = threads
                img = renderer.render_subplot_batches(
                    batches, "折线", 0.0, 6.4, 64.0, 64, 40, 64.0, 40.0, 2.0,
                )
                self.assertIsNotNone(img)
                self.assertIsNone(renderer._raster_error)
                self.assertEqual((img.width(), img.height()), (64, 40))
                return bytes(img.constBits())

            parallel = render(4)
            single = render(1)
            self.assertEqual(parallel, single)
            self.assertGreater(sum(parallel[3::4]), 0)
        finally:
            renderer.cleanup()
