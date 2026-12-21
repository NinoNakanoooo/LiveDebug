"""live_debug GUI entrypoint and public compatibility exports (PySide6 HUD)."""

from __future__ import annotations

from .core import (
    ARCH_BUCKET,
    ARCH_MAX,
    DARK_THEME,
    HIST_LIMIT,
    HIST_LIMIT_MAX,
    HIST_LIMIT_MIN,
    LIGHT_THEME,
    MODE_E1,
    MODE_E3,
    MODE_M4,
    MODE_Q1,
    MODE_Q4,
    MODE_R9,
    PALETTE,
    WatchItem,
    _csv_columns,
    _csv_num,
    _display_y,
    _fmt_y,
    _fnum,
    _merge_arch,
    _parse_range,
    build_initial_config,
    children_of,
    euler_ryp_to_matrix,
    load_config,
    quat_to_matrix,
    resolve_var,
    save_config,
)
from .qt_app import LiveDebugMainWindow, main

LiveDebugApp = LiveDebugMainWindow

__all__ = [
    "ARCH_BUCKET",
    "ARCH_MAX",
    "DARK_THEME",
    "HIST_LIMIT",
    "HIST_LIMIT_MAX",
    "HIST_LIMIT_MIN",
    "LIGHT_THEME",
    "MODE_E1",
    "MODE_E3",
    "MODE_M4",
    "MODE_Q1",
    "MODE_Q4",
    "MODE_R9",
    "PALETTE",
    "LiveDebugApp",
    "LiveDebugMainWindow",
    "WatchItem",
    "_csv_columns",
    "_csv_num",
    "_display_y",
    "_fmt_y",
    "_fnum",
    "_merge_arch",
    "_parse_range",
    "build_initial_config",
    "children_of",
    "euler_ryp_to_matrix",
    "load_config",
    "main",
    "quat_to_matrix",
    "resolve_var",
    "save_config",
]

if __name__ == "__main__":
    main()
