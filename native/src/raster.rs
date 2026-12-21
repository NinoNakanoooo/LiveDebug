//! Software rasterizer for the waveform canvas (premultiplied RGBA8888, top-down rows).
//!
//! Replaces the offscreen OpenGL framebuffer + `toImage()` readback on the hot path:
//! the decimated pixel envelopes are drawn straight into a reusable NumPy buffer
//! (wrapped by `QImage` without copying) using scanline anti-aliased coverage.
//!
//! Coordinates are mapped from logical data space to device pixels once per frame
//! (`Batch::prepare`); row strips only rasterize the already-mapped geometry.
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Condvar, Mutex, OnceLock};

use numpy::{PyArrayMethods, PyReadonlyArray1, PyReadwriteArray3, PyUntypedArrayMethods};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

const STYLE_STEP: u8 = 0;
const STYLE_LINE: u8 = 1;
const STYLE_SCATTER: u8 = 2;

// (r, g, b, t, min, max, last)
type Src<'py> = (
    u8,
    u8,
    u8,
    PyReadonlyArray1<'py, f64>,
    PyReadonlyArray1<'py, f64>,
    PyReadonlyArray1<'py, f64>,
    PyReadonlyArray1<'py, f64>,
);
// (row_start_device_px, row_end_device_px, series, ymax, inv_y, y_off_logical)
type BatchIn<'py> = (usize, usize, Vec<Src<'py>>, f64, f64, f64);

#[derive(Clone, Copy)]
struct Color {
    r: u8,
    g: u8,
    b: u8,
}

impl Color {
    #[inline(always)]
    fn packed(self) -> u32 {
        (self.r as u32) | ((self.g as u32) << 8) | ((self.b as u32) << 16) | 0xff00_0000
    }
}

/// Drawing constants derived once per frame from style/line width/scale.
struct StyleParams {
    style: u8,
    hw_base: f32,
    radius: f32,
    t_dx: f32,
    t_dy: f32,
    ext: f32,
}

struct Series {
    color: Color,
    // Raw logical data (consumed by `prepare`).
    raw_t: Vec<f64>,
    raw_mn: Vec<f64>,
    raw_mx: Vec<f64>,
    raw_ls: Vec<f64>,
    // Device-space geometry (filled once by `prepare`, shared by every strip).
    n: usize,
    hw: f32,
    xs: Vec<f32>,
    y_ls: Vec<f32>,
    y_mn: Vec<f32>,
    y_mx: Vec<f32>,
    pts: Vec<(f32, f32)>,
}

struct Batch {
    sy0: i32,
    sy1: i32,
    ymax: f64,
    inv_y: f64,
    y_off: f64,
    series: Vec<Series>,
}

fn snapshot(array: &PyReadonlyArray1<'_, f64>) -> PyResult<Vec<f64>> {
    if !array.data().is_aligned() || array.strides()[0] % 8 != 0 {
        return Err(PyValueError::new_err("unaligned waveform data"));
    }
    Ok(match array.as_slice() {
        Ok(values) => values.to_vec(),
        Err(_) => array.as_array().iter().copied().collect(),
    })
}

#[inline(always)]
fn clamp01(v: f32) -> f32 {
    v.max(0.0).min(1.0)
}

#[inline(always)]
fn overlap(a0: f32, a1: f32, b0: f32, b1: f32) -> f32 {
    // Length of [a0, a1] ∩ [b0, b1], assuming a1 >= a0 and b1 >= b0.
    (a1.min(b1) - a0.max(b0)).max(0.0)
}

/// Source-over of `c` with partial coverage (0 < cov < 1) into a premultiplied pixel.
#[inline(always)]
fn blend_partial(px: *mut u32, idx: usize, c: Color, cov: f32) {
    let a = (cov.max(0.0).min(1.0) * 255.0 + 0.5) as u32;
    let inv = 255 - a;
    // Safety: callers only pass indices inside the rasterized band.
    unsafe {
        let d = *px.add(idx);
        let r = ((c.r as u32) * a + (d & 0xff) * inv + 254) / 255;
        let g = ((c.g as u32) * a + ((d >> 8) & 0xff) * inv + 254) / 255;
        let b = ((c.b as u32) * a + ((d >> 16) & 0xff) * inv + 254) / 255;
        let al = (a + ((d >> 24) * inv + 127) / 255).min(255);
        // Keep the premultiplied invariant (colour <= alpha) despite independent rounding.
        let r = r.min(al);
        let g = g.min(al);
        let b = b.min(al);
        *px.add(idx) = r | (g << 8) | (b << 16) | (al << 24);
    }
}

