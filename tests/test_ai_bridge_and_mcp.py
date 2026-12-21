"""Tests for #23: DWARF decl locations, AI signal/MLP/LQR engine, MCP/HTTP bridge, and GUI orchestration."""

from __future__ import annotations

import io
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from live_debug.ai_bridge import (
    AI_TOOL_SPECS,
    AiBridgeServer,
    build_ai_system_prompt,
    build_mcp_config_snippet,
    canonical_tool_name,
)
from live_debug.ai_engine import (
    ClosedLoopControllerHub,
    ExternalPolicyBinding,
    InternalInjectorBinding,
    OutputMapping,
    compile_safe_expr,
    eval_safe_expr,
    summarize_watch_waveform,
)
from live_debug.backend import Var
from live_debug.core import WatchItem, refine_vars_with_dwarf, resolve_var
from live_debug.elfsyms import infer_dtype, list_symbols, load_dwarf_decl_locations, load_dwarf_types
from live_debug.mcp import _read_next_message, _write_response, handle_stdio_request
from live_debug.qt_app import LiveDebugMainWindow
from live_debug.qt_dialogs import SymbolPaletteDialog


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _pump(ms: int = 40) -> None:
    app = _get_app()
    deadline = time.monotonic() + max(0.005, ms / 1000.0)
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.004)


def _http_json(url: str, body: dict | None = None, *, pump_qt: bool = True) -> tuple[int, dict]:
    def _do() -> tuple[int, dict]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            url,
            data=data,
            headers={"Content-Type": "application/json"} if data is not None else {},
            method="POST" if data is not None else "GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    if not pump_qt:
        return _do()

    app = _get_app()
    box: list[tuple[int, dict]] = []
    err: list[Exception] = []
    done = threading.Event()

    def _worker() -> None:
        try:
            box.append(_do())
        except Exception as exc:  # noqa: BLE001
            err.append(exc)
        finally:
            done.set()

    th = threading.Thread(target=_worker, daemon=True)
    th.start()
    while not done.is_set():
        app.processEvents()
        time.sleep(0.004)
    th.join(timeout=1.0)
    if err:
        raise err[0]
    return box[0]


class TestDwarfDeclLocations(unittest.TestCase):
    def test_gcc_dwarf4_variable_decl_file_and_line_and_tooltip(self):
        gcc = shutil.which("gcc")
        if not gcc:
            self.skipTest("gcc not available")
        app = _get_app()
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "ctrl_vars.c"
            elf = Path(tmp) / "ctrl_vars.elf"
            src.write_text(
                "typedef struct {\n"
                "    float kp;\n"
                "    float ki;\n"
                "} PidCfg_t;\n"
                "volatile PidCfg_t g_pid = {1.5f, 0.25f};\n"
                "volatile float g_ref_sig = 0.0f;\n"
                "int main(void) { return (int)(g_pid.kp + g_ref_sig); }\n",
                encoding="utf-8",
            )
            subprocess.run([gcc, "-g", "-gdwarf-4", "-O0", str(src), "-o", str(elf)], check=True)

            nodes = load_dwarf_types(str(elf))
            locs = load_dwarf_decl_locations(str(elf))
            self.assertIn("g_pid", nodes)
            self.assertIn("g_ref_sig", nodes)
            self.assertEqual(nodes["g_pid"].decl_line, 5)
            self.assertEqual(nodes["g_ref_sig"].decl_line, 6)
            self.assertEqual(Path(nodes["g_ref_sig"].decl_file).resolve(), src.resolve())
            self.assertEqual(locs["g_pid"][1], 5)
            self.assertEqual(locs["g_ref_sig"][1], 6)

            base_syms = [
                Var(s.name, s.addr, s.size, *infer_dtype(s.name, s.size))
                for s in list_symbols(str(elf))
            ]
            refine_vars_with_dwarf(base_syms, nodes)
            ref_var = resolve_var("g_ref_sig", base_syms)
            self.assertIsNotNone(ref_var)
            self.assertEqual(ref_var.decl_line, 6)
            self.assertEqual(Path(ref_var.decl_file).resolve(), src.resolve())

            dlg = SymbolPaletteDialog(
                None,
                get_symbols=lambda: base_syms,
                on_add_watch=lambda _v: None,
                on_bind_pose=lambda _k, _v: None,
            )
            try:
                it = dlg.tree.findItems("g_ref_sig", Qt.MatchContains, 0)[0]
                tip = it.toolTip(0)
                self.assertIn("源码定义", tip)
                self.assertIn("ctrl_vars.c:6", tip)
            finally:
                dlg.close()
                app.processEvents()


