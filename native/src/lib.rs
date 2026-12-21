//! Optional LiveDebug kernels. Keep the ABI in sync with live_debug/native.py.
use pyo3::prelude::*;

mod elf;
#[cfg(feature = "probe-rs")]
mod probe;
mod raster;
mod sampling;
mod wave;

#[pymodule]
fn livedebug_native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("API_VERSION", 1)?;
    sampling::register(m)?;
    elf::register(m)?;
    wave::register(m)?;
    raster::register(m)?;
    #[cfg(feature = "probe-rs")]
    probe::register(m)?;
    Ok(())
}