#[inline(always)]
fn put_px(px: *mut u32, idx: usize, c: Color, cov: f32) {
    if cov >= 1.0 {
        // Safety: callers only pass indices inside the rasterized band.
        unsafe { *px.add(idx) = c.packed(); }
    } else if cov > 0.0 {
        blend_partial(px, idx, c, cov);
    }
}

struct Ctx {
    w: usize,
    y0: i32,
    y1: i32,
    px: *mut u32,
}

/// Filled circle (scatter points and degenerate segments).
fn draw_dot(ctx: &Ctx, cx: f32, cy: f32, radius: f32, c: Color) {
    let ext = radius + 0.5;
    let min_x = (cx - ext).floor().max(0.0) as i32;
    let max_x = (cx + ext).ceil().min(ctx.w as f32 - 1.0) as i32;
    let min_y = (cy - ext).floor().max(ctx.y0 as f32) as i32;
    let max_y = (cy + ext).ceil().min(ctx.y1 as f32 - 1.0) as i32;
    if min_x > max_x || min_y > max_y {
        return;
    }
    for y in min_y..=max_y {
        let ey = y as f32 + 0.5 - cy;
        let row = (y - ctx.y0) as usize * ctx.w;
        for x in min_x..=max_x {
            let ex = x as f32 + 0.5 - cx;
            let cov = clamp01(ext - (ex * ex + ey * ey).sqrt());
            if cov > 0.0 {
                put_px(ctx.px, row + x as usize, c, cov);
            }
        }
    }
}

const MAX_BAR_COLS: usize = 96;

/// Vertically aligned thick segment with square ends (step-mode envelope bars).
/// Row-major writes keep cache lines hot even for tall spikes, which dominate the
/// worst-case pixel count.
fn draw_vbar(ctx: &Ctx, x: f32, y_a: f32, y_b: f32, hw: f32, c: Color) {
    let probe = (2.0 * hw + 2.0).ceil() as usize;
    if probe == 0 || probe > MAX_BAR_COLS {
        draw_segment_general(ctx, x, y_a, x, y_b, hw, c);
        return;
    }
    let ya = y_a.min(y_b) - hw;
    let yb = y_a.max(y_b) + hw;
    let row_start = (ya.floor() as i32).max(ctx.y0);
    let row_end = (yb.floor() as i32).min(ctx.y1 - 1);
    if row_start > row_end {
        return;
    }
    let edge = hw + 0.5;
    let xmin = (x - edge).floor() as i32;
    let xmax = (x + edge).ceil() as i32;
    let ncols = (xmax - xmin + 1).max(0) as usize;
    if ncols == 0 || ncols > MAX_BAR_COLS {
        draw_segment_general(ctx, x, y_a, x, y_b, hw, c);
        return;
    }
    let mut cov_x = [0f32; MAX_BAR_COLS];
    let mut alphas = [0u32; MAX_BAR_COLS];
    let mut invs = [0u32; MAX_BAR_COLS];
    let mut prem = [(0u32, 0u32, 0u32); MAX_BAR_COLS];
    let mut any = false;
    for k in 0..ncols {
        let dx = (xmin + k as i32) as f32 + 0.5 - x;
        let cov = clamp01(edge - dx.abs());
        cov_x[k] = cov;
        let a = (cov * 255.0 + 0.5) as u32;
        alphas[k] = a;
        invs[k] = 255 - a;
        prem[k] = (
            ((c.r as u32) * a + 127) / 255,
            ((c.g as u32) * a + 127) / 255,
            ((c.b as u32) * a + 127) / 255,
        );
        any |= a > 0;
    }
    if !any {
        return;
    }
    let k_lo = (xmin.max(0) - xmin) as usize;
    let k_hi = (xmax.min(ctx.w as i32 - 1) - xmin) as usize;
    if k_lo > k_hi {
        return;
    }
    let col0 = xmin + k_lo as i32;
    // Interior rows: coverage only depends on the column.
    let full_lo = (ya.ceil() as i32).max(row_start);
    let full_hi = ((yb - 1.0).floor() as i32).min(row_end);
    for y in full_lo..=full_hi {
        let row = (y - ctx.y0) as usize * ctx.w + col0 as usize;
        for k in k_lo..=k_hi {
            let a = alphas[k];
            if a == 0 {
                continue;
            }
            unsafe {
                let p = ctx.px.add(row + k as usize);
                if a >= 255 {
                    *p = c.packed();
                } else {
                    let d = *p;
                    let (sr, sg, sb) = prem[k];
                    let inv = invs[k];
                    let al = (a + (((d >> 24) * inv + 127) / 255)).min(255);
                    let r = (sr + (((d & 0xff) * inv + 127) / 255)).min(al);
                    let g = (sg + ((((d >> 8) & 0xff) * inv + 127) / 255)).min(al);
                    let b = (sb + ((((d >> 16) & 0xff) * inv + 127) / 255)).min(al);
                    *p = r | (g << 8) | (b << 16) | (al << 24);
                }
            }
        }
    }
    for y in row_start..=row_end {
        if y >= full_lo && y <= full_hi {
            continue;
        }
        let py = y as f32;
        let cov_y = clamp01(overlap(ya, yb, py, py + 1.0));
        if cov_y <= 0.0 {
            continue;
        }
        let row = (y - ctx.y0) as usize * ctx.w;
        for k in k_lo..=k_hi {
            let cov = cov_x[k] * cov_y;
            if cov > 0.0 {
                put_px(ctx.px, row + (col0 + k as i32) as usize, c, cov);
            }
        }
    }
}