class TestAiSignalAndClosedLoopEngine(unittest.TestCase):
    def test_ast_safe_expr_allows_math_and_blocks_builtins(self):
        tree = compile_safe_expr("clamp(0.5 * (kp - x0) + sin(t * 0.0), -2.0, 2.0)")
        val = eval_safe_expr(tree, {"t": 1.0, "kp": 10.0, "x0": 0.0})
        self.assertAlmostEqual(val, 2.0, places=6)

        with self.assertRaises(ValueError):
            compile_safe_expr("__import__('os').system('echo pwned')")
        with self.assertRaises(ValueError):
            compile_safe_expr("(lambda x: x)(1)")
        with self.assertRaises(ValueError):
            compile_safe_expr("kp.__class__")

    def test_waveforms_lqr_mlp_and_clamping(self):
        t0 = 100.0
        b_sin = InternalInjectorBinding(
            id="s1",
            kind="sine",
            outputs=[OutputMapping(target="u", virtual_name="ai.s1.out0", min_val=-0.6, max_val=0.6)],
            params={"amp": 1.0, "freq": 2.0, "offset": 0.0},
            t_start=t0,
        )
        b_sin.prepare()
        v_peak = b_sin.evaluate(t0 + 0.125, [])[0]  # sin(pi/2) = 1.0 -> clamped to 0.6
        self.assertAlmostEqual(v_peak, 0.6, places=6)

        b_lqr = InternalInjectorBinding(
            id="lqr1",
            kind="lqr",
            inputs=["x0", "x1"],
            outputs=[OutputMapping(target="u", virtual_name="ai.lqr1.u", min_val=-5.0, max_val=5.0)],
            params={"K": [[2.0, 0.5]], "ref": [1.0, 0.0], "offset": [0.2]},
            t_start=t0,
        )
        b_lqr.prepare()
        # u = -[2, 0.5] @ ([3, 2] - [1, 0]) + 0.2 = -(4 + 1) + 0.2 = -4.8
        self.assertAlmostEqual(b_lqr.evaluate(t0, [3.0, 2.0])[0], -4.8, places=6)

        with tempfile.TemporaryDirectory() as tmp:
            npz_path = Path(tmp) / "policy.npz"
            w0 = np.array([[1.0, -1.0], [0.5, 0.5]], dtype=np.float64)
            b0 = np.array([0.0, 0.1], dtype=np.float64)
            w1 = np.array([[2.0, -1.0]], dtype=np.float64)
            b1 = np.array([0.25], dtype=np.float64)
            np.savez(npz_path, W0=w0, b0=b0, act0="relu", W1=w1, b1=b1, act1="linear")
            b_mlp = InternalInjectorBinding(
                id="mlp1",
                kind="mlp",
                inputs=["a", "b"],
                outputs=[OutputMapping(target="u", virtual_name="ai.mlp1.u", min_val=-10.0, max_val=10.0)],
                params={"model_path": str(npz_path)},
                t_start=t0,
            )
            b_mlp.prepare()
            # h0 = relu([2-1+0, 1+0.5+0.1]) = [1.0, 1.6]; out = 2*1.0 - 1.6 + 0.25 = 0.65
            self.assertAlmostEqual(b_mlp.evaluate(t0, [2.0, 1.0])[0], 0.65, places=6)

    def test_hub_watchdog_and_emergency_stop_and_wave_summary(self):
        hub = ClosedLoopControllerHub()
        pol = ExternalPolicyBinding(
            id="nn_wd",
            inputs=["x"],
            outputs=[OutputMapping(target="u", virtual_name="nn.nn_wd.out0", min_val=-1.0, max_val=1.0)],
            mode="write",
            watchdog_ms=80,
            last_step_mono=10.0,
            step_count=5,
        )
        hub.register_policy(pol)
        self.assertEqual(hub.check_watchdogs(now_mono=10.05), [])
        self.assertEqual(pol.mode, "write")
        self.assertEqual(hub.check_watchdogs(now_mono=10.20), ["nn_wd"])
        self.assertEqual(pol.mode, "shadow")
        self.assertTrue(pol.timed_out)

        pol.mode = "write"
        inj = InternalInjectorBinding(id="i1", kind="const", outputs=[OutputMapping(virtual_name="ai.i1.o")])
        hub.register_injector(inj)
        est = hub.emergency_stop()
        self.assertEqual(est, {"stopped_injectors": 1, "downgraded_policies": 1})
        self.assertFalse(hub.has_active_injectors())
        self.assertEqual(pol.mode, "shadow")

        # Spectral + statistical summary check on 10 Hz sine
        wi = WatchItem(var=Var("s10", 0x2000_0000, 4, "f32", 1))
        for k in range(256):
            t = k / 200.0
            wi.append_sample(t, [2.0 * math.sin(2.0 * math.pi * 10.0 * t)], b"")
        stat = summarize_watch_waveform(wi, window_s=2.0, fft_top_k=3, points=8)
        self.assertEqual(stat["sample_count"], 256)
        self.assertEqual(len(stat["samples"]), 8)
        self.assertAlmostEqual(stat["vpp"], 4.0, delta=0.05)
        self.assertTrue(stat["fft_peaks"])
        self.assertAlmostEqual(stat["fft_peaks"][0]["freq_hz"], 10.0, delta=1.5)


