"""AI bridge tool executors & fast closed-loop policy step handler (#23)."""

from __future__ import annotations

import fnmatch
import math
from pathlib import Path
import time
from typing import Any

from .ai_engine import (
    ExternalPolicyBinding,
    InternalInjectorBinding,
    build_output_mappings,
    summarize_watch_waveform,
)
from .backend import (
    MockBackend,
    Var,
    apply_bitfield_write,
    format_var_values,
    pack_value,
    parse_formatted_value,
    resolve_pointer_var_addr,
    unpack_value,
)
from .core import (
    WatchItem,
    children_of,
    resolve_var,
)
from .elfsyms import load_code_resolver, load_dwarf_decl_locations
from .svd import build_mock_svd_device, discover_svd_files, extract_field, format_field_value, load_svd_file


def _err(code: str, message: str, **extra: Any) -> dict[str, Any]:
    out = {"ok": False, "error_code": code, "error": message}
    out.update(extra)
    return out


def _require_write_unlock(win: Any) -> dict[str, Any] | None:
    if bool(getattr(win, "_ai_write_unlocked", False)):
        return None
    return _err(
        "WRITE_LOCKED",
        "AI 写入与内核控制当前处于锁定状态（方案 X）。请在「AI 接口」对话框勾选「允许 AI 写入目标内存」后重试。",
        write_unlocked=False,
    )


def _json_num_or_list(vals: Any):
    if isinstance(vals, list):
        out = []
        for v in vals:
            if isinstance(v, (int, float)):
                fv = float(v)
                out.append(fv if math.isfinite(fv) else None)
            else:
                out.append(v)
        return out
    return vals


def build_ai_state(win: Any) -> dict[str, Any]:
    """Return a clean JSON-serializable snapshot of LiveDebug state."""
    backend = getattr(win, "backend", None)
    connected = bool(backend is not None and getattr(backend, "connected", False))
    probe_name = getattr(backend, "probe_tag", "") if backend is not None else getattr(win, "probe_type", "")
    bridge = getattr(win, "_ai_bridge", None)
    hub = getattr(win, "_ai_hub", None)

    sv = _find_svd_view(win)
    svd_dev = getattr(sv, "_device", None) if sv is not None else None
    svd_label = getattr(svd_dev, "name", "") if svd_dev is not None else ""

    watches: list[dict[str, Any]] = []
    with win._state_lock:
        watch_snap = list(win.watch)
    for w in watch_snap:
        kind = (
            "offline"
            if getattr(w, "_offline", False)
            else ("virtual" if (getattr(w, "_virtual_stream", False) or getattr(w, "_rtt_stream", False)) else "live")
        )
        watches.append(
            {
                "name": w.var.name,
                "addr": f"0x{w.var.addr:08X}" if w.var.addr else "0x00000000",
                "dtype": w.var.dtype,
                "count": int(w.var.count),
                "is_struct": bool(w.var.is_struct),
                "kind": kind,
                "visible": bool(w.visible),
                "samples": int(w.sample_count),
                "last_values": _json_num_or_list(list(w.last_vals)) if w.last_vals else [],
                "formatted": format_var_values(w.var, w.last_vals, w.last_raw) if (w.last_vals or w.last_raw) else "",
                "decl_file": getattr(w.var, "decl_file", ""),
                "decl_line": int(getattr(w.var, "decl_line", 0) or 0),
            }
        )

    windows = []
    for sw in getattr(win.stage, "windows", []):
        windows.append(
            {
                "win_id": sw.win_id,
                "kind": sw.kind,
                "tag": sw.short_tag,
                "title": sw.title,
                "minimized": bool(sw.minimized),
                "snap_zone": sw.snap_zone,
            }
        )

    elf_path = getattr(win, "elf_path", "")
    return {
        "ok": True,
        "connected": connected,
        "running": bool(getattr(win, "_running", False)),
        "paused": bool(getattr(win, "_paused", False)),
        "device": getattr(win, "device_name", ""),
        "probe": probe_name or getattr(win, "probe_type", ""),
        "elf": elf_path,
        "elf_path": elf_path,
        "svd": svd_label,
        "symbol_count": len(getattr(win, "symbols", []) or []),
        "write_unlocked": bool(getattr(win, "_ai_write_unlocked", False)),
        "bridge_running": bool(bridge.running) if bridge is not None else False,
        "bridge_port": int(bridge.port) if bridge is not None else 0,
        "bridge_calls": int(bridge.call_count) if bridge is not None else 0,
        "watch_count": len(watches),
        "watch": watches,
        "watches": watches,
        "window_count": len(windows),
        "windows": windows,
        "ai_engine": hub.snapshot() if hub is not None else {"injectors": [], "external_policies": []},
    }


def _symbol_to_dict(v: Var) -> dict[str, Any]:
    decl_file = str(getattr(v, "decl_file", "") or "")
    decl_line = int(getattr(v, "decl_line", 0) or 0)
    return {
        "name": v.name,
        "addr": f"0x{int(v.addr):08X}" if v.addr else "0x00000000",
        "size": int(v.total_bytes),
        "dtype": v.dtype,
        "count": int(v.count),
        "is_struct": bool(v.is_struct),
        "is_ptr": bool(v.is_ptr),
        "decl_file": decl_file,
        "decl_line": decl_line,
        "decl": f"{decl_file}:{decl_line}" if (decl_file and decl_line > 0) else "",
    }


def _ensure_virtual_watch(win: Any, name: str, color_hint: str = "") -> WatchItem:
    item = win._get_watch_item(name)
    if item is None:
        item = win._ensure_virtual_watch_var(name, color_hint=color_hint)
    return item


def _ensure_plot_var(win: Any, var_name: str) -> None:
    wv = win.wave_view
    if wv is None:
        sw = win._spawn_component("wave", focus=False, animate=False)
        wv = sw.content
    if wv is not None and var_name not in wv.canvas.selected_vars:
        wv.add_var(var_name)


def _read_var_fresh(win: Any, var: Var) -> tuple[list[float], bytes]:
    backend = getattr(win, "backend", None)
    if backend is None or not getattr(backend, "connected", False):
        raise RuntimeError("设备未连接")
    if var.is_dynamic_ptr:
        target_addr = resolve_pointer_var_addr(var, lambda a, s: backend.read(a, s))
        if target_addr is None:
            raise ValueError(f"{var.name} 当前指针为 NULL 或越界")
    else:
        target_addr = var.addr
    raw = backend.read(target_addr, var.total_bytes)
    vals = unpack_value(var, raw)
    return vals, raw


def _write_var_checked(
    win: Any,
    var: Var,
    value: Any,
    *,
    min_val: float | None = None,
    max_val: float | None = None,
) -> dict[str, Any]:
    backend = getattr(win, "backend", None)
    if backend is None or not getattr(backend, "connected", False):
        raise RuntimeError("设备未连接")

    if isinstance(value, str):
        values = parse_formatted_value(var, value)
    elif isinstance(value, (list, tuple)):
        values = [float(x) for x in value]
    else:
        values = [float(value)]

    if not values:
        raise ValueError(f"{var.name}: 写入值为空")

    clamped = False
    clipped: list[Any] = []
    for x in values:
        fx = float(x)
        if not math.isfinite(fx):
            raise ValueError(f"{var.name}: 拒绝非有限数值 ({x})")
        if min_val is not None and fx < min_val:
            fx = float(min_val)
            clamped = True
        if max_val is not None and fx > max_val:
            fx = float(max_val)
            clamped = True
        if var.dtype in ("u8", "i8", "u16", "i16", "u32", "i32", "u64", "i64"):
            clipped.append(int(round(fx)))
        else:
            clipped.append(fx)

    if var.is_dynamic_ptr:
        target_addr = resolve_pointer_var_addr(var, lambda a, s: backend.read(a, s))
        if target_addr is None:
            raise ValueError(f"{var.name} 当前指针为 NULL 或越界，无法写入")
    else:
        target_addr = var.addr

    if var.bit_size > 0:
        data = apply_bitfield_write(backend, target_addr, var, int(clipped[0]))
    else:
        data = pack_value(var, clipped)
        backend.write(target_addr, data)

    win._pose_var_cache.pop(var.name, None)
    win._child_last_vals.pop(var.name, None)
    item = win._get_watch_item(var.name)
    if item is not None:
        item.last_vals = list(clipped)
        item.last_raw = data

    return {
        "var": var.name,
        "name": var.name,
        "addr": f"0x{target_addr:08X}",
        "values": clipped,
        "clamped": clamped,
        "formatted": format_var_values(var, clipped, data),
    }


