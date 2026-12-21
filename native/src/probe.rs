//! Opt-in SWD session. A poll acquires core 0 once and reads every region
//! without reacquiring the GIL or crossing the GDB protocol boundary.
use std::{fmt::Display, sync::Mutex, time::Duration};

use probe_rs::{
    config::Registry,
    probe::{list::Lister, DebugProbeSelector, WireProtocol},
    Core, MemoryInterface, Permissions, Session,
};
use pyo3::{
    exceptions::{PyConnectionError, PyOSError, PyValueError},
    prelude::*,
};

#[pyclass(frozen, module = "livedebug_native")]
struct ProbeRsSession {
    session: Mutex<Option<Session>>,
    #[pyo3(get)]
    info: String,
}

fn io_error(error: impl Display) -> PyErr {
    PyOSError::new_err(format!("probe-rs: {error}"))
}

fn check_span(addr: u32, len: usize) -> PyResult<()> {
    if len > 0 && len - 1 > (u32::MAX - addr) as usize {
        return Err(PyValueError::new_err(
            "probe-rs: 访问范围超出 32 位地址空间",
        ));
    }
    Ok(())
}

fn read_spans(
    core: &mut impl MemoryInterface,
    spans: Vec<(u32, usize)>,
) -> Result<Vec<Vec<u8>>, probe_rs::Error> {
    let mut result = Vec::with_capacity(spans.len());
    for (addr, len) in spans {
        let addr = u64::from(addr);
        let mut buf = vec![0; len];
        // Do not use MemoryInterface::read, which can touch adjacent
        // MMIO registers while rounding an unaligned span to words.
        if len == 2 && addr.is_multiple_of(2) {
            buf.copy_from_slice(&core.read_word_16(addr)?.to_le_bytes());
        } else if len > 0 && addr.is_multiple_of(4) && len.is_multiple_of(4) {
            core.read_mem_32bit(addr, &mut buf)?;
        } else if len > 0 {
            core.read_8(addr, &mut buf)?;
        }
        result.push(buf);
    }
    Ok(result)
}

impl ProbeRsSession {
    fn with_core<T: Send>(
        &self,
        py: Python<'_>,
        op: impl FnOnce(&mut Core<'_>) -> Result<T, probe_rs::Error> + Send,
    ) -> PyResult<T> {
        py.detach(|| {
            let mut guard = self.session.lock().map_err(io_error)?;
            let session = guard
                .as_mut()
                .ok_or_else(|| PyConnectionError::new_err("probe-rs 未连接"))?;
            let mut core = session.core(0).map_err(io_error)?;
            op(&mut core).map_err(io_error)
        })
    }
}

#[pymethods]
impl ProbeRsSession {
    #[new]
    fn new(py: Python<'_>, chips: Vec<String>, selector: String, speed_khz: u32) -> PyResult<Self> {
        py.detach(move || {
            let filter = if selector.contains(':') {
                Some(
                    selector
                        .parse::<DebugProbeSelector>()
                        .map_err(|_| PyValueError::new_err("probe-rs: 需要 VID:PID[:SERIAL]"))?,
                )
            } else {
                None
            };
            // Resolve Cube package aliases in the registry before opening USB.
            // Never retry a failed attach with a different probe or target.
            let registry = Registry::from_builtin_families();
            let target = chips
                .iter()
                .find_map(|chip| registry.get_target_by_name(chip).ok())
                .ok_or_else(|| {
                    PyValueError::new_err(format!("probe-rs 找不到唯一目标: {chips:?}"))
                })?;
            if !target
                .cores
                .first()
                .is_some_and(|c| c.core_type.is_cortex_m())
            {
                return Err(PyValueError::new_err("probe-rs 直连仅支持 Cortex-M 内核 0"));
            }
            let probes = Lister::new().list_all();
            let mut matches = probes.iter().filter(|p| match &filter {
                Some(f) => f.matches_probe(p),
                None => {
                    selector.is_empty() || p.serial_number.as_deref() == Some(selector.as_str())
                }
            });
            let info = matches.next().ok_or_else(|| {
                PyConnectionError::new_err("probe-rs 未找到匹配的探针，请检查 USB 和探针标识")
            })?;
            if matches.next().is_some() {
                return Err(PyValueError::new_err(
                    "probe-rs 匹配多支探针，请指定 VID:PID:SERIAL",
                ));
            }
            let mut probe = info.open().map_err(io_error)?;
            probe.select_protocol(WireProtocol::Swd).map_err(io_error)?;
            let speed = probe.set_speed(speed_khz).map_err(io_error)?;
            let label = format!("{} · {} · {speed} kHz", info.identifier, target.name);
            let session = probe
                .attach_with_registry(target, Permissions::default(), &registry)
                .map_err(io_error)?;
            Ok(Self {
                session: Mutex::new(Some(session)),
                info: label,
            })
        })
    }