class TestMcpStdioAndBridgeProtocol(unittest.TestCase):
    def test_mcp_stdio_framing_and_offline_fallback(self):
        calls: list[tuple[str, dict]] = []

        def _exec(name: str, args: dict) -> dict:
            calls.append((name, args))
            return {"ok": True, "echo": name, "args": args}

        srv = AiBridgeServer(
            on_execute_command=_exec,
            on_controller_step=lambda p: {"ok": True, "step": p},
        )
        port = srv.start(0)
        try:
            base = f"http://127.0.0.1:{port}"
            code, health = _http_json(f"{base}/health")
            self.assertEqual(code, 200)
            self.assertTrue(health["ok"])
            code, schema = _http_json(f"{base}/schema")
            self.assertEqual(code, 200)
            self.assertEqual(len(schema["tools"]), len(AI_TOOL_SPECS))

            # NDJSON + Content-Length stdio parsing/writing roundtrip
            init_resp = handle_stdio_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"}, base)
            self.assertEqual(init_resp["result"]["serverInfo"]["name"], "live-debug-mcp")

            list_resp = handle_stdio_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, base)
            self.assertEqual(len(list_resp["result"]["tools"]), len(AI_TOOL_SPECS))

            call_resp = handle_stdio_request(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "search_symbols", "arguments": {"query": "kp"}},
                },
                base,
            )
            self.assertFalse(call_resp["result"]["isError"])
            decoded = json.loads(call_resp["result"]["content"][0]["text"])
            self.assertEqual(decoded["echo"], "ld_search_symbols")
            self.assertEqual(canonical_tool_name("estop"), "ld_emergency_stop")

            # Framed Content-Length stream helper roundtrip
            buf = io.StringIO()
            _write_response(buf, {"jsonrpc": "2.0", "id": 9, "method": "ping"}, framed=True)
            buf.seek(0)
            msg, was_framed = _read_next_message(buf)
            self.assertTrue(was_framed)
            self.assertEqual(msg["method"], "ping")

            # Prompt & config snippet sanity
            snip = json.loads(build_mcp_config_snippet(port=port))
            self.assertIn("live-debug", snip["mcpServers"])
            prompt = build_ai_system_prompt({"device": "STM32F407", "elf": "fw.elf"}, port=port)
            self.assertIn("STM32F407", prompt)
            self.assertIn("shadow", prompt)
        finally:
            srv.stop()

        # Offline fallback on tools/list still returns complete tool catalog
        offline_list = handle_stdio_request(
            {"jsonrpc": "2.0", "id": 10, "method": "tools/list"},
            "http://127.0.0.1:1",
        )
        self.assertEqual(len(offline_list["result"]["tools"]), len(AI_TOOL_SPECS))