def _find_svd_view(win: Any):
    from .qt_mem_svd import SvdPeripheralView

    svs = win._all_views(SvdPeripheralView)
    return svs[0] if svs else None


def _cmd_get_state(win: Any, _args: dict[str, Any]) -> dict[str, Any]:
    return build_ai_state(win)


def _cmd_search_symbols(win: Any, args: dict[str, Any]) -> dict[str, Any]:
    query = str(args.get("query", "") or "").strip()
    has_decl = bool(args.get("has_decl", False))
    type_kind = str(args.get("type_kind", "all") or "all").strip().lower()
    expand = bool(args.get("expand", False))
    offset = max(0, int(args.get("offset", 0) or 0))
    limit = max(1, min(500, int(args.get("limit", 40) or 40)))

    pool: list[Var] = list(getattr(win, "symbols", []) or [])
    seen = {v.name for v in pool}
    for v in (getattr(win, "_child_vars", {}) or {}).values():
        if v.name not in seen:
            pool.append(v)
            seen.add(v.name)

    use_glob = any(ch in query for ch in "*?[]")
    q_low = query.lower()

    matches: list[Var] = []
    for v in pool:
        if type_kind == "struct" and not v.is_struct:
            continue
        if type_kind == "ptr" and not v.is_ptr:
            continue
        if type_kind == "scalar" and (v.is_struct or v.count != 1):
            continue
        if has_decl and not (getattr(v, "decl_file", "") and getattr(v, "decl_line", 0) > 0):
            continue
        if q_low:
            nm_low = v.name.lower()
            if use_glob:
                if not fnmatch.fnmatchcase(nm_low, q_low):
                    continue
            elif q_low not in nm_low:
                continue
        matches.append(v)

    matches.sort(key=lambda v: (0 if q_low and v.name.lower() == q_low else 1, v.name.lower()))
    page = matches[offset : offset + limit]
    syms_out: list[dict[str, Any]] = []
    for v in page:
        entry = _symbol_to_dict(v)
        if expand and (v.is_struct or v.count > 1):
            kids = children_of(v, limit=32)
            entry["children"] = [_symbol_to_dict(k) for k in kids]
        syms_out.append(entry)
    return {
        "ok": True,
        "total": len(matches),
        "offset": offset,
        "limit": limit,
        "symbols": syms_out,
    }


def _cmd_get_code_location(win: Any, args: dict[str, Any]) -> dict[str, Any]:
    var_name = str(args.get("var_name", "") or "").strip()
    addr_raw = args.get("addr") if "addr" in args else args.get("address")
    func_name = str(args.get("func_name", "") or "").strip()
    elf_path = str(getattr(win, "elf_path", "") or "").strip()

    res: dict[str, Any] = {"ok": True, "elf_path": elf_path}
    if var_name:
        var = resolve_var(var_name, win.symbols, win._child_vars)
        if var is None:
            return _err("SYMBOL_NOT_FOUND", f"未找到符号 {var_name}")
        dfile = str(getattr(var, "decl_file", "") or "")
        dline = int(getattr(var, "decl_line", 0) or 0)
        if (not dfile or dline <= 0) and elf_path:
            locs = load_dwarf_decl_locations(elf_path)
            if var.name in locs:
                dfile, dline = locs[var.name]
        res["var"] = {
            "name": var.name,
            "addr": f"0x{var.addr:08X}",
            "dtype": var.dtype,
            "decl_file": dfile,
            "decl_line": dline,
            "decl": f"{dfile}:{dline}" if (dfile and dline > 0) else "",
        }

    resolver = None
    if (addr_raw is not None or func_name) and elf_path:
        resolver = load_code_resolver(elf_path)

    if addr_raw is not None:
        addr_int = int(addr_raw, 0) if isinstance(addr_raw, str) else int(addr_raw)
        if resolver is not None:
            loc = resolver.resolve(addr_int)
            loc_dict = {
                "addr": f"0x{loc.addr:08X}",
                "function": loc.func,
                "offset": int(loc.offset),
                "file": loc.file,
                "line": int(loc.line),
                "formatted": loc.format(),
            }
        else:
            loc_dict = {"addr": f"0x{addr_int:08X}", "note": "无 ELF，无法解析源码行"}
        res["location"] = loc_dict
        res["address_location"] = loc_dict

    if func_name:
        if resolver is not None:
            hits = []
            fn_low = func_name.lower()
            for r_lo, r_sz, nm in getattr(resolver, "_funcs", []):
                if fn_low in nm.lower():
                    loc = resolver.resolve(r_lo)
                    hits.append(
                        {
                            "name": nm,
                            "addr": f"0x{r_lo:08X}",
                            "end": f"0x{r_lo + max(0, r_sz):08X}",
                            "file": loc.file,
                            "line": int(loc.line),
                        }
                    )
                    if len(hits) >= 20:
                        break
            res["functions"] = hits
        else:
            res["functions"] = []

    return res


def _cmd_read_snapshot(win: Any, args: dict[str, Any]) -> dict[str, Any]:
    names = [str(x).strip() for x in (args.get("names") or []) if str(x).strip()]
    include_watch = bool(args.get("include_watch", True if not names else False))
    fresh = bool(args.get("fresh", True))

    target_names: list[str] = list(dict.fromkeys(names))
    if include_watch:
        with win._state_lock:
            for w in win.watch:
                if w.var.name not in target_names:
                    target_names.append(w.var.name)

    values: dict[str, Any] = {}
    errors: dict[str, str] = {}
    backend_ok = win._backend_connected()

    for nm in target_names:
        w = win._get_watch_item(nm)
        if w is not None and (getattr(w, "_offline", False) or getattr(w, "_virtual_stream", False) or getattr(w, "_rtt_stream", False)):
            vals = list(w.last_vals) if w.last_vals else []
            values[nm] = {
                "values": _json_num_or_list(vals),
                "dtype": w.var.dtype,
                "source": "virtual_or_offline",
                "samples": int(w.sample_count),
                "last_t": float(w.times_view()[-1]) if w.sample_count > 0 else None,
            }
            continue

        var = (w.var if w is not None else None) or resolve_var(nm, win.symbols, win._child_vars)
        if var is None:
            errors[nm] = "未找到符号"
            continue
        if fresh and backend_ok and not getattr(win, "_paused", False):
            try:
                vals, raw = _read_var_fresh(win, var)
                values[nm] = {
                    "values": _json_num_or_list(vals),
                    "formatted": format_var_values(var, vals, raw),
                    "addr": f"0x{var.addr:08X}",
                    "dtype": var.dtype,
                    "source": "hardware_read",
                }
                continue
            except Exception as exc:  # noqa: BLE001
                errors[nm] = str(exc)
                continue
        if w is not None and (w.last_vals or w.last_raw):
            vals = list(w.last_vals)
            values[nm] = {
                "values": _json_num_or_list(vals),
                "formatted": format_var_values(w.var, vals, w.last_raw),
                "addr": f"0x{w.var.addr:08X}",
                "dtype": w.var.dtype,
                "source": "watch_cache",
                "last_t": float(w.times_view()[-1]) if w.sample_count > 0 else None,
            }
        elif backend_ok:
            try:
                vals, raw = _read_var_fresh(win, var)
                values[nm] = {
                    "values": _json_num_or_list(vals),
                    "formatted": format_var_values(var, vals, raw),
                    "addr": f"0x{var.addr:08X}",
                    "dtype": var.dtype,
                    "source": "hardware_read",
                }
            except Exception as exc:  # noqa: BLE001
                errors[nm] = str(exc)
        else:
            errors[nm] = "设备未连接且无缓存"

    return {"ok": True, "ts": time.time(), "values": values, "errors": errors}


