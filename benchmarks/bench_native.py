"""Compare kernels on the same inputs. Hardware access requires --jlink-f407."""

import argparse
import statistics
import time
import timeit
from pathlib import Path
from unittest.mock import patch

import numpy as np

from live_debug import core, elfsyms, native
from live_debug.backend import JLinkBackend, Var, coalesce_read_regions
from live_debug.qt_app import LiveDebugMainWindow


def compare(label, python_fn, rust_fn, iterations, unit=1e6):
    results = [[], []]
    for i in range(7):
        for k in (i % 2, 1 - i % 2):
            elapsed = timeit.timeit((python_fn, rust_fn)[k], number=iterations)
            results[k].append(elapsed * unit / iterations)
    a, b = map(statistics.median, results)
    print(f"{label:<24} Python {a:9.3f}  Rust {b:9.3f}  {a/b:.2f}x")


def bench_offline(elf):
    if elf:
        for func in (elfsyms.list_symbols, elfsyms.load_dwarf_types, elfsyms.load_code_resolver):
            def run(accelerator):
                with patch.object(elfsyms, "native_core", accelerator):
                    func(elf)
            compare(f"{func.__name__} (ms)", lambda: run(None), lambda: run(native.core), 1, 1e3)

    item = core.WatchItem(Var("sig", 0x20000000, 8, "f64"))
    item._cap = item._len = 1_000_000
    item._t_buf = np.linspace(0, 1000, item._len)
    item._y_buf = np.sin(2 * item._t_buf)
    item._y_buf[500123] = 999
    item.ensure_mipmap()
    for style in ("折线", "阶跃"):
        def draw(accelerator):
            with patch.object(core, "native_core", accelerator):
                core.decimate_watch_item(item, 0, 1000, 1200, style)
        compare(f"1M {style} (ms)", lambda: draw(None), lambda: draw(native.core), 20, 1e3)

    for n in (1, 4, 16, 64):
        decode = make_decoder(n)
        compare(f"{n}ch decode (us)", lambda: decode(False), lambda: decode(True), 2000)


def make_decoder(n, backend=None):
    variables = [Var(f"x{i}", 0x20000000 + 4 * i, 4, "u32") for i in range(n)]
    regions = coalesce_read_regions(variables)
    roots = {v.name for v in variables}
    children = set()
    plan = native.make_sample_plan(regions, roots, children)
    if plan is None:
        raise RuntimeError("native decoder missing")
    payload = [bytes(4 * n)]
    unpack = LiveDebugMainWindow._unpack_regions

    def decode(accelerated):
        if backend is not None:
            blob = backend.read_regions(regions)[id(regions[0])]
            if len(blob) != 4 * n:
                raise IOError("short SRAM read")
            payload[0] = blob
        rows, _ = unpack(regions, payload, roots, children, plan if accelerated else None)
        if len(rows) != n:
            raise RuntimeError("incomplete decode")
        return rows

    for _ in range(10):
        if decode(True) != unpack(regions, payload, roots, children)[0]:
            raise RuntimeError("different decoded values on the same bytes")
    return decode


def bench_render():
    """Measure full Qt canvas redraws, including the cost of grabbing each frame.

    The waveform software rasterizer (``wave_raster``) stays active in both arms and is
    bound when the renderer is constructed, so ``accelerator=None`` only switches the
    Python decimation / offscreen-GL fallback path (``LIVEDEBUG_NATIVE=0`` disables the
    whole extension, including the software rasterizer).
    """
    from PySide6.QtWidgets import QApplication
    from live_debug.qt_wave import WaveCanvasWidget

    app = QApplication.instance() or QApplication([])
    print("Qt platform", app.platformName())
    times = np.linspace(0, 1000, 1_000_000)
    items = []
    for i in range(4):
        item = core.WatchItem(Var(f"x{i}", 0, 8, "f64"), color=core.PALETTE[i])
        item._cap = item._len = len(times)
        item._t_buf, item._y_buf = times, np.sin(times * 2 + i)
        item._yinit, item._ylo, item._yhi = True, -1, 1
        item.ensure_mipmap()
        items.append(item)
    cfg = {**core.DARK_THEME, "wave_style": "折线"}
    canvas = WaveCanvasWidget(get_watch=lambda: items, get_cfg=lambda: cfg)
    canvas.resize(1200, 640)
    canvas.fit_width = True

    def draw(accelerator):
        with patch.object(core, "native_core", accelerator):
            canvas.update()
            return canvas.grab().toImage()

    try:
        reference, image = draw(None), draw(native.core)
        if reference.isNull() or not canvas._view or reference != image:
            raise RuntimeError("canvas unavailable or rendering differs")
        compare("4x1M Qt redraw (ms)", lambda: draw(None), lambda: draw(native.core), 15, 1e3)
    finally:
        canvas.close()


def bench_jlink():
    # The only target operation here is a contiguous read of STM32F407 SRAM.
    backend = JLinkBackend(device="STM32F407IG", speed_khz=4000)
    try:
        backend.connect(mode="attach")
        print("STM32F407IG, J-Link SWD 4 MHz, read + decode, median polls/s")
        for n in (1, 4, 16, 64):
            decode = make_decoder(n, backend)
            results = [[], []]
            for i in range(7):
                for k in (i % 2, 1 - i % 2):
                    start = time.perf_counter()
                    for _ in range(500):
                        decode(k)
                    results[k].append(500 / (time.perf_counter() - start))
            a, b = map(statistics.median, results)
            print(f"{n:2d}ch   Python {a:.1f}   Rust {b:.1f}   {100 * (b / a - 1):+.1f}%")
    finally:
        backend.disconnect()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--elf", type=Path, help="optional local ELF for timing")
    parser.add_argument("--render", action="store_true", help="also compare Qt canvas rendering")
    parser.add_argument("--jlink-f407", action="store_true",
                        help="also attach to one STM32F407IG via J-Link and read SRAM at 0x20000000")
    args = parser.parse_args()
    if native.core is None:
        parser.error(native.status)
    bench_offline(args.elf)
    if args.render:
        bench_render()
    if args.jlink_f407:
        bench_jlink()
