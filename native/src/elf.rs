//! Parse ELF and DWARF without holding the GIL. All addresses and DIE offsets
//! come from the same byte snapshot, even when a linker replaces the file.
use gimli::{self as g, AttributeValue as Value, Dwarf, EndianSlice, Reader, RunTimeEndian, Unit};
use object::{elf, Object, ObjectSection, ObjectSymbol, SectionFlags, SymbolFlags};
use pyo3::{exceptions::PyValueError, prelude::*};
use std::collections::{HashMap, HashSet};
use std::path::PathBuf;

type Result<T> = std::result::Result<T, Box<dyn std::error::Error + Send + Sync>>;
type Slice<'a> = EndianSlice<'a, RunTimeEndian>;
type Symbol = (String, u64, u64, &'static str);
type Function = (u64, u64, String);
type Line = (u64, String, u64);

fn read_elf<T: Send>(
    py: Python<'_>,
    path: PathBuf,
    parse: impl FnOnce(&object::File<'_>) -> Result<T> + Send,
) -> PyResult<T> {
    py.detach(move || {
        let bytes = std::fs::read(path)?;
        let file = object::File::parse(&*bytes)?;
        if file.format() != object::BinaryFormat::Elf {
            return Err("expected ELF".into());
        }
        parse(&file)
    })
    .map_err(|e| PyValueError::new_err(e.to_string()))
}

#[pyfunction]
fn elf_symbols(py: Python<'_>, path: PathBuf) -> PyResult<Vec<Symbol>> {
    read_elf(py, path, |file| {
        let dynamic = file.section_by_name(".symtab").is_none();
        if dynamic && file.section_by_name(".dynsym").is_none() {
            return Err("no ELF symbol table".into());
        }
        let mut result = Vec::new();
        let mut seen = HashSet::new();
        for symbol in if dynamic {
            file.dynamic_symbols()
        } else {
            file.symbols()
        } {
            let SymbolFlags::Elf { st_info, .. } = symbol.flags() else {
                continue;
            };
            if !matches!(st_info & 0x0f, elf::STT_OBJECT | elf::STT_NOTYPE) {
                continue;
            }
            let binding = match st_info >> 4 {
                elf::STB_GLOBAL => "STB_GLOBAL",
                elf::STB_WEAK => "STB_WEAK",
                _ => continue,
            };
            let addr = symbol.address();
            let size = symbol.size();
            let name = symbol.name()?;
            if !name.is_empty() && (addr != 0 || size != 0) && seen.insert((name, addr)) {
                result.push((name.to_owned(), addr, size, binding));
            }
        }
        Ok(result)
    })
}

fn read_dwarf<T>(
    file: &object::File<'_>,
    parse: impl FnOnce(&Dwarf<Slice<'_>>) -> Result<T>,
) -> Result<T> {
    // pyelftools handles relocations and supplementary debug files. Never
    // return partially relocated offsets from a relocatable .o file.
    if file.kind() == object::ObjectKind::Relocatable
        || file.section_by_name(".gnu_debuglink").is_some()
        || file.section_by_name(".zdebug_info").is_some()
    {
        return Err("use pyelftools for external/relocatable debug sections".into());
    }
    let endian = if file.is_little_endian() {
        RunTimeEndian::Little
    } else {
        RunTimeEndian::Big
    };
    let sections = g::DwarfSections::load(|id| match file.section_by_name(id.name()) {
        Some(s) => s.uncompressed_data(),
        None => Ok(std::borrow::Cow::Borrowed(&[][..])),
    })?;
    parse(&sections.borrow(|data| EndianSlice::new(data, endian)))
}

// Match _line_entry_path: for DWARF <= 4, directory zero means there is
// no explicit include directory. Only variable declarations add DW_AT_comp_dir.
fn source_path<'a>(
    dwarf: &Dwarf<Slice<'a>>,
    unit: &Unit<Slice<'a>>,
    hdr: &g::LineProgramHeader<Slice<'a>>,
    index: u64,
) -> Result<String> {
    if index == 0 && hdr.version() < 5 {
        return Ok(String::new());
    }
    let Some(entry) = hdr.file(index) else {
        return Ok(String::new());
    };
    let name = dwarf
        .attr_string(unit, entry.path_name())?
        .to_string_lossy();
    if name.is_empty()
        || name.starts_with(['/', '\\'])
        || (hdr.version() < 5 && entry.directory_index() == 0)
    {
        return Ok(name.into_owned());
    }
    if let Some(dir) = entry.directory(hdr) {
        let dir = dwarf.attr_string(unit, dir)?.to_string_lossy();
        if !dir.is_empty() {
            let sep = if dir.contains('\\') && !dir.contains('/') {
                '\\'
            } else {
                '/'
            };
            return Ok(format!("{}{sep}{name}", dir.trim_end_matches(['/', '\\'])));
        }
    }
    Ok(name.into_owned())
}

#[pyfunction]
fn elf_code(py: Python<'_>, path: PathBuf) -> PyResult<(Vec<Function>, Vec<Line>)> {
    read_elf(py, path, |file| {
        let executable: HashSet<_> = file
            .sections()
            .filter(|s| match s.flags() {
                SectionFlags::Elf { sh_flags } => sh_flags & u64::from(elf::SHF_EXECINSTR) != 0,
                _ => false,
            })
            .map(|s| s.index())
            .collect();
        let mut functions = Vec::new();
        for symbol in file.symbols().chain(file.dynamic_symbols()) {
            let SymbolFlags::Elf { st_info, .. } = symbol.flags() else {
                continue;
            };
            if !matches!(st_info & 0x0f, elf::STT_FUNC | elf::STT_NOTYPE)
                || !symbol
                    .section_index()
                    .is_some_and(|i| executable.contains(&i))
            {
                continue;
            }
            let addr = symbol.address() & !1;
            let name = symbol.name()?;
            if addr != 0 && !name.is_empty() && !name.starts_with('$') {
                functions.push((addr, symbol.size(), name.to_owned()));
            }
        }
        let lines = read_dwarf(file, |dwarf| {
            let mut lines = Vec::new();
            let mut units = dwarf.units();
            while let Some(header) = units.next()? {
                let unit = dwarf.unit(header)?;
                let Some(program) = unit.line_program.clone() else {
                    continue;
                };
                let mut paths = HashMap::new();
                let mut rows = program.rows();
                while let Some((hdr, row)) = rows.next_row()? {
                    let pc = row.address() & !1;
                    if row.end_sequence() {
                        lines.push((pc, String::new(), 0));
                    } else if let Some(n) = row.line() {
                        let idx = row.file_index();
                        if let std::collections::hash_map::Entry::Vacant(e) = paths.entry(idx) {
                            e.insert(source_path(dwarf, &unit, hdr, idx)?);
                        }
                        if !paths[&idx].is_empty() {
                            lines.push((pc, paths[&idx].clone(), n.get()));
                        }
                    }
                }
            }
            Ok(lines)
        })?;
        Ok((functions, lines))
    })
}

// Return only layout metadata. Python shares a single recursive TypeNode
// builder with pyelftools, including enum signedness and pointer cycle handling.
type Layout = (&'static str, String, Vec<(&'static str, i128)>, Vec<usize>);
type Variable = (String, usize, String, u64, String);
type Index = (HashMap<usize, Layout>, Vec<Variable>);

fn index_types(dwarf: &Dwarf<Slice<'_>>) -> Result<Index> {
    let mut layouts: HashMap<usize, Layout> = HashMap::new();
    let mut variables = Vec::new();
    let mut units = dwarf.units();
    while let Some(header) = units.next()? {
        let unit = dwarf.unit(header)?;
        let base = unit
            .header
            .offset()
            .as_debug_info_offset()
            .ok_or("unsupported type unit")?
            .0;
        let comp_dir = unit
            .comp_dir
            .map(|s| s.to_string_lossy().into_owned())
            .unwrap_or_default();
        let mut ancestors = Vec::new();
        let mut entries = unit.entries();
        let mut depth = 0isize;
        while let Some((delta, die)) = entries.next_dfs()? {
            depth += delta;
            if depth < 0 || depth as usize > ancestors.len() {
                return Err("invalid DIE nesting".into());
            }
            ancestors.truncate(depth as usize);
            let off = base + die.offset().0;
            let parent = ancestors.last().copied();
            ancestors.push(off);
            let tag = die.tag();
            match tag {
                g::DW_TAG_member | g::DW_TAG_enumerator | g::DW_TAG_subrange_type => {
                    let Some(layout) = parent.and_then(|key| layouts.get_mut(&key)) else {
                        continue;
                    };
                    layout.3.push(off);
                }
                g::DW_TAG_variable
                | g::DW_TAG_const_type
                | g::DW_TAG_volatile_type
                | g::DW_TAG_typedef
                | g::DW_TAG_restrict_type
                | g::DW_TAG_atomic_type
                | g::DW_TAG_pointer_type
                | g::DW_TAG_enumeration_type
                | g::DW_TAG_base_type
                | g::DW_TAG_array_type
                | g::DW_TAG_structure_type
                | g::DW_TAG_class_type
                | g::DW_TAG_union_type => {}
                _ => continue,
            }
            let mut name = String::new();
            let mut type_ref = None;
            let (mut file, mut line) = (0, 0);
            let mut has_origin = false;
            let mut attrs = die.attrs();
            let mut fields = Vec::new();
            while let Some(attr) = attrs.next()? {
                let key = attr.name();
                let value = attr.raw_value();
                match key {
                    g::DW_AT_name => {
                        name = dwarf
                            .attr_string(&unit, value)?
                            .to_string_lossy()
                            .into_owned();
                    }
                    g::DW_AT_type => {
                        let Value::UnitRef(rel) = value else {
                            return Err("use pyelftools for non-local type references".into());
                        };
                        type_ref = Some(
                            rel.to_debug_info_offset(&unit.header)
                                .ok_or("invalid type offset")?
                                .0,
                        );
                    }
                    g::DW_AT_decl_file => file = value.udata_value().unwrap_or(0),
                    g::DW_AT_decl_line => line = value.udata_value().unwrap_or(0),
                    g::DW_AT_specification | g::DW_AT_abstract_origin => has_origin = true,
                    g::DW_AT_byte_size
                    | g::DW_AT_declaration
                    | g::DW_AT_encoding
                    | g::DW_AT_bit_size
                    | g::DW_AT_bit_offset
                    | g::DW_AT_data_bit_offset
                    | g::DW_AT_data_member_location
                    | g::DW_AT_const_value
                    | g::DW_AT_count
                    | g::DW_AT_upper_bound => {
                        let number = match value {
                            Value::Sdata(n) => i128::from(n),
                            Value::Flag(b) => i128::from(b),
                            Value::Block(mut expr) | Value::Exprloc(g::Expression(mut expr)) => {
                                // A constant member offset is exactly one DW_OP_plus_uconst.
                                // Never apply just the prefix of a dynamic expression.
                                if key != g::DW_AT_data_member_location
                                    || expr.read_u8().ok() != Some(g::DW_OP_plus_uconst.0)
                                {
                                    continue;
                                }
                                let Ok(offset) = expr.read_uleb128() else {
                                    continue;
                                };
                                if !expr.is_empty() {
                                    continue;
                                }
                                i128::from(offset)
                            }
                            _ => i128::from(
                                value.udata_value().ok_or("non-constant layout attribute")?,
                            ),
                        };
                        fields.push((key.static_string().ok_or("unknown attribute")?, number));
                    }
                    _ => {}
                }
            }
            if tag == g::DW_TAG_variable {
                let Some(target) = type_ref else { continue };
                if name.is_empty() {
                    continue;
                }
                if has_origin && (file == 0 || line == 0) {
                    return Err("use pyelftools to resolve inherited declarations".into());
                }
                let src = match &unit.line_program {
                    Some(lp) if file > 0 => source_path(dwarf, &unit, lp.header(), file)?,
                    _ => String::new(),
                };
                variables.push((name, target, src, line, comp_dir.clone()));
            } else {
                if let Some(target) = type_ref {
                    fields.push(("DW_AT_type", target as i128));
                }
                layouts.insert(
                    off,
                    (
                        tag.static_string().ok_or("unknown tag")?,
                        name,
                        fields,
                        Vec::new(),
                    ),
                );
            }
        }
    }
    Ok((layouts, variables))
}

#[pyfunction]
fn elf_types(py: Python<'_>, path: PathBuf) -> PyResult<Index> {
    read_elf(py, path, |file| read_dwarf(file, index_types))
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(elf_symbols, m)?)?;
    m.add_function(wrap_pyfunction!(elf_types, m)?)?;
    m.add_function(wrap_pyfunction!(elf_code, m)?)?;
    Ok(())
}
