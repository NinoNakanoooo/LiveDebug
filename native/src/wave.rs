//! Pixel-bucket envelopes for dense, already windowed waveform data.
use numpy::{IntoPyArray, PyArray1, PyArrayMethods, PyReadonlyArray1, PyUntypedArrayMethods};
use pyo3::{exceptions::PyValueError, prelude::*};

type Input<'py> = PyReadonlyArray1<'py, f64>;
type Points<'py> = Bound<'py, PyArray1<f64>>;
type Envelope<'py> = (Points<'py>, Points<'py>, Points<'py>, Points<'py>);

// A read-only NumPy borrow does not prevent Python from changing an array after
// we release the GIL. Snapshot the viewport, never the entire WatchItem.
fn snapshot(array: &Input<'_>) -> PyResult<Vec<f64>> {
    if !array.data().is_aligned() || array.strides()[0] % 8 != 0 {
        return Err(PyValueError::new_err("unaligned waveform data"));
    }
    Ok(match array.as_slice() {
        Ok(values) => values.to_vec(),
        // The four columns of an archived prefix can be strided views.
        Err(_) => array.as_array().iter().copied().collect(),
    })
}

#[pyfunction]
fn wave_envelope<'py>(
    py: Python<'py>,
    times: Input<'py>,
    lower: Input<'py>,
    upper: Input<'py>,
    last: Input<'py>,
    window: (f64, f64, usize),
    line: bool,
) -> PyResult<Envelope<'py>> {
    let (lo, span, width) = window;
    let n = times.len();
    if width == 0
        || width > i64::MAX as usize
        || lower.len() != n
        || upper.len() != n
        || last.len() != n
    {
        return Err(PyValueError::new_err("invalid waveform width or lengths"));
    }
    let ts = snapshot(&times)?;
    let mn = snapshot(&lower)?;
    // Raw (non-pyramid) samples share one array for all three value channels.
    let upper = (!upper.is(&*lower)).then(|| snapshot(&upper)).transpose()?;
    let last = (!last.is(&*lower)).then(|| snapshot(&last)).transpose()?;

    let (t, y, max, end) = py.detach(|| {
        let mx = upper.as_deref().unwrap_or(&mn);
        let ls = last.as_deref().unwrap_or(&mn);
        let cap = width.min(n);
        let mut t = Vec::with_capacity(if line { 2 * cap } else { cap });
        let mut y = Vec::with_capacity(t.capacity());
        let mut max = Vec::with_capacity(if line { 0 } else { cap });
        let mut end = Vec::with_capacity(max.capacity());
        let pixel = |time: f64| {
            // Keep NumPy's operation order at pixel boundaries. Non-finite
            // and overflowing int64 conversions are clipped to pixel zero.
            let x = (time - lo) / span * width as f64;
            if x >= i64::MAX as f64 {
                0
            } else {
                (x as i64).clamp(0, width as i64 - 1)
            }
        };
        let mut i = 0;
        while i < n {
            let bucket = pixel(ts[i]);
            if !line {
                let (mut min_val, mut max_val) = (mn[i], mx[i]);
                i += 1;
                while i < n && pixel(ts[i]) == bucket {
                    if mn[i] <= min_val || mn[i].is_nan() {
                        min_val = mn[i];
                    }
                    if mx[i] >= max_val || mx[i].is_nan() {
                        max_val = mx[i];
                    }
                    i += 1;
                }
                t.push(ts[i - 1]);
                y.push(min_val);
                max.push(max_val);
                end.push(ls[i - 1]);
                continue;
            }
            let (mut a, mut b) = (i, i);
            i += 1;
            while i < n && pixel(ts[i]) == bucket {
                // argmin/argmax keep the first tie and the first NaN.
                if mn[i] < mn[a] || (mn[i].is_nan() && !mn[a].is_nan()) {
                    a = i;
                }
                if mx[i] > mx[b] || (mx[i].is_nan() && !mx[b].is_nan()) {
                    b = i;
                }
                i += 1;
            }
            if a == b {
                t.push(ts[i - 1]);
                y.push(ls[i - 1]);
            } else {
                t.extend([ts[a.min(b)], ts[a.max(b)]]);
                y.extend(if a < b {
                    [mn[a], mx[b]]
                } else {
                    [mx[b], mn[a]]
                });
            }
        }
        (t, y, max, end)
    });
    let t = t.into_pyarray(py);
    let y = y.into_pyarray(py);
    if line {
        Ok((t, y.clone(), y.clone(), y))
    } else {
        Ok((t, y, max.into_pyarray(py), end.into_pyarray(py)))
    }
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(wave_envelope, m)?)
}
