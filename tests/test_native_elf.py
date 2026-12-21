"""Differential checks for object/gimli and the reference pyelftools reader."""

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from live_debug import elfsyms as elf


_SOURCE = """\
struct Wide { char prefix[300]; unsigned tail; };
_Static_assert(__builtin_offsetof(struct Wide, tail) == 300, "unexpected ABI");
volatile struct Wide wide;
enum State { OFF = -1, RUN = 1 };
struct Node {
    enum State state;
    unsigned mode : 3;
    signed trim : 5;
    float gains[3];
    struct Node *next;
};
volatile struct Node motor = { RUN, 2, -4, { 1.0, 2.0, 3.0 }, 0 };
__attribute__((weak)) int weak_ref = 7;
int main(void) { return motor.state + weak_ref; }
"""


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("gcc"), "requires an ELF toolchain")
class TestElfAcceleration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "sample.elf"
        self.source = self.path.with_suffix(".c")
        self.source.write_text(_SOURCE, encoding="utf-8")

    def compile(self, *flags):
        subprocess.run(
            ["gcc", "-O0", *flags, str(self.source), "-o", str(self.path)],
            check=True,
            capture_output=True,
        )

    def assert_types_equal(self, actual, expected):
        """Walk recursive pointers without calling TypeNode.__eq__ on a cycle."""
        self.assertEqual(actual.keys(), expected.keys())
        pending = [(v, expected[k]) for k, v in actual.items()]
        seen = set()
        while pending:
            a, b = pending.pop()
            if a is None or b is None:
                self.assertIs(a, b)
                continue
            key = (id(a), id(b))
            if key in seen:
                continue
            seen.add(key)
            for field in ("kind", "name", "size", "dtype", "count", "enum_map",
                          "bit_offset", "bit_size", "decl_file", "decl_line"):
                self.assertEqual(getattr(a, field), getattr(b, field), field)
            self.assertEqual(len(a.members), len(b.members))
            for ma, mb in zip(a.members, b.members):
                self.assertEqual(ma[:2], mb[:2])
                pending.append((ma[2], mb[2]))
            pending.append((a.elem, b.elem))

    def assert_reference_matches(self):
        with patch.object(elf, "native_core", None):
            symbols = elf.list_symbols(self.path)
            types = elf.load_dwarf_types(self.path)
            code = elf.load_code_resolver(self.path)
        self.assertIn("weak_ref", {s.name for s in symbols if s.binding == "STB_WEAK"})
        # Disallow silent Python fallback hiding a broken native implementation.
        with patch("elftools.elf.elffile.ELFFile", side_effect=AssertionError("unexpected fallback")) as reader:
            self.assertEqual(elf.list_symbols(self.path), symbols)
            self.assert_types_equal(elf.load_dwarf_types(self.path), types)
            actual = elf.load_code_resolver(self.path)
            self.assertEqual(actual._funcs, code._funcs)
            self.assertEqual(actual._lines, code._lines)
            reader.assert_not_called()

    def test_dwarf2_multibyte_member_offset(self):
        self.compile("-gdwarf-2")
        for mode in (None, elf.native_core) if elf.native_core else (None,):
            with self.subTest(native=mode is not None), patch.object(elf, "native_core", mode):
                types = elf.load_dwarf_types(self.path)
                self.assertEqual(dict((n, off) for n, off, _ in types["wide"].members)["tail"], 300)
        self.assertEqual(elf._member_expression_offset(bytes([0x23, 0xAC, 2])), 300)
        for expr in ([0x23, 0xAC], [0x23, 1, 0x06], [0x23] + [0x80] * 9 + [2], [0x06, 1]):
            self.assertEqual(elf._member_expression_offset(expr), 0)

    @unittest.skipUnless(elf.native_core, "requires the optional native wheel")
    def test_dwarf_layouts_and_code(self):
        for version in (2, 4, 5):
            with self.subTest(version=version):
                self.compile(f"-gdwarf-{version}")
                self.assert_reference_matches()

    @unittest.skipUnless(elf.native_core, "requires the optional native wheel")
    def test_stripped_dynamic_symbols_without_dwarf(self):
        self.compile("-s", "-rdynamic")
        self.assert_reference_matches()
        self.assertEqual(elf.load_dwarf_types(self.path), {})

    def test_unsupported_input_uses_reference_reader(self):
        self.compile("-gdwarf-4")
        with patch.object(elf, "native_core") as rejected:
            rejected.elf_symbols.side_effect = ValueError
            rejected.elf_types.side_effect = ValueError
            rejected.elf_code.side_effect = ValueError
            self.assertIn("motor", {s.name for s in elf.list_symbols(self.path)})
            self.assertEqual(elf.load_dwarf_types(self.path)["motor"].kind, "struct")
            self.assertTrue(elf.load_code_resolver(self.path).has_symbols)
