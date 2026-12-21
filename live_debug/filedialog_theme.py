"""主题化的文件选择对话框。

Tk 自带的 ``tk_getOpenFile`` 在 Linux 下是 Tcl 自绘窗口，颜色写死，很难跟
深色主题；这里用纯 ttk 控件重新实现一个，颜色全部走应用当前主题的 ttk 样式
（TFrame / TLabel / TEntry / TButton / TCombobox / Treeview），因此换主题时
不用额外处理。

用法::

    from .filedialog_theme import ask_file
    path = ask_file(self, mode="open", title="选择 ELF/AXF 文件",
                    initialdir=self._last_dir("elf"),
                    filetypes=[("ELF/AXF", "*.elf *.axf *.out"), ("所有文件", "*.*")])

返回选中的绝对路径；用户取消时返回空字符串。
"""

from __future__ import annotations

import os
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk

__all__ = ["ThemedFileDialog", "ask_file"]


def match_patterns(name: str, patterns: str) -> bool:
    """判断文件名是否匹配 ``*.elf *.axf`` 这样的多模式串。"""
    pats = [p.strip().lower() for p in str(patterns).split() if p.strip()]
    if not pats or "*.*" in pats or "*" in pats:
        return True
    low = name.lower()
    for p in pats:
        if p.startswith("*."):
            if low.endswith(p[1:]):
                return True
        elif p.endswith("*"):
            if low.startswith(p[:-1]):
                return True
        elif low == p:
            return True
    return False


def _human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            digits = 0 if unit in ("B", "KB") else 1
            return f"{n:.{digits}f} {unit}"
        n /= 1024.0
    return f"{n:.1f} GB"


