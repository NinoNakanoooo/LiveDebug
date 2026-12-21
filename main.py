#!/usr/bin/env python3
"""Convenience entry: `python main.py` from the repo root (no install needed)."""

import multiprocessing as mp
import os
import shutil
import subprocess
import sys
import traceback

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)


def _ensure_stdio_streams() -> None:
    """Guard against sys.stdout/stderr being None under pythonw.exe on Windows."""
    if sys.stdout is None:
        try:
            sys.stdout = open(os.devnull, "w", encoding="utf-8")
        except OSError:
            pass
    if sys.stderr is None:
        try:
            sys.stderr = open(os.devnull, "w", encoding="utf-8")
        except OSError:
            pass


def _startup_log_path() -> str:
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "live_debug", "startup_error.log")


def _report_startup_error(exc: BaseException, tb_text: str) -> str:
    """Persist startup traceback to disk and show a native Windows alert when consoleless."""
    log_file = _startup_log_path()
    try:
        os.makedirs(os.path.dirname(log_file), exist_ok=True)
        with open(log_file, "w", encoding="utf-8") as fh:
            fh.write(f"Python: {sys.executable}\n")
            fh.write(f"Version: {sys.version}\n")
            fh.write(f"CWD: {os.getcwd()}\n\n")
            fh.write(tb_text)
    except OSError:
        log_file = ""

    hint = ""
    low = tb_text.lower()
    if os.name == "nt" and ("dll load failed" in low or "pyside6" in low or "shiboken6" in low):
        hint = (
            "常见原因：系统缺少 Microsoft Visual C++ 2015–2022 (x64) 运行库，"
            "或当前 Python/.venv 中的 PySide6 安装不完整。\n\n"
        )

    msg = f"Live Debug 启动失败：\n{exc}\n\n{hint}"
    if log_file:
        msg += f"详细错误日志已保存至：\n{log_file}\n\n"
    msg += tb_text[-1200:]

    if sys.stderr is not None and sys.stderr.name != os.devnull:
        sys.stderr.write(tb_text + "\n")
    if os.name == "nt":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(0, msg, "Live Debug 启动失败", 0x10)
        except Exception:  # noqa: BLE001
            pass
    return log_file


def _pyside6_candidates() -> list[str]:
    """Return ordered Python / live-debug executable candidates that may have PySide6."""
    home = Path_home = os.path.expanduser("~")
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
        cands = [
            os.path.join(home, "anaconda3", "python.exe"),
            os.path.join(home, "miniconda3", "python.exe"),
            os.path.join(home, "miniforge3", "python.exe"),
            os.path.join(home, "mambaforge", "python.exe"),
            os.path.join(home, ".venv", "Scripts", "python.exe"),
            os.path.join(_HERE, ".venv", "Scripts", "python.exe"),
        ]
        for ver in ("Python313", "Python312", "Python311", "Python310", "Python39"):
            cands.append(os.path.join(local_app, "Programs", "Python", ver, "python.exe"))
        for cmd in ("python", "live-debug"):
            found = shutil.which(cmd)
            if found:
                cands.append(found)
        return cands

    return [
        os.path.join(Path_home, "anaconda3", "bin", "python3"),
        os.path.join(Path_home, "miniconda3", "bin", "python3"),
        os.path.join(Path_home, "miniforge3", "bin", "python3"),
        os.path.join(Path_home, ".local", "bin", "python3"),
        os.path.join(_HERE, ".venv", "bin", "python3"),
        shutil.which("live-debug"),
    ]


def _ensure_pyside6() -> None:
    """If launched via a Python without PySide6, relaunch with the PySide6 interpreter."""
    if getattr(sys, "frozen", False):
        return
    try:
        from PySide6 import QtWidgets  # noqa: F401
        return
    except Exception:  # noqa: BLE001
        pass
    if os.environ.get("LIVE_DEBUG_REEXEC"):
        return
    extra_kw = {}
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        extra_kw["creationflags"] = subprocess.CREATE_NO_WINDOW
    for cand in _pyside6_candidates():
        if not cand or not os.path.exists(cand):
            continue
        if os.path.realpath(cand) == os.path.realpath(sys.executable):
            continue
        env = dict(os.environ, LIVE_DEBUG_REEXEC="1")
        stem = os.path.splitext(os.path.basename(cand))[0].lower()
        if stem == "live-debug":
            cmd = [cand, *sys.argv[1:]]
        else:
            try:
                ok = subprocess.run(
                    [cand, "-c", "from PySide6 import QtWidgets"],
                    capture_output=True,
                    timeout=10,
                    **extra_kw,
                ).returncode == 0
            except Exception:  # noqa: BLE001
                ok = False
            if not ok:
                continue
            cmd = [cand, os.path.abspath(__file__), *sys.argv[1:]]
        if os.name == "nt":
            sys.exit(subprocess.call(cmd, env=env))
        os.execve(cand, cmd, env)


if __name__ == "__main__":
    mp.freeze_support()
    _ensure_stdio_streams()
    try:
        _ensure_pyside6()
        from live_debug.app import main  # noqa: E402

        main()
    except SystemExit:
        raise
    except BaseException as exc:  # noqa: BLE001
        _report_startup_error(exc, traceback.format_exc())
        raise SystemExit(1) from exc