class TestAiMainWindowEndToEnd(unittest.TestCase):
    def setUp(self) -> None:
        _get_app()
        self.win = LiveDebugMainWindow(probe="mock")
        self.win.show()
        self.win._toggle_connect("attach")
        self.port = self.win._ai_bridge.start(0)
        self.base = f"http://127.0.0.1:{self.port}"
        _pump(30)

    def tearDown(self) -> None:
        self.win.close()
        _pump(30)

    def test_dialog_cards_theme_and_demo_buttons(self):
        self.win._open_ai_dialog()
        dlg = self.win._ai_dlg
        self.assertIsNotNone(dlg)
        self.assertTrue(dlg.isVisible())
        self.assertIn("网桥运行中", dlg.status_badge.text())
        self.assertIn("只读 + 影子模式", dlg.engine_lbl.text())
        self.assertIn("ld_inject_signal", dlg.prompt_edit.toPlainText())

        # Demo shadow wave insertion button works without write unlock
        dlg.demo_wave_btn.click()
        deadline = time.monotonic() + 1.5
        item = self.win._get_watch_item("ai.demo_sine.ref")
        while time.monotonic() < deadline and (item is None or item.sample_count < 3):
            _pump(25)
            item = self.win._get_watch_item("ai.demo_sine.ref")
        self.assertTrue(self.win._ai_hub.has_active_injectors())
        self.assertIsNotNone(item)
        self.assertGreaterEqual(item.sample_count, 3)

        # Light/Dark theme switch does not throw and updates dialog
        from live_debug.core import DARK_THEME, LIGHT_THEME
        self.win.cfg.update(LIGHT_THEME)
        self.win._apply_cfg()
        self.win.cfg.update(DARK_THEME)
        self.win._apply_cfg()
        dlg.unlock_chk.setChecked(True)
        self.assertTrue(self.win._ai_write_unlocked)
        dlg.estop_btn.click()
        self.assertFalse(self.win._ai_write_unlocked)
        self.assertFalse(self.win._ai_hub.has_active_injectors())

    def test_scheme_x_safety_and_dual_mode_closed_loop_control(self):
        # 1. Scheme X blocks write/core mutations while locked
        code, res = _http_json(
            f"{self.base}/command",
            {"command": "ld_write_vars", "args": {"writes": [{"name": "kp_pos", "value": 3.5}]}},
        )
        self.assertEqual(code, 400)
        self.assertEqual(res["error_code"], "WRITE_LOCKED")

        code, res = _http_json(
            f"{self.base}/command",
            {
                "command": "ld_inject_signal",
                "args": {"id": "w_try", "kind": "sine", "mode": "write", "target": "kp_pos"},
            },
        )
        self.assertEqual(code, 400)
        self.assertEqual(res["error_code"], "WRITE_LOCKED")

        code, res = _http_json(
            f"{self.base}/command",
            {"command": "ld_probe_control", "args": {"action": "pause"}},
        )
        self.assertEqual(code, 400)
        self.assertEqual(res["error_code"], "WRITE_LOCKED")

        # 2. Shadow mode external NN policy + /controller/step is allowed when locked
        code, res = _http_json(
            f"{self.base}/command",
            {
                "command": "ld_bind_external_policy",
                "args": {
                    "id": "nn_shadow",
                    "inputs": ["counter", "sin_5hz"],
                    "outputs": [{"target": "kp_pos", "virtual_name": "nn.shadow.kp", "min": -2.0, "max": 2.0}],
                    "mode": "shadow",
                    "watchdog_ms": 150,
                },
            },
        )
        self.assertEqual(code, 200)
        self.assertTrue(res["ok"])

        code, step_res = _http_json(
            f"{self.base}/controller/step",
            {"id": "nn_shadow", "outputs": [9.5]},
        )
        self.assertEqual(code, 200)
        self.assertFalse(step_res["wrote_hw"])
        self.assertAlmostEqual(step_res["applied"][0]["value"], 2.0, places=6)
        self.assertTrue(step_res["applied"][0]["clamped"])
        self.assertIn("counter", step_res["inputs"])
        _pump(40)
        nn_item = self.win._get_watch_item("nn.shadow.kp")
        self.assertIsNotNone(nn_item)
        self.assertGreaterEqual(nn_item.sample_count, 1)

        # 3. Unlock writes -> ld_write_vars, active write injector, external NN write + watchdog downgrade
        self.win._set_ai_write_unlocked(True)

        code, wres = _http_json(
            f"{self.base}/command",
            {"command": "ld_write_vars", "args": {"writes": [{"name": "kp_pos", "value": 4.25}]}},
        )
        self.assertEqual(code, 200)
        self.assertAlmostEqual(wres["written"][0]["values"][0], 4.25, places=5)

        code, snap = _http_json(f"{self.base}/command", {"command": "ld_read_snapshot", "args": {"names": ["kp_pos"]}})
        self.assertEqual(code, 200)
        self.assertAlmostEqual(snap["values"]["kp_pos"]["values"][0], 4.25, places=5)

        # Active write policy with hard clamp & watchdog timeout
        code, _ = _http_json(
            f"{self.base}/command",
            {
                "command": "ld_bind_external_policy",
                "args": {
                    "id": "nn_live",
                    "inputs": ["counter"],
                    "outputs": [{"target": "kp_pos", "virtual_name": "nn.live.kp", "min": -1.25, "max": 1.25}],
                    "mode": "write",
                    "watchdog_ms": 80,
                },
            },
        )
        self.assertEqual(code, 200)
        code, step_live = _http_json(
            f"{self.base}/controller/step",
            {"id": "nn_live", "outputs": [-99.0]},
        )
        self.assertEqual(code, 200)
        self.assertTrue(step_live["wrote_hw"])
        self.assertAlmostEqual(step_live["applied"][0]["value"], -1.25, places=6)

        _, snap2 = _http_json(f"{self.base}/command", {"command": "ld_read_snapshot", "args": {"names": ["kp_pos"]}})
        self.assertAlmostEqual(snap2["values"]["kp_pos"]["values"][0], -1.25, places=5)

        # Wait for watchdog -> downgraded to shadow automatically
        time.sleep(0.14)
        _pump(40)
        pol = self.win._ai_hub.get_policy("nn_live")
        self.assertEqual(pol.mode, "shadow")
        self.assertTrue(pol.timed_out)

        # Built-in LQR/Sine write injector during polling updates hardware & virtual channels together
        code, _ = _http_json(
            f"{self.base}/command",
            {
                "command": "ld_inject_signal",
                "args": {
                    "id": "inj_hw",
                    "kind": "const",
                    "mode": "write",
                    "outputs": [{"target": "kp_pos", "virtual_name": "ai.inj_hw.kp", "min": -5.0, "max": 5.0}],
                    "params": {"value": 2.75},
                },
            },
        )
        self.assertEqual(code, 200)
        self.win._start_polling()
        _pump(120)
        self.win._stop_polling()

        _, snap3 = _http_json(f"{self.base}/command", {"command": "ld_read_snapshot", "args": {"names": ["kp_pos"]}})
        self.assertAlmostEqual(snap3["values"]["kp_pos"]["values"][0], 2.75, places=5)
        self.assertGreaterEqual(self.win._get_watch_item("ai.inj_hw.kp").sample_count, 1)

        # Emergency stop over MCP Streamable HTTP works even if user later locks/unlocks
        code, est_mcp = _http_json(
            f"{self.base}/mcp",
            {"jsonrpc": "2.0", "id": 77, "method": "tools/call", "params": {"name": "ld_emergency_stop", "arguments": {}}},
        )
        self.assertEqual(code, 200)
        est_body = json.loads(est_mcp["result"]["content"][0]["text"])
        self.assertFalse(est_body["write_unlocked"])
        self.assertFalse(self.win._ai_hub.has_active_injectors())

    def test_ui_orchestration_svd_and_fault_tools(self):
        # Batch open pose + bind imu_quat + bind wave subplots + expand struct
        code, res = _http_json(
            f"{self.base}/command",
            {
                "command": "ld_batch",
                "args": {
                    "commands": [
                        {"command": "ld_manage_watch", "args": {"action": "expand", "names": ["demo_flags", "sin_5hz"]}},
                        {"command": "ld_bind_pose", "args": {"shape": "sphere", "mode": "q1", "bindings": {"q_single": "imu_quat"}, "follow": True}},
                        {"command": "ld_bind_plots", "args": {"target": "wave", "var": "sin_5hz", "subplot_count": 2, "subplot": 1, "normalize": True}},
                    ]
                },
            },
        )
        self.assertEqual(code, 200)
        self.assertTrue(res["ok"])
        self.assertIsNotNone(self.win.pose_view)
        self.assertEqual(self.win.pose_view.q_cb.currentText(), "imu_quat")
        self.assertEqual(self.win.pose_view.follow_idx, 0)
        self.assertIn("sin_5hz", self.win.wave_view.watched_names())
        self.assertEqual(self.win.wave_view.canvas.channel_subplot["sin_5hz"], 1)

        # Read Mock SVD TIM1 cleanly
        code, svd_res = _http_json(
            f"{self.base}/command",
            {"command": "ld_read_svd", "args": {"peripheral": "TIM1"}},
        )
        self.assertEqual(code, 200)
        self.assertEqual(svd_res["peripheral"], "TIM1")
        self.assertTrue(any(r["name"] == "CR1" for r in svd_res["registers"]))

        # Diagnose Mock HardFault scenario cleanly
        code, fault_res = _http_json(
            f"{self.base}/command",
            {"command": "ld_diagnose_fault", "args": {"mock_scenario": "bfsr_preciserr"}},
        )
        self.assertEqual(code, 200)
        self.assertTrue(fault_res["in_fault"])
        self.assertTrue(fault_res["findings"])

        # Exercise remaining tools: search_symbols, analyze_wave, xy/fft plot bind, window spawn/tile/close, rtt & watch fmt
        code, sym_res = _http_json(
            f"{self.base}/command",
            {"command": "ld_search_symbols", "args": {"query": "demo_flags", "expand": True}},
        )
        self.assertEqual(code, 200)
        self.assertGreaterEqual(sym_res["total"], 1)
        self.assertTrue(sym_res["symbols"][0].get("children"))

        code, _ = _http_json(
            f"{self.base}/command",
            {"command": "ld_manage_watch", "args": {"action": "add", "names": ["demo_q15"]}},
        )
        self.assertEqual(code, 200)
        code, wfmt = _http_json(
            f"{self.base}/command",
            {"command": "ld_manage_watch", "args": {"action": "set_format", "names": ["demo_q15"], "fmt": "hex"}},
        )
        self.assertEqual(code, 200)
        self.assertIn("demo_q15", wfmt["updated"])

        self.win._start_polling()
        _pump(100)
        self.win._stop_polling()
        code, aw_res = _http_json(
            f"{self.base}/command",
            {"command": "ld_analyze_wave", "args": {"vars": ["sin_5hz"], "window_s": 2.0, "points": 8}},
        )
        self.assertEqual(code, 200)
        self.assertEqual(len(aw_res["channels"]), 1)
        self.assertGreaterEqual(aw_res["channels"][0]["sample_count"], 1)

        code, xy_res = _http_json(
            f"{self.base}/command",
            {"command": "ld_bind_plots", "args": {"target": "xy", "x_var": "sin_5hz", "y_var": "cos_15hz"}},
        )
        self.assertEqual(code, 200)
        self.assertEqual(xy_res["x_var"], "sin_5hz")

        code, fft_res = _http_json(
            f"{self.base}/command",
            {"command": "ld_bind_plots", "args": {"target": "fft", "var": "sin_15hz"}},
        )
        self.assertEqual(code, 200)
        self.assertIn("sin_15hz", fft_res["vars"])

        code, rtt_sp = _http_json(
            f"{self.base}/command",
            {"command": "ld_manage_window", "args": {"action": "spawn", "kind": "rtt", "snap_zone": "right"}},
        )
        self.assertEqual(code, 200)
        rtt_wid = rtt_sp["win_id"]
        code, rtt_rd = _http_json(
            f"{self.base}/command",
            {"command": "ld_read_rtt", "args": {"lines": 20, "win_id": rtt_wid}},
        )
        self.assertEqual(code, 200)

        code, tile_res = _http_json(
            f"{self.base}/command",
            {"command": "ld_manage_window", "args": {"action": "tile", "tile_mode": "grid"}},
        )
        self.assertEqual(code, 200)

        code, cls_res = _http_json(
            f"{self.base}/command",
            {"command": "ld_manage_window", "args": {"action": "close", "win_id": rtt_wid}},
        )
        self.assertEqual(code, 200)


if __name__ == "__main__":
    unittest.main()