class ThemedFileDialog(tk.Toplevel):
    """模态文件对话框，外观跟随应用主题。"""

    def __init__(
        self,
        app,
        *,
        mode: str = "open",
        title: str = "选择文件",
        initialdir: str = "",
        filetypes: list[tuple[str, str]] | None = None,
        initialfile: str = "",
    ) -> None:
        super().__init__(app.root)
        self.app = app
        self.mode = mode
        self.filetypes = list(filetypes or [("所有文件", "*.*")])
        self.result = ""

        self.title(title)
        self.configure(bg=app.cfg.get("win_bg", "#1e1e1e"))
        self.transient(app.root)
        self.resizable(True, True)
        self.minsize(620, 420)
        self.geometry("760x520")

        self._cwd = Path(initialdir).expanduser()
        if not self._cwd.is_dir():
            self._cwd = Path.home()

        self._build()
        self._refresh()
        if initialfile:
            self.name_var.set(initialfile)
            self._select_name(initialfile)

        self.bind("<Escape>", lambda _e: self._cancel())
        self.bind("<Return>", lambda _e: self._accept())
        self.protocol("WM_DELETE_WINDOW", self._cancel)

        # 居中到主窗口
        try:
            self.update_idletasks()
            rx, ry = app.root.winfo_rootx(), app.root.winfo_rooty()
            rw, rh = app.root.winfo_width(), app.root.winfo_height()
            w, h = self.winfo_width(), self.winfo_height()
            self.geometry(f"+{rx + max(0, (rw - w) // 2)}+{ry + max(0, (rh - h) // 2)}")
        except Exception:  # noqa: BLE001
            pass

        self.grab_set()
        self.tree.focus_set()

    # ---------------------------------------------------------------- UI
    def _build(self) -> None:
        pad = {"padx": 8, "pady": 4}

        top = ttk.Frame(self, padding=(8, 8, 8, 4))
        top.pack(fill="x")
        ttk.Label(top, text="位置:").pack(side="left")
        self.dir_var = tk.StringVar(value=str(self._cwd))
        self.dir_entry = ttk.Entry(top, textvariable=self.dir_var, font=("TkFixedFont",))
        self.dir_entry.pack(side="left", fill="x", expand=True, padx=(6, 6))
        self.dir_entry.bind("<Return>", lambda _e: self._goto(self.dir_var.get()))
        ttk.Button(top, text="前往", width=6, command=lambda: self._goto(self.dir_var.get())).pack(side="left")
        ttk.Button(top, text="上一级", width=7, command=self._up).pack(side="left", padx=(4, 0))
        ttk.Button(top, text="主目录", width=7, command=lambda: self._goto(str(Path.home()))).pack(side="left", padx=(4, 0))

        body = ttk.Frame(self, padding=(8, 0, 8, 0))
        body.pack(fill="both", expand=True)
        cols = ("size", "mtime")
        self.tree = ttk.Treeview(body, columns=cols, show="tree headings", selectmode="browse", height=14)
        self.tree.heading("#0", text="名称", anchor="w")
        self.tree.heading("size", text="大小", anchor="e")
        self.tree.heading("mtime", text="修改时间", anchor="w")
        self.tree.column("#0", width=420, minwidth=220, stretch=True)
        self.tree.column("size", width=90, minwidth=70, anchor="e", stretch=False)
        self.tree.column("mtime", width=150, minwidth=120, stretch=False)
        vs = ttk.Scrollbar(body, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vs.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vs.grid(row=0, column=1, sticky="ns")
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        self.tree.bind("<Double-1>", self._on_double)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        bottom = ttk.Frame(self, padding=(8, 6, 8, 8))
        bottom.pack(fill="x")
        row1 = ttk.Frame(bottom)
        row1.pack(fill="x")
        ttk.Label(row1, text="文件名:").pack(side="left")
        self.name_var = tk.StringVar()
        self.name_entry = ttk.Entry(row1, textvariable=self.name_var)
        self.name_entry.pack(side="left", fill="x", expand=True, padx=(8, 8))
        self.ok_btn = ttk.Button(row1, text="打开" if self.mode == "open" else "保存",
                                 style="Accent.TButton" if self.mode != "open" else "TButton",
                                 width=8, command=self._accept)
        self.ok_btn.pack(side="left")
        ttk.Button(row1, text="取消", width=8, command=self._cancel).pack(side="left", padx=(6, 0))

        row2 = ttk.Frame(bottom)
        row2.pack(fill="x", pady=(8, 0))
        ttk.Label(row2, text="文件类型:").pack(side="left")
        self.type_var = tk.StringVar(value=self.filetypes[0][0])
        self.type_combo = ttk.Combobox(row2, textvariable=self.type_var, state="readonly",
                                       values=[t[0] for t in self.filetypes], width=28)
        self.type_combo.pack(side="left", padx=(8, 0))
        self.type_combo.bind("<<ComboboxSelected>>", lambda _e: self._refresh())
        self.count_lbl = ttk.Label(row2, text="")
        self.count_lbl.pack(side="right")

    # ------------------------------------------------------------- actions
    def _patterns(self) -> str:
        label = self.type_var.get()
        for lab, pat in self.filetypes:
            if lab == label:
                return pat
        return "*.*"

    def _goto(self, path: str) -> None:
        p = Path(path).expanduser()
        if p.is_file():
            self._cwd = p.parent
            self.name_var.set(p.name)
        elif p.is_dir():
            self._cwd = p
        else:
            return
        self._refresh()

    def _up(self) -> None:
        self._goto(str(self._cwd.parent))

    def _refresh(self) -> None:
        self.tree.delete(*self.tree.get_children())
        self.dir_var.set(str(self._cwd))
        pat = self._patterns()
        dirs: list[Path] = []
        files: list[Path] = []
        try:
            for entry in self._cwd.iterdir():
                try:
                    if entry.is_dir():
                        dirs.append(entry)
                    elif entry.is_file() and match_patterns(entry.name, pat):
                        files.append(entry)
                except OSError:
                    continue
        except OSError:
            self.count_lbl.configure(text="无法读取目录")
            return
        dirs.sort(key=lambda p: p.name.lower())
        files.sort(key=lambda p: p.name.lower())
        for d in dirs:
            self.tree.insert("", "end", iid=str(d), text="▸ " + d.name, values=("", ""))
        for f in files:
            try:
                st = f.stat()
                mtime = time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime))
                size = _human_size(st.st_size)
            except OSError:
                mtime, size = "", ""
            self.tree.insert("", "end", iid=str(f), text="   " + f.name, values=(size, mtime))
        self.count_lbl.configure(text=f"{len(dirs)} 个文件夹 · {len(files)} 个文件")

    def _current_path(self) -> Path | None:
        sel = self.tree.selection()
        return Path(sel[0]) if sel else None

    def _on_select(self, _e=None) -> None:
        p = self._current_path()
        if p is not None and p.is_file():
            self.name_var.set(p.name)

    def _on_double(self, _e=None) -> None:
        p = self._current_path()
        if p is None:
            return
        if p.is_dir():
            self._goto(str(p))
        else:
            self.name_var.set(p.name)
            self._accept()

    def _select_name(self, name: str) -> None:
        target = str(self._cwd / name)
        if self.tree.exists(target):
            self.tree.selection_set(target)
            self.tree.see(target)

    def _accept(self) -> None:
        name = self.name_var.get().strip()
        if not name:
            p = self._current_path()
            if p is None or p.is_dir():
                return
            self.result = str(p)
        else:
            p = Path(name).expanduser()
            if not p.is_absolute():
                p = self._cwd / p
            if p.is_dir():
                self._goto(str(p))
                return
            if self.mode == "open" and not p.exists():
                self.count_lbl.configure(text="文件不存在")
                return
            if self.mode == "save" and p.exists():
                from tkinter import messagebox
                if not messagebox.askyesno("确认", f"{p.name} 已存在，要覆盖吗？", parent=self):
                    return
            self.result = str(p)
        self._close()

    def _cancel(self) -> None:
        self.result = ""
        self._close()

    def _close(self) -> None:
        try:
            self.grab_release()
        except Exception:  # noqa: BLE001
            pass
        self.destroy()


def ask_file(app, *, mode: str = "open", title: str = "选择文件",
             initialdir: str = "", filetypes=None, initialfile: str = "") -> str:
    """弹出主题化文件对话框，返回路径或空串。"""
    dlg = ThemedFileDialog(app, mode=mode, title=title, initialdir=initialdir,
                           filetypes=filetypes, initialfile=initialfile)
    app.root.wait_window(dlg)
    return dlg.result
