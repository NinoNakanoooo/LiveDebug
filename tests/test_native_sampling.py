"""Parity of the compiled SWD / J-Link HSS decoder with Python's unpack_value."""

import os
import struct
import sys
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from live_debug import native
from live_debug.backend import ReadRegion, Var, coalesce_read_regions
from live_debug.qt_app import LiveDebugMainWindow as Window


class TestNativeLoader(unittest.TestCase):
    def test_disabled_missing_and_incompatible_extensions(self):
        with patch.dict(os.environ, LIVEDEBUG_NATIVE="off"):
            self.assertIsNone(native._load_core()[0])
        with patch.dict(os.environ, LIVEDEBUG_NATIVE="1"):
            for module in (None, SimpleNamespace(API_VERSION=0), SimpleNamespace(API_VERSION=1)):
                with patch.dict(sys.modules, livedebug_native=module):
                    self.assertIsNone(native._load_core()[0])

    def test_cache_invalidated_when_layout_changes_but_size_does_not(self):
        var = Var("a", 0x20000000, 4, "i32")
        key = Window._read_plan_key([var], [])
        for other in (replace(var, dtype="u32"), replace(var, dtype="u16", count=2),
                      replace(var, bit_offset=1, bit_size=3)):
            self.assertEqual(other.total_bytes, var.total_bytes)
            self.assertNotEqual(key, Window._read_plan_key([other], []))
        self.assertNotEqual(key, Window._read_plan_key([], [(var.name, var)]))


@unittest.skipUnless(native.core, "requires the optional native wheel")
class TestSamplePlan(unittest.TestCase):
    def test_integer_float_array_and_mixed_root_child_layouts(self):
        variables, blobs = [], []
        for i, (dtype, fmt, values) in enumerate((
            ("u8", "B", [0, 255]), ("i8", "b", [-128, 127]),
            ("u16", "H", [0, 65535]), ("i16", "h", [-32768, 32767]),
            ("u32", "I", [1, 2**32-1]), ("i32", "i", [-2**31, 2**31-1]),
            ("u64", "Q", [2**53+1, 2**64-1]), ("i64", "q", [-2**63, 2**63-1]),
            ("f32", "f", [0.1, -9.25]), ("f64", "d", [-0.0, float("inf")]),
        )):
            data = struct.pack("<"+fmt*2, *values)
            variables.append(Var(dtype, 0x20000001 + 0x1000*i, len(data), dtype, 2))
            blobs.append(data)
        regs = coalesce_read_regions(variables)
        roots, children = ({v.name for v in variables[i::2]} for i in (0, 1))
        plan = native.make_sample_plan(regs, roots, children)
        self.assertIsNotNone(plan)
        for payload in (blobs, blobs[:-1], [b"", b"x", *blobs[2:]], []):
            expected = Window._unpack_regions(regs, payload, roots, children)
            self.assertEqual(plan.decode(payload), expected)
        mutable = [bytearray(b) for b in blobs]
        self.assertEqual(Window._unpack_regions(regs, mutable, roots, children, plan),
                         Window._unpack_regions(regs, mutable, roots, children))

    def test_overlaps_signed_bitfields_and_partial_last_field(self):
        variables = [
            Var("header", 0, 1, "u8"),
            Var("signed", 1, 2, "i16", bit_offset=4, bit_size=5),
            Var("unsigned", 1, 2, "u16", bit_offset=4, bit_size=5),
            Var("single", 2, 1, "i8", bit_offset=7, bit_size=1),
            Var("wide", 3, 8, "i64", bit_offset=0, bit_size=64),
        ]
        regs = coalesce_read_regions(variables)
        roots = {v.name for v in variables}
        plan = native.make_sample_plan(regs, roots, set())
        payload = b"\x01\xf0\xff" + struct.pack("<q", -2**63)
        for end in range(len(payload)+1):
            blobs = [payload[:end]]
            self.assertEqual(plan.decode(blobs), Window._unpack_regions(regs, blobs, roots, set()))
        rows, _ = plan.decode([payload])
        self.assertEqual([v[0] for _, v, _ in rows], [1, -1, 31, -1, -2**63])

    def test_reference_decoder_for_unsupported_layouts(self):
        v = Var("x", 0, 4, "u32")
        for variables in ([v, v], [replace(v, dtype="unknown")], [replace(v, deref_offsets=(0,))],
                          [replace(v, bit_offset=31, bit_size=2)]):
            regs = [ReadRegion(0, 4, [(item, 0) for item in variables])]
            self.assertIsNone(native.make_sample_plan(regs, {"x"}, set()))
