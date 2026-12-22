"""Trigger settings dialog for the oscilloscope-style trigger engine."""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .qt_theme import DialogOpenAnimator
from .trigger import (
    TRIGGER_KINDS,
    TRIGGER_MODES,
    TriggerConfig,
    compile_trigger,
    format_trigger_summary,
)


class TriggerDialog(QDialog):
    """Non-modal configuration panel for edge / level / expression triggers.

    Signals are plain callbacks so the dialog stays decoupled from the main window:

    - ``get_sources() -> list[str]``: candidate signal names (watched + symbols).
    - ``get_config() -> TriggerConfig``: current armed/disabled configuration.
    - ``get_state() -> tuple[str, str]``: ``(state_key, description)`` for the status card.
    - ``on_apply(cfg) -> tuple[bool, str]``: validate/arm; returns ``(ok, message)``.
    - ``on_disarm() -> None``: disarm current trigger.
    """

    def __init__(
        self,
        parent: QWidget | None,
        get_cfg: Callable[[], dict],
        get_sources: Callable[[], list[str]],
        get_config: Callable[[], TriggerConfig],
        get_state: Callable[[], tuple[str, str]],
        on_apply: Callable[[TriggerConfig], tuple[bool, str]],
        on_disarm: Callable[[], None],
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("触发设置")
        self.setModal(False)
        self.resize(560, 520)
        self._get_cfg = get_cfg
        self._get_sources = get_sources
        self._get_config = get_config
        self._get_state = get_state
        self._on_apply = on_apply
        self._on_disarm = on_disarm
        self._dlg_anim = DialogOpenAnimator(self, get_cfg)
        self._loading = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(12)

        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        title = QLabel("触发设置")
        title.setObjectName("section")
        title.setStyleSheet("font-size: 15pt; font-weight: 700;")
        hdr.addWidget(title)
        sub = QLabel("命中后采集后窗并暂停 MCU 冻结现场")
        sub.setObjectName("muted")
        hdr.addWidget(sub)
        hdr.addStretch(1)
        badge = QLabel("Ctrl+T")
        badge.setObjectName("chip")
        hdr.addWidget(badge)
        close_btn = QPushButton("✕")
        close_btn.setObjectName("ghost")
        close_btn.setFixedSize(28, 28)
        close_btn.setStyleSheet("padding: 0px; border-radius: 14px;")
        close_btn.setAutoDefault(False)
        close_btn.clicked.connect(self.close)
        hdr.addWidget(close_btn)
        lay.addLayout(hdr)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)

        def _lbl(text: str) -> QLabel:
            lab = QLabel(text)
            lab.setObjectName("muted")
            lab.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            return lab

        row = 0
        grid.addWidget(_lbl("信号源"), row, 0)
        self.source_cb = QComboBox()
        self.source_cb.setEditable(True)
        self.source_cb.setInsertPolicy(QComboBox.NoInsert)
        self.source_cb.setMinimumWidth(260)
        self.source_cb.setToolTip("观测变量或符号名（可直接输入）；条件表达式触发时可留空")
        grid.addWidget(self.source_cb, row, 1)
        row += 1

        grid.addWidget(_lbl("触发类型"), row, 0)
        self.kind_cb = QComboBox()
        for key, label in TRIGGER_KINDS:
            self.kind_cb.addItem(label, key)
        grid.addWidget(self.kind_cb, row, 1)
        row += 1

        grid.addWidget(_lbl("触发电平"), row, 0)
        self.level_spin = QDoubleSpinBox()
        self.level_spin.setDecimals(4)
        self.level_spin.setRange(-1e9, 1e9)
        self.level_spin.setSingleStep(0.1)
        self.level_spin.setKeyboardTracking(False)
        self.level_spin.setToolTip("上升沿 / 下降沿在此电平穿越时触发；高/低电平按 ≥ / ≤ 判定")
        grid.addWidget(self.level_spin, row, 1)
        row += 1

        grid.addWidget(_lbl("条件表达式"), row, 0)
        self.cond_edit = QLineEdit()
        self.cond_edit.setPlaceholderText("如 sin_5hz > 0.3 and cos_15hz < 0（非零即命中）")
        self.cond_edit.setToolTip(
            "白名单安全表达式：比较 / and / or / + - * / 与数学函数；"
            "变量名中的 . -> [ ] 等字符写成下划线（如 rtt.ch0 写成 rtt_ch0）"
        )
        grid.addWidget(self.cond_edit, row, 1)
        row += 1

        self.hint_lbl = QLabel()
        self.hint_lbl.setObjectName("muted")
        self.hint_lbl.setWordWrap(True)
        grid.addWidget(self.hint_lbl, row, 1)
        row += 1

        grid.addWidget(_lbl("预触发比例"), row, 0)
        self.pre_spin = QSpinBox()
        self.pre_spin.setRange(0, 90)
        self.pre_spin.setSingleStep(5)
        self.pre_spin.setSuffix(" %")
        self.pre_spin.setToolTip("冻结后触发零点在捕获窗口中的水平位置（0% 最左，50% 居中）")
        grid.addWidget(self.pre_spin, row, 1)
        row += 1

        grid.addWidget(_lbl("后窗时长"), row, 0)
        self.post_spin = QSpinBox()
        self.post_spin.setRange(0, 60000)
        self.post_spin.setSingleStep(10)
        self.post_spin.setSuffix(" ms")
        self.post_spin.setToolTip("触发点之后继续采集的时间；采满即暂停 MCU 并冻结画面（0 = 命中立即暂停）")
        grid.addWidget(self.post_spin, row, 1)
        row += 1

        grid.addWidget(_lbl("触发模式"), row, 0)
        self.mode_cb = QComboBox()
        for key, label in TRIGGER_MODES:
            self.mode_cb.addItem(label, key)
        self.mode_cb.setToolTip("单次：命中后需手动重新武装；正常：点「恢复」后自动重新武装等待下一次触发")
        grid.addWidget(self.mode_cb, row, 1)
        row += 1
        lay.addLayout(grid)

        card = QFrame()
        card.setObjectName("card")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(14, 10, 14, 10)
        cl.setSpacing(4)
        state_cap = QLabel("当前状态")
        state_cap.setObjectName("muted")
        cl.addWidget(state_cap)
        self.state_lbl = QLabel("未配置触发")
        self.state_lbl.setObjectName("triggerState")
        self.state_lbl.setProperty("trig", "off")
        self.state_lbl.setWordWrap(True)
        cl.addWidget(self.state_lbl)
        self.preview_lbl = QLabel()
        self.preview_lbl.setObjectName("muted")
        self.preview_lbl.setWordWrap(True)
        cl.addWidget(self.preview_lbl)
        lay.addWidget(card)

        self.err_lbl = QLabel()
        self.err_lbl.setObjectName("errorLabel")
        self.err_lbl.setWordWrap(True)
        self.err_lbl.setVisible(False)
        lay.addWidget(self.err_lbl)
        lay.addStretch(1)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.disarm_btn = QPushButton("解除触发")
        self.disarm_btn.setObjectName("ghost")
        self.disarm_btn.setAutoDefault(False)
        self.disarm_btn.clicked.connect(self.disarm)
        foot.addWidget(self.disarm_btn)
        foot.addStretch(1)
        self.cancel_btn = QPushButton("关闭")
        self.cancel_btn.setObjectName("ghost")
        self.cancel_btn.setAutoDefault(False)
        self.cancel_btn.clicked.connect(self.close)
        foot.addWidget(self.cancel_btn)
        self.apply_btn = QPushButton("应用并武装")
        self.apply_btn.setObjectName("primary")
        self.apply_btn.setAutoDefault(False)
        self.apply_btn.setDefault(True)
        self.apply_btn.clicked.connect(self.apply)
        foot.addWidget(self.apply_btn)
        lay.addLayout(foot)

        self.kind_cb.currentIndexChanged.connect(self._on_form_changed)
        self.mode_cb.currentIndexChanged.connect(self._on_form_changed)
        self.source_cb.currentTextChanged.connect(self._on_form_changed)
        self.level_spin.valueChanged.connect(self._on_form_changed)
        self.cond_edit.textChanged.connect(self._on_form_changed)
        self.pre_spin.valueChanged.connect(self._on_form_changed)
        self.post_spin.valueChanged.connect(self._on_form_changed)
        self.cond_edit.returnPressed.connect(self.apply)

        self.sync_theme()
        self._sync_kind_fields()
        self.refresh()

    # ------------------------------------------------------------------ theme
    def sync_theme(self) -> None:
        cfg = self._get_cfg() or {}
        danger = cfg.get("danger", "#F28B82")
        self.err_lbl.setStyleSheet(f"color: {danger}; font-size: 9pt;")

    # ------------------------------------------------------------------ data
    def refresh(self) -> None:
        """Reload current config, available sources and live state into the widgets."""
        cfg = TriggerConfig.from_dict(self._get_config().to_dict())
        self._loading = True
        try:
            self._populate_sources(list(self._get_sources() or []), cfg.source)
            idx = self.kind_cb.findData(cfg.kind)
            self.kind_cb.setCurrentIndex(max(0, idx))
            midx = self.mode_cb.findData(cfg.mode)
            self.mode_cb.setCurrentIndex(max(0, midx))
            self.level_spin.setValue(float(cfg.level))
            self.cond_edit.setText(cfg.cond)
            self.pre_spin.setValue(int(round(cfg.pre_pct)))
            self.post_spin.setValue(int(round(cfg.post_ms)))
        finally:
            self._loading = False
        self._show_error("")
        self._sync_kind_fields()
        self.refresh_state()

    def _populate_sources(self, sources: list[str], current: str) -> None:
        self.source_cb.blockSignals(True)
        self.source_cb.clear()
        seen: set[str] = set()
        items: list[str] = []
        for raw in sources:
            nm = str(raw or "").strip()
            if nm and nm not in seen:
                seen.add(nm)
                items.append(nm)
        if current and current not in seen:
            items.insert(0, current)
        self.source_cb.addItems(items)
        if current:
            self.source_cb.setCurrentText(current)
        elif items:
            self.source_cb.setCurrentIndex(0)
        else:
            self.source_cb.setEditText("")
        self.source_cb.blockSignals(False)

    def _sync_kind_fields(self) -> None:
        is_cond = self.kind_cb.currentData() == "condition"
        self.level_spin.setEnabled(not is_cond)
        self.cond_edit.setEnabled(is_cond)
        if is_cond:
            self.hint_lbl.setText(
                "条件成立（非零）即命中；可用观测变量、and / or / 比较运算与 sin、cos、sqrt、abs、clamp 等白名单函数。"
            )
        else:
            self.hint_lbl.setText(
                "边沿触发需要连续两帧比较（首帧仅建立基准）；高/低电平触发在任意帧首次满足时命中。电平单位与源变量一致。"
            )

    def _on_form_changed(self, *_args) -> None:
        if self._loading:
            return
        self._sync_kind_fields()
        self._update_preview()

    def refresh_state(self) -> None:
        key, text = self._get_state()
        self.state_lbl.setText(text)
        if self.state_lbl.property("trig") != key:
            self.state_lbl.setProperty("trig", key)
            self.state_lbl.style().unpolish(self.state_lbl)
            self.state_lbl.style().polish(self.state_lbl)
        self._update_preview()

    def _update_preview(self) -> None:
        try:
            preview = format_trigger_summary(self.collect())
        except Exception:  # noqa: BLE001
            preview = ""
        self.preview_lbl.setText(f"当前配置：{preview}" if preview else "")

    def _show_error(self, text: str) -> None:
        self.err_lbl.setText(text or "")
        self.err_lbl.setVisible(bool(text))

    def collect(self) -> TriggerConfig:
        kind = str(self.kind_cb.currentData() or "rising")
        mode = str(self.mode_cb.currentData() or "single")
        return TriggerConfig(
            enabled=True,
            source=self.source_cb.currentText().strip(),
            kind=kind,
            level=float(self.level_spin.value()),
            cond=self.cond_edit.text().strip(),
            pre_pct=float(self.pre_spin.value()),
            post_ms=float(self.post_spin.value()),
            mode=mode,
        )

    # ------------------------------------------------------------------ actions
    def apply(self) -> bool:
        cfg = self.collect()
        try:
            compile_trigger(cfg)
        except ValueError as exc:
            self._show_error(str(exc))
            return False
        ok, msg = self._on_apply(cfg)
        if not ok:
            self._show_error(msg or "应用触发配置失败")
            return False
        self._show_error("")
        self.hide()
        return True

    def disarm(self) -> None:
        self._on_disarm()
        self._show_error("")
        self.refresh_state()