    fn read_regions(&self, py: Python<'_>, spans: Vec<(u32, usize)>) -> PyResult<Vec<Vec<u8>>> {
        // Reject an invalid plan before any peripheral reads take effect.
        // A damaged ELF can describe a multi-gigabyte symbol. Do not allocate
        // unbounded buffers for one GUI poll or one RTT read.
        let mut remaining = 64 * 1024 * 1024usize;
        for &(addr, len) in &spans {
            check_span(addr, len)?;
            remaining = remaining
                .checked_sub(len)
                .ok_or_else(|| PyOSError::new_err("probe-rs: 单次读取总量超过 64 MiB"))?;
        }
        self.with_core(py, |core| read_spans(core, spans))
    }

    fn write(&self, py: Python<'_>, addr: u32, data: Vec<u8>) -> PyResult<()> {
        check_span(addr, data.len())?;
        self.with_core(py, |core| {
            let addr = u64::from(addr);
            if data.is_empty() {
                return Ok(());
            }
            if data.len() == 2 && addr.is_multiple_of(2) {
                core.write_word_16(addr, u16::from_le_bytes([data[0], data[1]]))?;
            } else if addr.is_multiple_of(4) && data.len().is_multiple_of(4) {
                core.write_mem_32bit(addr, &data)?;
            } else {
                core.write_8(addr, &data)?;
            }
            core.flush()
        })
    }

    fn is_halted(&self, py: Python<'_>) -> PyResult<bool> {
        self.with_core(py, |core| core.core_halted())
    }

    fn halt(&self, py: Python<'_>) -> PyResult<u64> {
        self.with_core(py, |core| Ok(core.halt(Duration::from_secs(1))?.pc))
    }

    fn run(&self, py: Python<'_>) -> PyResult<()> {
        self.with_core(py, |core| core.run())
    }

    fn reset(&self, py: Python<'_>, halt: bool) -> PyResult<Option<u64>> {
        self.with_core(py, |core| {
            if halt {
                Ok(Some(core.reset_and_halt(Duration::from_secs(1))?.pc))
            } else {
                core.reset()?;
                Ok(None)
            }
        })
    }

    fn close(&self, py: Python<'_>) -> PyResult<()> {
        // Session::drop performs USB I/O during debug-port teardown.
        py.detach(|| {
            drop(self.session.lock().map_err(io_error)?.take());
            Ok(())
        })
    }
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<ProbeRsSession>()
}

#[cfg(test)]
mod tests {
    use super::read_spans;
    use probe_rs::{CoreDump, CoreType, InstructionSet};

    #[test]
    fn sparse_reads_are_exact_ordered_and_do_not_round_outwards() {
        // Unmapped bytes represent side-effectful registers. Reading one more
        // byte than requested would fail the simulated access.
        let mut dump = CoreDump {
            registers: Default::default(),
            data: vec![
                (0x1001..0x1004, vec![1, 2, 3]),
                (0x2002..0x2004, vec![4, 5]),
                (0x3000..0x3004, vec![6, 7, 8, 9]),
            ],
            instruction_set: InstructionSet::Thumb2,
            supports_native_64bit_access: false,
            core_type: CoreType::Armv7em,
            fpu_support: false,
            floating_point_register_count: None,
        };
        let spans = vec![(0x3000, 4), (0x1001, 3), (0x2002, 2), (0, 0), (0x1002, 1)];
        assert_eq!(
            read_spans(&mut dump, spans).unwrap(),
            vec![vec![6, 7, 8, 9], vec![1, 2, 3], vec![4, 5], vec![], vec![2]]
        );
        assert!(read_spans(&mut dump, vec![(0x1001, 3), (0x2002, 4)]).is_err());
    }
}