def _cmd_analyze_wave(win: Any, args: dict[str, Any]) -> dict[str, Any]:
    raw_names = args.get("vars") if args.get("vars") is not None else args.get("names")
    names = [str(x).strip() for x in (raw_names or []) if str(x).strip()]
    window_s = max(0.05, float(args.get("window_s", 5.0) or 5.0))
    fft_top_k = max(0, min(20, int(args.get("fft_top_k", 5) or 0)))
    points = max(0, min(256, int(args.get("points", 0) or 0)))

    with win._state_lock:
        watch_list = list(win.watch)
    missing: list[str] = []
    if not names:
        items = [w for w in watch_list if w.sample_count > 0]
    else:
        by_nm = {w.var.name: w for w in watch_list}
        items = [by_nm[nm] for nm in names if nm in by_nm]
        missing = [nm for nm in names if nm not in by_nm]

    analysis = [
        summarize_watch_waveform(it, window_s=window_s, fft_top_k=fft_top_k, points=points)
        for it in items
    ]
    return {"ok": True, "window_s": window_s, "channels": analysis, "missing": missing}


def _cmd_read_svd(win: Any, args: dict[str, Any]) -> dict[str, Any]:
    if not win._backend_connected():
        return _err("NOT_CONNECTED", "请先连接调试探针或 Mock 后台后再读取外设寄存器。")
    periph_name = str(args.get("peripheral", "") or "").strip()
    reg_list = [str(x).strip().lower() for x in (args.get("registers") or []) if str(x).strip()]
    reg_single = str(args.get("register", "") or "").strip().lower()
    if reg_single:
        reg_list.append(reg_single)
    include_se = bool(
        args.get("include_side_effect")
        if "include_side_effect" in args
        else args.get("include_side_effects", False)
    )

    sv = _find_svd_view(win)
    dev = getattr(sv, "_device", None) if sv is not None else None
    if dev is None:
        svd_path = str(args.get("svd_path", "") or "").strip()
        if svd_path:
            dev = load_svd_file(svd_path)
        elif isinstance(win.backend, MockBackend):
            dev = build_mock_svd_device()
        else:
            extra_dirs = [str(Path(win.elf_path).parent)] if win.elf_path else []
            recents = [str(x) for x in ((win.cfg or {}).get("recent_svds") or []) if isinstance(x, str)]
            found = discover_svd_files(
                extra_dirs=extra_dirs,
                device_hint=getattr(win, "device_name", ""),
                recent_paths=recents,
            )
            if found:
                dev = load_svd_file(found[0][1])
    if dev is None:
        return _err("SVD_NOT_FOUND", "当前设备尚未加载 SVD 描述文件，请在界面打开外设寄存器视图选择 SVD 或传入 svd_path。")

    periphs = list(getattr(dev, "peripherals", []) or [])
    if not periph_name:
        return {
            "ok": True,
            "device": getattr(dev, "name", ""),
            "peripherals": [
                {
                    "name": p.name,
                    "base": f"0x{p.base_address:08X}",
                    "registers": len(p.registers),
                    "group": getattr(p, "group_name", ""),
                }
                for p in periphs
            ],
        }

    p_low = periph_name.lower()
    target_p = next((p for p in periphs if p.name.lower() == p_low), None)
    if target_p is None:
        target_p = next((p for p in periphs if p_low in p.name.lower()), None)
    if target_p is None:
        return _err("PERIPHERAL_NOT_FOUND", f"SVD 中未找到外设 {periph_name}")

    regs_out: list[dict[str, Any]] = []
    skipped_se: list[str] = []
    for reg in target_p.registers:
        if reg_list and not any(rf in reg.name.lower() for rf in reg_list):
            continue
        if not reg.readable:
            regs_out.append({"name": reg.name, "addr": f"0x{reg.addr:08X}", "access": "WO", "value": None})
            continue
        if reg.has_read_side_effect and not include_se:
            skipped_se.append(reg.name)
            continue
        try:
            raw = win._backend_read(reg.addr, reg.size_bytes)
            val = int.from_bytes(raw[: reg.size_bytes], "little", signed=False)
        except Exception as exc:  # noqa: BLE001
            regs_out.append({"name": reg.name, "addr": f"0x{reg.addr:08X}", "error": str(exc)})
            continue
        f_list = []
        for fld in reg.fields:
            fval = extract_field(val, fld)
            f_entry: dict[str, Any] = {
                "name": fld.name,
                "lsb": fld.bit_offset,
                "width": fld.bit_width,
                "value": fval,
                "formatted": format_field_value(fval, fld),
            }
            if fld.enums and fval in fld.enums:
                f_entry["enum"] = fld.enums[fval]
            f_list.append(f_entry)
        regs_out.append(
            {
                "name": reg.name,
                "addr": f"0x{reg.addr:08X}",
                "value": val,
                "hex": f"0x{val:0{reg.size_bytes * 2}X}",
                "fields": f_list,
            }
        )
    return {
        "ok": True,
        "peripheral": target_p.name,
        "base": f"0x{target_p.base_address:08X}",
        "skipped_side_effect_registers": skipped_se,
        "registers": regs_out,
    }


def _cmd_diagnose_fault(win: Any, args: dict[str, Any]) -> dict[str, Any]:
    if not win._backend_connected():
        return _err("NOT_CONNECTED", "请先连接调试探针或 Mock 后台再执行 HardFault 诊断。")
    scen = str(args.get("mock_scenario") or args.get("scenario") or "").strip()
    rep = win.diagnose_fault(scen)

    def _loc_dict(loc):
        if loc is None:
            return None
        return {
            "addr": f"0x{loc.addr:08X}",
            "function": loc.func,
            "offset": int(loc.offset),
            "file": loc.file,
            "line": int(loc.line),
            "formatted": loc.format(),
        }

    return {
        "ok": True,
        "device": rep.device,
        "target_mode": rep.target_mode,
        "in_fault": bool(rep.in_fault),
        "halted": bool(rep.halted),
        "summary": rep.summary,
        "vect_name": rep.vect_name,
        "stack_source": rep.stack_source,
        "stack_addr": f"0x{rep.stack_addr:08X}" if rep.stack_addr is not None else None,
        "fault_addr_label": rep.fault_addr_label,
        "fault_addr": f"0x{rep.fault_addr:08X}" if rep.fault_addr is not None else None,
        "fault_addr_valid": bool(rep.fault_addr_valid),
        "pc_location": _loc_dict(rep.pc_loc),
        "stacked_pc_location": _loc_dict(rep.stacked_pc_loc),
        "stacked_lr_location": _loc_dict(rep.stacked_lr_loc),
        "backtrace": [_loc_dict(loc) for loc in (rep.backtrace_locs or [])],
        "findings": [
            {
                "register": f.register,
                "bit": f.bit_name,
                "severity": f.severity,
                "title": f.title,
                "detail": f.detail,
            }
            for f in (rep.findings or [])
        ],
        "hints": list(rep.hints or []),
        "core_regs": {k: f"0x{v:08X}" for k, v in (rep.core_regs or {}).items()},
        "scb_regs": {k: f"0x{v:08X}" for k, v in (rep.scb_regs or {}).items()},
    }


