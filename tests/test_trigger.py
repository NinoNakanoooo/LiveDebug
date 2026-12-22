"""Tests for the oscilloscope trigger: pure engine, settings dialog and window integration."""

from __future__ import annotations

import math
import os
import sys
import tempfile
import time
import unittest

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel

from live_debug.backend import Var
from live_debug.core import DARK_THEME, WatchItem
from live_debug.qt_app import LiveDebugMainWindow
from live_debug.qt_trigger import TriggerDialog
from live_debug.qt_wave import WaveCanvasWidget
from live_debug.trigger import (
    TriggerConfig,
    TriggerEngine,
    TriggerEvent,
    compile_trigger,
    condition_env,
    format_trigger_short,
    format_trigger_summary,
    trigger_expr_ident,
)


def _ensure_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv[:1])
    return app


def _snap(**values: float) -> dict:
    return {name: ([float(v)], b"") for name, v in values.items()}


class TestTriggerEnginePure(unittest.TestCase):
    def test_config_validation_errors(self) -> None:
        for bad in (
            TriggerConfig(kind="rising", source=""),
            TriggerConfig(kind="above", source="x", level=float("nan")),
            TriggerConfig(kind="nope", source="x"),
            TriggerConfig(kind="rising", source="x", pre_pct=95.0),
            TriggerConfig(kind="rising", source="x", post_ms=-1.0),
            TriggerConfig(kind="rising", source="x", mode="weird"),
            TriggerConfig(kind="condition", cond=""),
            TriggerConfig(kind="condition", cond="sin_5hz > 0.3 and"),
            TriggerConfig(kind="condition", cond="__import__('os').system('echo hi')"),
            TriggerConfig(kind="condition", cond="open('/etc/passwd')"),
        ):
            with self.assertRaises(ValueError, msg=f"should reject {bad}"):
                compile_trigger(bad)
        good = TriggerConfig(kind="condition", cond="sin_5hz > 0.3 and cos_15hz < 0", pre_pct=30, post_ms=10)
        self.assertIsNotNone(compile_trigger(good))
        self.assertIsNone(compile_trigger(TriggerConfig(kind="rising", source="sig", level=0.5)))

    def test_from_dict_sanitizes_and_roundtrips(self) -> None:
        cfg = TriggerConfig.from_dict(
            {
                "enabled": True,
                "source": " sin_5hz ",
                "kind": "falling",
                "level": "0.25",
                "cond": "  x > 1 ",
                "pre_pct": 120,
                "post_ms": -5,
                "mode": "normal",
            }
        )
        self.assertTrue(cfg.enabled)
        self.assertEqual(cfg.source, "sin_5hz")
        self.assertEqual(cfg.kind, "falling")
        self.assertAlmostEqual(cfg.level, 0.25)
        self.assertEqual(cfg.cond, "x > 1")
        self.assertEqual(cfg.pre_pct, 90.0)
        self.assertEqual(cfg.post_ms, 0.0)
        self.assertEqual(cfg.mode, "normal")
        self.assertEqual(TriggerConfig.from_dict(cfg.to_dict()), cfg)
        self.assertEqual(TriggerConfig.from_dict(None), TriggerConfig())
        self.assertEqual(TriggerConfig.from_dict({"kind": "x", "mode": "y"}).kind, "rising")
        self.assertEqual(TriggerConfig.from_dict({"kind": "x", "mode": "y"}).mode, "single")

    def test_rising_edge_post_window_then_fired_once(self) -> None:
        eng = TriggerEngine(
            TriggerConfig(enabled=True, source="sig", kind="rising", level=0.5, post_ms=100.0)
        )
        self.assertEqual(eng.state, TriggerEngine.IDLE)
        self.assertIsNone(eng.feed(0.0, _snap(sig=0.1)))
        eng.arm()
        self.assertTrue(eng.armed)
        # First sample only seeds the edge baseline: starting already above must not trigger.
        self.assertIsNone(eng.feed(0.000, _snap(sig=1.0)))
        self.assertIsNone(eng.feed(0.002, _snap(sig=1.2)))
        # Missing source frames are ignored.
        self.assertIsNone(eng.feed(0.003, _snap(other=1.0)))
        self.assertIsNone(eng.feed(0.004, _snap(sig=-0.2)))
        ev = eng.feed(0.010, _snap(sig=0.6))
        self.assertIsInstance(ev, TriggerEvent)
        self.assertEqual(ev.kind, "hit")
        self.assertAlmostEqual(ev.t, 0.010)
        self.assertAlmostEqual(ev.value, 0.6)
        self.assertAlmostEqual(ev.hit_t, 0.010)
        self.assertTrue(eng.hit)
        # Post window: no event until 100 ms after the hit.
        self.assertIsNone(eng.feed(0.050, _snap(sig=0.6)))
        self.assertAlmostEqual(eng.post_progress(0.060), 0.5, places=3)
        self.assertTrue(eng.hit)
        ev2 = eng.feed(0.109, _snap(sig=0.7))
        self.assertIsNone(ev2)
        self.assertTrue(eng.hit)
        ev2 = eng.feed(0.111, _snap(sig=0.7))
        self.assertIsNotNone(ev2)
        self.assertEqual(ev2.kind, "fired")
        self.assertAlmostEqual(ev2.hit_t, 0.010)
        self.assertAlmostEqual(ev2.t, 0.111)
        self.assertTrue(eng.fired)
        self.assertEqual(eng.post_progress(0.2), 1.0)
        # Fired is terminal until re-armed.
        self.assertIsNone(eng.feed(0.200, _snap(sig=-1.0)))
        self.assertIsNone(eng.feed(0.210, _snap(sig=1.0)))
        self.assertIsNone(eng.feed(0.220, _snap(sig=2.0)))
        # Re-arm resets hit/pre/edge state.
        eng.arm()
        self.assertTrue(eng.armed)
        self.assertIsNone(eng.hit_t)
        self.assertIsNone(eng.feed(0.300, _snap(sig=0.0)))
        ev3 = eng.feed(0.302, _snap(sig=0.55))
        self.assertIsNotNone(ev3)
        self.assertEqual(ev3.kind, "hit")
        self.assertAlmostEqual(ev3.hit_t, 0.302)

    def test_falling_edge_fires_immediately_when_post_zero(self) -> None:
        eng = TriggerEngine(TriggerConfig(enabled=True, source="sig", kind="falling", level=1.0, post_ms=0.0))
        eng.arm()
        self.assertIsNone(eng.feed(0.0, _snap(sig=2.0)))
        ev = eng.feed(0.1, _snap(sig=1.0))
        self.assertIsNotNone(ev)
        self.assertEqual(ev.kind, "fired")
        self.assertAlmostEqual(ev.hit_t, 0.1)
        self.assertAlmostEqual(ev.t, 0.1)
        self.assertTrue(eng.fired)
        # Strict crossing: no trigger when previous never exceeded level.
        eng.arm()
        self.assertIsNone(eng.feed(0.2, _snap(sig=1.0)))
        self.assertIsNone(eng.feed(0.3, _snap(sig=0.5)))

    def test_above_below_triggers_on_any_sample(self) -> None:
        eng = TriggerEngine(TriggerConfig(enabled=True, source="sig", kind="above", level=2.0, post_ms=0.0))
        eng.arm()
        ev = eng.feed(0.0, _snap(sig=1.0))
        self.assertIsNone(ev)
        ev = eng.feed(0.01, _snap(sig=2.0))
        self.assertIsNotNone(ev)
        self.assertEqual(ev.kind, "fired")

        eng = TriggerEngine(TriggerConfig(enabled=True, source="sig", kind="below", level=-1.0, post_ms=5.0))
        eng.arm()
        self.assertIsNone(eng.feed(0.0, _snap(sig=0.0)))
        ev = eng.feed(0.01, _snap(sig=-1.5))
        self.assertEqual(ev.kind, "hit")
        self.assertEqual(eng.state, TriggerEngine.HIT)
        self.assertIsNone(eng.feed(0.014, _snap(sig=-1.5)))
        ev = eng.feed(0.015, _snap(sig=-1.5))
        self.assertEqual(ev.kind, "fired")

    def test_condition_trigger_and_eval_error(self) -> None:
        cfg = TriggerConfig(
            enabled=True,
            kind="condition",
            cond="(sin_5hz > 0.3 and cos_15hz < 0) or rtt_ch0 >= 2",
            post_ms=0.0,
        )
        eng = TriggerEngine(cfg)
        eng.arm()
        self.assertIsNone(eng.feed(0.0, _snap(sin_5hz=0.5, cos_15hz=0.5, **{"rtt.ch0": 0.0})))
        ev = eng.feed(0.01, _snap(sin_5hz=0.5, cos_15hz=-0.2, **{"rtt.ch0": 0.0}))
        self.assertIsNotNone(ev)
        self.assertEqual(ev.kind, "fired")
        # Dotted raw names are addressed through sanitized aliases.
        eng.arm()
        ev = eng.feed(0.02, _snap(sin_5hz=0.0, cos_15hz=0.0, **{"rtt.ch0": 2.5}))
        self.assertIsNotNone(ev)
        self.assertEqual(ev.kind, "fired")
        # Unknown symbol -> error event and idle state.
        bad = TriggerConfig(enabled=True, kind="condition", cond="missing_var > 1", post_ms=0.0)
        eng2 = TriggerEngine(bad)
        eng2.arm()
        ev = eng2.feed(0.0, _snap(sin_5hz=1.0))
        self.assertIsNotNone(ev)
        self.assertEqual(ev.kind, "error")
        self.assertIn("missing_var", ev.message)
        self.assertEqual(eng2.state, TriggerEngine.IDLE)
        self.assertIsNone(eng2.feed(0.1, _snap(sin_5hz=1.0)))

    def test_condition_env_and_expr_ident(self) -> None:
        self.assertEqual(trigger_expr_ident("rtt.ch0"), "rtt_ch0")
        self.assertEqual(trigger_expr_ident("s->field[1]"), "s__field_1_")
        self.assertEqual(trigger_expr_ident("1bad"), "_1bad")
        env = condition_env(
            {
                "plain": ([3], b""),
                "rtt.ch0": ([1.5], b""),
                "nested.var": ([-2.0], b""),
                "empty": ([], b""),
                "scalar": 4.0,
            }
        )
        self.assertEqual(env["plain"], 3.0)
        self.assertEqual(env["rtt_ch0"], 1.5)
        self.assertEqual(env["nested_var"], -2.0)
        self.assertEqual(env["scalar"], 4.0)
        self.assertNotIn("empty", env)

    def test_summary_formatting_and_disarm(self) -> None:
        cfg = TriggerConfig(
            enabled=True, source="sin_5hz", kind="rising", level=0.5, pre_pct=25.0, post_ms=60.0, mode="single"
        )
        short = format_trigger_short(cfg)
        summary = format_trigger_summary(cfg)
        self.assertIn("sin_5hz", short)
        self.assertIn("0.5", short)
        self.assertIn("前 25%", summary)
        self.assertIn("后窗 60 ms", summary)
        self.assertIn("单次", summary)
        cond_summary = format_trigger_summary(
            TriggerConfig(enabled=True, kind="condition", cond="sin_5hz > 0.3", pre_pct=0, post_ms=0, mode="normal")
        )
        self.assertIn("sin_5hz > 0.3", cond_summary)
        self.assertIn("前 0%", cond_summary)
        self.assertIn("正常", cond_summary)

        eng = TriggerEngine(cfg).arm()
        eng.disarm()
        self.assertEqual(eng.state, TriggerEngine.IDLE)
        self.assertIsNone(eng.feed(0.0, _snap(sin_5hz=0.0)))
        self.assertIsNone(eng.feed(0.01, _snap(sin_5hz=1.0)))


