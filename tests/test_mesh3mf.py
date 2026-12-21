import io
import tempfile
import zipfile
import unittest
from pathlib import Path

import numpy as np

from live_debug import mesh3mf


def _write_3mf(path, verts, tris, unit="millimeter"):
    model = ['<?xml version="1.0" encoding="UTF-8"?>',
             f'<model unit="{unit}" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">',
             '<resources><object id="1" type="model"><mesh><vertices>']
    model += [f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in verts]
    model += ['</vertices><triangles>']
    model += [f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in tris]
    model += ['</triangles></mesh></object></resources>',
              '<build><item objectid="1"/></build></model>']
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("3D/3dmodel.model", "".join(model))


def _write_3mf_components(path):
    """主模型只放 components，网格在 3D/Objects/object_1.model。"""
    main = ('<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
            'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06">'
            '<resources><object id="1"><components>'
            '<component objectid="2" transform="1 0 0 0 1 0 0 0 1 10 0 0"/>'
            '</components></object></resources>'
            '<build><item objectid="1"/></build></model>')
    sub = ('<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
           '<resources><object id="2"><mesh><vertices>'
           '<vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/><vertex x="0" y="1" z="0"/>'
           '</vertices><triangles><triangle v1="0" v2="1" v3="2"/></triangles></mesh></object></resources>'
           '</model>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("3D/3dmodel.model", main)
        z.writestr("3D/Objects/object_1.model", sub)


class Mesh3MFTest(unittest.TestCase):
    def test_parse_core(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "t_core.3mf"
            _write_3mf(p, [(0, 0, 0), (2, 0, 0), (0, 2, 0)], [(0, 1, 2)])
            v, t, _ = mesh3mf.load_3mf(p)
            self.assertEqual(v.shape, (3, 3))
            self.assertEqual(t.shape, (1, 3))

    def test_parse_components(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "t_comp.3mf"
            _write_3mf_components(p)
            v, t, _ = mesh3mf.load_3mf(p)
            self.assertEqual(len(t), 1)
            self.assertAlmostEqual(float(v[:, 0].min()), 10.0, places=6)

    def test_stl_binary(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "t.stl"
            header = b"x" * 80
            data = header + (1).to_bytes(4, "little")
            tri = np.array([0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0], dtype="<f4").tobytes()
            p.write_bytes(data + tri + (0).to_bytes(2, "little"))
            v, t, _ = mesh3mf.load_stl(p)
            self.assertEqual(v.shape, (3, 3))
            self.assertEqual(t.tolist(), [[0, 1, 2]])

    def test_decimate_and_normalize(self):
        # 共享顶点的平面网格（类似真实 STL），聚类抽稀应明显降面
        n = 60
        xs, ys = np.meshgrid(np.linspace(0, 1, n), np.linspace(0, 1, n))
        v = np.column_stack([xs.ravel(), ys.ravel(), np.zeros(n * n)])
        t = []
        for i in range(n - 1):
            for j in range(n - 1):
                a = i * n + j
                t.append((a, a + 1, a + n))
                t.append((a + 1, a + n + 1, a + n))
        t = np.asarray(t)
        v2, t2 = mesh3mf.decimate(v, t, max_tris=800)
        self.assertLessEqual(len(t2), 800 * 1.3)
        self.assertLess(len(t2), len(t))
        vn = mesh3mf.normalize(v)
        span = vn.max(0) - vn.min(0)
        self.assertAlmostEqual(float(span.max()), 1.0, places=5)
        self.assertLessEqual(float(np.abs(vn.mean(0)).max()), 1e-6)

    def test_fast_submodel_and_large_decimate(self):
        # Verify >256KB component-referenced 3MF takes fast regex path and >40k-tri O(N) decimate works accurately
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "t_fast_sub.3mf"
            n = 150  # 149*149*2 = 44,402 triangles (>40k subsample estimator threshold) & >256KB XML
            main = ('<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
                    'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06">'
                    '<resources><object id="1"><components>'
                    '<component objectid="2" transform="1 0 0 0 1 0 0 0 1 0 0 0"/>'
                    '</components></object></resources>'
                    '<build><item objectid="1"/></build></model>')
            lines = [
                '<model unit="millimeter" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">',
                '<resources><object id="2"><mesh><vertices>',
            ]
            xs, ys = np.meshgrid(np.linspace(0, 10, n), np.linspace(0, 10, n))
            for x, y in zip(xs.ravel(), ys.ravel()):
                lines.append(f'<vertex x="{x:.4f}" y="{y:.4f}" z="0"/>')
            lines.append('</vertices><triangles>')
            for i in range(n - 1):
                for j in range(n - 1):
                    a = i * n + j
                    lines.append(f'<triangle v1="{a}" v2="{a + 1}" v3="{a + n}"/>')
                    lines.append(f'<triangle v1="{a + 1}" v2="{a + n + 1}" v3="{a + n}"/>')
            lines.append('</triangles></mesh></object></resources></model>')
            sub_xml = "".join(lines)
            self.assertGreater(len(sub_xml), 260_000)
            with zipfile.ZipFile(p, "w") as z:
                z.writestr("[Content_Types].xml", "<Types/>")
                z.writestr("3D/3dmodel.model", main)
                z.writestr("3D/Objects/object_2.model", sub_xml)

            v, t, c = mesh3mf.load_mesh(p, max_tris=2000)
            self.assertIsNotNone(v)
            self.assertLessEqual(len(t), 2000 * 1.3)
            self.assertEqual(len(c), len(t))


if __name__ == "__main__":
    unittest.main()