def _find_rtt_views(win: Any, win_id: str = ""):
    from .qt_rtt import RttTerminalView

    if win_id:
        sw = win.stage.find_window(win_id)
        if sw is not None and isinstance(sw.content, RttTerminalView):
            return [sw.content]
    return win._all_views(RttTerminalView)


def _cmd_read_rtt(win: Any, args: dict[str, Any]) -> dict[str, Any]:
    lines_n = max(1, min(500, int(args.get("lines", 80) or 80)))
    win_id = str(args.get("win_id", "") or "").strip()
    grep_s = str(args.get("filter", "") or "").strip().lower()
    send_cmd = args.get("send_cmd")

    rvs = _find_rtt_views(win, win_id)
    sent_ok = False
    if send_cmd is not None:
        locked = _require_write_unlock(win)
        if locked is not None:
            return locked
        if not rvs:
            return _err("RTT_VIEW_NOT_OPEN", "请先打开并启动 RTT 终端后再发送 Down 命令。")
        rv0 = rvs[0]
        if not rv0._running:
            return _err("RTT_NOT_RUNNING", "RTT 终端尚未启动。")
        eol = str(rv0.eol_cb.currentData() or "\n")
        payload = (str(send_cmd) + eol).encode("utf-8")
        with rv0._transport_lock:
            tr = rv0._transport
            if tr is None or not tr.active:
                return _err("RTT_NOT_ACTIVE", "RTT 传输未激活。")
            tr.write_down(rv0._down_idx, payload)
        sent_ok = True

    term_lines: list[str] = []
    running_any = False
    stats: list[dict[str, Any]] = []
    for rv in rvs:
        running_any = running_any or bool(rv._running)
        stats.append(
            {
                "running": bool(rv._running),
                "stream_enabled": bool(rv._stream_enabled),
                "hz": round(float(rv._last_hz), 2),
                "kbps": round(float(rv._last_kbps), 2),
            }
        )
        for ts, _raw, plain in list(rv._lines):
            full = f"{ts}{plain}"
            if grep_s and grep_s not in full.lower():
                continue
            term_lines.append(full)
    term_lines = term_lines[-lines_n:]

    with win._state_lock:
        rtt_ch = [
            summarize_watch_waveform(w, window_s=5.0, fft_top_k=3, points=0)
            for w in win.watch
            if getattr(w, "_rtt_stream", False) or w.var.name.startswith("rtt.")
        ]
    return {
        "ok": True,
        "rtt_windows": len(rvs),
        "rtt_running": running_any,
        "sent_cmd": sent_ok,
        "stats": stats,
        "terminal_lines": term_lines,
        "stream_channels": rtt_ch,
    }


def _cmd_manage_window(win: Any, args: dict[str, Any]) -> dict[str, Any]:
    action = str(args.get("action", "list") or "list").strip().lower()
    kind = str(args.get("kind", "") or "").strip().lower()
    win_id = str(args.get("win_id", "") or "").strip()
    zone_alias = {
        "top_left": "tl",
        "top_right": "tr",
        "bottom_left": "bl",
        "bottom_right": "br",
    }
    raw_zone = args.get("snap_zone")
    snap_zone = zone_alias.get(str(raw_zone).strip().lower(), str(raw_zone).strip().lower()) if raw_zone else None
    title = args.get("title")

    valid_kinds = ("wave", "pose", "xy", "fft", "svd", "mem", "rtt")
    if action in ("spawn", "open"):
        if kind not in valid_kinds:
            return _err("INVALID_KIND", f"不支持的窗口类型 {kind!r}，可选: {', '.join(valid_kinds)}")
        sw = win._spawn_component(
            kind,
            snap_zone=snap_zone,
            title=str(title) if title else None,
            focus=True,
            animate=False,
        )
        return {"ok": True, "win_id": sw.win_id, "kind": sw.kind, "title": sw.title, "snap_zone": sw.snap_zone}

    if action in ("tile", "arrange"):
        raw_mode = str(args.get("tile_mode") or args.get("layout") or args.get("mode") or "grid").strip().lower()
        mode_map = {"grid": "grid", "side": "h", "h": "h", "stack": "cascade", "cascade": "cascade"}
        mode = mode_map.get(raw_mode, "grid")
        win._tile_windows(mode)
        return {"ok": True, "tiled": mode}

    if action == "list":
        return {"ok": True, "windows": build_ai_state(win)["windows"]}

    target_sw = win.stage.find_window(win_id) if win_id else None
    if target_sw is None and kind in valid_kinds:
        target_sw = next((sw for sw in win.stage.windows if sw.kind == kind), None)
    if target_sw is None:
        return _err("WINDOW_NOT_FOUND", f"未找到目标窗口 win_id={win_id!r} kind={kind!r}")

    if action == "close":
        wid = target_sw.win_id
        win._close_component_window(wid)
        return {"ok": True, "closed": wid}
    if action == "focus":
        win.stage.focus_window(target_sw.win_id)
        return {"ok": True, "focused": target_sw.win_id}
    if action == "minimize":
        win.stage.minimize_window(target_sw.win_id)
        return {"ok": True, "minimized": target_sw.win_id}
    if action == "restore":
        win.stage.restore_window(target_sw.win_id)
        return {"ok": True, "restored": target_sw.win_id}
    if action == "snap":
        zone = snap_zone or "full"
        win.stage.snap_window(target_sw.win_id, zone)
        return {"ok": True, "win_id": target_sw.win_id, "snap_zone": zone}
    return _err("INVALID_ACTION", f"不支持的窗口动作: {action}")


def _cmd_manage_watch(win: Any, args: dict[str, Any]) -> dict[str, Any]:
    action = str(args.get("action", "add") or "add").strip().lower()
    names = [str(x).strip() for x in (args.get("names") or []) if str(x).strip()]

    if action == "clear":
        with win._state_lock:
            existing_names = [w.var.name for w in win.watch]
        for nm in existing_names:
            win._remove_watch(nm)
        return {"ok": True, "cleared": len(existing_names)}

    if action == "clear_samples":
        win._clear_plots()
        return {"ok": True, "cleared_samples": True}

    if action == "set_format":
        fmt = str(args.get("fmt", "auto") or "auto").strip().lower()
        updated: list[str] = []
        missing: list[str] = []
        for nm in names:
            item = win._get_watch_item(nm)
            if item is None:
                missing.append(nm)
                continue
            item.set_display_format(fmt)
            updated.append(nm)
        win._sync_hud_and_views()
        return {"ok": True, "fmt": fmt, "updated": updated, "missing": missing}

    if action in ("add", "expand"):
        added: list[str] = []
        missing: list[str] = []
        expand_list: list[str] = []
        for nm in names:
            item = win._get_watch_item(nm)
            if item is None:
                var = resolve_var(nm, win.symbols, win._child_vars)
                if var is None:
                    missing.append(nm)
                    continue
                win._ensure_watch_var(var)
                added.append(var.name)
                if var.is_struct or action == "expand":
                    expand_list.append(var.name)
            elif action == "expand":
                expand_list.append(item.var.name)
        win._sync_hud_and_views()
        if expand_list:
            win.hud.expand_names(expand_list)
        return {"ok": True, "added": added, "expanded": expand_list, "missing": missing}

    if action == "remove":
        for nm in names:
            win._remove_watch(nm)
        return {"ok": True, "removed": names}

    if action == "collapse":
        collapsed: list[str] = []
        for nm in names:
            row = win.hud._root_rows.get(nm) or win.hud._all_child_by_name.get(nm)
            if row is not None and row._expanded:
                win.hud._toggle_expand(row.var, row)
                collapsed.append(nm)
        return {"ok": True, "collapsed": collapsed}

    return _err("INVALID_ACTION", f"不支持的观测动作: {action}")