/// General thick segment as an extended quad (square caps) with area-style anti-aliasing.
fn draw_segment_general(ctx: &Ctx, x0: f32, y0: f32, x1: f32, y1: f32, hw: f32, c: Color) {
    let dx = x1 - x0;
    let dy = y1 - y0;
    let adx = dx.abs();
    let ady = dy.abs();
    let len = (dx * dx + dy * dy).sqrt();
    if len < 1e-4 {
        draw_dot(ctx, x0, y0, hw, c);
        return;
    }
    let ux = dx / len;
    let uy = dy / len;
    // Extend by hw at both ends so the quad has square caps.
    let ax0 = x0 - ux * hw;
    let ay0 = y0 - uy * hw;
    let ax1 = x1 + ux * hw;
    let ay1 = y1 + uy * hw;
    let w_i = ctx.w as i32;
    if adx >= ady {
        // X-major: one vertical span per device column.
        let (ax, ay, bx, by) = if ax0 <= ax1 {
            (ax0, ay0, ax1, ay1)
        } else {
            (ax1, ay1, ax0, ay0)
        };
        let slope = (by - ay) / (bx - ax);
        let half_v = hw * len / adx;
        let cx0 = (ax.floor() as i32).max(0);
        let cx1 = (bx.floor() as i32).min(w_i - 1);
        for x in cx0..=cx1 {
            let pxf = x as f32;
            let cov_x = clamp01(overlap(ax, bx, pxf, pxf + 1.0));
            if cov_x <= 1e-4 {
                continue;
            }
            let xc = (pxf + 0.5).clamp(ax, bx);
            let yc = ay + slope * (xc - ax);
            let top = yc - half_v;
            let bot = yc + half_v;
            let ry0 = (top.floor() as i32).max(ctx.y0);
            let ry1 = (bot.floor() as i32).min(ctx.y1 - 1);
            let xu = x as usize;
            if cov_x >= 1.0 {
                for y in ry0..=ry1 {
                    let py = y as f32;
                    let cov_y = clamp01(overlap(top, bot, py, py + 1.0));
                    if cov_y > 0.0 {
                        put_px(ctx.px, (y - ctx.y0) as usize * ctx.w + xu, c, cov_y);
                    }
                }
            } else {
                for y in ry0..=ry1 {
                    let py = y as f32;
                    let cov_y = clamp01(overlap(top, bot, py, py + 1.0));
                    let cov = cov_x * cov_y;
                    if cov > 0.0 {
                        put_px(ctx.px, (y - ctx.y0) as usize * ctx.w + xu, c, cov);
                    }
                }
            }
        }
    } else {
        // Y-major: one horizontal span per device row.
        let (ax, ay, bx, by) = if ay0 <= ay1 {
            (ax0, ay0, ax1, ay1)
        } else {
            (ax1, ay1, ax0, ay0)
        };
        let slope = (bx - ax) / (by - ay);
        let half_h = hw * len / ady;
        let ry0 = (ay.floor() as i32).max(ctx.y0);
        let ry1 = (by.floor() as i32).min(ctx.y1 - 1);
        for y in ry0..=ry1 {
            let py = y as f32;
            let cov_y = clamp01(overlap(ay, by, py, py + 1.0));
            if cov_y <= 1e-4 {
                continue;
            }
            let yc = (py + 0.5).clamp(ay, by);
            let xc = ax + slope * (yc - ay);
            let xl = xc - half_h;
            let xr = xc + half_h;
            let rx0 = (xl.floor() as i32).max(0);
            let rx1 = (xr.floor() as i32).min(w_i - 1);
            let row = (y - ctx.y0) as usize * ctx.w;
            if cov_y >= 1.0 {
                for x in rx0..=rx1 {
                    let pxf = x as f32;
                    let cov_x = clamp01(overlap(xl, xr, pxf, pxf + 1.0));
                    if cov_x > 0.0 {
                        put_px(ctx.px, row + x as usize, c, cov_x);
                    }
                }
            } else {
                for x in rx0..=rx1 {
                    let pxf = x as f32;
                    let cov_x = clamp01(overlap(xl, xr, pxf, pxf + 1.0));
                    let cov = cov_x * cov_y;
                    if cov > 0.0 {
                        put_px(ctx.px, row + x as usize, c, cov);
                    }
                }
            }
        }
    }
}

