"""Load the optional wheel once. A source update may precede its native wheel."""

import os


def _load_core():
    if os.environ.get("LIVEDEBUG_NATIVE", "").strip().lower() in {"0", "off", "false"}:
        return None, "disabled by LIVEDEBUG_NATIVE"
    try:
        import livedebug_native
    except (ImportError, OSError) as exc:
        return None, str(exc)
    if getattr(livedebug_native, "API_VERSION", None) != 1:
        return None, "incompatible livedebug-native API, rebuild the wheel"
    required = ("SamplePlan", "elf_symbols", "elf_types", "elf_code", "wave_envelope")
    if not all(callable(getattr(livedebug_native, name, None)) for name in required):
        return None, "incomplete livedebug-native extension"
    return livedebug_native, "native"


core, status = _load_core()


def make_sample_plan(regions, root_names, child_names):
    """Prepare a decoder for this watch layout, never for dynamic pointers."""
    if core is None or not regions:
        return None
    fields = []
    names = set()
    for block, region in enumerate(regions):
        for var, offset in region.slices:
            name = var.name
            if name not in root_names and name not in child_names:
                continue
            if name in names or var.is_dynamic_ptr:
                # With duplicate names a short read can change which row wins.
                return None
            names.add(name)
            fields.append((block, offset, var.total_bytes, name, name not in root_names,
                           var.dtype, var.count, var.bit_offset or 0, var.bit_size))
    try:
        return core.SamplePlan(fields)
    except (TypeError, ValueError, OverflowError):
        # Unknown formats and unusual bitfields use backend.unpack_value.
        return None