def _cmd_bind_plots(win: Any, args: dict[str, Any]) -> dict[str, Any]:
    from .qt_plots import FFTView, XYPlotView
    from .qt_wave import WaveView

    plot_type = str(args.get("target") or args.get("plot_type") or "wave").strip().lower()
    win_id = str(args.get("win_id", "") or "").strip()
    open_missing = bool(args.get("open_if_missing", True))

    def _get_target_view(cls, kind_name: str):
        if win_id:
            sw = win.stage.find_window(win_id)
            if sw is not None and isinstance(sw.content, cls):
                return sw, sw.content
        for sw in win.stage.windows:
            if isinstance(sw.content, cls):
                return sw, sw.content
        if open_missing:
            sw = win._spawn_component(kind_name, focus=True, animate=False)
            return sw, sw.content
        return None, None

    if plot_type == "wave":
        sw, wv = _get_target_view(WaveView, "wave")
        if wv is None:
            return _err("WINDOW_NOT_FOUND", "未打开波形图窗口")
        vars_list = [str(v).strip() for v in (args.get("vars") or []) if str(v).strip()]
        single_var = str(args.get("var", "") or "").strip()
        if single_var and single_var not in vars_list:
            vars_list.append(single_var)
        remove_list = [str(v).strip() for v in (args.get("remove") or []) if str(v).strip()]
        for nm in remove_list:
            wv.remove_var(nm)
        for nm in vars_list:
            if not (nm.startswith("ai.") or nm.startswith("nn.") or nm.startswith("rtt.")):
                win._ensure_watch_name(nm)
            wv.add_var(nm)
        if args.get("subplot_count") is not None:
            wv.set_subplot_count(max(1, min(6, int(args["subplot_count"]))))
        if single_var and args.get("subplot") is not None:
            sp = max(0, min(5, int(args["subplot"])))
            if wv.canvas.subplot_count < sp + 1:
                wv.set_subplot_count(sp + 1)
            wv.canvas.assign_var_subplot(single_var, sp)
        subplots = args.get("subplots")
        if isinstance(subplots, dict):
            for nm, pane_i in subplots.items():
                snm = str(nm).strip()
                if snm:
                    sp = max(0, min(5, int(pane_i)))
                    if wv.canvas.subplot_count < sp + 1:
                        wv.set_subplot_count(sp + 1)
                    wv.canvas.assign_var_subplot(snm, sp)
        norm_arg = args.get("normalize") if "normalize" in args else args.get("normalized")
        if isinstance(norm_arg, dict):
            for nm, flag in norm_arg.items():
                wv.canvas.set_var_normalized(str(nm).strip(), bool(flag))
        elif isinstance(norm_arg, bool):
            for nm in (vars_list or wv.watched_names()):
                wv.canvas.set_var_normalized(nm, norm_arg)
        if args.get("win_secs") is not None:
            wv.canvas.win_secs = max(0.1, float(args["win_secs"]))
            if hasattr(wv, "win_spin"):
                wv.win_spin.setValue(wv.canvas.win_secs)
        wv.canvas.update()
        win._sync_hud_and_views()
        return {
            "ok": True,
            "win_id": sw.win_id,
            "plot_type": "wave",
            "vars": wv.watched_names(),
            "subplots": dict(wv.canvas.channel_subplot),
        }

    if plot_type == "xy":
        sw, xv = _get_target_view(XYPlotView, "xy")
        if xv is None:
            return _err("WINDOW_NOT_FOUND", "未打开 XY 相图窗口")
        if args.get("x_var") is not None:
            xv.set_x_var(str(args["x_var"]).strip())
        if args.get("y_var") is not None:
            xv.set_y_var(str(args["y_var"]).strip())
        return {"ok": True, "win_id": sw.win_id, "plot_type": "xy", "x_var": xv.canvas.x_var, "y_var": xv.canvas.y_var}

    if plot_type == "fft":
        sw, fv = _get_target_view(FFTView, "fft")
        if fv is None:
            return _err("WINDOW_NOT_FOUND", "未打开 FFT 频谱窗口")
        for nm in (args.get("remove") or []):
            fv.remove_var(str(nm).strip())
        add_list = [str(v).strip() for v in (args.get("vars") or []) if str(v).strip()]
        if args.get("var"):
            sv_nm = str(args["var"]).strip()
            if sv_nm and sv_nm not in add_list:
                add_list.append(sv_nm)
        for nm in add_list:
            fv.add_var(nm)
        return {"ok": True, "win_id": sw.win_id, "plot_type": "fft", "vars": fv.watched_names()}

    return _err("INVALID_PLOT_TYPE", f"未知图表类型 {plot_type!r}，可选: wave, xy, fft")


def _cmd_bind_pose(win: Any, args: dict[str, Any]) -> dict[str, Any]:
    from .qt_pose import MODE_E1, MODE_E3, MODE_M4, MODE_Q1, MODE_Q4, MODE_R9, PoseView

    win_id = str(args.get("win_id", "") or "").strip()
    sw = win.stage.find_window(win_id) if win_id else None
    if sw is None or not isinstance(sw.content, PoseView):
        sw = next((s for s in win.stage.windows if isinstance(s.content, PoseView)), None)
    if sw is None:
        sw = win._spawn_component("pose", focus=True, animate=False)
    pv: PoseView = sw.content

    if bool(args.get("add_object") or args.get("new_object")) or not pv.pose_objs:
        pv._obj_add()
    elif args.get("object_idx") is not None:
        idx = int(args["object_idx"])
        if 0 <= idx < len(pv.pose_objs):
            pv.pose_sel = idx
            pv._refresh_obj_cb()
            pv._obj_load(idx)

    model_path = str(args.get("model_path", "") or "").strip()
    if model_path:
        pv.file_path = model_path
        pv.file_lbl.setText(Path(model_path).name)
        pv.model_cb.setCurrentText("文件")
    elif args.get("shape") is not None or args.get("model") is not None:
        raw_shape = str(args.get("shape") if "shape" in args else args.get("model")).strip()
        shape_map = {
            "cube": "正方体",
            "box": "正方体",
            "sphere": "球",
            "none": "无",
            "file": "文件",
            "mesh": "文件",
        }
        pv.model_cb.setCurrentText(shape_map.get(raw_shape.lower(), raw_shape))

    mode_in = str(args.get("mode", "") or "").strip()
    mode_map = {
        "q1": MODE_Q1,
        "quat_vec": MODE_Q1,
        "quaternion": MODE_Q1,
        "q4": MODE_Q4,
        "quat_scalar": MODE_Q4,
        "e1": MODE_E1,
        "euler_vec": MODE_E1,
        "euler": MODE_E1,
        "e3": MODE_E3,
        "euler_scalar": MODE_E3,
        "r9": MODE_R9,
        "rot_mat": MODE_R9,
        "m4": MODE_M4,
        "mat4": MODE_M4,
    }
    if mode_in:
        resolved_mode = mode_map.get(mode_in.lower(), mode_in)
        if resolved_mode in (MODE_Q1, MODE_Q4, MODE_E1, MODE_E3, MODE_R9, MODE_M4):
            pv.mode_cb.setCurrentText(resolved_mode)

    bindings = args.get("bindings") or {}
    if isinstance(bindings, dict):
        slot_aliases = {
            "q": "q_single",
            "quat": "q_single",
            "qw": "q_w",
            "qx": "q_x",
            "qy": "q_y",
            "qz": "q_z",
            "e": "e_single",
            "euler": "e_single",
            "roll": "e_roll",
            "yaw": "e_yaw",
            "pitch": "e_pitch",
            "px": "pos_x",
            "py": "pos_y",
            "pz": "pos_z",
        }
        valid_slots = {
            "pos_x", "pos_y", "pos_z",
            "q_single", "q_w", "q_x", "q_y", "q_z",
            "r9", "m4",
            "e_single", "e_roll", "e_yaw", "e_pitch",
        }
        for raw_slot, raw_var in bindings.items():
            var_name = str(raw_var or "").strip()
            if not var_name:
                continue
            slot = slot_aliases.get(str(raw_slot).strip().lower(), str(raw_slot).strip())
            if slot not in valid_slots:
                continue
            win._ensure_watch_name(var_name)
            pv.bind_variable(slot, var_name)

    if args.get("follow") is not None:
        pv.follow_idx = pv.pose_sel if bool(args["follow"]) else -1
        pv._refresh_follow_cb()
    if args.get("trail") is not None:
        tr = args["trail"]
        if isinstance(tr, bool):
            pv.trail_spin.setValue(2.0 if tr else 0.1)
            if not tr:
                pv.obj_trails.clear()
        else:
            pv.trail_spin.setValue(max(0.1, min(60.0, float(tr))))

    pv.store_current()
    pv.redraw_now()
    win._sync_hud_and_views()
    return {
        "ok": True,
        "win_id": sw.win_id,
        "object_idx": pv.pose_sel,
        "mode": pv.mode_cb.currentText(),
        "bindings": dict(bindings) if isinstance(bindings, dict) else {},
    }