#[inline(always)]
fn draw_segment(ctx: &Ctx, x0: f32, y0: f32, x1: f32, y1: f32, hw: f32, c: Color) {
    let dx = x1 - x0;
    let dy = y1 - y0;
    let adx = dx.abs();
    let ady = dy.abs();
    if adx < 0.01 && ady < 0.01 {
        draw_dot(ctx, x0, y0, hw, c);
    } else if adx < 0.01 {
        draw_vbar(ctx, x0, y0, y1, hw, c);
    } else if adx <= 2.5 && ady > 2.0 {
        // Near-vertical stroke (dense envelope zigzags): a vertical bar is visually
        // indistinguishable at <=2.5 device px of horizontal drift and far cheaper.
        draw_vbar(ctx, 0.5 * (x0 + x1), y0, y1, hw, c);
    } else {
        draw_segment_general(ctx, x0, y0, x1, y1, hw, c);
    }
}

#[inline(always)]
fn map_x(t: f64, lo: f64, inv_t: f64, x_max_logical: f64, sx: f64) -> f32 {
    let x = (t - lo) * inv_t;
    let x = if x.is_nan() { 0.0 } else { x.clamp(0.0, x_max_logical) };
    (x * sx) as f32
}

impl Series {
    /// Project raw logical samples into device-pixel coordinates exactly once.
    #[allow(clippy::too_many_arguments)]
    fn prepare(
        &mut self,
        style: u8,
        line_w: f64,
        lo: f64,
        inv_t: f64,
        x_max_logical: f64,
        sx: f64,
        sy: f64,
        ymax: f64,
        inv_y: f64,
        y_off: f64,
        hw_base: f32,
        scale: f64,
    ) {
        let t = std::mem::take(&mut self.raw_t);
        let ls = std::mem::take(&mut self.raw_ls);
        let n = t.len();
        self.n = n;
        if n == 0 {
            self.raw_mn = Vec::new();
            self.raw_mx = Vec::new();
            return;
        }
        let map_y = |y: f64| -> f32 { ((y_off + (ymax - y) * inv_y) * sy) as f32 };
        if style == STYLE_SCATTER {
            self.pts.reserve(n);
            for i in 0..n {
                let yv = ls[i];
                if !yv.is_finite() || !t[i].is_finite() {
                    continue;
                }
                self.pts.push((map_x(t[i], lo, inv_t, x_max_logical, sx), map_y(yv)));
            }
            self.raw_mn = Vec::new();
            self.raw_mx = Vec::new();
            return;
        }
        let mut xs = Vec::with_capacity(n);
        let mut y_ls = Vec::with_capacity(n);
        for i in 0..n {
            xs.push(map_x(t[i], lo, inv_t, x_max_logical, sx));
            y_ls.push(map_y(ls[i]));
        }
        if style == STYLE_STEP {
            let mn = std::mem::take(&mut self.raw_mn);
            let mx = std::mem::take(&mut self.raw_mx);
            self.y_mn = mn.iter().map(|&v| map_y(v)).collect();
            self.y_mx = mx.iter().map(|&v| map_y(v)).collect();
            let x_first = xs[0];
            let x_last = xs[n - 1];
            let dense = n >= 400 && (x_last - x_first) <= n as f32 * 2.2 * sx as f32;
            self.hw = if dense {
                (0.5f64.min(0.5 * line_w) * scale) as f32
            } else {
                hw_base
            };
        } else {
            self.raw_mn = Vec::new();
            self.raw_mx = Vec::new();
            self.hw = hw_base;
        }
        self.xs = xs;
        self.y_ls = y_ls;
    }
}

