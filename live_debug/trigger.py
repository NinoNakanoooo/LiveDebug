"""Oscilloscope-style trigger engine (pure Python, UI-independent).

``TriggerConfig`` describes *what* to look for on a watched signal:

- ``rising`` / ``falling``  — edge crossing of ``level`` (needs a previous sample)
- ``above`` / ``below``     — level compare on any sample
- ``condition``             — whitelisted safe expression over observed variables
                              (e.g. ``sin_5hz > 0.3 and cos_15hz < 0``; dots in names
                              are written as underscores: ``rtt_ch0 > 1``)

After the trigger fires the engine keeps consuming frames until ``post_ms`` has
elapsed (post-trigger window) and then reports a ``fired`` event; the main window
pauses the MCU core at that point to freeze the scene and places the trigger-zero
marker on every waveform canvas aligned to ``pre_pct`` of the captured window.
"""

from __future__ import annotations

import ast
import math
import re
from dataclasses import asdict, dataclass
from typing import Any, Mapping

from .ai_engine import compile_safe_expr, eval_safe_expr


TRIGGER_KINDS: tuple[tuple[str, str], ...] = (
    ("rising", "上升沿 ↑"),
    ("falling", "下降沿 ↓"),
    ("above", "高电平 ≥"),
    ("below", "低电平 ≤"),
    ("condition", "条件表达式"),
)

TRIGGER_MODES: tuple[tuple[str, str], ...] = (
    ("single", "单次"),
    ("normal", "正常（恢复后自动重新武装）"),
)

KIND_LABELS: dict[str, str] = dict(TRIGGER_KINDS)
MODE_LABELS: dict[str, str] = dict(TRIGGER_MODES)

KIND_SYMBOLS: dict[str, str] = {
    "rising": "↑ 穿越",
    "falling": "↓ 穿越",
    "above": "≥",
    "below": "≤",
}


@dataclass
class TriggerConfig:
    """User-facing trigger settings (persisted only inside the running session)."""

    enabled: bool = False
    source: str = ""
    kind: str = "rising"
    level: float = 0.0
    cond: str = ""
    pre_pct: float = 30.0
    post_ms: float = 100.0
    mode: str = "single"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> "TriggerConfig":
        """Build a sanitized config from loosely-typed data (never raises)."""
        if not isinstance(data, Mapping):
            return cls()
        kind = str(data.get("kind", "rising"))
        if kind not in KIND_LABELS:
            kind = "rising"
        mode = str(data.get("mode", "single"))
        if mode not in MODE_LABELS:
            mode = "single"
        try:
            level = float(data.get("level", 0.0))
        except (TypeError, ValueError):
            level = 0.0
        if not math.isfinite(level):
            level = 0.0
        try:
            pre_pct = float(data.get("pre_pct", 30.0))
        except (TypeError, ValueError):
            pre_pct = 30.0
        if not math.isfinite(pre_pct):
            pre_pct = 30.0
        try:
            post_ms = float(data.get("post_ms", 100.0))
        except (TypeError, ValueError):
            post_ms = 100.0
        if not math.isfinite(post_ms):
            post_ms = 100.0
        return cls(
            enabled=bool(data.get("enabled", False)),
            source=str(data.get("source", "") or "").strip(),
            kind=kind,
            level=level,
            cond=str(data.get("cond", "") or "").strip(),
            pre_pct=max(0.0, min(90.0, pre_pct)),
            post_ms=max(0.0, min(60000.0, post_ms)),
            mode=mode,
        )


def trigger_expr_ident(name: str) -> str:
    """Alias usable inside condition expressions (dots / deref chars become ``_``)."""
    ident = re.sub(r"\W", "_", str(name or "").strip())
    if not ident:
        return "_"
    if ident[0].isdigit():
        ident = "_" + ident
    return ident


def _first_number(entry: Any) -> float | None:
    """Extract the first scalar from a snapshot value ``(vals, raw)`` / list / scalar."""
    if entry is None:
        return None
    if isinstance(entry, (tuple, list)) and entry and isinstance(entry[0], (list, tuple)):
        # (vals, raw) snapshot pair
        vals = entry[0]
        entry = vals
    if isinstance(entry, (tuple, list)):
        if not entry:
            return None
        try:
            v = float(entry[0])
        except (TypeError, ValueError):
            return None
        return v if math.isfinite(v) else None
    try:
        v = float(entry)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def condition_env(by_name: Mapping[str, Any]) -> dict[str, float]:
    """Scalar namespace for condition expressions (raw identifier + sanitized alias)."""
    env: dict[str, float] = {}
    for name, entry in by_name.items():
        val = _first_number(entry)
        if val is None:
            continue
        nm = str(name)
        if nm.isidentifier():
            env.setdefault(nm, val)
        env.setdefault(trigger_expr_ident(nm), val)
    return env


def _validate(cfg: TriggerConfig) -> ast.Expression | None:
    """Validate ``cfg`` and compile the condition expression when needed."""
    if cfg.kind not in KIND_LABELS:
        raise ValueError(f"未知触发类型: {cfg.kind}")
    if cfg.mode not in MODE_LABELS:
        raise ValueError(f"未知触发模式: {cfg.mode}")
    if not math.isfinite(float(cfg.pre_pct)) or not (0.0 <= float(cfg.pre_pct) <= 90.0):
        raise ValueError("预触发比例需在 0–90% 之间")
    if not math.isfinite(float(cfg.post_ms)) or not (0.0 <= float(cfg.post_ms) <= 60000.0):
        raise ValueError("后窗时长需在 0–60000 ms 之间")
    if cfg.kind == "condition":
        expr = (cfg.cond or "").strip()
        if not expr:
            raise ValueError("请填写条件表达式，例如 sin_5hz > 0.3 and cos_15hz < 0")
        try:
            return compile_safe_expr(expr)
        except SyntaxError as exc:
            raise ValueError(f"条件表达式语法错误: {exc.msg}") from exc
        except ValueError as exc:
            raise ValueError(f"条件表达式无效: {exc}") from exc
    if not str(cfg.source or "").strip():
        raise ValueError("请选择或填写触发信号源变量")
    if not math.isfinite(float(cfg.level)):
        raise ValueError("触发电平必须是有限数值")
    return None