def _cmd_batch(win: Any, args: dict[str, Any]) -> dict[str, Any]:
    raw_cmds = args.get("commands")
    if not isinstance(raw_cmds, list):
        return _err("INVALID_ARGS", "ld_batch 需要 commands 列表")
    results: list[dict[str, Any]] = []
    all_ok = True
    for entry in raw_cmds[:32]:
        if not isinstance(entry, dict):
            results.append(_err("INVALID_ENTRY", "命令项必须是对象"))
            all_ok = False
            continue
        sub_name = str(entry.get("command", "") or entry.get("name", "")).strip()
        if sub_name in ("batch", "ld_batch"):
            results.append(_err("NESTED_BATCH_FORBIDDEN", "禁止在 ld_batch 内递归调用 batch"))
            all_ok = False
            continue
        sub_args = entry.get("args") if isinstance(entry.get("args"), dict) else {}
        res = execute_ai_tool(win, sub_name, sub_args)
        results.append({"command": sub_name, **res})
        if not res.get("ok", False):
            all_ok = False
    return {"ok": all_ok, "count": len(results), "results": results}


def _cmd_write_vars(win: Any, args: dict[str, Any]) -> dict[str, Any]:
    locked = _require_write_unlock(win)
    if locked is not None:
        return locked
    if not win._backend_connected():
        return _err("NOT_CONNECTED", "请先连接调试探针或 Mock 后台后再写入变量。")

    writes = args.get("writes")
    if not isinstance(writes, list) or not writes:
        if ("var" in args or "name" in args) and "value" in args:
            writes = [args]
        else:
            return _err("INVALID_ARGS", "请提供 writes 列表: [{name, value, min?, max?}]")

    done_list: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for entry in writes:
        if not isinstance(entry, dict):
            continue
        nm = str(entry.get("name", "") or entry.get("var", "")).strip()
        val = entry.get("value")
        min_v = entry.get("min")
        max_v = entry.get("max")
        var = resolve_var(nm, win.symbols, win._child_vars)
        if var is None:
            w = win._get_watch_item(nm)
            var = w.var if w is not None else None
        if var is None:
            errors.append({"name": nm, "error": f"未找到变量 {nm}"})
            continue
        if getattr(var, "is_struct", False) and not getattr(var, "bit_size", 0):
            errors.append({"name": nm, "error": "结构体根节点不支持整块写入，请指定具体叶成员"})
            continue
        try:
            res = _write_var_checked(
                win,
                var,
                val,
                min_val=float(min_v) if min_v is not None else None,
                max_val=float(max_v) if max_v is not None else None,
            )
            done_list.append(res)
            win._log(f"AI 写入 {res['name']} = {res['formatted']}", "ok")
        except Exception as exc:  # noqa: BLE001
            errors.append({"name": nm, "error": str(exc)})

    if done_list:
        win._sync_hud_and_views()
    return {"ok": len(errors) == 0, "written": done_list, "errors": errors}