impl Batch {
    #[allow(clippy::too_many_arguments)]
    fn prepare(
        &mut self,
        style: u8,
        line_w: f64,
        lo: f64,
        inv_t: f64,
        x_max_logical: f64,
        sx: f64,
        sy: f64,
        hw_base: f32,
        scale: f64,
    ) {
        let ymax = self.ymax;
        let inv_y = self.inv_y;
        let y_off = self.y_off;
        for s in &mut self.series {
            s.prepare(
                style,
                line_w,
                lo,
                inv_t,
                x_max_logical,
                sx,
                sy,
                ymax,
                inv_y,
                y_off,
                hw_base,
                scale,
            );
        }
    }
}

fn draw_series(ctx: &Ctx, s: &Series, sp: &StyleParams) {
    let n = s.n;
    if n == 0 {
        return;
    }
    let c = s.color;
    if sp.style == STYLE_SCATTER {
        for &(x, y) in &s.pts {
            draw_dot(ctx, x, y, sp.radius, c);
        }
        return;
    }
    if sp.style == STYLE_LINE {
        if n == 1 {
            let x = s.xs[0];
            let y = s.y_ls[0];
            if y.is_finite() {
                let ext = sp.ext;
                draw_segment_general(ctx, x - ext, y, x + ext, y, sp.hw_base, c);
            }
            return;
        }
        let mut px_prev = s.xs[0];
        let mut py_prev = s.y_ls[0];
        for i in 1..n {
            let px = s.xs[i];
            let py = s.y_ls[i];
            if px_prev.is_finite() && py_prev.is_finite() && px.is_finite() && py.is_finite() {
                draw_segment(ctx, px_prev, py_prev, px, py, sp.hw_base, c);
            }
            px_prev = px;
            py_prev = py;
        }
        return;
    }
    // Step mode: horizontal last-value run followed by a vertical min..max envelope bar.
    let hw_v = s.hw;
    let t_dx = sp.t_dx;
    let t_dy = sp.t_dy;
    let mut px_prev = s.xs[0];
    let mut prev_last = s.y_ls[0];
    if (s.y_mx[0] - s.y_mn[0]).abs() > t_dy {
        draw_vbar(ctx, px_prev, s.y_mn[0], s.y_mx[0], hw_v, c);
    }
    for i in 1..n {
        let px = s.xs[i];
        let y_mn = s.y_mn[i];
        let y_mx = s.y_mx[i];
        let y_ls = s.y_ls[i];
        if px - px_prev > t_dx {
            draw_segment(ctx, px_prev, prev_last, px, prev_last, sp.hw_base, c);
        }
        let lo_y = y_mn.min(y_mx).min(prev_last).min(y_ls);
        let hi_y = y_mn.max(y_mx).max(prev_last).max(y_ls);
        if hi_y - lo_y > t_dy {
            draw_vbar(ctx, px, lo_y, hi_y, hw_v, c);
        }
        px_prev = px;
        prev_last = y_ls;
    }
}

fn rasterize_band(
    rows: &mut [u8],
    width: usize,
    band_y0: i32,
    band_y1: i32,
    batches: &[Batch],
    sp: &StyleParams,
) {
    let stride = width * 4;
    let npx = rows.len() / 4;
    let px = rows.as_mut_ptr() as *mut u32;
    // Safety: RGBA8888 rows are 4-byte aligned and rows.len() is a multiple of 4.
    let words = unsafe { std::slice::from_raw_parts_mut(px, npx) };
    words.fill(0);
    for batch in batches {
        let by0 = batch.sy0.max(band_y0);
        let by1 = batch.sy1.min(band_y1);
        if by1 <= by0 {
            continue;
        }
        let start = (by0 - band_y0) as usize * stride;
        let ctx = Ctx {
            w: width,
            y0: by0,
            y1: by1,
            px: unsafe { px.add(start / 4) },
        };
        for s in &batch.series {
            draw_series(&ctx, s, sp);
        }
    }
}