class TestTriggerOverlayPure(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.qapp = _ensure_app()

    def _canvas(self) -> tuple[WaveCanvasWidget, WatchItem]:
        cfg = {**DARK_THEME, "wave_line_width": 1.8}
        var = Var("sig", 0x2000_0000, 4, "f32", 1)
        it = WatchItem(var, color="#6EA8FE")
        for i in range(401):
            t = i * 0.005
            it.append_sample(t, [math.sin(2.0 * math.pi * t)], b"")
        return WaveCanvasWidget(get_watch=lambda: [it], get_cfg=lambda: cfg), it

    def test_trigger_marker_frames_trigger_zero_at_pre_ratio(self) -> None:
        canvas, _it = self._canvas()
        try:
            canvas.resize(640, 360)
            canvas.win_secs = 1.5
            canvas.set_trigger_marker(1.2, pre_ratio=0.3, post_sec=0.2)
            self.assertAlmostEqual(canvas.trigger_marker_t, 1.2)
            self.assertAlmostEqual(canvas.trigger_pre_ratio, 0.3)
            self.assertIsNotNone(canvas._trigger_view)
            lo, hi = canvas._trigger_view
            self.assertAlmostEqual(hi - lo, 0.2 / 0.7, places=6)
            self.assertAlmostEqual((1.2 - lo) / (hi - lo), 0.3, places=6)
            self.assertGreaterEqual(lo, 0.0)
            self.assertLessEqual(hi, 2.0)
            img = canvas.grab().toImage()
            self.assertFalse(img.isNull())
            self.assertIsNotNone(canvas._view)
            view_lo, view_hi = canvas._view[0], canvas._view[1]
            self.assertAlmostEqual(view_lo, lo, places=6)
            self.assertAlmostEqual(view_hi, hi, places=6)
            # Marker must remain inside the painted range.
            self.assertLessEqual(view_lo, 1.2)
            self.assertGreaterEqual(view_hi, 1.2)

            # Zoom/drag releases the trigger framing but keeps the marker line.
            canvas._release_trigger_view()
            self.assertIsNone(canvas._trigger_view)
            self.assertIsNotNone(canvas.trigger_marker_t)
            self.assertAlmostEqual(canvas.win_secs, 0.2 / 0.7, places=6)
            canvas.grab()

            # Clearing removes both the line and the special framing.
            canvas.clear_trigger_marker(reset_pan=True)
            self.assertIsNone(canvas.trigger_marker_t)
            self.assertIsNone(canvas._trigger_view)
            self.assertEqual(canvas._pan_off, 0.0)

            # reset_view also clears a trigger marker
            canvas.set_trigger_marker(0.5, pre_ratio=0.5, post_sec=0.5)
            self.assertIsNotNone(canvas.trigger_marker_t)
            canvas.reset_view()
            self.assertIsNone(canvas.trigger_marker_t)
            self.assertIsNone(canvas._trigger_view)
        finally:
            canvas.close()

    def test_trigger_marker_ignores_bad_input_and_small_data(self) -> None:
        cfg = {**DARK_THEME}
        canvas = WaveCanvasWidget(get_watch=lambda: [], get_cfg=lambda: cfg)
        try:
            canvas.resize(400, 240)
            canvas.set_trigger_marker(float("nan"))
            self.assertIsNone(canvas.trigger_marker_t)
            canvas.set_trigger_marker(0.5, pre_ratio=0.3, post_sec=0.1)
            self.assertIsNone(canvas._trigger_view)
            self.assertAlmostEqual(canvas.trigger_marker_t, 0.5)
            canvas.clear_trigger_marker(reset_pan=False)
            self.assertIsNone(canvas.trigger_marker_t)
            self.assertIsNone(canvas._trigger_view)
        finally:
            canvas.close()


class TestTriggerDialog(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.qapp = _ensure_app()

    def test_dialog_collect_apply_validation_and_disarm(self) -> None:
        cfg = {**DARK_THEME}
        applied: list[TriggerConfig] = []
        disarmed: list[int] = []
        state = {"key": "off", "text": "未配置触发"}
        accept = {"ok": True, "msg": ""}

        def on_apply(c: TriggerConfig) -> tuple[bool, str]:
            applied.append(c)
            return accept["ok"], accept["msg"]

        dlg = TriggerDialog(
            None,
            lambda: cfg,
            lambda: ["sin_5hz", "cos_15hz"],
            lambda: TriggerConfig(),
            lambda: (state["key"], state["text"]),
            on_apply,
            lambda: disarmed.append(1),
        )
        try:
            self.assertEqual([dlg.kind_cb.itemData(i) for i in range(dlg.kind_cb.count())],
                             ["rising", "falling", "above", "below", "condition"])
            self.assertEqual(dlg.source_cb.currentText(), "sin_5hz")
            self.assertTrue(dlg.level_spin.isEnabled())
            self.assertFalse(dlg.cond_edit.isEnabled())
            self.assertEqual(dlg.state_lbl.text(), "未配置触发")
            self.assertEqual(dlg.pre_spin.value(), 30)
            self.assertEqual(dlg.post_spin.value(), 100)
            self.assertIn("前 30%", dlg.preview_lbl.text())

            dlg.source_cb.setCurrentText("cos_15hz")
            dlg.kind_cb.setCurrentIndex(dlg.kind_cb.findData("above"))
            dlg.level_spin.setValue(0.75)
            dlg.pre_spin.setValue(40)
            dlg.post_spin.setValue(250)
            dlg.mode_cb.setCurrentIndex(dlg.mode_cb.findData("normal"))
            self.assertTrue(dlg.apply())
            self.assertEqual(len(applied), 1)
            c = applied[0]
            self.assertTrue(c.enabled)
            self.assertEqual(c.source, "cos_15hz")
            self.assertEqual(c.kind, "above")
            self.assertAlmostEqual(c.level, 0.75)
            self.assertEqual(c.pre_pct, 40.0)
            self.assertEqual(c.post_ms, 250.0)
            self.assertEqual(c.mode, "normal")
            self.assertTrue(dlg.err_lbl.isHidden())

            # Condition mode hides level semantically and requires an expression.
            dlg.kind_cb.setCurrentIndex(dlg.kind_cb.findData("condition"))
            self.assertFalse(dlg.level_spin.isEnabled())
            self.assertTrue(dlg.cond_edit.isEnabled())
            self.assertFalse(dlg.apply())
            self.assertEqual(len(applied), 1)
            self.assertFalse(dlg.err_lbl.isHidden())
            self.assertIn("条件表达式", dlg.err_lbl.text())
            dlg.cond_edit.setText("sin_5hz > 0.3 and cos_15hz < 0")
            self.assertTrue(dlg.apply())
            self.assertEqual(len(applied), 2)
            self.assertEqual(applied[-1].kind, "condition")
            self.assertEqual(applied[-1].cond, "sin_5hz > 0.3 and cos_15hz < 0")
            self.assertTrue(dlg.err_lbl.isHidden())

            # Empty source for edge triggers is rejected locally.
            dlg.kind_cb.setCurrentIndex(dlg.kind_cb.findData("rising"))
            dlg.source_cb.setEditText("")
            self.assertFalse(dlg.apply())
            self.assertEqual(len(applied), 2)
            self.assertIn("信号源", dlg.err_lbl.text())
            self.assertFalse(dlg.err_lbl.isHidden())

            # Callback rejection message is surfaced and the dialog stays usable.
            dlg.source_cb.setCurrentText("sin_5hz")
            accept["ok"] = False
            accept["msg"] = "找不到信号源变量：sin_5hz"
            self.assertFalse(dlg.apply())
            self.assertEqual(len(applied), 3)
            self.assertIn("找不到信号源变量", dlg.err_lbl.text())
            accept["ok"] = True

            # Disarm forwards to the callback and refreshes state text.
            state["key"], state["text"] = "armed", "等待触发中…"
            dlg.refresh_state()
            self.assertEqual(dlg.state_lbl.text(), "等待触发中…")
            self.assertEqual(dlg.state_lbl.property("trig"), "armed")
            dlg.disarm()
            self.assertEqual(disarmed, [1])

            # refresh() reloads a pre-existing config into the widgets.
            def existing() -> TriggerConfig:
                return TriggerConfig(
                    enabled=True, source="cos_15hz", kind="falling", level=-1.25,
                    cond="ignored", pre_pct=15, post_ms=80, mode="normal",
                )

            dlg2 = TriggerDialog(
                None,
                lambda: cfg,
                lambda: ["sin_5hz"],
                existing,
                lambda: ("fired", "已触发 @ t=1.0000s"),
                on_apply,
                lambda: None,
            )
            try:
                self.assertEqual(dlg2.source_cb.currentText(), "cos_15hz")
                self.assertEqual(dlg2.kind_cb.currentData(), "falling")
                self.assertAlmostEqual(dlg2.level_spin.value(), -1.25)
                self.assertEqual(dlg2.pre_spin.value(), 15)
                self.assertEqual(dlg2.post_spin.value(), 80)
                self.assertEqual(dlg2.mode_cb.currentData(), "normal")
                self.assertEqual(dlg2.state_lbl.property("trig"), "fired")
            finally:
                dlg2.close()
        finally:
            dlg.close()


class TestTriggerMainWindow(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp_cfg = tempfile.TemporaryDirectory()
        cls._old_xdg = os.environ.get("XDG_CONFIG_HOME")
        cls._old_upd = os.environ.get("LIVE_DEBUG_DISABLE_AUTO_UPDATE")
        os.environ["XDG_CONFIG_HOME"] = cls._tmp_cfg.name
        os.environ["LIVE_DEBUG_DISABLE_AUTO_UPDATE"] = "1"
        cls.qapp = _ensure_app()

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._old_xdg is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = cls._old_xdg
        if cls._old_upd is None:
            os.environ.pop("LIVE_DEBUG_DISABLE_AUTO_UPDATE", None)
        else:
            os.environ["LIVE_DEBUG_DISABLE_AUTO_UPDATE"] = cls._old_upd
        cls._tmp_cfg.cleanup()

    def _new_window(self) -> LiveDebugMainWindow:
        win = LiveDebugMainWindow(theme_override="dark")
        win.cfg["animations"] = False
        win.resize(1280, 800)
        win.show()
        self.qapp.processEvents()
        time.sleep(0.08)
        self.qapp.processEvents()
        return win

    def _wait_samples(self, win: LiveDebugMainWindow, timeout: float = 4.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.qapp.processEvents()
            if win.watch and any(it.sample_count > 0 for it in win.watch):
                return
            time.sleep(0.01)
        self.fail("no samples collected before timeout")

    def _wait_trigger_paused(self, win: LiveDebugMainWindow, timeout: float = 4.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.qapp.processEvents()
            if win._paused:
                return
            time.sleep(0.01)
        self.fail("trigger did not pause the MCU before timeout")

    def test_rising_trigger_fires_freezes_scene_and_single_shot_resume(self) -> None:
        win = self._new_window()
        try:
            self.assertTrue(win.run_demo("foc"))
            self._wait_samples(win)
            # Let a little history accumulate so pre-trigger data exists.
            deadline = time.monotonic() + 1.0
            while time.monotonic() < deadline:
                self.qapp.processEvents()
                if max(it.sample_count for it in win.watch) >= 25:
                    break
                time.sleep(0.01)
            self.assertIn("⚡ 触发", win.trig_btn.text())
            self.assertEqual(win.trig_btn.property("trig"), "off")

            cfg = TriggerConfig(
                enabled=True,
                source="sin_5hz",
                kind="rising",
                level=0.3,
                pre_pct=25.0,
                post_ms=60.0,
                mode="single",
            )
            ok, msg = win.apply_trigger(cfg)
            self.assertTrue(ok, msg)
            eng = win._trigger_engine
            self.assertIsNotNone(eng)
            self.assertTrue(eng.armed)
            self.assertEqual(win.trig_btn.property("trig"), "armed")
            self.assertIn("等待", win.trig_btn.text())
            self.assertIn("触发已武装", win.log_edit.toPlainText())
            self.assertAlmostEqual(win._trigger_cfg.post_ms, 60.0)

            self._wait_trigger_paused(win)
            self.assertEqual(eng.state, TriggerEngine.FIRED)
            self.assertIsNotNone(eng.hit_t)
            hit_t = float(eng.hit_t)
            self.assertAlmostEqual(win._trigger_hit_t, hit_t, places=6)
            self.assertTrue(win.backend.is_halted())
            self.assertIn("恢复", win.pause_btn.text())
            self.assertEqual(win.trig_btn.property("trig"), "fired")
            self.assertIn("已触发", win.trig_btn.text())
            log = win.log_edit.toPlainText()
            self.assertIn("⚡ 触发命中", log)
            self.assertIn("已冻结并暂停 MCU 内核", log)
            # Post window was actually captured: last sample is ~60ms after the trigger.
            ref = max(win.watch, key=lambda w: w.sample_count)
            self.assertGreaterEqual(float(ref.times_view()[-1]) - hit_t, 0.059)
            self.assertLess(float(ref.times_view()[-1]) - hit_t, 0.30)

            canvas = win.wave_view.canvas
            self.assertAlmostEqual(canvas.trigger_marker_t, hit_t, places=6)
            self.assertIsNotNone(canvas._trigger_view)
            lo, hi = canvas._trigger_view
            self.assertAlmostEqual(hi - lo, 0.06 / 0.75, places=4)
            self.assertAlmostEqual((hit_t - lo) / (hi - lo), 0.25, places=3)
            canvas.grab()
            self.assertIsNotNone(canvas._view)
            self.assertLessEqual(canvas._view[0], hit_t)
            self.assertGreaterEqual(canvas._view[1], hit_t)
            self.assertAlmostEqual(canvas._view[0], lo, places=5)
            self.assertAlmostEqual(canvas._view[1], hi, places=5)

            # Single-shot: resuming clears the marker and does NOT re-arm.
            n_before = sum(it.sample_count for it in win.watch)
            win._toggle_pause()
            self.assertFalse(win._paused)
            self.assertIsNone(canvas.trigger_marker_t)
            self.assertIsNone(canvas._trigger_view)
            self.assertEqual(eng.state, TriggerEngine.FIRED)
            self.assertEqual(win.trig_btn.property("trig"), "fired")
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                self.qapp.processEvents()
                if sum(it.sample_count for it in win.watch) > n_before:
                    break
                time.sleep(0.01)
            self.assertGreater(sum(it.sample_count for it in win.watch), n_before)

            # Re-arming manually works from the fired state.
            self.assertTrue(win.apply_trigger(win._trigger_cfg)[0])
            self.assertTrue(win._trigger_engine.armed)
            self.assertEqual(win.trig_btn.property("trig"), "armed")
        finally:
            win._stop_session()
            win.close()

    def test_normal_mode_rearms_after_resume_and_fires_twice(self) -> None:
        win = self._new_window()
        try:
            self.assertTrue(win.run_demo("foc"))
            self._wait_samples(win)
            cfg = TriggerConfig(
                enabled=True,
                source="sin_5hz",
                kind="rising",
                level=0.3,
                pre_pct=20.0,
                post_ms=20.0,
                mode="normal",
            )
            ok, msg = win.apply_trigger(cfg)
            self.assertTrue(ok, msg)
            eng = win._trigger_engine
            self._wait_trigger_paused(win)
            first_hit = float(eng.hit_t)
            self.assertEqual(win.trig_btn.property("trig"), "fired")
            self.assertIn("触发命中", win.log_edit.toPlainText())

            win._toggle_pause()
            self.assertFalse(win._paused)
            self.assertTrue(eng.armed)
            self.assertEqual(win.trig_btn.property("trig"), "armed")
            self.assertIn("触发已重新武装", win.log_edit.toPlainText())
            self.assertIsNone(win.wave_view.canvas.trigger_marker_t)

            self._wait_trigger_paused(win)
            second_hit = float(eng.hit_t)
            self.assertGreater(second_hit, first_hit + 0.05)
            self.assertEqual(win.trig_btn.property("trig"), "fired")
            self.assertIsNotNone(win.wave_view.canvas.trigger_marker_t)
        finally:
            win._stop_session()
            win.close()

    def test_trigger_dialog_command_palette_and_disarm(self) -> None:
        win = self._new_window()
        try:
            self.assertTrue(win.run_demo("foc"))
            self._wait_samples(win)
            win._open_trigger_dialog()
            dlg = win._trigger_dlg
            self.assertIsInstance(dlg, TriggerDialog)
            self.assertTrue(dlg.isVisible())
            items = [dlg.source_cb.itemText(i) for i in range(dlg.source_cb.count())]
            self.assertEqual(items[0], "sin_5hz")
            self.assertIn("am_mod", items)
            self.assertIn("step_damped", items)
            # High level never fires during the synchronous assertions below.
            dlg.source_cb.setCurrentText("cos_15hz")
            dlg.kind_cb.setCurrentIndex(dlg.kind_cb.findData("above"))
            dlg.level_spin.setValue(2.0)
            dlg.pre_spin.setValue(20)
            dlg.post_spin.setValue(40)
            dlg.mode_cb.setCurrentIndex(dlg.mode_cb.findData("normal"))
            self.assertTrue(dlg.apply())
            self.assertFalse(dlg.isVisible())
            self.assertTrue(win._trigger_cfg.enabled)
            self.assertEqual(win._trigger_cfg.source, "cos_15hz")
            self.assertIsNotNone(win._trigger_engine)
            self.assertEqual(win.trig_btn.property("trig"), "armed")

            # Command palette exposes trigger commands and can disarm.
            win._open_command_palette()
            pal = win._cmd_dlg
            pal.search_edit.setText("触发")
            titles = [pal.tree.topLevelItem(i).text(0) for i in range(pal.tree.topLevelItemCount())]
            self.assertGreaterEqual(len(titles), 3)
            self.assertIn("解除触发", titles)
            self.assertIn("重新武装触发", titles)
            self.assertTrue(any("触发设置" in t for t in titles))
            for i in range(pal.tree.topLevelItemCount()):
                if pal.tree.topLevelItem(i).text(0) == "解除触发":
                    pal.tree.setCurrentItem(pal.tree.topLevelItem(i))
                    break
            self.assertTrue(pal.run_current())
            self.assertFalse(win._trigger_cfg.enabled)
            self.assertIsNone(win._trigger_engine)
            self.assertEqual(win.trig_btn.property("trig"), "off")
            self.assertIn("触发已解除", win.log_edit.toPlainText())

            # Reopen dialog and apply an invalid edge config through the window callback.
            win._open_trigger_dialog()
            dlg = win._trigger_dlg
            dlg.kind_cb.setCurrentIndex(dlg.kind_cb.findData("rising"))
            dlg.source_cb.setEditText("definitely_missing_signal")
            dlg.level_spin.setValue(0.5)
            self.assertFalse(dlg.apply())
            self.assertIn("找不到信号源变量", dlg.err_lbl.text())
            self.assertFalse(win._trigger_cfg.enabled)

            # Shortcuts sheet mentions Ctrl+T.
            win._open_shortcuts_help()
            texts = " | ".join(lbl.text() for lbl in win._shortcuts_dlg.findChildren(QLabel))
            self.assertIn("Ctrl+T", texts)
        finally:
            win._stop_session()
            win.close()

    def test_trigger_survives_session_reset_and_is_cleared_on_disconnect(self) -> None:
        win = self._new_window()
        try:
            self.assertTrue(win.run_demo("foc"))
            self._wait_samples(win)
            ok, _msg = win.apply_trigger(
                TriggerConfig(enabled=True, source="rpy_x", kind="above", level=999.0, post_ms=0.0)
            )
            self.assertTrue(ok)
            # Source not in the FOC watch list was auto-added for observation.
            self.assertIn("rpy_x", [w.var.name for w in win.watch])
            self.assertTrue(win._trigger_engine.armed)
            # Starting a new demo session resets trigger state cleanly.
            self.assertTrue(win.run_demo("waves"))
            self.assertFalse(win._trigger_cfg.enabled)
            self.assertIsNone(win._trigger_engine)
            self.assertEqual(win.trig_btn.property("trig"), "off")
            # Normal firing path then disconnect clears everything.
            self._wait_samples(win)
            ok, _msg = win.apply_trigger(
                TriggerConfig(enabled=True, source="square_wave", kind="rising", level=0.0, post_ms=0.0)
            )
            self.assertTrue(ok)
            self._wait_trigger_paused(win)
            self.assertEqual(win.trig_btn.property("trig"), "fired")
            win._stop_session()
            self.assertFalse(win._trigger_cfg.enabled)
            self.assertIsNone(win._trigger_engine)
            self.assertIsNone(win.wave_view.canvas.trigger_marker_t)
            self.assertEqual(win.trig_btn.property("trig"), "off")
        finally:
            win._stop_session()
            win.close()


if __name__ == "__main__":
    unittest.main()
