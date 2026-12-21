"""DWARF type parsing + tree expansion tests for live_debug."""

import os
import unittest

from live_debug.elfsyms import TypeNode, load_dwarf_types
from live_debug.backend import Var, pack_value, unpack_value, _SIZES
from live_debug.app import children_of

ELF = "/home/oxide/STM32CubeIDE/TEST_20260501/TEST_20260501/Debug/TEST_20260501.elf"


class TestDwarfOnRealElf(unittest.TestCase):
    @unittest.skipUnless(os.path.exists(ELF), "real ELF not present")
    def test_real_elf_structs_and_arrays(self):
        types = load_dwarf_types(ELF)
        self.assertTrue(types, "DWARF types should be parsed")

        gyro = types.get("gyro")
        self.assertIsNotNone(gyro)
        self.assertEqual(gyro.kind, "struct")
        self.assertEqual(len(gyro.members), 3)
        names = [m[0] for m in gyro.members]
        self.assertEqual(names, ["roll", "pitch", "yaw"])

        pid = types.get("BMI088_Timp_PID")
        self.assertIsNotNone(pid)
        self.assertEqual(pid.kind, "struct")
        self.assertEqual(pid.size, 56)
        self.assertIn(("Kp", 0), [(m[0], m[1]) for m in pid.members[:1]])

        qekf = types.get("QEKF_INS")
        self.assertIsNotNone(qekf)
        self.assertEqual(qekf.kind, "struct")
        # nested array member q (float[4])
        q_member = next((m for m in qekf.members if m[0] == "q"), None)
        self.assertIsNotNone(q_member)
        self.assertEqual(q_member[2].kind, "array")
        self.assertEqual(q_member[2].count, 4)

        arr = types.get("IMU_QuaternionEKF_P")
        self.assertIsNotNone(arr)
        self.assertEqual(arr.kind, "array")
        self.assertEqual(arr.count, 36)

        vx = types.get("vx")
        self.assertIsNotNone(vx)
        self.assertEqual((vx.kind, vx.dtype), ("base", "f32"))


class TestChildrenOf(unittest.TestCase):
    def _f32(self):
        return TypeNode("base", "float", 4, dtype="f32")

    def test_struct_expansion_offsets(self):
        node = TypeNode("struct", "s", 12, members=[
            ("a", 0, self._f32()), ("b", 4, self._f32()), ("c", 8, self._f32()),
        ])
        var = Var("s", 0x1000, 12, "u8", 12, is_struct=True, layout=node)
        kids = children_of(var)
        self.assertEqual([k.name for k in kids], ["s.a", "s.b", "s.c"])
        self.assertEqual([k.addr for k in kids], [0x1000, 0x1004, 0x1008])
        self.assertEqual(kids[0].dtype, "f32")

    def test_array_expansion(self):
        node = TypeNode("array", "float[3]", 12, elem=self._f32(), count=3)
        var = Var("gyro", 0x2000, 12, "f32", 3, layout=node)
        kids = children_of(var)
        self.assertEqual([k.name for k in kids], ["gyro[0]", "gyro[1]", "gyro[2]"])
        self.assertEqual(kids[1].addr, 0x2004)

    def test_heuristic_array_without_dwarf(self):
        var = Var("buf", 0x3000, 16, "f32", 4)
        kids = children_of(var)
        self.assertEqual(len(kids), 4)
        self.assertEqual(kids[2].addr, 0x3008)

    def test_nested_array_of_struct(self):
        inner = TypeNode("struct", "pt", 8, members=[
            ("x", 0, self._f32()), ("y", 4, self._f32()),
        ])
        node = TypeNode("array", "pt[2]", 16, elem=inner, count=2)
        var = Var("pts", 0x4000, 16, "u8", 2, layout=node)
        kids = children_of(var)
        self.assertEqual(len(kids), 2)
        self.assertTrue(kids[0].is_struct)
        grand = children_of(kids[0])
        self.assertEqual([k.name for k in grand], ["pts[0].x", "pts[0].y"])


class TestU64(unittest.TestCase):
    def test_u64_pack_unpack(self):
        self.assertEqual(_SIZES["u64"], 8)
        var = Var("n", 0, 8, "u64", 1)
        data = pack_value(var, [2**40])
        self.assertEqual(unpack_value(var, data), [2**40])


if __name__ == "__main__":
    unittest.main()