const STRIP_ROWS: usize = 24;

struct PoolJob {
    ptr: usize,
    width: usize,
    height: usize,
    sp: StyleParams,
    work: Vec<Batch>,
    n_strips: usize,
    next_strip: AtomicUsize,
    remaining: AtomicUsize,
}

struct Pool {
    state: Mutex<PoolState>,
    work_cv: Condvar,
    done: Mutex<bool>,
    done_cv: Condvar,
    workers: usize,
}

struct PoolState {
    job: Option<Arc<PoolJob>>,
    generation: u64,
    shutdown: bool,
}

static POOL: OnceLock<Arc<Pool>> = OnceLock::new();

fn run_strips(job: &PoolJob, strip_y0: usize, strip_y1: usize) {
    let stride = job.width * 4;
    // Safety: each strip index is claimed by exactly one thread and strips are disjoint.
    let band = unsafe {
        std::slice::from_raw_parts_mut(
            (job.ptr as *mut u8).add(strip_y0 * stride),
            (strip_y1 - strip_y0) * stride,
        )
    };
    rasterize_band(
        band,
        job.width,
        strip_y0 as i32,
        strip_y1 as i32,
        &job.work,
        &job.sp,
    );
}

fn worker_loop(pool: Arc<Pool>) {
    let mut seen = 0u64;
    loop {
        let job = {
            let mut st = pool.state.lock().unwrap();
            loop {
                if st.generation != seen {
                    seen = st.generation;
                    break st.job.clone();
                }
                if st.shutdown {
                    return;
                }
                st = pool.work_cv.wait(st).unwrap();
            }
        };
        let Some(job) = job else { continue };
        loop {
            let idx = job.next_strip.fetch_add(1, Ordering::Relaxed);
            if idx >= job.n_strips {
                break;
            }
            let y0 = idx * STRIP_ROWS;
            let y1 = (y0 + STRIP_ROWS).min(job.height);
            let res = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                run_strips(&job, y0, y1);
            }));
            let _ = res;
            if job.remaining.fetch_sub(1, Ordering::AcqRel) == 1 {
                let mut d = pool.done.lock().unwrap();
                *d = true;
                pool.done_cv.notify_all();
            }
        }
    }
}

fn get_pool(workers: usize) -> Arc<Pool> {
    POOL.get_or_init(|| {
        let pool = Arc::new(Pool {
            state: Mutex::new(PoolState { job: None, generation: 0, shutdown: false }),
            work_cv: Condvar::new(),
            done: Mutex::new(true),
            done_cv: Condvar::new(),
            workers,
        });
        for i in 0..workers {
            let p = Arc::clone(&pool);
            let _ = std::thread::Builder::new()
                .name(format!("ld-raster-{i}"))
                .spawn(move || worker_loop(p));
        }
        pool
    })
    .clone()
}

