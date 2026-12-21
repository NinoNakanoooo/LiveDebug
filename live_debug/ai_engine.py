"""Signal generator, AST-safe NumPy formula/LQR/MLP closed-loop engine, and telemetry analyzer (#23)."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
import json
import math
from pathlib import Path
import threading
import time
from typing import Any

import numpy as np

from .qt_plots import compute_fft_spectrum, extract_significant_peaks

_SAFE_MATH_FUNCS: dict[str, Any] = {
    "abs": abs,
    "min": min,
    "max": max,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
    "atan2": math.atan2,
    "sinh": math.sinh,
    "cosh": math.cosh,
    "tanh": math.tanh,
    "exp": math.exp,
    "log": math.log,
    "log10": math.log10,
    "sqrt": math.sqrt,
    "floor": math.floor,
    "ceil": math.ceil,
    "clamp": lambda v, lo, hi: max(float(lo), min(float(hi), float(v))),
    "clip": lambda v, lo, hi: max(float(lo), min(float(hi), float(v))),
    "sign": lambda v: 1.0 if float(v) > 0.0 else (-1.0 if float(v) < 0.0 else 0.0),
    "pi": math.pi,
    "e": math.e,
}

_ALLOWED_BINOPS = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
    ast.FloorDiv: lambda a, b: a // b,
    ast.Mod: lambda a, b: a % b,
    ast.Pow: lambda a, b: a**b,
}

_ALLOWED_CMPOPS = {
    ast.Eq: lambda a, b: a == b,
    ast.NotEq: lambda a, b: a != b,
    ast.Lt: lambda a, b: a < b,
    ast.LtE: lambda a, b: a <= b,
    ast.Gt: lambda a, b: a > b,
    ast.GtE: lambda a, b: a >= b,
}


def compile_safe_expr(expr: str) -> ast.Expression:
    """Parse and whitelist-validate a scalar math expression for closed-loop rules."""
    tree = ast.parse((expr or "").strip(), mode="eval")
    for node in ast.walk(tree):
        if isinstance(
            node,
            (
                ast.Expression,
                ast.BinOp,
                ast.UnaryOp,
                ast.Compare,
                ast.IfExp,
                ast.BoolOp,
                ast.Call,
                ast.Subscript,
                ast.Constant,
                ast.Name,
                ast.Load,
                ast.Add,
                ast.Sub,
                ast.Mult,
                ast.Div,
                ast.FloorDiv,
                ast.Mod,
                ast.Pow,
                ast.USub,
                ast.UAdd,
                ast.Not,
                ast.And,
                ast.Or,
                ast.Eq,
                ast.NotEq,
                ast.Lt,
                ast.LtE,
                ast.Gt,
                ast.GtE,
            ),
        ):
            if isinstance(node, ast.Call):
                if not isinstance(node.func, ast.Name) or node.func.id not in _SAFE_MATH_FUNCS:
                    raise ValueError(f"表达式仅允许调用白名单数学函数: {ast.dump(node.func)}")
                if node.keywords:
                    raise ValueError("表达式函数调用不支持关键字参数")
            continue
        raise ValueError(f"表达式包含不允许的语法节点: {type(node).__name__}")
    return tree


def eval_safe_expr(tree: ast.Expression, env: dict[str, Any]) -> float:
    """Evaluate a validated AST expression cleanly without builtins."""

    def _ev(node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return _ev(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float, bool)):
                return float(node.value)
            raise ValueError("表达式仅允许数值常量")
        if isinstance(node, ast.Name):
            if node.id in env:
                return env[node.id]
            if node.id in _SAFE_MATH_FUNCS:
                return _SAFE_MATH_FUNCS[node.id]
            raise ValueError(f"未知表达式符号: {node.id}")
        if isinstance(node, ast.UnaryOp):
            v = _ev(node.operand)
            if isinstance(node.op, ast.USub):
                return -float(v)
            if isinstance(node.op, ast.UAdd):
                return +float(v)
            if isinstance(node.op, ast.Not):
                return 0.0 if float(v) else 1.0
        if isinstance(node, ast.BinOp):
            fn = _ALLOWED_BINOPS.get(type(node.op))
            if fn is None:
                raise ValueError(f"不支持的运算符: {type(node.op).__name__}")
            return float(fn(float(_ev(node.left)), float(_ev(node.right))))
        if isinstance(node, ast.Compare):
            left = float(_ev(node.left))
            for op, right_node in zip(node.ops, node.comparators):
                fn = _ALLOWED_CMPOPS.get(type(op))
                if fn is None:
                    raise ValueError("不支持的比较运算符")
                right = float(_ev(right_node))
                if not fn(left, right):
                    return 0.0
                left = right
            return 1.0
        if isinstance(node, ast.BoolOp):
            vals = [bool(_ev(v)) for v in node.values]
            res = all(vals) if isinstance(node.op, ast.And) else any(vals)
            return 1.0 if res else 0.0
        if isinstance(node, ast.IfExp):
            return float(_ev(node.body) if float(_ev(node.test)) != 0.0 else _ev(node.orelse))
        if isinstance(node, ast.Subscript):
            arr = _ev(node.value)
            idx_val = int(round(float(_ev(node.slice))))
            return float(arr[idx_val])
        if isinstance(node, ast.Call):
            fn = _SAFE_MATH_FUNCS.get(node.func.id)
            if not callable(fn):
                raise ValueError(f"不可调用函数: {node.func.id}")
            args = [float(_ev(a)) for a in node.args]
            return float(fn(*args))
        raise ValueError(f"不支持的表达式节点: {type(node).__name__}")

    val = float(_ev(tree))
    if not math.isfinite(val):
        raise ValueError("表达式计算产生了 NaN/Inf")
    return val


@dataclass
class OutputMapping:
    """Single controller/signal output channel mapping with hard safety clamp."""

    target: str = ""
    virtual_name: str = ""
    min_val: float | None = None
    max_val: float | None = None

    def clamp(self, value: float) -> tuple[float, bool]:
        fv = float(value)
        if not math.isfinite(fv):
            raise ValueError(f"输出 {self.virtual_name or self.target} 数值非法 ({value})")
        clamped = False
        if self.min_val is not None and fv < float(self.min_val):
            fv = float(self.min_val)
            clamped = True
        if self.max_val is not None and fv > float(self.max_val):
            fv = float(self.max_val)
            clamped = True
        return fv, clamped

    def to_dict(self) -> dict[str, Any]:
        return {
            "target": self.target,
            "virtual_name": self.virtual_name,
            "min": self.min_val,
            "max": self.max_val,
        }


def _apply_activation(vec: np.ndarray, act: str) -> np.ndarray:
    a = (act or "linear").strip().lower()
    if a in ("linear", "none", "identity"):
        return vec
    if a == "tanh":
        return np.tanh(vec)
    if a == "relu":
        return np.maximum(vec, 0.0)
    if a == "sigmoid":
        return 1.0 / (1.0 + np.exp(-np.clip(vec, -60.0, 60.0)))
    if a == "gelu":
        return 0.5 * vec * (1.0 + np.tanh(math.sqrt(2.0 / math.pi) * (vec + 0.044715 * (vec**3))))
    raise ValueError(f"不支持的激活函数: {act}")


def load_mlp_layers(params: dict[str, Any]) -> list[tuple[np.ndarray, np.ndarray, str]]:
    """Load MLP layers ``[(W, b, act), ...]`` from inline JSON dicts or a ``.json``/``.npz`` file."""
    raw_layers = params.get("layers")
    model_path = str(params.get("model_path", "") or "").strip()
    if raw_layers is None and model_path:
        p = Path(model_path).expanduser()
        if not p.is_file():
            raise FileNotFoundError(f"找不到模型权重文件: {p}")
        if p.suffix.lower() == ".npz":
            data = np.load(str(p), allow_pickle=False)
            idx = 0
            parsed: list[tuple[np.ndarray, np.ndarray, str]] = []
            while f"W{idx}" in data:
                w = np.asarray(data[f"W{idx}"], dtype=np.float64)
                b = np.asarray(data[f"b{idx}"] if f"b{idx}" in data else np.zeros(w.shape[0]), dtype=np.float64)
                act_key = f"act{idx}"
                act = str(data[act_key].item() if hasattr(data[act_key], "item") else data[act_key]) if act_key in data else (
                    "tanh" if f"W{idx + 1}" in data else "linear"
                )
                parsed.append((w, b.reshape(-1), act))
                idx += 1
            if not parsed:
                raise ValueError(f"{p.name} 中未找到 W0/b0 格式层权重")
            return parsed
        obj = json.loads(p.read_text(encoding="utf-8"))
        raw_layers = obj.get("layers", obj) if isinstance(obj, dict) else obj

    if not isinstance(raw_layers, list) or not raw_layers:
        raise ValueError("mlp 模式需要提供 layers 权重列表或 model_path (.json/.npz)")
    out: list[tuple[np.ndarray, np.ndarray, str]] = []
    for layer in raw_layers:
        w = np.asarray(layer["W"], dtype=np.float64)
        b = np.asarray(layer.get("b", np.zeros(w.shape[0])), dtype=np.float64).reshape(-1)
        act = str(layer.get("act", "linear"))
        if w.ndim != 2 or w.shape[0] != b.shape[0]:
            raise ValueError(f"MLP 层维度不匹配: W={w.shape}, b={b.shape}")
        out.append((w, b, act))
    return out


@dataclass
class InternalInjectorBinding:
    """In-process waveform generator or NumPy closed-loop controller."""

    id: str
    kind: str  # "sine" | "square" | "triangle" | "step" | "chirp" | "const" | "lqr" | "expr" | "mlp"
    inputs: list[str] = field(default_factory=list)
    outputs: list[OutputMapping] = field(default_factory=list)
    mode: str = "shadow"  # "shadow" | "write"
    params: dict[str, Any] = field(default_factory=dict)
    t_start: float = field(default_factory=time.monotonic)
    last_values: list[float] = field(default_factory=list)
    eval_count: int = 0
    _compiled_exprs: list[ast.Expression] = field(default_factory=list, repr=False)
    _mlp_layers: list[tuple[np.ndarray, np.ndarray, str]] = field(default_factory=list, repr=False)
    _k_mat: np.ndarray | None = field(default=None, repr=False)
    _ref_vec: np.ndarray | None = field(default=None, repr=False)
    _bias_vec: np.ndarray | None = field(default=None, repr=False)

    def prepare(self) -> None:
        k = (self.kind or "sine").strip().lower()
        self.kind = k
        if k == "expr":
            exprs = self.params.get("exprs")
            if exprs is None and "expr" in self.params:
                exprs = [self.params["expr"]]
            if not isinstance(exprs, list) or not exprs:
                raise ValueError("expr 模式需要提供 expr 或 exprs 列表")
            self._compiled_exprs = [compile_safe_expr(str(e)) for e in exprs]
        elif k == "lqr":
            if "K" not in self.params:
                raise ValueError("lqr 模式需要提供 K 增益矩阵")
            kmat = np.asarray(self.params["K"], dtype=np.float64)
            if kmat.ndim == 1:
                kmat = kmat.reshape(1, -1)
            self._k_mat = kmat
            ref = self.params.get("ref")
            self._ref_vec = np.asarray(ref, dtype=np.float64).reshape(-1) if ref is not None else np.zeros(kmat.shape[1])
            bias = self.params.get("offset")
            self._bias_vec = (
                np.asarray(bias, dtype=np.float64).reshape(-1)
                if bias is not None
                else np.zeros(kmat.shape[0])
            )
        elif k == "mlp":
            self._mlp_layers = load_mlp_layers(self.params)

    def evaluate(self, now_mono: float, input_values: list[float]) -> list[float]:
        t = max(0.0, float(now_mono) - self.t_start)
        k = self.kind
        n_out = max(1, len(self.outputs))

        if k in ("sine", "square", "triangle", "step", "chirp", "const"):
            amp = float(self.params.get("amp", 1.0))
            freq = float(self.params.get("freq", 1.0))
            offset = float(self.params.get("offset", 0.0))
            phase = float(self.params.get("phase", 0.0))
            if k == "const":
                val = float(self.params.get("value", offset))
            elif k == "sine":
                val = offset + amp * math.sin(2.0 * math.pi * freq * t + phase)
            elif k == "square":
                duty = max(0.01, min(0.99, float(self.params.get("duty", 0.5))))
                cyc = (freq * t + phase / (2.0 * math.pi)) % 1.0
                val = offset + (amp if cyc < duty else -amp)
            elif k == "triangle":
                cyc = (freq * t + phase / (2.0 * math.pi)) % 1.0
                tri = (4.0 * cyc - 1.0) if cyc < 0.5 else (3.0 - 4.0 * cyc)
                val = offset + amp * tri
            elif k == "step":
                t_step = float(self.params.get("step_time", 0.5))
                init = float(self.params.get("initial", offset))
                target_v = float(self.params.get("value", offset + amp))
                val = target_v if t >= t_step else init
            else:  # chirp
                f0 = float(self.params.get("freq", 0.5))
                f1 = float(self.params.get("freq_end", 10.0))
                dur = max(0.1, float(self.params.get("period", 5.0)))
                tc = t % dur
                inst_phase = 2.0 * math.pi * (f0 * tc + 0.5 * ((f1 - f0) / dur) * (tc**2)) + phase
                val = offset + amp * math.sin(inst_phase)
            raw_vals = [val] * n_out
        elif k == "lqr":
            assert self._k_mat is not None and self._ref_vec is not None and self._bias_vec is not None
            x = np.zeros(self._k_mat.shape[1], dtype=np.float64)
            take = min(len(input_values), x.shape[0])
            if take > 0:
                x[:take] = input_values[:take]
            u = -(self._k_mat @ (x - self._ref_vec)) + self._bias_vec
            raw_vals = [float(u[i]) for i in range(min(n_out, u.shape[0]))]
        elif k == "mlp":
            h = np.asarray(input_values, dtype=np.float64).reshape(-1)
            for w, b, act in self._mlp_layers:
                if h.shape[0] != w.shape[1]:
                    padded = np.zeros(w.shape[1], dtype=np.float64)
                    cnt = min(h.shape[0], w.shape[1])
                    padded[:cnt] = h[:cnt]
                    h = padded
                h = _apply_activation(w @ h + b, act)
            raw_vals = [float(h[i]) if i < h.shape[0] else 0.0 for i in range(n_out)]
        elif k == "expr":
            env: dict[str, Any] = {"t": t, "x": list(input_values)}
            for i, iv in enumerate(input_values):
                env[f"x{i}"] = float(iv)
            for nm, iv in zip(self.inputs, input_values):
                safe_nm = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in nm)
                env[safe_nm] = float(iv)
            raw_vals = [
                eval_safe_expr(self._compiled_exprs[min(i, len(self._compiled_exprs) - 1)], env)
                for i in range(n_out)
            ]
        else:
            raise ValueError(f"未知注入类型: {k}")

        out_clamped: list[float] = []
        for idx, mapping in enumerate(self.outputs):
            rv = raw_vals[idx] if idx < len(raw_vals) else raw_vals[-1]
            cv, _ = mapping.clamp(rv)
            out_clamped.append(cv)
        self.last_values = out_clamped
        self.eval_count += 1
        return out_clamped

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "inputs": list(self.inputs),
            "outputs": [o.to_dict() for o in self.outputs],
            "mode": self.mode,
            "eval_count": self.eval_count,
            "last_values": list(self.last_values),
        }


@dataclass
class ExternalPolicyBinding:
    """External PyTorch / ONNX / Python closed-loop controller session with watchdog."""

    id: str
    inputs: list[str]
    outputs: list[OutputMapping]
    mode: str = "shadow"  # "shadow" | "write"
    watchdog_ms: int = 500
    created_mono: float = field(default_factory=time.monotonic)
    last_step_mono: float = 0.0
    step_count: int = 0
    timed_out: bool = False
    last_outputs: list[float] = field(default_factory=list)
    last_clamped: list[bool] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "inputs": list(self.inputs),
            "outputs": [o.to_dict() for o in self.outputs],
            "mode": self.mode,
            "watchdog_ms": self.watchdog_ms,
            "step_count": self.step_count,
            "timed_out": self.timed_out,
            "last_outputs": list(self.last_outputs),
            "last_clamped": list(self.last_clamped),
        }


class ClosedLoopControllerHub:
    """Thread-safe registry managing built-in injectors and external neural-net bindings."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._injectors: dict[str, InternalInjectorBinding] = {}
        self._policies: dict[str, ExternalPolicyBinding] = {}

    def register_injector(self, binding: InternalInjectorBinding) -> InternalInjectorBinding:
        binding.prepare()
        with self._lock:
            self._injectors[binding.id] = binding
        return binding

    def remove_injector(self, inj_id: str) -> bool:
        with self._lock:
            return self._injectors.pop(inj_id, None) is not None

    def register_policy(self, policy: ExternalPolicyBinding) -> ExternalPolicyBinding:
        with self._lock:
            self._policies[policy.id] = policy
        return policy

    def remove_policy(self, pol_id: str) -> bool:
        with self._lock:
            return self._policies.pop(pol_id, None) is not None

    def list_injectors(self) -> list[InternalInjectorBinding]:
        with self._lock:
            return list(self._injectors.values())

    def list_policies(self) -> list[ExternalPolicyBinding]:
        with self._lock:
            return list(self._policies.values())

    def get_policy(self, pol_id: str) -> ExternalPolicyBinding | None:
        with self._lock:
            return self._policies.get(pol_id)

    def has_active_injectors(self) -> bool:
        with self._lock:
            return bool(self._injectors)

    def check_watchdogs(self, now_mono: float | None = None) -> list[str]:
        """Downgrade any stalled ``write`` external policies to ``shadow`` on timeout."""
        now = time.monotonic() if now_mono is None else float(now_mono)
        tripped: list[str] = []
        with self._lock:
            for pol in self._policies.values():
                if (
                    pol.mode == "write"
                    and pol.step_count > 0
                    and pol.last_step_mono > 0.0
                    and (now - pol.last_step_mono) * 1000.0 > max(50, int(pol.watchdog_ms))
                ):
                    pol.mode = "shadow"
                    pol.timed_out = True
                    tripped.append(pol.id)
        return tripped

    def emergency_stop(self) -> dict[str, int]:
        """Stop all injectors immediately and downgrade/clear write policies."""
        with self._lock:
            n_inj = len(self._injectors)
            self._injectors.clear()
            n_pol = 0
            for pol in self._policies.values():
                if pol.mode == "write":
                    pol.mode = "shadow"
                    n_pol += 1
        return {"stopped_injectors": n_inj, "downgraded_policies": n_pol}

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "injectors": [b.to_dict() for b in self._injectors.values()],
                "external_policies": [p.to_dict() for p in self._policies.values()],
            }


