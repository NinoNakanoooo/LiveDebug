"""Tests for #4 (NumPy storage & decimation) and #5 (precision & lossless CSV export)."""

from __future__ import annotations

import csv
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np
from PySide6.QtWidgets import QApplication

from live_debug.backend import Var
from live_debug.core import (
    WatchItem,
    _fmt_probe_val,
    _fmt_y,
    decimate_watch_item,
    export_watch_csv,
    hist_rate,
    sample_at,
)
from live_debug.qt_dialogs import HistoryDialog


def _ensure_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv[:1])
    return app


class TestWaveAndHistoryPrecision(unittest.TestCase):
    def test_u64_exact_and_raw_csv_export(self) -> None:
        v_u64 = Var("big_ts", 0x2000_0000, 8, "u64", 1)
        v_f32 = Var("val_f", 0x2000_0008, 4, "f32", 1)
        w1 = WatchItem(v_u64)
        w2 = WatchItem(v_f32)

        big1 = (1 << 60) + 1234567
        big2 = (1 << 60) + 1234568  # differs only in lowest bit (beyond float64 53-bit precision)
        # Non-uniform sub-ms timestamps (e.g. 2 kHz -> 0.5 ms apart)
        w1.append_sample(0.000500, [big1], b"")
        w2.append_sample(0.000500, [10000.125], b"")
        w1.append_sample(0.001000, [big2], b"")
        w2.append_sample(0.001000, [10000.130859375], b"")
        w1.append_sample(0.001800, [big2], b"")  # irregular jittered dt

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "raw.csv"
            nrows, info = export_watch_csv(p, [w1, w2], mode="raw", precision=9)
            self.assertEqual(nrows, 3)
            self.assertIn("原始", info)
            with p.open("r", encoding="utf-8") as fp:
                rows = list(csv.reader(fp))
            self.assertEqual(rows[0], ["Index", "Time", "big_ts", "val_f"])
            self.assertEqual(rows[1][2], str(big1))
            self.assertEqual(rows[2][2], str(big2))
            self.assertNotEqual(rows[1][2], rows[2][2])
            self.assertAlmostEqual(float(rows[1][1]), 0.0005, places=6)
            self.assertAlmostEqual(float(rows[3][1]), 0.0018, places=6)
            self.assertAlmostEqual(float(rows[2][3]), 10000.130859375, places=6)

            # Resample mode must use actual capture rate (~1538 Hz), not clamped to display_hz=60
            p_res = Path(td) / "resample.csv"
            n_res, info_res = export_watch_csv(p_res, [w1, w2], mode="resample", precision=9)
            self.assertIn("等间隔", info_res)
            self.assertGreaterEqual(n_res, 3)

    def test_million_point_decimation_preserves_spike_and_is_fast(self) -> None:
        var = Var("sig", 0x2000_0000, 4, "f32", 1)
        item = WatchItem(var)
        n = 1_000_000
        # Bulk populate 1,000,000 samples cleanly to test rendering decimation
        t_arr = np.linspace(0.0, 1000.0, n, dtype=np.float64)
        y_arr = np.sin(t_arr * 2.0)
        y_arr[500_123] = 999.0  # narrow 1-sample spike
        item._cap = n + 1024
        item._t_buf = np.empty(item._cap, dtype=np.float64)
        item._y_buf = np.empty(item._cap, dtype=np.float64)
        item._t_buf[:n] = t_arr
        item._y_buf[:n] = y_arr
        item._len = n
        item._ylo = float(y_arr.min())
        item._yhi = float(y_arr.max())
        item._yinit = True

        # Build L1 pyramid + decimate full 1,000,000-sample span across both step & line styles
        t_dec0 = time.perf_counter()
        t_p, mn_p, mx_p, ls_p, wlo, whi = decimate_watch_item(item, 0.0, 1000.0, 1200, "阶跃")
        dt_step = time.perf_counter() - t_dec0
        self.assertLessEqual(len(t_p), 1205)
        self.assertAlmostEqual(whi, 999.0)
        self.assertGreater(float(np.max(mx_p)), 998.0)

        t_dec1 = time.perf_counter()
        t_l, mn_l, mx_l, _ls_l, _wlo2, whi2 = decimate_watch_item(item, 0.0, 1000.0, 1200, "折线")
        dt_line = time.perf_counter() - t_dec1
        self.assertLessEqual(len(t_l), 2410)
        self.assertAlmostEqual(whi2, 999.0)
        self.assertGreater(float(np.max(mx_l)), 998.0)

        # Warm pyramid pass must be sub-50ms even on busy CI
        t_warm0 = time.perf_counter()
        decimate_watch_item(item, 0.0, 1000.0, 1200, "阶跃")
        dt_warm = time.perf_counter() - t_warm0
        self.assertLess(dt_warm, 0.05, f"warm 1M-point decimation took {dt_warm*1000:.2f}ms")
        self.assertLess(dt_step, 0.5)
        self.assertLess(dt_line, 0.5)

        # Zoomed-in window returns exact samples without pyramid compression
        t_z, _, _, _, _, _ = decimate_watch_item(item, 500.0, 500.2, 1200, "阶跃")
        self.assertGreater(len(t_z), 150)
        self.assertLess(len(t_z), 300)

    def test_bounded_archive_and_axis_formatting(self) -> None:
        var = Var("offset_sig", 0x2000_0000, 4, "f32", 1)
        item = WatchItem(var, maxlen=50)
        for i in range(120):
            item.append_sample(i * 0.01, [10000.1 + i * 0.0002], b"")
        self.assertEqual(item.sample_count, 50)
        self.assertGreater(len(item._arch), 0)
        self.assertIsNotNone(sample_at(item, 0.05, "阶跃"))
        # _fmt_y & _fmt_probe_val preserve fine variations over large DC offsets
        lbl_a = _fmt_y(10000.10, 0.05)
        lbl_b = _fmt_y(10000.14, 0.05)
        self.assertNotEqual(lbl_a, lbl_b)
        self.assertEqual(_fmt_probe_val(10000.1234, 0.05), "10000.1234")

        eff, act = hist_rate(item, 60.0)
        self.assertAlmostEqual(act, 100.0, places=2)
        self.assertAlmostEqual(eff, 100.0, places=2)

    def test_history_dialog_raw_and_resample_modes(self) -> None:
        _ensure_app()
        var = Var("x", 0x2000_0000, 4, "f32", 1)
        item = WatchItem(var)
        item.append_sample(0.001, [1.234567], b"")
        item.append_sample(0.002, [2.345678], b"")
        item.append_sample(0.004, [3.456789], b"")
        dlg = HistoryDialog(
            parent=None,  # type: ignore[arg-type]
            get_watch=lambda: [item],
            get_disp_hz=lambda: 60.0,
            on_export_csv=lambda: None,
        )
        try:
            self.assertEqual(dlg.mode_cb.currentText(), "原始样本")
            self.assertEqual(dlg.model.rowCount(), 3)
            self.assertEqual(dlg.model.data(dlg.model.index(2, 0)), "0.004000")
            dlg.mode_cb.setCurrentText("等间隔重采样")
            self.assertGreaterEqual(dlg.model.rowCount(), 3)
        finally:
            dlg.close()

    def test_wave_canvas_gpu_orientation_and_20_waves(self) -> None:
        from live_debug.core import DARK_THEME
        from live_debug.qt_wave import WaveCanvasWidget

        _ensure_app()
        cfg = {**DARK_THEME, "wave_line_width": 4.0}
        var = Var("step_sig", 0x2000_0000, 4, "f32", 1)
        it = WatchItem(var, color="#ff2020")
        for t, y in ((0.0, 8.0), (0.25, 8.0), (0.48, 8.0), (0.52, -8.0), (0.75, -8.0), (1.0, -8.0)):
            it.append_sample(t, [y], b"")

        canvas = WaveCanvasWidget(get_watch=lambda: [it], get_cfg=lambda: cfg)
        try:
            canvas.resize(420, 260)
            canvas.fit_width = True
            canvas.yscale_mode = "锁定Y"
            canvas.ymin_custom = -10.0
            canvas.ymax_custom = 10.0

            def count_red(img, x0: int, x1: int, y0: int, y1: int) -> int:
                cnt = 0
                for py in range(max(0, y0), min(img.height(), y1)):
                    for px in range(max(0, x0), min(img.width(), x1)):
                        c = img.pixelColor(px, py)
                        if c.red() > 170 and c.green() < 90 and c.blue() < 90:
                            cnt += 1
                return cnt

            for style in ("阶跃", "折线", "散点"):
                canvas.render_style = style
                img = canvas.grab().toImage()
                self.assertIsNotNone(canvas._view)
                _lo, _hi, xw, left, _right, top, bot = canvas._view
                dpr = float(img.devicePixelRatioF()) or (img.width() / max(1.0, float(canvas.width())))
                l_px = int(round(left * dpr))
                t_px = int(round(top * dpr))
                xw_px = int(round(xw * dpr))
                yh_px = img.height() - t_px - int(round(bot * dpr))
                mid_x = l_px + xw_px // 2
                mid_y = t_px + yh_px // 2
                # With t in [0, 1] and fit_width pad [-0.2, 1.2], transition t=0.5 sits at x = l_px + 0.5*xw_px
                ul = count_red(img, l_px + int(10 * dpr), mid_x - int(16 * dpr), t_px + 2, mid_y - int(12 * dpr))
                ur = count_red(img, mid_x + int(16 * dpr), l_px + xw_px - int(10 * dpr), t_px + 2, mid_y - int(12 * dpr))
                ll = count_red(img, l_px + int(10 * dpr), mid_x - int(16 * dpr), mid_y + int(12 * dpr), t_px + yh_px - 2)
                lr = count_red(img, mid_x + int(16 * dpr), l_px + xw_px - int(10 * dpr), mid_y + int(12 * dpr), t_px + yh_px - 2)
                self.assertGreater(ul, 5, f"expected high-Y signal in upper-left for {style}, got {ul}")
                self.assertGreater(lr, 5, f"expected low-Y signal in lower-right for {style}, got {lr}")
                self.assertEqual(ur, 0, f"unexpected signal in upper-right for {style}")
                self.assertEqual(ll, 0, f"unexpected signal in lower-left for {style}")

            # 20 multi-channel sine smoke test across full-HD-sized canvas
            items_20: list[WatchItem] = []
            ts = np.linspace(0.0, 2.0, 2000, dtype=np.float64)
            for idx in range(20):
                wvar = Var(f"sin_{idx}", 0x2000_0000 + idx * 4, 4, "f32", 1)
                wi = WatchItem(wvar, color="#38bdf8")
                ys = np.sin(ts * 6.283 + idx * 0.3)
                wi._cap = 2048
                wi._t_buf = np.empty(2048, dtype=np.float64)
                wi._y_buf = np.empty(2048, dtype=np.float64)
                wi._t_buf[:2000] = ts
                wi._y_buf[:2000] = ys
                wi._len = 2000
                wi._ylo = -1.0
                wi._yhi = 1.0
                wi._yinit = True
                items_20.append(wi)
            canvas._get_watch = lambda: items_20
            canvas.yscale_mode = "当前Y"
            canvas.render_style = "阶跃"
            canvas.resize(1280, 720)
            img20 = canvas.grab().toImage()
            self.assertGreaterEqual(img20.width(), 1280)
        finally:
            canvas.cleanup()
            canvas.close()

    def test_wave_multi_subplots_and_single_channel_normalization(self) -> None:
        from live_debug.core import DARK_THEME
        from live_debug.qt_wave import WaveCanvasWidget

        _ensure_app()
        cfg = {**DARK_THEME, "wave_line_width": 4.0}
        # Channel A: 0..1000 high-to-low, Channel B: -0.02..+0.02 low-to-high
        it_big = WatchItem(Var("big_sig", 0x2000_0000, 4, "f32", 1), color="#ff2020", subplot_idx=0)
        it_tiny = WatchItem(Var("tiny_sig", 0x2000_0004, 4, "f32", 1), color="#20e040", subplot_idx=1)
        for t, yb, yt in (
            (0.0, 1000.0, -0.02),
            (0.45, 1000.0, -0.02),
            (0.55, 0.0, 0.02),
            (1.0, 0.0, 0.02),
        ):
            it_big.append_sample(t, [yb], b"")
            it_tiny.append_sample(t, [yt], b"")

        canvas = WaveCanvasWidget(get_watch=lambda: [it_big, it_tiny], get_cfg=lambda: cfg)
        try:
            canvas.resize(520, 400)
            canvas.fit_width = True
            canvas.render_style = "折线"
            canvas.subplot_count = 2
            img = canvas.grab().toImage()
            self.assertEqual(len(canvas._panes), 2)
            _lo, _hi, xw, left, _right, top, _bot = canvas._view
            dpr = float(img.devicePixelRatioF()) or (img.width() / max(1.0, float(canvas.width())))

            def count_rgb(x0, x1, y0, y1, pred):
                c = 0
                for py in range(max(0, y0), min(img.height(), y1)):
                    for px in range(max(0, x0), min(img.width(), x1)):
                        if pred(img.pixelColor(px, py)):
                            c += 1
                return c

            is_red = lambda q: q.red() > 170 and q.green() < 90
            is_green = lambda q: q.green() > 170 and q.red() < 90
            _i0, st0, sh0, y0_lo, y0_hi = canvas._panes[0]
            _i1, st1, sh1, y1_lo, y1_hi = canvas._panes[1]
            self.assertGreater(y0_hi, 900.0)
            self.assertLess(abs(y1_hi), 0.1)
            lx = int(round((left + 10) * dpr))
            rx = int(round((left + xw - 10) * dpr))
            p0_y0, p0_y1 = int(round(st0 * dpr)), int(round((st0 + sh0) * dpr))
            p1_y0, p1_y1 = int(round(st1 * dpr)), int(round((st1 + sh1) * dpr))

            # Red appears in Subplot 1 only; Green appears in Subplot 2 only
            self.assertGreater(count_rgb(lx, rx, p0_y0, p0_y1, is_red), 20)
            self.assertEqual(count_rgb(lx, rx, p1_y0, p1_y1, is_red), 0)
            self.assertGreater(count_rgb(lx, rx, p1_y0, p1_y1, is_green), 20)
            self.assertEqual(count_rgb(lx, rx, p0_y0, p0_y1, is_green), 0)

            # Now test single-channel 0-1 normalization overlaying 0..1000 onto 0..1 without squashing!
            it_unit = WatchItem(Var("unit_sig", 0x2000_0008, 4, "f32", 1), color="#20e040", subplot_idx=0)
            for t, y in ((0.0, 0.0), (0.45, 0.0), (0.55, 1.0), (1.0, 1.0)):
                it_unit.append_sample(t, [y], b"")
            it_big.normalized = True
            canvas._get_watch = lambda: [it_big, it_unit]
            canvas.subplot_count = 1
            img_norm = canvas.grab().toImage()
            self.assertEqual(len(canvas._panes), 1)
            _, _, _, ymin_n, ymax_n = canvas._panes[0]
            self.assertGreater(ymin_n, -0.25)
            self.assertLess(ymax_n, 1.25)
            # Check both normalized red (top-left) and unnormalized unit green (top-right) appear in upper plot half
            _lo, _hi, xw_n, l_n, _, t_n, b_n = canvas._view
            mid_y = int(round((t_n + (canvas.height() - t_n - b_n) * 0.5) * dpr))
            top_px = int(round(t_n * dpr))
            l_px = int(round((l_n + 8) * dpr))
            r_px = int(round((l_n + xw_n - 8) * dpr))
            red_top = sum(1 for py in range(top_px, mid_y) for px in range(l_px, r_px) if is_red(img_norm.pixelColor(px, py)))
            green_top = sum(1 for py in range(top_px, mid_y) for px in range(l_px, r_px) if is_green(img_norm.pixelColor(px, py)))
            self.assertGreater(red_top, 10)
            self.assertGreater(green_top, 10)
        finally:
            canvas.cleanup()
            canvas.close()


if __name__ == "__main__":
    unittest.main()
