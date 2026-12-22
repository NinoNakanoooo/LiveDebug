"""Usability layer: one-click demo scenarios, in-canvas welcome panel and command palette.

Everything here is optional polish on top of the raw debugging stack:
- ``DEMO_SCENARIOS`` describes curated offline Mock scenarios (channel mix, styles, extra views).
- ``welcome_layout`` / ``paint_welcome_panel`` / ``welcome_hit`` are pure helpers used by
  ``WaveCanvasWidget`` to draw the empty-state getting-started panel (also unit-testable).
- ``DemoHubDialog``, ``CommandPaletteDialog`` and ``ShortcutsDialog`` are non-modal dialogs.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .core import _mix_hex
from .qt_theme import DialogOpenAnimator


# --------------------------------------------------------------------------- demo scenarios
@dataclass(frozen=True)
class DemoChannel:
    name: str
    color: str
    subplot: int = 0
    normalized: bool = False


@dataclass(frozen=True)
class DemoScenario:
    id: str
    badge: str
    title: str
    subtitle: str
    channels: tuple[DemoChannel, ...]
    subplot_count: int = 1
    render_style: str = "折线"
    win_secs: float = 5.0
    poll_ms: float = 2.0
    display_hz: int = 60
    force_normalize: bool = False
    extra_views: tuple[tuple[str, dict], ...] = ()
    pose_bindings: tuple[tuple[str, str], ...] = ()
    layout: str = ""

    def channel_names(self) -> list[str]:
        return [c.name for c in self.channels]

    def wave_state(self) -> dict:
        return {
            "vars": self.channel_names(),
            "channel_subplot": {c.name: c.subplot for c in self.channels},
            "channel_norm": {c.name: bool(c.normalized) for c in self.channels},
            "win_secs": float(self.win_secs),
            "fit_width": False,
            "render_style": self.render_style,
            "yscale_mode": "当前Y",
            "subplot_count": int(self.subplot_count),
            "force_normalize": bool(self.force_normalize),
            "display_hz": int(self.display_hz),
        }


DEMO_SCENARIOS: tuple[DemoScenario, ...] = (
    DemoScenario(
        id="foc",
        badge="FOC",
        title="电机 FOC 电流环",
        subtitle="双相电流 · 速度阶跃 · 调制波，4 通道 3 子图实时示波",
        channels=(
            DemoChannel("sin_5hz", "#6EA8FE", subplot=0),
            DemoChannel("cos_15hz", "#4FD1B5", subplot=0),
            DemoChannel("step_damped", "#F6C177", subplot=1),
            DemoChannel("am_mod", "#C792EA", subplot=2),
        ),
        subplot_count=3,
        render_style="折线",
        win_secs=3.0,
        poll_ms=2.0,
    ),
    DemoScenario(
        id="dsp",
        badge="DSP",
        title="混合信号与 FFT 频谱",
        subtitle="三音叠加 + AM 调制 + 白噪声，联动实时 FFT 频谱窗",
        channels=(
            DemoChannel("mix_triple", "#8AB4F8", subplot=0),
            DemoChannel("am_mod", "#F6C177", subplot=1),
            DemoChannel("white_noise", "#7AD49B", subplot=2),
        ),
        subplot_count=3,
        render_style="折线",
        win_secs=4.0,
        poll_ms=2.0,
        extra_views=(("fft", {"vars": ["mix_triple"]}),),
        layout="h",
    ),
    DemoScenario(
        id="pose",
        badge="3D 姿态",
        title="3D 姿态与欧拉角",
        subtitle="四元数驱动 3D 姿态与轨迹，三轴欧拉角同步波形",
        channels=(
            DemoChannel("rpy_x", "#8AB4F8", subplot=0),
            DemoChannel("rpy_y", "#F6C177", subplot=1),
            DemoChannel("rpy_z", "#7AD49B", subplot=2),
        ),
        subplot_count=3,
        render_style="折线",
        win_secs=4.0,
        poll_ms=2.0,
        extra_views=(("pose", {"pose_objects": []}),),
        pose_bindings=(
            ("q_single", "imu_quat"),
            ("pos_x", "pos_x"),
            ("pos_y", "pos_y"),
            ("pos_z", "pos_z"),
        ),
        layout="h",
    ),
    DemoScenario(
        id="waves",
        badge="SIGNAL",
        title="经典测试波形",
        subtitle="方波 / 三角 / 锯齿 / PWM 四子图，阶跃绘制数字示波器观感",
        channels=(
            DemoChannel("square_wave", "#F29D9A", subplot=0),
            DemoChannel("triangle_wave", "#F6C177", subplot=1),
            DemoChannel("sawtooth_wave", "#8AB4F8", subplot=2),
            DemoChannel("pwm_pulse", "#7AD49B", subplot=3),
        ),
        subplot_count=4,
        render_style="阶跃",
        win_secs=3.0,
        poll_ms=2.0,
    ),
)

DEFAULT_DEMO_ID = "foc"


def get_demo_scenario(scenario_id: str) -> DemoScenario | None:
    for sc in DEMO_SCENARIOS:
        if sc.id == scenario_id:
            return sc
    return None


# --------------------------------------------------------------------------- welcome panel (in-canvas)
# action id, glyph, title, description, primary, shortcut
WELCOME_CARDS: tuple[tuple[str, str, str, str, bool, str], ...] = (
    ("demo", "▶", "一键体验演示", "离线 Mock 电机 FOC 实时波形，1 秒看到效果", True, "Ctrl+Shift+D"),
    ("hub", "✦", "演示场景库", "FOC · 混合信号/FFT · 3D 姿态 · 测试波形", False, ""),
    ("connect", "◎", "连接探针 / 选择 ELF", "J-Link · ST-Link · CMSIS-DAP · Mock", False, ""),
    ("palette", "⌕", "变量索引", "Ctrl+K 搜索符号或按地址添加变量", False, "Ctrl+K"),
    ("open", "▤", "打开工程 / 导入 CSV", "回放 .livedebug 工程或外部数据", False, ""),
)

WELCOME_SHORTCUTS = "Space 暂停/恢复 · Ctrl+K 变量索引 · Ctrl+Shift+P 命令面板 · Ctrl+Shift+D 一键演示 · F1 快捷键"


def _welcome_card_list() -> list[dict]:
    cards: list[dict] = []
    for cid, glyph, title, desc, primary, kbd in WELCOME_CARDS:
        cards.append({
            "id": cid, "glyph": glyph, "title": title, "desc": desc, "primary": primary, "kbd": kbd,
        })
    return cards


def welcome_layout(w: float, h: float) -> dict | None:
    """Compute the welcome panel geometry in logical widget coordinates (or None if too small)."""
    if w < 620 or h < 470:
        return None
    pad = 26.0
    inner_gap = 12.0
    panel_w = min(760.0, max(600.0, w - 120.0))
    col_w = (panel_w - pad * 2 - inner_gap) / 2.0
    primary_h = 78.0
    small_h = 72.0
    header_h = 62.0
    footer_h = 24.0
    body_h = primary_h + inner_gap + small_h * 2 + 10.0
    panel_h = pad + header_h + body_h + 14.0 + footer_h + pad
    if panel_h > h - 30.0:
        return None
    x0 = (w - panel_w) / 2.0
    y0 = max(16.0, (h - panel_h) / 2.0 - 8.0)
    panel = QRectF(x0, y0, panel_w, panel_h)
    title_pos = QPointF(x0 + pad, y0 + pad + 20.0)
    sub_pos = QPointF(x0 + pad, y0 + pad + 42.0)
    skip_rect = QRectF(x0 + panel_w - pad - 86.0, y0 + pad - 2.0, 86.0, 24.0)
    cards: list[tuple[str, QRectF]] = []
    cy = y0 + pad + header_h
    for card in _welcome_card_list():
        if card["primary"]:
            cards.append((card["id"], QRectF(x0 + pad, cy, panel_w - pad * 2, primary_h)))
            cy += primary_h + inner_gap
            break
    smalls = [c for c in _welcome_card_list() if not c["primary"]]
    for idx, card in enumerate(smalls):
        col = idx % 2
        row = idx // 2
        cx = x0 + pad + col * (col_w + inner_gap)
        ry = cy + row * (small_h + 10.0)
        cards.append((card["id"], QRectF(cx, ry, col_w, small_h)))
    rows = (len(smalls) + 1) // 2
    footer_y = cy + rows * (small_h + 10.0) - 10.0 + 14.0
    footer_rect = QRectF(x0 + pad, footer_y, panel_w - pad * 2, footer_h)
    return {
        "panel": panel,
        "title_pos": title_pos,
        "sub_pos": sub_pos,
        "skip_rect": skip_rect,
        "cards": cards,
        "footer_rect": footer_rect,
    }


def welcome_hit(layout: dict | None, x: float, y: float) -> str | None:
    if not layout:
        return None
    pt = QPointF(x, y)
    if layout["skip_rect"].contains(pt):
        return "skip"
    for cid, rect in layout["cards"]:
        if rect.contains(pt):
            return cid
    return None


def welcome_point_in_panel(layout: dict | None, x: float, y: float) -> bool:
    return bool(layout) and layout["panel"].contains(QPointF(x, y))


def _ui_font(pt: int, weight: QFont.Weight = QFont.Normal) -> QFont:
    f = QFont()
    f.setPointSize(pt)
    f.setWeight(weight)
    return f


def paint_welcome_panel(
    p: QPainter,
    layout: dict,
    cfg: dict,
    hover_id: str | None = None,
) -> None:
    """Draw the getting-started panel onto an existing painter (logical coords)."""
    dark = cfg.get("theme", "dark") == "dark"
    fg = QColor(cfg.get("fg", "#E6EAF4"))
    muted = QColor(cfg.get("muted", "#A4AEC4"))
    accent = QColor(cfg.get("accent", "#8AB4F8"))
    primary = QColor(cfg.get("primary", "#8AB4F8"))
    on_primary = QColor(cfg.get("on_primary", "#062B66"))
    border = QColor(cfg.get("border", "#3E4761"))
    plot_bg = cfg.get("plot_bg", "#131722")
    win_bg = cfg.get("win_bg", "#10131A")

    panel: QRectF = layout["panel"]
    p.save()

    # Panel shell: soft rounded glass card
    shell_a = QColor(_mix_hex(plot_bg, win_bg, 0.35))
    shell_a.setAlpha(238)
    p.setPen(QPen(QColor(border.red(), border.green(), border.blue(), 120), 1.0))
    p.setBrush(shell_a)
    p.drawRoundedRect(panel, 20.0, 20.0)

    # Title & subtitle
    f_title = _ui_font(15, QFont.Bold)
    p.setFont(f_title)
    p.setPen(fg)
    p.drawText(layout["title_pos"], "开始使用 LiveDebug")
    p.setFont(_ui_font(9))
    p.setPen(muted)
    p.drawText(layout["sub_pos"], "实时变量示波与 3D 姿态调试 · 任选一种方式开始")

    # Skip link
    skip_rect: QRectF = layout["skip_rect"]
    skip_hover = hover_id == "skip"
    p.setPen(accent if skip_hover else muted)
    p.setFont(_ui_font(8))
    p.drawText(skip_rect, Qt.AlignRight | Qt.AlignVCenter, "跳过引导 ✕")

    cards_by_id = {c["id"]: c for c in _welcome_card_list()}
    for cid, rect in layout["cards"]:
        card = cards_by_id.get(cid)
        if card is None:
            continue
        hovered = hover_id == cid
        if card["primary"]:
            grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            grad.setColorAt(0.0, primary)
            grad.setColorAt(1.0, primary.darker(124) if dark else primary.lighter(112))
            p.setPen(Qt.NoPen)
            p.setBrush(grad)
            p.drawRoundedRect(rect, 16.0, 16.0)
            if hovered:
                p.setPen(QPen(QColor(255, 255, 255, 150), 1.4))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 16.0, 16.0)
            # glyph disc
            gx = rect.x() + 36.0
            gy = rect.center().y()
            disc_r = 20.0
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 46))
            p.drawEllipse(QPointF(gx, gy), disc_r, disc_r)
            p.setPen(on_primary)
            p.setFont(_ui_font(13, QFont.Bold))
            p.drawText(QRectF(gx - disc_r, gy - disc_r, disc_r * 2, disc_r * 2), Qt.AlignCenter, card["glyph"])
            # title / desc
            tx = rect.x() + 70.0
            p.setPen(on_primary)
            p.setFont(_ui_font(12, QFont.Bold))
            p.drawText(QRectF(tx, rect.y() + 15.0, rect.width() - 220.0, 24.0), Qt.AlignLeft | Qt.AlignVCenter, card["title"])
            sub_col = QColor(on_primary)
            sub_col.setAlpha(205)
            p.setPen(sub_col)
            p.setFont(_ui_font(9))
            p.drawText(QRectF(tx, rect.y() + 41.0, rect.width() - 210.0, 22.0), Qt.AlignLeft | Qt.AlignVCenter, card["desc"])
            # shortcut pill
            kbd = card["kbd"]
            if kbd:
                fm = QFontMetricsF(_ui_font(8, QFont.Bold))
                kw = fm.horizontalAdvance(kbd) + 20.0
                krect = QRectF(rect.right() - kw - 18.0, rect.center().y() - 12.0, kw, 24.0)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(255, 255, 255, 54))
                p.drawRoundedRect(krect, 9.0, 9.0)
                p.setPen(on_primary)
                p.setFont(_ui_font(8, QFont.Bold))
                p.drawText(krect, Qt.AlignCenter, kbd)
        else:
            base_bg = QColor(_mix_hex(plot_bg, fg.name(), 0.085 if dark else 0.05))
            if hovered:
                base_bg = QColor(_mix_hex(plot_bg, accent.name(), 0.22 if dark else 0.14))
            p.setPen(QPen(accent if hovered else QColor(border.red(), border.green(), border.blue(), 110), 1.0))
            p.setBrush(base_bg)
            p.drawRoundedRect(rect, 14.0, 14.0)
            # glyph chip
            chip = QRectF(rect.x() + 14.0, rect.y() + 15.0, 30.0, 30.0)
            chip_bg = QColor(accent)
            chip_bg.setAlpha(44 if hovered else 30)
            p.setPen(Qt.NoPen)
            p.setBrush(chip_bg)
            p.drawRoundedRect(chip, 9.0, 9.0)
            p.setPen(accent)
            p.setFont(_ui_font(11, QFont.Bold))
            p.drawText(chip, Qt.AlignCenter, card["glyph"])
            tx = rect.x() + 54.0
            p.setPen(fg)
            p.setFont(_ui_font(10, QFont.Bold))
            title_rect = QRectF(tx, rect.y() + 11.0, rect.width() - 64.0, 22.0)
            p.drawText(title_rect, Qt.AlignLeft | Qt.AlignVCenter, card["title"])
            p.setPen(muted)
            p.setFont(_ui_font(8))
            fm = QFontMetricsF(_ui_font(8))
            desc = fm.elidedText(card["desc"], Qt.ElideRight, max(40.0, rect.width() - 64.0 - 10.0))
            p.drawText(QRectF(tx, rect.y() + 34.0, rect.width() - 64.0, 30.0), Qt.AlignLeft | Qt.AlignTop, desc)

    # Footer shortcuts
    footer: QRectF = layout["footer_rect"]
    p.setFont(_ui_font(8))
    p.setPen(muted)
    fm_f = QFontMetricsF(_ui_font(8))
    p.drawText(footer, Qt.AlignCenter, fm_f.elidedText(WELCOME_SHORTCUTS, Qt.ElideRight, footer.width()))

    p.restore()


# --------------------------------------------------------------------------- scenario hub dialog
class ScenarioCard(QFrame):
    """Clickable frosted card describing one demo scenario."""

    clicked = Signal(str)

    def __init__(self, scenario: DemoScenario, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.scenario = scenario
        self.setObjectName("scenarioCard")
        self.setCursor(Qt.PointingHandCursor)
        self.setProperty("hover", False)
        self.setFrameShape(QFrame.NoFrame)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)

        top = QHBoxLayout()
        top.setSpacing(8)
        badge = QLabel(scenario.badge)
        badge.setObjectName("chip")
        top.addWidget(badge)
        top.addStretch(1)
        go = QLabel("立即体验 →")
        go.setObjectName("goLabel")
        top.addWidget(go)
        lay.addLayout(top)

        title = QLabel(scenario.title)
        title.setObjectName("section")
        lay.addWidget(title)

        sub = QLabel(scenario.subtitle)
        sub.setObjectName("muted")
        sub.setWordWrap(True)
        lay.addWidget(sub)

        dots = []
        for ch in scenario.channels[:4]:
            dots.append(
                f'<span style="color:{ch.color}; font-weight:700;">●</span> '
                f'<span>{ch.name}</span>'
            )
        chips = QLabel("&nbsp;&nbsp;".join(dots))
        chips.setTextFormat(Qt.RichText)
        chips.setObjectName("muted")
        chips.setStyleSheet("font-size: 8pt;")
        lay.addWidget(chips)
        lay.addStretch(1)

    def _set_hover(self, on: bool) -> None:
        if bool(self.property("hover")) == on:
            return
        self.setProperty("hover", on)
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._set_hover(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._set_hover(False)
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.scenario.id)
        super().mouseReleaseEvent(event)


class DemoHubDialog(QDialog):
    """Scenario gallery: pick a curated offline demo and launch it in one click."""

    scenario_chosen = Signal(str)
    open_project_requested = Signal()
    target_requested = Signal()

    def __init__(self, parent: QWidget, get_cfg: Callable[[], dict]) -> None:
        super().__init__(parent)
        self.setWindowTitle("演示场景库")
        self.setModal(False)
        self.resize(780, 452)
        self._get_cfg = get_cfg
        self._dlg_anim = DialogOpenAnimator(self, get_cfg)
        self.cards: dict[str, ScenarioCard] = {}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(12)

        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        title = QLabel("演示场景库")
        title.setObjectName("section")
        title.setStyleSheet("font-size: 15pt; font-weight: 700;")
        hdr.addWidget(title)
        sub = QLabel("一键载入离线场景 · 无需探针与 ELF")
        sub.setObjectName("muted")
        hdr.addWidget(sub)
        hdr.addStretch(1)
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
        grid.setVerticalSpacing(12)
        for idx, sc in enumerate(DEMO_SCENARIOS):
            card = ScenarioCard(sc, self)
            card.clicked.connect(self._choose)
            self.cards[sc.id] = card
            grid.addWidget(card, idx // 2, idx % 2)
        lay.addLayout(grid, 1)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        hint = QLabel("演示在本地 Mock 后端运行，不访问任何硬件；随时点「断开」结束")
        hint.setObjectName("muted")
        foot.addWidget(hint)
        foot.addStretch(1)
        btn_open = QPushButton("打开工程…")
        btn_open.setObjectName("ghost")
        btn_open.setAutoDefault(False)
        btn_open.clicked.connect(lambda: (self.hide(), self.open_project_requested.emit()))
        foot.addWidget(btn_open)
        btn_tgt = QPushButton("连接真实探针…")
        btn_tgt.setObjectName("primary")
        btn_tgt.setAutoDefault(False)
        btn_tgt.clicked.connect(lambda: (self.hide(), self.target_requested.emit()))
        foot.addWidget(btn_tgt)
        lay.addLayout(foot)

        self._apply_card_hovers()

    def _apply_card_hovers(self) -> None:
        return

    def _choose(self, scenario_id: str) -> None:
        self.hide()
        self.scenario_chosen.emit(scenario_id)

    def choose(self, scenario_id: str) -> None:
        """Programmatic selection (also used by tests)."""
        if scenario_id in self.cards:
            self._choose(scenario_id)


# --------------------------------------------------------------------------- command palette
@dataclass
class CommandItem:
    title: str
    category: str
    shortcut: str
    hint: str
    run: Callable[[], None]
    keywords: str = ""

    def matches(self, query: str) -> bool:
        q = query.strip().lower()
        if not q:
            return True
        hay = f"{self.title} {self.category} {self.keywords} {self.shortcut} {self.hint}".lower()
        return all(tok in hay for tok in q.split())


class CommandPaletteDialog(QDialog):
    """Searchable action palette (Ctrl+Shift+P) covering capture, windows, projects and demos."""

    def __init__(
        self,
        parent: QWidget,
        get_cfg: Callable[[], dict],
        get_commands: Callable[[], list[CommandItem]],
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("命令面板")
        self.setModal(False)
        self.resize(640, 520)
        self._get_commands = get_commands
        self._dlg_anim = DialogOpenAnimator(self, get_cfg)
        self._items: dict[int, CommandItem] = {}
        self._visible_commands: list[CommandItem] = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        hdr = QHBoxLayout()
        title = QLabel("命令面板")
        title.setObjectName("section")
        hdr.addWidget(title)
        hdr.addStretch(1)
        hint = QLabel("Ctrl+Shift+P")
        hint.setObjectName("muted")
        hdr.addWidget(hint)
        lay.addLayout(hdr)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("输入命令、功能或快捷键…（↑↓ 选择 · Enter 执行 · Esc 关闭）")
        self.search_edit.textChanged.connect(self.refresh)
        self.search_edit.returnPressed.connect(self.run_current)
        self.search_edit.installEventFilter(self)
        lay.addWidget(self.search_edit)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["命令", "快捷键", "分类"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setColumnWidth(0, 370)
        self.tree.setColumnWidth(1, 96)
        self.tree.setColumnWidth(2, 96)
        self.tree.itemDoubleClicked.connect(lambda *_: self.run_current())
        lay.addWidget(self.tree, 1)

        foot = QLabel("变量索引 Ctrl+K · 一键演示 Ctrl+Shift+D · 暂停/恢复 Space · 快捷键 F1")
        foot.setObjectName("muted")
        lay.addWidget(foot)

        self.refresh()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self.search_edit and event.type() == QEvent.KeyPress:
            key = event.key()
            if key in (Qt.Key_Down, Qt.Key_Up):
                self._move_selection(1 if key == Qt.Key_Down else -1)
                return True
        return super().eventFilter(obj, event)

    def _move_selection(self, delta: int) -> None:
        n = self.tree.topLevelItemCount()
        if n <= 0:
            return
        cur = self.tree.currentItem()
        idx = self.tree.indexOfTopLevelItem(cur) if cur is not None else -1
        idx = max(0, min(n - 1, idx + delta))
        self.tree.setCurrentItem(self.tree.topLevelItem(idx))

    def refresh(self) -> None:
        query = self.search_edit.text().strip()
        self.tree.clear()
        self._items.clear()
        self._visible_commands = []
        for cmd in self._get_commands():
            if not cmd.matches(query):
                continue
            item = QTreeWidgetItem(self.tree, [cmd.title, cmd.shortcut, cmd.category])
            if cmd.hint:
                item.setToolTip(0, cmd.hint)
            self._items[id(item)] = cmd
            self._visible_commands.append(cmd)
        if self.tree.topLevelItemCount() > 0:
            self.tree.setCurrentItem(self.tree.topLevelItem(0))

    def run_current(self) -> bool:
        item = self.tree.currentItem()
        if item is None:
            return False
        cmd = self._items.get(id(item))
        if cmd is None:
            return False
        self.hide()
        cmd.run()
        return True


# --------------------------------------------------------------------------- shortcuts help
SHORTCUT_ROWS: tuple[tuple[str, str], ...] = (
    ("Ctrl+Shift+D", "一键体验演示（离线 Mock 电机 FOC 场景）"),
    ("Ctrl+Shift+P", "命令面板（搜索并执行全部操作）"),
    ("Ctrl+T", "触发设置（上升/下降沿、电平或条件表达式触发）"),
    ("Ctrl+K", "变量索引 / 添加观测变量（符号树 + 手动地址）"),
    ("Space", "暂停 / 恢复 MCU 内核运行"),
    ("Ctrl+L", "展开 / 收起底部日志抽屉"),
    ("F1", "打开本快捷键说明"),
    ("左键拖拽", "波形平移 / 拖动时间标记与 A/B 标尺"),
    ("滚轮", "缩放波形时间窗口"),
    ("中键单击", "添加 / 删除时间标记"),
    ("Alt+左键", "从该时刻进入时光机回放"),
    ("右键画布", "子图管理 / 归一化 / 复位视角，或弹出变量菜单"),
    ("双击 HUD 数值", "行内改写 RAM（十进制 / 0x / 0b / 枚举）"),
)


class ShortcutsDialog(QDialog):
    """Compact reference sheet for shortcuts and mouse gestures."""

    def __init__(self, parent: QWidget, get_cfg: Callable[[], dict]) -> None:
        super().__init__(parent)
        self.setWindowTitle("快捷键与操作")
        self.setModal(False)
        self.resize(560, 520)
        self._dlg_anim = DialogOpenAnimator(self, get_cfg)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 16)
        lay.setSpacing(10)
        hdr = QHBoxLayout()
        title = QLabel("快捷键与操作")
        title.setObjectName("section")
        hdr.addWidget(title)
        hdr.addStretch(1)
        btn = QPushButton("✕")
        btn.setObjectName("ghost")
        btn.setFixedSize(26, 26)
        btn.setStyleSheet("padding: 0px; border-radius: 13px;")
        btn.setAutoDefault(False)
        btn.clicked.connect(self.close)
        hdr.addWidget(btn)
        lay.addLayout(hdr)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(8)
        for row, (key, desc) in enumerate(SHORTCUT_ROWS):
            k = QLabel(key)
            k.setObjectName("chip")
            k.setAlignment(Qt.AlignCenter)
            d = QLabel(desc)
            grid.addWidget(k, row, 0)
            grid.addWidget(d, row, 1)
        grid.setColumnStretch(0, 0)
        grid.setColumnStretch(1, 1)
        lay.addLayout(grid, 1)

        foot = QLabel("完整功能见「✦ 演示场景库」与右键菜单；Ctrl+Shift+P 可搜索全部操作")
        foot.setObjectName("muted")
        foot.setWordWrap(True)
        lay.addWidget(foot)
