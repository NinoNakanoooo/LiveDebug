"""Material Design 3 translucent AI debugging & MCP bridge dialog."""

from __future__ import annotations

import json
import sys
from typing import Callable

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .ai_bridge import (
    AI_BRIDGE_DEFAULT_PORT,
    AI_TOOL_SPECS,
    build_ai_system_prompt,
    build_mcp_config_snippet,
)
from .qt_theme import (
    MONO_FONT_FALLBACK_CSS,
    DialogOpenAnimator,
    clear_frosted_cache,
    hex_to_rgba,
    paint_frosted_glass,
)


class AiBridgeDialog(QDialog):
    """4-card M3 frosted dialog for LiveDebug's AI, MCP, and closed-loop control bridge."""

    def __init__(
        self,
        parent: QWidget,
        cfg: dict,
        *,
        get_state: Callable[[], dict],
        is_bridge_running: Callable[[], bool],
        get_port: Callable[[], int],
        get_recent_calls: Callable[[], list[dict]],
        on_start_bridge: Callable[[int], tuple[bool, str]],
        on_stop_bridge: Callable[[], None],
        on_set_write_unlocked: Callable[[bool], None],
        on_emergency_stop: Callable[[], dict],
        on_insert_demo_wave: Callable[[], dict],
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("AI 调试接口")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setObjectName("updateCard")
        self.setModal(False)
        self.resize(980, 740)
        self.setMinimumSize(820, 620)

        self.cfg = cfg
        self._get_state = get_state
        self._is_bridge_running = is_bridge_running
        self._get_port = get_port
        self._get_recent_calls = get_recent_calls
        self._on_start_bridge = on_start_bridge
        self._on_stop_bridge = on_stop_bridge
        self._on_set_write_unlocked = on_set_write_unlocked
        self._on_emergency_stop = on_emergency_stop
        self._on_insert_demo_wave = on_insert_demo_wave
        self._drag_offset = None
        self._syncing_ui = False
        self._dlg_anim = DialogOpenAnimator(self, lambda: self.cfg)

        self._build_ui()
        self.refresh_state()
        self.sync_theme()

        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(800)
        self._refresh_timer.timeout.connect(self._on_tick)

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 16, 20, 16)
        outer.setSpacing(10)

        # Header
        hdr = QWidget()
        hdr.setObjectName("aiDlgHdr")
        hdr.setStyleSheet("QWidget#aiDlgHdr { background: transparent; }")
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(10)

        title_lbl = QLabel("AI 调试接口")
        title_lbl.setObjectName("section")
        title_lbl.setStyleSheet("font-size: 11.5pt; font-weight: 700; background: transparent;")
        hl.addWidget(title_lbl)

        self.status_badge = QLabel("未启动网桥")
        hl.addWidget(self.status_badge)
        hl.addStretch(1)

        self.copy_prompt_hdr_btn = QPushButton("复制 AI 提示词")
        self.copy_prompt_hdr_btn.setAutoDefault(False)
        self.copy_prompt_hdr_btn.setCursor(Qt.PointingHandCursor)
        self.copy_prompt_hdr_btn.clicked.connect(self._copy_prompt)
        hl.addWidget(self.copy_prompt_hdr_btn)

        cls_btn = QPushButton("✕")
        cls_btn.setObjectName("ghost")
        cls_btn.setFixedSize(28, 28)
        cls_btn.setStyleSheet("padding: 0px; border-radius: 14px;")
        cls_btn.setAutoDefault(False)
        cls_btn.clicked.connect(self.close)
        hl.addWidget(cls_btn)
        outer.addWidget(hdr)

        intro = QLabel(
            "AI 可只读分析变量/寄存器/HardFault、编排波形与 3D 视图，并以影子对比或解锁后的实机模式注入闭环信号与神经网络策略。"
        )
        intro.setWordWrap(True)
        intro.setObjectName("muted")
        intro.setStyleSheet("font-size: 8.8pt; background: transparent;")
        outer.addWidget(intro)

        # Scrollable cards body
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; }")

        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(0, 0, 4, 0)
        bl.setSpacing(10)

        # Top row: Card A & Card B
        top_row = QHBoxLayout()
        top_row.setSpacing(10)

        # Card A: Local scripts / Closed-loop Python & built-in waveforms
        self.card_a = QFrame()
        self.card_a.setObjectName("aiCardA")
        al = QVBoxLayout(self.card_a)
        al.setContentsMargins(14, 12, 14, 12)
        al.setSpacing(8)

        al_t = QLabel("方式 A · 本地闭环与波形脚本")
        al_t.setStyleSheet("font-weight: 700; font-size: 10pt; background: transparent;")
        al.addWidget(al_t)

        al_sub = QLabel("由外部 PyTorch/NumPy 进程高频推理回注，或直接调用内建正弦/LQR/MLP 闭环引擎。")
        al_sub.setWordWrap(True)
        al_sub.setObjectName("muted")
        al_sub.setStyleSheet("font-size: 8.3pt; background: transparent;")
        al.addWidget(al_sub)

        self.code_a = QPlainTextEdit()
        self.code_a.setReadOnly(True)
        self.code_a.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.code_a.setMinimumHeight(180)
        al.addWidget(self.code_a, 1)

        ab_row = QHBoxLayout()
        ab_row.setSpacing(8)
        self.copy_api_btn = QPushButton("复制 API 说明")
        self.copy_api_btn.setAutoDefault(False)
        self.copy_api_btn.clicked.connect(self._copy_api_spec)
        ab_row.addWidget(self.copy_api_btn)

        self.demo_wave_btn = QPushButton("插入影子波形示例")
        self.demo_wave_btn.setAutoDefault(False)
        self.demo_wave_btn.clicked.connect(self._insert_demo_wave)
        ab_row.addWidget(self.demo_wave_btn)
        ab_row.addStretch(1)
        al.addLayout(ab_row)
        top_row.addWidget(self.card_a, 11)

        # Card B: Bridge Server + MCP + Scheme X Safety
        self.card_b = QFrame()
        self.card_b.setObjectName("aiCardB")
        bl_b = QVBoxLayout(self.card_b)
        bl_b.setContentsMargins(14, 12, 14, 12)
        bl_b.setSpacing(8)

        bb_t = QLabel("方式 B · 本地网桥 / MCP 接入")
        bb_t.setStyleSheet("font-weight: 700; font-size: 10pt; background: transparent;")
        bl_b.addWidget(bb_t)

        port_row = QHBoxLayout()
        port_row.setSpacing(6)
        addr_lbl = QLabel("监听地址")
        addr_lbl.setObjectName("muted")
        addr_lbl.setStyleSheet("background: transparent;")
        port_row.addWidget(addr_lbl)

        self.addr_box = QLabel("http://127.0.0.1:")
        self.addr_box.setStyleSheet(f"font-family: {MONO_FONT_FALLBACK_CSS}; font-size: 9pt; background: transparent;")
        port_row.addWidget(self.addr_box)

        self.port_spin = QSpinBox()
        self.port_spin.setRange(1024, 65535)
        self.port_spin.setValue(int(self._get_port() or AI_BRIDGE_DEFAULT_PORT))
        self.port_spin.setFixedWidth(84)
        self.port_spin.valueChanged.connect(lambda _v: self._refresh_snippets())
        port_row.addWidget(self.port_spin)
        port_row.addStretch(1)
        bl_b.addLayout(port_row)

        ctl_row = QHBoxLayout()
        ctl_row.setSpacing(8)
        self.bridge_btn = QPushButton("▶ 启动 AI 网桥")
        self.bridge_btn.setObjectName("primary")
        self.bridge_btn.setAutoDefault(False)
        self.bridge_btn.setCursor(Qt.PointingHandCursor)
        self.bridge_btn.clicked.connect(self._toggle_bridge)
        ctl_row.addWidget(self.bridge_btn)

        self.estop_btn = QPushButton("⏹ 急停全部注入")
        self.estop_btn.setObjectName("dangerBtn")
        self.estop_btn.setAutoDefault(False)
        self.estop_btn.setCursor(Qt.PointingHandCursor)
        self.estop_btn.clicked.connect(self._trigger_estop)
        ctl_row.addWidget(self.estop_btn)
        ctl_row.addStretch(1)
        bl_b.addLayout(ctl_row)

        # Scheme X lock control
        self.unlock_chk = QCheckBox("允许 AI 写入目标内存与内核控制（方案 X）")
        self.unlock_chk.setToolTip(
            "默认关闭：AI 仅可读取变量/SVD/HardFault、编排图表/3D 视图及注入虚拟影子曲线；勾选后才允许实际写 MCU RAM、启用 write 模式或暂停/复位内核。"
        )
        self.unlock_chk.toggled.connect(self._on_unlock_toggled)
        bl_b.addWidget(self.unlock_chk)

        self.engine_lbl = QLabel("只读 + 影子模式 · 0 路内建注入 / 0 路外部策略")
        self.engine_lbl.setWordWrap(True)
        self.engine_lbl.setObjectName("muted")
        self.engine_lbl.setStyleSheet("font-size: 8.3pt; background: transparent;")
        bl_b.addWidget(self.engine_lbl)

        note_lbl = QLabel("网桥严格仅监听 127.0.0.1；支持 MCP stdio (python -m live_debug.mcp) 与 Streamable HTTP (/mcp)。")
        note_lbl.setWordWrap(True)
        note_lbl.setObjectName("muted")
        note_lbl.setStyleSheet("font-size: 8.2pt; background: transparent;")
        bl_b.addWidget(note_lbl)

        mcp_row = QHBoxLayout()
        mcp_row.setSpacing(8)
        self.copy_mcp_json_btn = QPushButton("复制 MCP 配置 (JSON)")
        self.copy_mcp_json_btn.setAutoDefault(False)
        self.copy_mcp_json_btn.clicked.connect(self._copy_mcp_json)
        mcp_row.addWidget(self.copy_mcp_json_btn)

        self.copy_mcp_cmd_btn = QPushButton("复制 MCP 启动命令")
        self.copy_mcp_cmd_btn.setAutoDefault(False)
        self.copy_mcp_cmd_btn.clicked.connect(self._copy_mcp_cmd)
        mcp_row.addWidget(self.copy_mcp_cmd_btn)
        mcp_row.addStretch(1)
        bl_b.addLayout(mcp_row)

        self.call_log_edit = QPlainTextEdit()
        self.call_log_edit.setReadOnly(True)
        self.call_log_edit.setMaximumHeight(82)
        self.call_log_edit.setPlaceholderText("最近 AI 工具调用记录将显示在这里…")
        bl_b.addWidget(self.call_log_edit)

        top_row.addWidget(self.card_b, 9)
        bl.addLayout(top_row)

        # Card C: External HTTP / Script Invocation
        self.card_c = QFrame()
        self.card_c.setObjectName("aiCardC")
        cl = QVBoxLayout(self.card_c)
        cl.setContentsMargins(14, 12, 14, 12)
        cl.setSpacing(8)

        cc_t = QLabel("外部 AI / HTTP 脚本调用")
        cc_t.setStyleSheet("font-weight: 700; font-size: 10pt; background: transparent;")
        cl.addWidget(cc_t)

        self.code_c = QPlainTextEdit()
        self.code_c.setReadOnly(True)
        self.code_c.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.code_c.setMinimumHeight(140)
        cl.addWidget(self.code_c)

        cmd_names = "  ".join(s["name"] for s in AI_TOOL_SPECS)
        self.cmd_list_lbl = QLabel(f"可用命令: {cmd_names} · GET /schema 返回完整 JSON Schema。")
        self.cmd_list_lbl.setWordWrap(True)
        self.cmd_list_lbl.setObjectName("muted")
        self.cmd_list_lbl.setStyleSheet("font-size: 8.2pt; background: transparent;")
        cl.addWidget(self.cmd_list_lbl)
        bl.addWidget(self.card_c)

        # Card D: Dynamic Prompt for AI
        self.card_d = QFrame()
        self.card_d.setObjectName("aiCardD")
        dl = QVBoxLayout(self.card_d)
        dl.setContentsMargins(14, 12, 14, 12)
        dl.setSpacing(8)

        dh = QHBoxLayout()
        dd_t = QLabel("给 AI 的提示词")
        dd_t.setStyleSheet("font-weight: 700; font-size: 10pt; background: transparent;")
        dh.addWidget(dd_t)
        dh.addStretch(1)
        self.refresh_prompt_btn = QPushButton("刷新上下文")
        self.refresh_prompt_btn.setObjectName("ghost")
        self.refresh_prompt_btn.setAutoDefault(False)
        self.refresh_prompt_btn.clicked.connect(self.refresh_state)
        dh.addWidget(self.refresh_prompt_btn)

        self.copy_prompt_card_btn = QPushButton("复制提示词")
        self.copy_prompt_card_btn.setAutoDefault(False)
        self.copy_prompt_card_btn.clicked.connect(self._copy_prompt)
        dh.addWidget(self.copy_prompt_card_btn)
        dl.addLayout(dh)

        self.prompt_edit = QPlainTextEdit()
        self.prompt_edit.setReadOnly(True)
        self.prompt_edit.setMinimumHeight(150)
        self.prompt_edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        dl.addWidget(self.prompt_edit)
        bl.addWidget(self.card_d)

        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh_state()
        self._refresh_timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._refresh_timer.stop()
        super().hideEvent(event)

    def _on_tick(self) -> None:
        if self.isVisible():
            self.refresh_state(refresh_prompt=False)

    def _active_port(self) -> int:
        if self._is_bridge_running():
            p = int(self._get_port() or 0)
            if p > 0:
                return p
        return int(self.port_spin.value() or AI_BRIDGE_DEFAULT_PORT)

    def _refresh_snippets(self) -> None:
        port = self._active_port()
        self.code_a.setPlainText(
            "# 方式 A1: 本地注入影子正弦参考波 (不修改 MCU 内存)\n"
            f"# POST http://127.0.0.1:{port}/command\n"
            '{"command":"ld_inject_signal","args":{\n'
            '  "id":"ref_sine","kind":"sine","mode":"shadow",\n'
            '  "target":"kp_pos","amp":0.8,"freq_hz":2.0,"offset":1.0\n'
            "}}\n\n"
            "# 方式 A2: 外部神经网络闭环推理步进 (PyTorch / ONNX / NumPy)\n"
            "import json, urllib.request\n"
            "req = urllib.request.Request(\n"
            f'    "http://127.0.0.1:{port}/controller/step",\n'
            '    data=json.dumps({"id":"nn_ctrl","outputs":[u_pred]}).encode(),\n'
            '    headers={"Content-Type":"application/json"},\n'
            ")\n"
            "res = json.loads(urllib.request.urlopen(req).read())\n"
            'obs = res["inputs"]  # 最新 MCU 变量观测快照\n'
        )
        self.code_c.setPlainText(
            f"curl -X POST http://127.0.0.1:{port}/command \\\n"
            '  -H "Content-Type: application/json" \\\n'
            "  -d '{\"command\":\"ld_get_state\"}'\n\n"
            "# 例: 原子批处理打开 3D 视图 + 绑定四元数 + 打开波形分屏\n"
            f"curl -X POST http://127.0.0.1:{port}/command \\\n"
            '  -H "Content-Type: application/json" \\\n'
            '  -d \'{"command":"ld_batch","args":{"commands":[\n'
            '    {"command":"ld_bind_pose","args":{"mode":"q1","bindings":{"q":"imu_quat"}}},\n'
            '    {"command":"ld_bind_plots","args":{"plot_type":"wave","vars":["imu_quat","sin_5hz"],"subplot_count":2,"subplots":{"sin_5hz":1}}}\n'
            "  ]}}'"
        )

    def refresh_state(self, *, refresh_prompt: bool = True) -> None:
        st = self._get_state()
        running = self._is_bridge_running()
        port = int(st.get("bridge_port") or self.port_spin.value() or AI_BRIDGE_DEFAULT_PORT)
        calls = int(st.get("bridge_calls") or 0)
        unlocked = bool(st.get("write_unlocked", False))

        self._syncing_ui = True
        try:
            if running:
                self.port_spin.setValue(port)
                self.port_spin.setEnabled(False)
                self.status_badge.setText(f"网桥运行中 · 127.0.0.1:{port} · {calls} 次调用")
                self.bridge_btn.setText("■ 停止 AI 网桥")
            else:
                self.port_spin.setEnabled(True)
                self.status_badge.setText("未启动网桥")
                self.bridge_btn.setText("▶ 启动 AI 网桥")
            self.unlock_chk.setChecked(unlocked)
        finally:
            self._syncing_ui = False

        eng = st.get("ai_engine") or {}
        inj_n = len(eng.get("injectors") or [])
        pol_n = len(eng.get("external_policies") or eng.get("policies") or [])
        mode_txt = "⚠ 已解锁写入与内核控制" if unlocked else "只读 + 影子模式"
        self.engine_lbl.setText(f"{mode_txt} · {inj_n} 路内建注入 / {pol_n} 路外部策略")

        recent = self._get_recent_calls()
        if recent:
            lines = [
                f"[{r.get('ts', '')}] {r.get('command', '')} ({r.get('endpoint', '')}) -> {'OK' if r.get('ok') else 'ERR'}"
                + (f" · {r.get('detail')}" if r.get("detail") else "")
                for r in recent[-10:]
            ]
            self.call_log_edit.setPlainText("\n".join(lines))
        else:
            self.call_log_edit.setPlainText("")

        self._refresh_snippets()
        if refresh_prompt or not self.prompt_edit.toPlainText().strip():
            self.prompt_edit.setPlainText(build_ai_system_prompt(st, port=port))
        self.sync_theme()

    def _toggle_bridge(self) -> None:
        if self._is_bridge_running():
            self._on_stop_bridge()
        else:
            ok, msg = self._on_start_bridge(int(self.port_spin.value()))
            if not ok and msg:
                self.engine_lbl.setText(msg)
        self.refresh_state()

    def _on_unlock_toggled(self, checked: bool) -> None:
        if self._syncing_ui:
            return
        self._on_set_write_unlocked(bool(checked))
        self.refresh_state()

    def _trigger_estop(self) -> None:
        self._on_emergency_stop()
        self.refresh_state()

    def _insert_demo_wave(self) -> None:
        res = self._on_insert_demo_wave()
        if res.get("ok"):
            self._flash_btn(self.demo_wave_btn, "✓ 已插入影子波形")
        self.refresh_state()

    def _flash_btn(self, btn: QPushButton, label: str) -> None:
        orig = btn.text()
        btn.setText(label)
        QTimer.singleShot(1300, btn, lambda b=btn, t=orig: b.setText(t))

    def _copy_text(self, text: str, btn: QPushButton | None = None, ack: str = "✓ 已复制") -> None:
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(text)
        if btn is not None:
            self._flash_btn(btn, ack)

    def _copy_api_spec(self) -> None:
        payload = {
            "base_url": f"http://127.0.0.1:{self._active_port()}",
            "endpoints": ["/health", "/schema", "/state", "/command", "/controller/step", "/mcp"],
            "tools": [s["name"] for s in AI_TOOL_SPECS],
            "note": "默认启用 Scheme X 安全锁，shadow 模式可安全观察对比波形。",
        }
        self._copy_text(json.dumps(payload, ensure_ascii=False, indent=2), self.copy_api_btn)

    def _copy_mcp_json(self) -> None:
        snippet = build_mcp_config_snippet(port=self._active_port(), python_exe=sys.executable)
        self._copy_text(snippet, self.copy_mcp_json_btn)

    def _copy_mcp_cmd(self) -> None:
        cmd = f'"{sys.executable}" -m live_debug.mcp --url http://127.0.0.1:{self._active_port()}'
        self._copy_text(cmd, self.copy_mcp_cmd_btn)

    def _copy_prompt(self) -> None:
        txt = self.prompt_edit.toPlainText().strip()
        if not txt:
            txt = build_ai_system_prompt(self._get_state(), port=self._active_port())
        self._copy_text(txt, self.copy_prompt_hdr_btn)

    def sync_theme(self) -> None:
        clear_frosted_cache(self)
        cfg = self.cfg
        is_dark = cfg.get("theme", "dark") == "dark"
        card_bg = cfg.get("card_bg", "#1C212E" if is_dark else "#D6DCE9")
        in_bg = cfg.get("plot_bg", "#101420" if is_dark else "#CBD2DF")
        fg = cfg.get("fg", "#E2E6F2" if is_dark else "#181C26")
        border = hex_to_rgba(cfg.get("border", "#3E4761" if is_dark else "#9EA8BE"), 130)

        running = self._is_bridge_running()
        tone = cfg.get("ok" if running else "muted", "#81C995" if running else "#8B93A7")
        badge_bg = hex_to_rgba(tone, 38 if running else 28)
        self.status_badge.setStyleSheet(
            f"background-color: {badge_bg}; color: {tone}; border: 1px solid {hex_to_rgba(tone, 145)}; "
            "border-radius: 9px; padding: 2px 10px; font-weight: 700; font-size: 8.5pt;"
        )

        card_css = (
            f"QFrame#aiCardA, QFrame#aiCardB, QFrame#aiCardC, QFrame#aiCardD "
            f"{{ background-color: {hex_to_rgba(card_bg, 212)}; border: 1px solid {border}; border-radius: 12px; }}"
        )
        for card in (self.card_a, self.card_b, self.card_c, self.card_d):
            card.setStyleSheet(card_css)

        mono_css = (
            f"QPlainTextEdit {{ background-color: {in_bg}; color: {fg}; border: 1px solid {border}; "
            f"border-radius: 8px; padding: 8px; font-family: {MONO_FONT_FALLBACK_CSS}; font-size: 8.8pt; }}"
        )
        for ed in (self.code_a, self.code_c, self.prompt_edit, self.call_log_edit):
            ed.setStyleSheet(mono_css)

        danger = cfg.get("danger", "#F28B82" if is_dark else "#B3261E")
        self.estop_btn.setStyleSheet(
            f"QPushButton {{ background-color: {hex_to_rgba(danger, 36)}; color: {danger}; "
            f"border: 1px solid {hex_to_rgba(danger, 150)}; border-radius: 8px; padding: 5px 12px; font-weight: 700; }}"
            f"QPushButton:hover {{ background-color: {hex_to_rgba(danger, 64)}; }}"
        )
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        paint_frosted_glass(
            self,
            p,
            backdrop=self.parentWidget(),
            cfg=self.cfg,
            radius=18.0,
            round_right=True,
            use_cache=True,
        )

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and event.position().y() <= 48:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_offset is not None:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_offset = None
        super().mouseReleaseEvent(event)