#[pyfunction]
#[pyo3(signature = (buffer, width, height, sx, sy, style, line_w, lo, inv_t, batches, threads=1))]
#[allow(clippy::too_many_arguments)]
fn wave_raster<'py>(
    py: Python<'py>,
    mut buffer: PyReadwriteArray3<'py, u8>,
    width: usize,
    height: usize,
    sx: f64,
    sy: f64,
    style: u8,
    line_w: f64,
    lo: f64,
    inv_t: f64,
    batches: Vec<BatchIn<'py>>,
    threads: usize,
) -> PyResult<()> {
    if width == 0 || height == 0 || width > 16384 || height > 16384 {
        return Err(PyValueError::new_err("invalid raster size"));
    }
    {
        let view = buffer.as_array();
        let shape = view.shape();
        if shape.len() != 3 || shape[0] != height || shape[1] != width || shape[2] != 4 {
            return Err(PyValueError::new_err("raster buffer must have shape (height, width, 4)"));
        }
        if view.strides() != [width as isize * 4, 4, 1] {
            return Err(PyValueError::new_err("raster buffer must be contiguous"));
        }
    }
    // Snapshot every channel while the GIL is held, then rasterize with it released.
    let mut work: Vec<Batch> = Vec::with_capacity(batches.len());
    for (sy0, sy1, series, ymax, inv_y, y_off) in &batches {
        let mut dst = Vec::with_capacity(series.len());
        for (r, g, b, t, mn, mx, ls) in series {
            let tv = snapshot(t)?;
            let n = tv.len();
            let (mnv, mxv, lsv) = if style == STYLE_STEP {
                let a = snapshot(mn)?;
                let c = snapshot(mx)?;
                let d = snapshot(ls)?;
                if a.len() != n || c.len() != n || d.len() != n {
                    return Err(PyValueError::new_err("mismatched waveform channel lengths"));
                }
                (a, c, d)
            } else {
                let d = snapshot(ls)?;
                if d.len() != n {
                    return Err(PyValueError::new_err("mismatched waveform channel lengths"));
                }
                (Vec::new(), Vec::new(), d)
            };
            dst.push(Series {
                color: Color { r: *r, g: *g, b: *b },
                raw_t: tv,
                raw_mn: mnv,
                raw_mx: mxv,
                raw_ls: lsv,
                n: 0,
                hw: 0.0,
                xs: Vec::new(),
                y_ls: Vec::new(),
                y_mn: Vec::new(),
                y_mx: Vec::new(),
                pts: Vec::new(),
            });
        }
        work.push(Batch {
            sy0: *sy0 as i32,
            sy1: *sy1 as i32,
            ymax: *ymax,
            inv_y: *inv_y,
            y_off: *y_off,
            series: dst,
        });
    }
    let ptr = {
        let mut view = buffer.as_array_mut();
        view.as_mut_ptr() as usize
    };
    let total = width * height * 4;
    let x_max_logical = if sx > 0.0 {
        (width as f64 - 1.0).max(0.0) / sx
    } else {
        0.0
    };
    let scale = 0.5 * (sx + sy);
    let sp = StyleParams {
        style,
        hw_base: (0.5f64.max(0.5 * line_w) * scale) as f32,
        radius: ((1.5f64.max(line_w) + 0.5) * scale) as f32,
        t_dx: 0.2 * sx as f32,
        t_dy: 0.5 * sy as f32,
        ext: 2.0 * sx as f32,
    };
    let n_threads = threads.max(1).min(height.max(1));
    py.detach(|| {
        // One-time projection of all channels into device pixels, shared by every strip.
        for batch in &mut work {
            batch.prepare(style, line_w, lo, inv_t, x_max_logical, sx, sy, sp.hw_base, scale);
        }
        let base = ptr as *mut u8;
        if n_threads <= 1 {
            // SAFETY: `buffer` holds an exclusive NumPy borrow for this whole call.
            let full = unsafe { std::slice::from_raw_parts_mut(base, total) };
            rasterize_band(full, width, 0, height as i32, &work, &sp);
            return;
        }
        let n_strips = (height + STRIP_ROWS - 1) / STRIP_ROWS;
        let job = Arc::new(PoolJob {
            ptr: base as usize,
            width,
            height,
            sp,
            work,
            n_strips,
            next_strip: AtomicUsize::new(0),
            remaining: AtomicUsize::new(n_strips),
        });
        let workers = n_threads.saturating_sub(1).max(1);
        let pool = get_pool(workers);
        {
            let mut d = pool.done.lock().unwrap();
            *d = false;
            let mut st = pool.state.lock().unwrap();
            st.job = Some(job.clone());
            st.generation = st.generation.wrapping_add(1);
        }
        pool.work_cv.notify_all();
        // Main thread participates in draining strips, then waits for the rest.
        loop {
            let idx = job.next_strip.fetch_add(1, Ordering::Relaxed);
            if idx >= job.n_strips {
                break;
            }
            let y0 = idx * STRIP_ROWS;
            let y1 = (y0 + STRIP_ROWS).min(height);
            run_strips(&job, y0, y1);
            if job.remaining.fetch_sub(1, Ordering::AcqRel) == 1 {
                let mut d = pool.done.lock().unwrap();
                *d = true;
                pool.done_cv.notify_all();
            }
        }
        let mut d = pool.done.lock().unwrap();
        while !*d {
            d = pool.done_cv.wait(d).unwrap();
        }
        // Drop the job reference before returning so the next call can install a fresh one.
        drop(d);
        let mut st = pool.state.lock().unwrap();
        st.job = None;
    });
    Ok(())
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(wave_raster, m)?)
}
