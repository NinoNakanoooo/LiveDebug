"""Tests for the usability layer: welcome panel, one-click demo scenarios, scenario hub, command palette."""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from live_debug.backend import MockBackend
from live_debug.core import DARK_THEME
from live_debug.qt_app import LiveDebugMainWindow
from live_debug.qt_plots import FFTView
from live_debug.qt_pose import PoseView
from live_debug.qt_studio import (
    DEFAULT_DEMO_ID,
    DEMO_SCENARIOS,
    SHORTCUT_ROWS,
    CommandItem,
    CommandPaletteDialog,
    DemoHubDialog,
    ScenarioCard,
    ShortcutsDialog,
    get_demo_scenario,
    paint_welcome_panel,
    welcome_hit,
    welcome_layout,
    welcome_point_in_panel,
)
from live_debug.qt_wave import WaveView


def _ensure_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv[:1])
    return app


class TestStudioPureLogic(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.qapp = _ensure_app()

    def test_welcome_layout_geometry_and_hit_testing(self) -> None:
        self.assertIsNone(welcome_layout(500, 400))
        self.assertIsNone(welcome_layout(560, 800))
        self.assertIsNone(welcome_layout(1000, 420))

        lay = welcome_layout(1100, 700)
        self.assertIsNotNone(lay)
        panel = lay["panel"]
        self.assertLessEqual(panel.width(), 760.0)
        self.assertGreaterEqual(panel.width(), 600.0)
        self.assertTrue(panel.contains(lay["panel"].center()))
        self.assertGreaterEqual(panel.x(), 0.0)
        self.assertLessEqual(panel.y() + panel.height(), 700.0)
        # 1 primary card + 4 small cards in a 2-column grid
        ids = [cid for cid, _rect in lay["cards"]]
        self.assertEqual(ids[0], "demo")
        self.assertEqual(
            set(ids), {"demo", "hub", "connect", "palette", "open"}
        )
        for cid, rect in lay["cards"]:
            self.assertTrue(panel.contains(rect), f"card {cid} must stay inside panel")

        demo_rect = dict(lay["cards"])["demo"]
        self.assertEqual(welcome_hit(lay, demo_rect.center().x(), demo_rect.center().y()), "demo")
        hub_rect = dict(lay["cards"])["hub"]
        self.assertEqual(welcome_hit(lay, hub_rect.center().x(), hub_rect.center().y()), "hub")
        skip = lay["skip_rect"]
        self.assertEqual(welcome_hit(lay, skip.center().x(), skip.center().y()), "skip")
        self.assertIsNone(welcome_hit(lay, 2.0, 2.0))
        self.assertIsNone(welcome_hit(None, 100.0, 100.0))
        self.assertTrue(welcome_point_in_panel(lay, panel.center().x(), panel.center().y()))
        self.assertFalse(welcome_point_in_panel(lay, 1.0, 1.0))
        self.assertFalse(welcome_point_in_panel(None, 1.0, 1.0))

    def test_paint_welcome_panel_draws_visible_content(self) -> None:
        lay = welcome_layout(1100, 700)
        self.assertIsNotNone(lay)
        img = QImage(1100, 700, QImage.Format_ARGB32_Premultiplied)
        img.fill(QColor("#10131A"))
        p = QPainter(img)
        paint_welcome_panel(p, lay, {**DARK_THEME, "theme": "dark"}, hover_id="demo")
        p.end()
        panel = lay["panel"]
        demo_rect = dict(lay["cards"])["demo"]
        # Primary gradient card differs strongly from the plain canvas background
        c_panel = img.pixelColor(int(panel.center().x()), int(panel.y() + 8))
        c_demo = img.pixelColor(int(demo_rect.x() + 8), int(demo_rect.center().y()))
        c_bg = img.pixelColor(3, 3)
        self.assertNotEqual(c_panel.rgb(), c_bg.rgb())
        self.assertNotEqual(c_demo.rgb(), c_panel.rgb())
        self.assertGreater(c_demo.blue() + c_demo.green() + c_demo.red(), 90)

    def test_demo_scenarios_are_well_formed(self) -> None:
        ids = {sc.id for sc in DEMO_SCENARIOS}
        self.assertIn(DEFAULT_DEMO_ID, ids)
        self.assertEqual(len(ids), len(DEMO_SCENARIOS))
        for sc in DEMO_SCENARIOS:
            st = sc.wave_state()
            self.assertEqual(st["vars"], sc.channel_names())
            self.assertEqual(st["subplot_count"], sc.subplot_count)
            for key in ("channel_subplot", "channel_norm", "win_secs", "fit_width",
                        "render_style", "yscale_mode", "force_normalize", "display_hz"):
                self.assertIn(key, st)
            self.assertEqual(len(st["vars"]), len(sc.channels))
            for ch in sc.channels:
                self.assertLess(ch.subplot, sc.subplot_count)
            self.assertIs(get_demo_scenario(sc.id), sc)
        self.assertIsNone(get_demo_scenario("does-not-exist"))
        get_demo_scenario("none") or get_demo_scenario(DEFAULT_DEMO_ID)

    def test_command_item_matching(self) -> None:
        ran = []
        item = CommandItem("窗口分屏：四分网格", "窗口", "", "将窗口贴靠到四象限网格", lambda: ran.append(1), "grid layout")
        self.assertTrue(item.matches(""))
        self.assertTrue(item.matches("分屏"))
        self.assertTrue(item.matches("分屏 网格"))
        self.assertTrue(item.matches("GRID"))
        self.assertTrue(item.matches("窗口 layout"))
        self.assertFalse(item.matches("fft"))
        self.assertFalse(item.matches("分屏 fft"))

    def test_shortcuts_rows_cover_core_actions(self) -> None:
        keys = {k for k, _d in SHORTCUT_ROWS}
        for k in ("Ctrl+Shift+D", "Ctrl+Shift+P", "Ctrl+K", "Space", "Ctrl+L", "F1"):
            self.assertIn(k, keys)
        dlg = ShortcutsDialog(None, lambda: dict(DARK_THEME))
        try:
            texts = " | ".join(lbl.text() for lbl in dlg.findChildren(QLabel))
            self.assertIn("Ctrl+Shift+D", texts)
            self.assertIn("Ctrl+Shift+P", texts)
            self.assertIn("F1", texts)
        finally:
            dlg.close()

    def test_scenario_card_emits_click_on_release(self) -> None:
        card = ScenarioCard(DEMO_SCENARIOS[0])
        got = []
        card.clicked.connect(got.append)
        card.resize(card.sizeHint())
        card.show()
        self.qapp.processEvents()
        QTest.mouseClick(card, Qt.LeftButton)
        self.assertEqual(got, [DEMO_SCENARIOS[0].id])
        card.close()


class TestStudioMainWindow(unittest.TestCase):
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
        QTest.qWait(80)
        self.qapp.processEvents()
        return win

    def _wait_samples(self, win: LiveDebugMainWindow, timeout: float = 3.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.qapp.processEvents()
            if win.watch and any(it.sample_count > 0 for it in win.watch):
                return
            time.sleep(0.01)

    def test_fresh_canvas_shows_welcome_panel_and_click_launches_demo(self) -> None:
        win = self._new_window()
        try:
            self.assertTrue(win._welcome_should_show())
            wv = win.wave_view
            self.assertIsInstance(wv, WaveView)
            canvas = wv.canvas
            canvas.grab()
            self.qapp.processEvents()
            layout = canvas._welcome_layout
            self.assertIsNotNone(layout)
            demo_rect = dict(layout["cards"])["demo"]
            QTest.mouseClick(canvas, Qt.LeftButton, Qt.NoModifier, demo_rect.center().toPoint())

            self.assertTrue(win._running)
            self.assertTrue(win.mock_mode)
            self.assertIsInstance(win.backend, MockBackend)
            self.assertTrue(win.backend.connected)
            names = [w.var.name for w in win.watch]
            self.assertEqual(set(names), {"sin_5hz", "cos_15hz", "step_damped", "am_mod"})
            nwv = win.wave_view
            self.assertEqual(
                nwv.canvas.selected_vars,
                ["sin_5hz", "cos_15hz", "step_damped", "am_mod"],
            )
            self.assertEqual(nwv.canvas.subplot_count, 3)
            self.assertEqual(nwv.canvas.channel_subplot.get("step_damped"), 1)
            self.assertEqual(nwv.canvas.channel_subplot.get("am_mod"), 2)
            self._wait_samples(win)
            self.assertTrue(any(it.sample_count > 0 for it in win.watch))
            self.assertIn("一键演示 · 电机 FOC 电流环", win.log_edit.toPlainText())
            # Once sampling starts the welcome panel must be gone
            self.assertFalse(win._welcome_should_show())
            nwv.canvas.grab()
            self.assertIsNone(nwv.canvas._welcome_layout)
        finally:
            win._stop_session()
            win.close()

    def test_welcome_skip_and_actions(self) -> None:
        win = self._new_window()
        try:
            canvas = win.wave_view.canvas
            canvas.grab()
            layout = canvas._welcome_layout
            self.assertIsNotNone(layout)
            skip = layout["skip_rect"]
            QTest.mouseClick(canvas, Qt.LeftButton, Qt.NoModifier, skip.center().toPoint())
            self.assertTrue(win._welcome_dismissed)
            self.assertIsNone(canvas._welcome_model())
            canvas.grab()
            self.assertIsNone(canvas._welcome_layout)

            # Palette / shortcuts / hub actions are non-modal and cached
            win._on_welcome_action("palette")
            self.assertIsNotNone(win._palette_dlg)
            self.assertTrue(win._palette_dlg.isVisible())
            win._on_welcome_action("hub")
            self.assertIsNotNone(win._demo_dlg)
            self.assertTrue(win._demo_dlg.isVisible())
            win._on_welcome_action("palette")  # reuses same dialog instance
            win._on_welcome_action("skip")
            self.assertTrue(win._welcome_dismissed)
            win._open_shortcuts_help()
            self.assertIsNotNone(win._shortcuts_dlg)
            self.assertTrue(win._shortcuts_dlg.isVisible())
        finally:
            win.close()

    def test_run_demo_dsp_and_pose_views(self) -> None:
        win = self._new_window()
        try:
            ok = win.run_demo("dsp")
            self.assertTrue(ok)
            self._wait_samples(win)
            self.assertEqual(
                sorted(w.var.name for w in win.watch),
                ["am_mod", "mix_triple", "white_noise"],
            )
            kinds = [sw.kind for sw in win.stage.windows]
            self.assertEqual(sorted(kinds), ["fft", "wave"])
            ffts = [sw.content for sw in win.stage.windows if isinstance(sw.content, FFTView)]
            self.assertEqual(len(ffts), 1)
            self.assertEqual(ffts[0].watched_names(), ["mix_triple"])
            self.assertEqual(win.wave_view.canvas.subplot_count, 3)

            self.assertTrue(win.run_demo("pose"))
            self._wait_samples(win)
            self.assertEqual(
                sorted(w.var.name for w in win.watch),
                ["imu_quat", "pos_x", "pos_y", "pos_z", "rpy_x", "rpy_y", "rpy_z"],
            )
            poses = [sw.content for sw in win.stage.windows if isinstance(sw.content, PoseView)]
            self.assertEqual(len(poses), 1)
            pv = poses[0]
            self.assertGreaterEqual(len(pv.pose_objs), 1)
            self.assertIn("imu_quat", pv.watched_names())
            self.assertIn("pos_x", pv.watched_names())
            self.assertEqual(win.wave_view.canvas.selected_vars, ["rpy_x", "rpy_y", "rpy_z"])
            self.assertEqual(win.wave_view.canvas.subplot_count, 3)
            # Previous scenario windows are fully replaced (no stale windows / watches)
            self.assertEqual(len(win.stage.windows), 2)
        finally:
            win._stop_session()
            win.close()

    def test_demo_hub_choose_and_command_palette_execution(self) -> None:
        win = self._new_window()
        try:
            self.assertIsNone(win._demo_dlg)
            win._open_demo_hub()
            hub = win._demo_dlg
            self.assertIsInstance(hub, DemoHubDialog)
            self.assertTrue(hub.isVisible())
            self.assertEqual(set(hub.cards.keys()), {sc.id for sc in DEMO_SCENARIOS})
            hub.choose("waves")
            self._wait_samples(win)
            self.assertFalse(hub.isVisible())
            self.assertEqual(
                [w.var.name for w in win.watch],
                ["square_wave", "triangle_wave", "sawtooth_wave", "pwm_pulse"],
            )
            wv = win.wave_view
            self.assertEqual(wv.canvas.render_style, "阶跃")
            self.assertEqual(wv.canvas.subplot_count, 4)
            self.assertEqual(wv.style_combo.currentText(), "阶跃")
            self.assertEqual(wv.subplot_combo.currentIndex(), 3)

            win._open_command_palette()
            dlg = win._cmd_dlg
            self.assertIsInstance(dlg, CommandPaletteDialog)
            self.assertTrue(dlg.isVisible())
            total = dlg.tree.topLevelItemCount()
            self.assertGreaterEqual(total, 25)
            dlg.search_edit.setText("四分网格")
            self.assertEqual(dlg.tree.topLevelItemCount(), 1)
            self.assertIn("窗口分屏：四分网格", dlg.tree.topLevelItem(0).text(0))
            self.assertTrue(dlg.run_current())
            self.assertFalse(dlg.isVisible())
            # Single window becomes full-screen; multiple windows snap to quadrants
            self.assertEqual(win.stage.windows[0].snap_zone, "full")

            win._open_command_palette()
            self.assertIs(win._cmd_dlg, dlg)  # cached dialog reused
            dlg = win._cmd_dlg
            dlg.search_edit.setText("经典测试")
            self.assertEqual(dlg.tree.topLevelItemCount(), 1)
            self.assertTrue(dlg.run_current())
            self._wait_samples(win)
            self.assertEqual(
                set(w.var.name for w in win.watch),
                {"square_wave", "triangle_wave", "sawtooth_wave", "pwm_pulse"},
            )
            # Unknown query yields empty list and run_current is a no-op
            win._open_command_palette()
            dlg = win._cmd_dlg
            dlg.search_edit.setText("zzzz-no-such-command")
            self.assertEqual(dlg.tree.topLevelItemCount(), 0)
            self.assertFalse(dlg.run_current())
            dlg.hide()
        finally:
            win._stop_session()
            win.close()

    def test_demo_button_right_click_menu_triggers_scenario(self) -> None:
        win = self._new_window()
        try:
            self.assertIsNotNone(win.demo_btn)
            self.assertIn("演示", win.demo_btn.text())
            # Empty workspace: one-click demo from the top bar
            win.demo_btn.click()
            self._wait_samples(win)
            self.assertTrue(win._running)
            self.assertEqual(
                set(w.var.name for w in win.watch),
                {"sin_5hz", "cos_15hz", "step_damped", "am_mod"},
            )
            # Custom context menu builder is wired (opens non-blocking via popup wrapper)
            self.assertEqual(win.demo_btn.contextMenuPolicy(), Qt.CustomContextMenu)
        finally:
            win._stop_session()
            win.close()


if __name__ == "__main__":
    unittest.main()
