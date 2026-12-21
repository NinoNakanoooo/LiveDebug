//! Compile a coalesced read plan once. Only immutable Python bytes cross the
//! detached section; neither a partial read nor a retry can touch the probe.
use pyo3::{
    exceptions::PyValueError,
    prelude::*,
    types::{PyBytes, PyList, PyString},
};

type Descriptor = (
    usize,
    usize,
    usize,
    Py<PyString>,
    bool,
    String,
    usize,
    u8,
    u8,
);
type Row<'py> = (
    Bound<'py, PyString>,
    Bound<'py, PyList>,
    Bound<'py, PyBytes>,
);
type Snapshots<'py> = (Vec<Row<'py>>, Vec<Row<'py>>);

#[derive(Clone, Copy)]
enum Kind {
    Unsigned,
    Signed,
    Float,
}

struct Field {
    block: usize,
    start: usize,
    end: usize,
    name: Py<PyString>,
    child: bool,
    kind: Kind,
    width: usize,
    count: usize,
    shift: u8,
    bits: u8,
}

#[derive(IntoPyObject)]
enum Number {
    Unsigned(u64),
    Signed(i64),
    Float(f64),
}

impl Field {
    fn compile(desc: Descriptor) -> PyResult<Self> {
        let (block, start, length, name, child, dtype, count, shift, bits) = desc;
        let (kind, width) = match dtype.as_str() {
            "u8" => (Kind::Unsigned, 1),
            "i8" => (Kind::Signed, 1),
            "u16" => (Kind::Unsigned, 2),
            "i16" => (Kind::Signed, 2),
            "u32" => (Kind::Unsigned, 4),
            "i32" => (Kind::Signed, 4),
            "u64" => (Kind::Unsigned, 8),
            "i64" => (Kind::Signed, 8),
            "f32" => (Kind::Float, 4),
            "f64" => (Kind::Float, 8),
            _ => return Err(PyValueError::new_err("unsupported sample type")),
        };
        let end = start
            .checked_add(length)
            .ok_or_else(|| PyValueError::new_err("invalid offset"))?;
        let count = if bits == 0 {
            count.min(length / width)
        } else {
            if matches!(kind, Kind::Float)
                || usize::from(bits) + usize::from(shift) > width * 8
                || length < width
            {
                return Err(PyValueError::new_err("invalid bit field"));
            }
            1
        };
        Ok(Self {
            block,
            start,
            end,
            name,
            child,
            kind,
            width,
            count,
            shift: if bits == 0 { 0 } else { shift },
            bits: if bits == 0 { (width * 8) as u8 } else { bits },
        })
    }

    fn number(&self, raw: &[u8]) -> Number {
        // chunks_exact supplies one complete element, even for unaligned data.
        let n = match self.width {
            1 => u64::from(raw[0]),
            2 => u64::from(u16::from_le_bytes(raw.try_into().unwrap())),
            4 => u64::from(u32::from_le_bytes(raw.try_into().unwrap())),
            _ => u64::from_le_bytes(raw.try_into().unwrap()),
        };
        let pad = 64 - self.bits;
        match self.kind {
            Kind::Unsigned => Number::Unsigned(((n >> self.shift) << pad) >> pad),
            Kind::Signed => Number::Signed((((n >> self.shift) << pad) as i64) >> pad),
            Kind::Float if self.width == 4 => Number::Float(f32::from_bits(n as u32) as f64),
            Kind::Float => Number::Float(f64::from_bits(n)),
        }
    }
}

#[pyclass(frozen)]
struct SamplePlan {
    fields: Vec<Field>,
}

#[pymethods]
impl SamplePlan {
    #[new]
    fn new(descriptors: Vec<Descriptor>) -> PyResult<Self> {
        let fields = descriptors
            .into_iter()
            .map(Field::compile)
            .collect::<PyResult<_>>()?;
        Ok(Self { fields })
    }

    fn decode<'py>(
        &self,
        py: Python<'py>,
        blobs: Vec<Bound<'py, PyBytes>>,
    ) -> PyResult<Snapshots<'py>> {
        // Keep the Python objects alive until the native scan has finished.
        let blocks: Vec<_> = blobs.iter().map(|b| b.as_bytes()).collect();
        let (rows, values) = py.detach(|| {
            let mut rows = Vec::with_capacity(self.fields.len());
            let mut values = Vec::with_capacity(self.fields.len());
            for field in &self.fields {
                if let Some(raw) = blocks
                    .get(field.block)
                    .and_then(|b| b.get(field.start..field.end))
                {
                    rows.push((field, raw));
                    values.extend(
                        raw.chunks_exact(field.width)
                            .take(field.count)
                            .map(|chunk| field.number(chunk)),
                    );
                }
            }
            (rows, values)
        });

        let mut roots = Vec::new();
        let mut children = Vec::new();
        let mut values = values.into_iter();
        for (field, raw) in rows {
            let dest = if field.child {
                &mut children
            } else {
                &mut roots
            };
            dest.push((
                field.name.bind(py).clone(),
                PyList::new(py, values.by_ref().take(field.count))?,
                PyBytes::new(py, raw),
            ));
        }
        Ok((roots, children))
    }
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<SamplePlan>()
}