def _normalize_output_dicts(raw_outputs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    norm: list[dict[str, Any]] = []
    for rec in raw_outputs:
        if isinstance(rec, str):
            norm.append({"target": rec})
            continue
        if not isinstance(rec, dict):
            continue
        d = dict(rec)
        if "virtual" in d and "virtual_name" not in d:
            d["virtual_name"] = d["virtual"]
        norm.append(d)
    return norm


def _cmd_inject_signal(win: Any, args: dict[str, Any]) -> dict[str, Any]:
    action = str(args.get("action", "set") or "set").strip().lower()
    inj_id = str(args.get("id", "sig0") or "sig0").strip()

    if action == "list":
        return {"ok": True, "injectors": [b.to_dict() for b in win._ai_hub.list_injectors()]}

    if action in ("remove", "stop"):
        removed = win._ai_hub.remove_injector(inj_id)
        win._sync_ai_timers()
        return {"ok": True, "stopped": inj_id, "existed": removed}

    kind = str(args.get("kind", "sine") or "sine").strip().lower()
    mode = str(args.get("mode", "shadow") or "shadow").strip().lower()
    if mode not in ("shadow", "write"):
        return _err("INVALID_MODE", f"无效模式 {mode!r}，可选 shadow / write")
    if mode == "write":
        locked = _require_write_unlock(win)
        if locked is not None:
            return locked
        if not win._backend_connected():
            return _err("NOT_CONNECTED", "实机 write 模式需要先连接调试探针或 Mock 后台。")

    inputs = [str(x).strip() for x in (args.get("inputs") or []) if str(x).strip()]
    target = str(args.get("target", "") or "").strip()
    raw_outputs = args.get("outputs")
    if isinstance(raw_outputs, list) and raw_outputs:
        outputs = build_output_mappings("ai", inj_id, _normalize_output_dicts(raw_outputs), default_target=target)
    else:
        outputs = build_output_mappings(
            "ai",
            inj_id,
            [
                {
                    "target": target,
                    "virtual_name": str(args.get("virtual_name") or args.get("virtual") or f"ai.{inj_id}.out0"),
                    "min": args.get("min"),
                    "max": args.get("max"),
                }
            ],
        )

    if mode == "write":
        missing_targets = []
        for om in outputs:
            if not om.target or resolve_var(om.target, win.symbols, win._child_vars) is None:
                missing_targets.append(om.target or "<empty>")
        if missing_targets:
            return _err("TARGET_NOT_FOUND", f"未找到写入目标变量: {', '.join(missing_targets)}")

    params = dict(args.get("params") or {})
    for k in (
        "amp",
        "freq",
        "freq_hz",
        "freq_end",
        "f0_hz",
        "f1_hz",
        "offset",
        "bias",
        "phase",
        "phase_deg",
        "duty",
        "step_time",
        "step_t",
        "initial",
        "period",
        "duration_s",
        "value",
        "expr",
        "exprs",
        "K",
        "ref",
        "layers",
        "model_path",
    ):
        if k in args and k not in params:
            params[k] = args[k]
    if "freq" not in params:
        if "freq_hz" in params:
            params["freq"] = params["freq_hz"]
        elif "f0_hz" in params:
            params["freq"] = params["f0_hz"]
    if "freq_end" not in params and "f1_hz" in params:
        params["freq_end"] = params["f1_hz"]
    if "offset" not in params and "bias" in params:
        params["offset"] = params["bias"]
    if "phase" not in params and "phase_deg" in params:
        params["phase"] = math.radians(float(params["phase_deg"]))
    if "step_time" not in params and "step_t" in params:
        params["step_time"] = params["step_t"]
    if "period" not in params and "duration_s" in params:
        params["period"] = params["duration_s"]

    binding = InternalInjectorBinding(
        id=inj_id,
        kind=kind,
        inputs=inputs,
        outputs=outputs,
        mode=mode,
        params=params,
    )
    try:
        binding.prepare()
        binding.evaluate(binding.t_start, [0.0] * len(inputs))
    except Exception as exc:  # noqa: BLE001
        return _err("INJECTOR_CONFIG_ERROR", str(exc))

    win._ai_hub.register_injector(binding)
    virt_names = [om.virtual_name for om in outputs]
    for vn in virt_names:
        _ensure_virtual_watch(win, vn)
    if bool(args.get("auto_plot", args.get("plot", True))):
        for vn in virt_names:
            _ensure_plot_var(win, vn)
        for om in outputs:
            if om.target and resolve_var(om.target, win.symbols, win._child_vars) is not None:
                _ensure_watch_name_safe(win, om.target)
    win._sync_ai_timers()
    win._log(f"AI 注入启动 [{mode}] {inj_id} ({kind}) -> {', '.join(virt_names)}", "info")
    return {"ok": True, "injector": binding.to_dict(), "virtual_channels": virt_names}


def _ensure_watch_name_safe(win: Any, nm: str) -> None:
    try:
        win._ensure_watch_name(nm)
        _ensure_plot_var(win, nm)
    except Exception:  # noqa: BLE001
        pass


def _cmd_bind_external_policy(win: Any, args: dict[str, Any]) -> dict[str, Any]:
    action = str(args.get("action", "register") or "register").strip().lower()
    pol_id = str(args.get("id", "nn0") or "nn0").strip()

    if action == "list":
        return {"ok": True, "policies": [p.to_dict() for p in win._ai_hub.list_policies()]}

    if action in ("remove", "stop"):
        removed = win._ai_hub.remove_policy(pol_id)
        return {"ok": True, "stopped": pol_id, "existed": removed}

    mode = str(args.get("mode", "shadow") or "shadow").strip().lower()
    if mode not in ("shadow", "write"):
        return _err("INVALID_MODE", f"无效模式 {mode!r}，可选 shadow / write")
    if mode == "write":
        locked = _require_write_unlock(win)
        if locked is not None:
            return locked
        if not win._backend_connected():
            return _err("NOT_CONNECTED", "实机 write 模式需要先连接调试探针或 Mock 后台。")

    inputs = [str(x).strip() for x in (args.get("inputs") or []) if str(x).strip()]
    raw_outputs = args.get("outputs")
    if not isinstance(raw_outputs, list) or not raw_outputs:
        target = str(args.get("target", "") or "").strip()
        raw_outputs = [
            {
                "target": target,
                "virtual_name": str(args.get("virtual_name") or args.get("virtual") or f"nn.{pol_id}.out0"),
                "min": args.get("min"),
                "max": args.get("max"),
            }
        ]
    outputs = build_output_mappings("nn", pol_id, _normalize_output_dicts(raw_outputs))
    if mode == "write":
        missing = [om.target or "<empty>" for om in outputs if not om.target or resolve_var(om.target, win.symbols, win._child_vars) is None]
        if missing:
            return _err("TARGET_NOT_FOUND", f"未找到写入目标变量: {', '.join(missing)}")

    watchdog_ms = max(50, int(args.get("watchdog_ms", 500) or 500))
    policy = ExternalPolicyBinding(
        id=pol_id,
        inputs=inputs,
        outputs=outputs,
        mode=mode,
        watchdog_ms=watchdog_ms,
    )
    win._ai_hub.register_policy(policy)

    for nm in inputs:
        _ensure_watch_name_safe(win, nm)
    virt_names = [om.virtual_name for om in outputs]
    for vn in virt_names:
        _ensure_virtual_watch(win, vn)
    if bool(args.get("auto_plot", args.get("plot", True))):
        for vn in virt_names:
            _ensure_plot_var(win, vn)
        for om in outputs:
            if om.target and resolve_var(om.target, win.symbols, win._child_vars) is not None:
                _ensure_watch_name_safe(win, om.target)

    win._sync_ai_timers()
    win._log(f"外部策略绑定 [{mode}] {pol_id}: {len(inputs)} 入 -> {', '.join(virt_names)}", "info")
    return {
        "ok": True,
        "policy": policy.to_dict(),
        "step_endpoint": f"POST /controller/step  (id={pol_id!r})",
        "virtual_channels": virt_names,
    }


def _cmd_emergency_stop(win: Any, _args: dict[str, Any]) -> dict[str, Any]:
    res = win._ai_emergency_stop()
    return {"ok": True, **res}


def _cmd_probe_control(win: Any, args: dict[str, Any]) -> dict[str, Any]:
    action = str(args.get("action", "status") or "status").strip().lower()
    if action == "status":
        st = build_ai_state(win)
        return {
            "ok": True,
            "connected": st["connected"],
            "running": st["running"],
            "paused": st["paused"],
            "device": st["device"],
            "probe": st["probe"],
            "write_unlocked": st["write_unlocked"],
        }

    if action in ("start_polling", "start_poll"):
        if not win._backend_connected():
            return _err("NOT_CONNECTED", "请先连接探针或 Mock 后台再开始采样。")
        win._start_polling()
        return {"ok": True, "action": "start_polling", "running": bool(win._running)}

    if action in ("stop_polling", "stop_poll"):
        win._stop_polling()
        return {"ok": True, "action": "stop_polling", "running": bool(win._running)}

    if action == "connect":
        mode = str(args.get("mode", "attach") or "attach").strip().lower()
        if mode == "download":
            locked = _require_write_unlock(win)
            if locked is not None:
                return locked
        if not win._backend_connected():
            win._toggle_connect(mode)
        return {"ok": True, "action": "connect", "mode": mode, "connected": win._backend_connected()}

    # Mutating / hardware-impacting operations require Scheme X unlock
    locked = _require_write_unlock(win)
    if locked is not None:
        return locked

    if action == "disconnect":
        if win._backend_connected():
            win._stop_session()
        return {"ok": True, "action": "disconnect", "connected": win._backend_connected()}

    if not win._backend_connected():
        return _err("NOT_CONNECTED", "探针未连接")

    if action in ("rtt_start", "rtt_stop", "rtt_send"):
        win_id = str(args.get("win_id", "") or "").strip()
        rvs = _find_rtt_views(win, win_id)
        if not rvs and action == "rtt_start":
            sw = win._spawn_component("rtt", focus=True, animate=False)
            rvs = [sw.content]
        if not rvs:
            return _err("RTT_VIEW_NOT_OPEN", "未找到打开的 RTT 终端窗口。")
        rv0 = rvs[0]
        if action == "rtt_start":
            ok = bool(rv0.start_rtt())
            return {"ok": ok, "action": "rtt_start", "running": bool(rv0._running)}
        if action == "rtt_stop":
            rv0.stop_rtt()
            return {"ok": True, "action": "rtt_stop", "running": bool(rv0._running)}
        rtt_cmd = str(args.get("rtt_cmd", "") or args.get("cmd", "") or "")
        if not rv0._running:
            return _err("RTT_NOT_RUNNING", "RTT 终端尚未启动。")
        eol = str(rv0.eol_cb.currentData() or "\n")
        payload = (rtt_cmd + eol).encode("utf-8")
        with rv0._transport_lock:
            tr = rv0._transport
            if tr is None or not tr.active:
                return _err("RTT_NOT_ACTIVE", "RTT 传输未激活。")
            written = tr.write_down(rv0._down_idx, payload)
        return {"ok": True, "action": "rtt_send", "written": int(written)}

    if action == "pause":
        if not win._paused:
            win._toggle_pause()
        return {"ok": True, "action": "pause", "paused": bool(win._paused)}
    if action == "resume":
        if win._paused:
            win._toggle_pause()
        return {"ok": True, "action": "resume", "paused": bool(win._paused)}
    if action in ("reset_run", "reset_halt"):
        ok = bool(win.reset_mcu(halt=(action == "reset_halt")))
        return {"ok": ok, "action": action, "paused": bool(win._paused)}

    return _err("INVALID_ACTION", f"不支持的控制动作: {action}")


_HANDLERS = {
    "ld_get_state": _cmd_get_state,
    "ld_search_symbols": _cmd_search_symbols,
    "ld_get_code_location": _cmd_get_code_location,
    "ld_read_snapshot": _cmd_read_snapshot,
    "ld_analyze_wave": _cmd_analyze_wave,
    "ld_read_svd": _cmd_read_svd,
    "ld_diagnose_fault": _cmd_diagnose_fault,
    "ld_read_rtt": _cmd_read_rtt,
    "ld_manage_window": _cmd_manage_window,
    "ld_manage_watch": _cmd_manage_watch,
    "ld_bind_plots": _cmd_bind_plots,
    "ld_bind_pose": _cmd_bind_pose,
    "ld_batch": _cmd_batch,
    "ld_write_vars": _cmd_write_vars,
    "ld_inject_signal": _cmd_inject_signal,
    "ld_bind_external_policy": _cmd_bind_external_policy,
    "ld_emergency_stop": _cmd_emergency_stop,
    "ld_probe_control": _cmd_probe_control,
}


def execute_ai_tool(win: Any, canonical_name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch a canonical ``ld_*`` tool on the Qt main thread."""
    from .ai_bridge import canonical_tool_name

    name = canonical_tool_name(canonical_name)
    fn = _HANDLERS.get(name)
    if fn is None:
        return _err("UNKNOWN_TOOL", f"未知 AI 工具或命令: {canonical_name}")
    return fn(win, dict(args or {}))


def step_external_policy(win: Any, payload: dict[str, Any]) -> dict[str, Any]:
    """Thread-safe fast closed-loop step handler for external PyTorch / NN processes."""
    if getattr(win, "_closing", False):
        return _err("WINDOW_CLOSING", "主窗口正在关闭")
    pol_id = str(payload.get("id", "nn0") or "nn0").strip()
    policy = win._ai_hub.get_policy(pol_id)
    if policy is None:
        return _err("POLICY_NOT_FOUND", f"策略 {pol_id!r} 尚未注册，请先调用 ld_bind_external_policy。")

    raw_outputs = payload.get("outputs")
    if not isinstance(raw_outputs, list) or not raw_outputs:
        return _err("INVALID_OUTPUTS", "POST /controller/step 需要非空 outputs 数值列表")
    if len(raw_outputs) != len(policy.outputs):
        return _err(
            "DIMENSION_MISMATCH",
            f"策略 {pol_id} 需要 {len(policy.outputs)} 路输出，实际收到 {len(raw_outputs)} 路",
        )

    now = time.monotonic()
    policy.last_step_mono = now
    policy.step_count += 1
    policy.timed_out = False
    seq = int(payload.get("seq", policy.step_count) or policy.step_count)

    applied: list[dict[str, Any]] = []
    clamped_vals: list[float] = []
    for om, raw_v in zip(policy.outputs, raw_outputs):
        try:
            cval, was_clamped = om.clamp(float(raw_v))
        except ValueError as exc:
            return _err("NON_FINITE_OUTPUT", str(exc))
        clamped_vals.append(cval)
        applied.append(
            {
                "target": om.target,
                "virtual_name": om.virtual_name,
                "raw": float(raw_v),
                "value": cval,
                "clamped": was_clamped,
            }
        )
    policy.last_outputs = list(clamped_vals)
    policy.last_clamped = [bool(x["clamped"]) for x in applied]

    wrote_hw = False
    hw_errors: list[str] = []
    effective_mode = policy.mode
    if policy.mode == "write" and not bool(getattr(win, "_ai_write_unlocked", False)):
        effective_mode = "shadow"
    if effective_mode == "write":
        backend = getattr(win, "backend", None)
        if backend is None or not getattr(backend, "connected", False):
            hw_errors.append("设备未连接")
        else:
            for om, cval in zip(policy.outputs, clamped_vals):
                if not om.target:
                    continue
                with win._state_lock:
                    var = resolve_var(om.target, win.symbols, win._child_vars)
                if var is None:
                    hw_errors.append(f"未找到 {om.target}")
                    continue
                try:
                    if var.is_dynamic_ptr:
                        taddr = resolve_pointer_var_addr(var, lambda a, s: backend.read(a, s))
                        if taddr is None:
                            hw_errors.append(f"{om.target} 指针无效")
                            continue
                    else:
                        taddr = var.addr
                    val_cast: Any = (
                        int(round(cval))
                        if var.dtype in ("u8", "i8", "u16", "i16", "u32", "i32", "u64", "i64")
                        else float(cval)
                    )
                    if var.bit_size > 0:
                        apply_bitfield_write(backend, taddr, var, int(val_cast))
                    else:
                        backend.write(taddr, pack_value(var, [val_cast]))
                    wrote_hw = True
                except Exception as exc:  # noqa: BLE001
                    hw_errors.append(f"{om.target}: {exc}")

    virt_pairs = [(om.virtual_name, float(cval)) for om, cval in zip(policy.outputs, clamped_vals)]
    win._enqueue_virtual_samples(now, virt_pairs)

    inputs_out: dict[str, Any] = {}
    backend = getattr(win, "backend", None)
    connected = bool(backend is not None and getattr(backend, "connected", False))
    for nm in policy.inputs:
        w = None
        var = None
        last_v = None
        with win._state_lock:
            w = next((it for it in win.watch if it.var.name == nm), None)
            if w is not None:
                var = w.var
                if w.last_vals:
                    last_v = list(w.last_vals)
            if var is None:
                var = resolve_var(nm, win.symbols, win._child_vars)
        if connected and var is not None and not (w is not None and getattr(w, "_virtual_stream", False)):
            try:
                taddr = resolve_pointer_var_addr(var, lambda a, s: backend.read(a, s)) if var.is_dynamic_ptr else var.addr
                if taddr is not None:
                    raw = backend.read(taddr, var.total_bytes)
                    vals = unpack_value(var, raw)
                    inputs_out[nm] = float(vals[0]) if len(vals) == 1 else _json_num_or_list(vals)
                    continue
            except Exception:  # noqa: BLE001
                pass
        if last_v is not None:
            inputs_out[nm] = float(last_v[0]) if len(last_v) == 1 else _json_num_or_list(last_v)
        else:
            inputs_out[nm] = None

    return {
        "ok": len(hw_errors) == 0,
        "id": pol_id,
        "mode": effective_mode,
        "seq": seq,
        "step_count": policy.step_count,
        "ts": now,
        "wrote_hw": wrote_hw,
        "errors": hw_errors,
        "applied": applied,
        "inputs": inputs_out,
    }