def compile_trigger(cfg: TriggerConfig) -> ast.Expression | None:
    """Public validation entry: raises ``ValueError`` with a user-facing message."""
    return _validate(cfg)


def format_trigger_short(cfg: TriggerConfig) -> str:
    """Compact one-line condition, e.g. ``↑ 穿越 sin_5hz ≥ 0.3`` or ``sin_5hz > 0.3``."""
    if cfg.kind == "condition":
        return (cfg.cond or "").strip()
    src = str(cfg.source or "").strip() or "?"
    if cfg.kind in ("rising", "falling"):
        return f"{KIND_SYMBOLS[cfg.kind]} {src} 电平 {float(cfg.level):g}"
    return f"{src} {KIND_SYMBOLS.get(cfg.kind, cfg.kind)} {float(cfg.level):g}"


def format_trigger_summary(cfg: TriggerConfig) -> str:
    """Full human-readable configuration summary (menu tooltips / logs)."""
    mode = MODE_LABELS.get(cfg.mode, cfg.mode)
    return (
        f"{format_trigger_short(cfg)} · 前 {float(cfg.pre_pct):.0f}% · "
        f"后窗 {float(cfg.post_ms):g} ms · {mode}"
    )


@dataclass
class TriggerEvent:
    """One-shot notification produced by :meth:`TriggerEngine.feed`."""

    kind: str  # "hit" | "fired" | "error"
    t: float
    value: float = 0.0
    hit_t: float | None = None
    message: str = ""


class TriggerEngine:
    """Trigger state machine: ``idle → armed → hit (post window) → fired``."""

    IDLE = "idle"
    ARMED = "armed"
    HIT = "hit"
    FIRED = "fired"

    def __init__(self, cfg: TriggerConfig) -> None:
        self.cfg = TriggerConfig.from_dict(cfg.to_dict())
        self._tree = _validate(self.cfg)
        self.state = self.IDLE
        self.hit_t: float | None = None
        self.hit_value: float = 0.0
        self._deadline: float | None = None
        self._prev: float | None = None

    @property
    def armed(self) -> bool:
        return self.state == self.ARMED

    @property
    def fired(self) -> bool:
        return self.state == self.FIRED

    @property
    def hit(self) -> bool:
        return self.state == self.HIT

    def arm(self) -> "TriggerEngine":
        """Reset edge history and start waiting for the next trigger."""
        self._tree = _validate(self.cfg)
        self.state = self.ARMED
        self.hit_t = None
        self.hit_value = 0.0
        self._deadline = None
        self._prev = None
        return self

    def disarm(self) -> None:
        self.state = self.IDLE
        self._prev = None
        self._deadline = None

    def feed(self, t: float, by_name: Mapping[str, Any]) -> TriggerEvent | None:
        """Consume one sampled frame ``(t, {name: (vals, raw)})``; return hit/fired/error."""
        if self.state in (self.IDLE, self.FIRED):
            return None
        t = float(t)
        if self.state == self.HIT:
            if self._deadline is not None and t >= self._deadline:
                self.state = self.FIRED
                return TriggerEvent("fired", t, self.hit_value, hit_t=self.hit_t)
            return None

        cfg = self.cfg
        if cfg.kind == "condition":
            env = condition_env(by_name)
            if not env:
                return None
            try:
                result = eval_safe_expr(self._tree, env)
            except Exception as exc:  # noqa: BLE001 - report to user, stop waiting
                self.state = self.IDLE
                return TriggerEvent("error", t, 0.0, message=str(exc))
            if result == 0.0:
                return None
            value = env.get(trigger_expr_ident(cfg.source), 0.0) if cfg.source else 0.0
            return self._on_hit(t, float(value))

        val = _first_number(by_name.get(cfg.source))
        if val is None:
            return None
        prev = self._prev
        self._prev = val
        lvl = float(cfg.level)
        kind = cfg.kind
        if kind == "rising":
            hit = prev is not None and prev < lvl <= val
        elif kind == "falling":
            hit = prev is not None and prev > lvl >= val
        elif kind == "above":
            hit = val >= lvl
        elif kind == "below":
            hit = val <= lvl
        else:
            hit = False
        if not hit:
            return None
        return self._on_hit(t, val)

    def _on_hit(self, t: float, value: float) -> TriggerEvent:
        self.hit_t = float(t)
        self.hit_value = float(value)
        post_sec = max(0.0, float(self.cfg.post_ms)) / 1000.0
        self._deadline = self.hit_t + post_sec
        if post_sec <= 0.0:
            self.state = self.FIRED
            return TriggerEvent("fired", t, self.hit_value, hit_t=self.hit_t)
        self.state = self.HIT
        return TriggerEvent("hit", t, self.hit_value, hit_t=self.hit_t)

    # ---- progress helper for UI progress hints -----------------------------
    def post_progress(self, now_t: float) -> float:
        """0..1 progress through the post-trigger window (only meaningful in HIT)."""
        if self.state != self.HIT or self.hit_t is None or self._deadline is None:
            return 1.0 if self.state == self.FIRED else 0.0
        span = self._deadline - self.hit_t
        if span <= 1e-12:
            return 1.0
        return max(0.0, min(1.0, (float(now_t) - self.hit_t) / span))
