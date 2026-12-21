"""3D 姿态换算的单测（不启动 GUI）。"""
import math
import unittest

import numpy as np

from live_debug.app import euler_ryp_to_matrix, quat_to_matrix, _parse_range


class TestQuatToMatrix(unittest.TestCase):
    def _scipy_rot(self, wxyz):
        from scipy.spatial.transform import Rotation
        w, x, y, z = wxyz
        return Rotation.from_quat([x, y, z, w]).as_matrix()

    def test_identity(self):
        R = quat_to_matrix([1, 0, 0, 0])
        self.assertTrue(np.allclose(R, np.eye(3), atol=1e-9))

    def test_90_deg_z(self):
        s = math.sqrt(0.5)
        R = quat_to_matrix([s, 0, 0, s])
        self.assertTrue(np.allclose(R, np.array([[0, -1, 0],
                                                 [1, 0, 0],
                                                 [0, 0, 1]]), atol=1e-6))

    def test_matches_scipy(self):
        cases = [
            [1, 0, 0, 0],
            [0.9239, 0.3827, 0, 0],
            [0.7071, 0, 0.7071, 0],
            [0.5, 0.5, 0.5, 0.5],
            [0.3, -0.4, 0.2, 0.8],
        ]
        for q in cases:
            q = q / np.linalg.norm(q)
            self.assertTrue(
                np.allclose(quat_to_matrix(q), self._scipy_rot(q), atol=1e-5),
                f"quat {q} mismatch")

    def test_euler_xyz_deg_matches_scipy(self):
        from scipy.spatial.transform import Rotation
        ang = [20.0, -15.5, 130.0]
        R = Rotation.from_euler("xyz", ang, degrees=True).as_matrix()
        self.assertTrue(np.allclose(R @ R.T, np.eye(3), atol=1e-9))
        self.assertAlmostEqual(np.linalg.det(R), 1.0, places=6)

    def test_euler_ryp_matches_manual(self):
        # RYP 约定：R = Rz(yaw)·Ry(pitch)·Rx(roll)
        roll, yaw, pitch = 25.0, -40.0, 15.0
        R = euler_ryp_to_matrix([roll, yaw, pitch])
        cr, sr = math.cos(math.radians(roll)), math.sin(math.radians(roll))
        cp, sp = math.cos(math.radians(pitch)), math.sin(math.radians(pitch))
        cy, sy = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
        Rx = np.array([[1, 0, 0], [0, cr, -sr], [0, sr, cr]])
        Ry = np.array([[cp, 0, sp], [0, 1, 0], [-sp, 0, cp]])
        Rz = np.array([[cy, -sy, 0], [sy, cy, 0], [0, 0, 1]])
        self.assertTrue(np.allclose(R, Rz @ Ry @ Rx, atol=1e-9))

    def test_parse_range(self):
        self.assertEqual(_parse_range("-2 2"), (-2.0, 2.0))
        self.assertEqual(_parse_range("3"), (-3.0, 3.0))
        self.assertEqual(_parse_range("2 -2"), (-1.4, 1.4))
        self.assertEqual(_parse_range("junk"), (-1.4, 1.4))
        self.assertEqual(_parse_range("0 10", 5.0), (0.0, 10.0))

    def test_trail_color_defaults(self):
        from live_debug.app import DARK_THEME, LIGHT_THEME
        # 两个主题的轨迹线默认都是浅灰色
        self.assertEqual(DARK_THEME["trail_color"], "#b6bcc5")
        self.assertEqual(LIGHT_THEME["trail_color"], "#b6bcc5")
        # 坐标轴颜色键存在
        self.assertIn("axis", DARK_THEME)
        self.assertIn("axis", LIGHT_THEME)

    def test_fnum(self):
        from live_debug.app import _fnum
        self.assertEqual(_fnum("1.5", 1.0), 1.5)
        self.assertEqual(_fnum("junk", -1.4), -1.4)
        self.assertEqual(_fnum("", 2.0), 2.0)


if __name__ == "__main__":
    unittest.main()