def build_output_mappings(
    prefix: str,
    binding_id: str,
    raw_outputs: list[dict[str, Any]] | None,
    *,
    default_target: str = "",
) -> list[OutputMapping]:
    """Normalize flexible AI output specification into clamped OutputMapping entries."""
    items = list(raw_outputs or [])
    if not items:
        items = [{"target": default_target}]
    mappings: list[OutputMapping] = []
    for idx, rec in enumerate(items):
        if isinstance(rec, str):
            rec = {"target": rec}
        target = str(rec.get("target", "") or "").strip()
        vname = str(rec.get("virtual_name", "") or "").strip() or f"{prefix}.{binding_id}.out{idx}"
        min_v = float(rec["min"]) if rec.get("min") is not None else None
        max_v = float(rec["max"]) if rec.get("max") is not None else None
        if min_v is not None and max_v is not None and min_v > max_v:
            raise ValueError(f"输出 {vname} 下限 {min_v} 大于上限 {max_v}")
        mappings.append(OutputMapping(target=target, virtual_name=vname, min_val=min_v, max_val=max_v))
    return mappings


def summarize_watch_waveform(
    item,
    *,
    window_s: float = 5.0,
    fft_top_k: int = 5,
    points: int = 0,
) -> dict[str, Any]:
    """Compute compact statistical + FFT spectral summary over the recent time window."""
    if item is None or item.sample_count <= 0:
        return {"name": getattr(getattr(item, "var", None), "name", ""), "sample_count": 0}
    ts = item.times_view()
    ys = item.disp_view()
    if len(ts) == 0:
        return {"name": item.var.name, "sample_count": 0}
    t_end = float(ts[-1])
    t_lo = t_end - max(0.05, float(window_s))
    i0 = int(np.searchsorted(ts, t_lo, side="left"))
    tw = ts[i0:]
    yw = ys[i0:]
    finite = np.isfinite(yw)
    if not np.any(finite):
        return {"name": item.var.name, "sample_count": 0}
    tf = tw[finite]
    yf = yw[finite]
    dt_span = float(tf[-1] - tf[0]) if len(tf) >= 2 else 0.0
    rate_hz = (len(tf) - 1) / dt_span if dt_span > 1e-9 else 0.0
    vmin = float(np.min(yf))
    vmax = float(np.max(yf))
    summary: dict[str, Any] = {
        "name": item.var.name,
        "sample_count": int(len(tf)),
        "t_start": round(float(tf[0]), 6),
        "t_end": round(float(tf[-1]), 6),
        "rate_hz": round(rate_hz, 2),
        "latest": float(yf[-1]),
        "min": vmin,
        "max": vmax,
        "mean": float(np.mean(yf)),
        "rms": float(np.sqrt(np.mean(yf * yf))),
        "vpp": vmax - vmin,
        "std": float(np.std(yf)),
    }
    if len(tf) >= 2 and dt_span > 1e-9:
        summary["slope"] = float((yf[-1] - yf[0]) / dt_span)

    if int(fft_top_k) > 0 and len(tf) >= 16:
        try:
            freqs, mags, _pk_f, _pk_val = compute_fft_spectrum(tf, yf, window_fn="Hann", remove_dc=True)
            peaks = extract_significant_peaks(freqs, mags, max_peaks=max(1, int(fft_top_k)))
            summary["fft_peaks"] = [
                {"freq_hz": round(float(f), 3), "amp": float(a)}
                for f, a in peaks
            ]
        except Exception:  # noqa: BLE001
            summary["fft_peaks"] = []

    if int(points) > 0:
        n_pts = min(int(points), len(tf), 256)
        idxs = np.linspace(0, len(tf) - 1, n_pts, dtype=np.int64)
        summary["samples"] = [
            [round(float(tf[k]), 6), float(yf[k])] for k in idxs
        ]
    return summary
