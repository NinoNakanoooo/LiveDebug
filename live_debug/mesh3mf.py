"""3MF / STL 网格读取 + 抽稀 + 归一化（无第三方依赖）。

3MF 是 ZIP + XML：``3D/3dmodel.model`` 里是 <vertices>/<triangles>；
Bambu/Prusa 等切片软件会把网格拆到 ``3D/Objects/object_*.model``，
主模型只用 <components p:path="..."> 引用，这里递归解析并套用变换。
"""
from __future__ import annotations

import io
import os
import re
import struct
import threading
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import numpy as np

CORE = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"
PROD = "{http://schemas.microsoft.com/3dmanufacturing/production/2015/06}"

_RE_OBJ_ID = re.compile(rb'<object\b[^>]*\bid="([^"]+)"')
_RE_VERTEX = re.compile(rb'<vertex\s+x="([^"]+)"\s+y="([^"]+)"\s+z="([^"]+)"\s*/?>')
_RE_TRIANGLE = re.compile(rb'<triangle\s+v1="(\d+)"\s+v2="(\d+)"\s+v3="(\d+)"')


def _try_fast_single_mesh(raw: bytes):
    """Fast regex-to-NumPy parser for large single-mesh 3MF sub-models without ElementTree DOM bloat."""
    if len(raw) < 256_000 or b"<basematerials" in raw or b"<component" in raw:
        return None
    if raw.count(b"<object") != 1 or raw.count(b"<mesh") != 1:
        return None
    m_id = _RE_OBJ_ID.search(raw[:4096])
    if m_id is None:
        return None
    oid = m_id.group(1).decode("utf-8", "ignore")
    v_s = raw.find(b"<vertices>")
    v_e = raw.find(b"</vertices>", v_s) if v_s >= 0 else -1
    t_s = raw.find(b"<triangles>", v_e) if v_e >= 0 else -1
    t_e = raw.find(b"</triangles>", t_s) if t_s >= 0 else -1
    if v_s < 0 or v_e < 0 or t_s < 0 or t_e < 0:
        return None
    vb = raw[v_s:v_e]
    tb = raw[t_s:t_e]
    if b'pid="' in tb or b'p1="' in tb or b'pid="' in raw[:v_s]:
        return None
    nv_tags = vb.count(b"<vertex")
    nt_tags = tb.count(b"<triangle ") + tb.count(b"<triangle\t") + tb.count(b"<triangle>")
    v_m = _RE_VERTEX.findall(vb)
    t_m = _RE_TRIANGLE.findall(tb)
    if len(v_m) != nv_tags or len(t_m) != nt_tags or nv_tags == 0 or nt_tags == 0:
        return None
    v_flat = b" ".join(x for tup in v_m for x in tup)
    t_flat = b" ".join(x for tup in t_m for x in tup)
    vs = np.fromstring(v_flat, dtype=np.float64, sep=" ")
    ts = np.fromstring(t_flat, dtype=np.int64, sep=" ")
    if len(vs) != nv_tags * 3 or len(ts) != nt_tags * 3:
        return None
    return oid, vs.reshape(nv_tags, 3), ts.reshape(nt_tags, 3)


def _matrix(txt: str | None) -> np.ndarray:
    """3MF 的 12 个数：4x3 行主序，返回 4x4。"""
    m = np.eye(4, dtype=np.float64)
    if not txt:
        return m
    v = [float(x) for x in txt.split()]
    if len(v) != 12:
        return m
    # 3MF: 前 9 个数是 3x3 旋转（行主序），后 3 个是平移
    m[:3, :3] = np.array(v[:9], dtype=np.float64).reshape(3, 3)
    m[:3, 3] = np.array(v[9:12], dtype=np.float64)
    return m


def _mesh_of(obj: ET.Element, mats: dict | None = None, fb: tuple | None = None):
    mesh = obj.find(CORE + "mesh")
    if mesh is None:
        return None
    v_parent = mesh.find(CORE + "vertices")
    t_parent = mesh.find(CORE + "triangles")
    v_iter = v_parent if v_parent is not None else mesh.iter(CORE + "vertex")
    t_iter = t_parent if t_parent is not None else mesh.iter(CORE + "triangle")

    vs = [(float(v.get("x", 0)), float(v.get("y", 0)), float(v.get("z", 0))) for v in v_iter]
    if not vs:
        return None

    default_col = fb or (128, 140, 165)
    if not mats:
        ts = [(int(t.get("v1", 0)), int(t.get("v2", 0)), int(t.get("v3", 0))) for t in t_iter]
        if not ts:
            return None
        col_arr = np.empty((len(ts), 3), dtype=np.uint8)
        col_arr[:] = default_col
        return np.asarray(vs, dtype=np.float64), np.asarray(ts, dtype=np.int64), col_arr

    opid = obj.get("pid")
    oidx = obj.get("pindex")
    ts = []
    tri_cols = []
    for t in t_iter:
        ts.append((int(t.get("v1", 0)), int(t.get("v2", 0)), int(t.get("v3", 0))))
        pid = t.get("pid", opid)
        p1 = t.get("p1", oidx)
        col = None
        if pid in mats and p1 is not None:
            try:
                pal = mats[pid]
                idx = int(p1)
                if 0 <= idx < len(pal):
                    col = pal[idx]
            except (ValueError, TypeError):
                col = None
        tri_cols.append(col if col is not None else default_col)
    if not ts:
        return None
    return np.asarray(vs, dtype=np.float64), np.asarray(ts, dtype=np.int64), np.asarray(tri_cols, dtype=np.uint8)


def _hex_rgb(txt: str | None):
    if not txt:
        return None
    t = txt.strip().lstrip("#")
    if len(t) < 6:
        return None
    try:
        return (int(t[0:2], 16), int(t[2:4], 16), int(t[4:6], 16))
    except ValueError:
        return None


def _slicer_colors(zf: zipfile.ZipFile) -> dict:
    """Bambu/Orca：project_settings.config 的 filament_colour + model_settings 的 extruder。"""
    import json
    out: dict = {}
    try:
        txt = zf.read("Metadata/project_settings.config").decode("utf-8", "ignore")
        filament = json.loads(txt).get("filament_colour") or []
        pal = [_hex_rgb(c) for c in filament]
    except Exception:  # noqa: BLE001
        return out
    if not pal:
        return out
    try:
        root = ET.fromstring(zf.read("Metadata/model_settings.config"))
        for obj in root.iter("object"):
            oid = obj.get("id")
            if not oid:
                continue
            for md in obj.iter("metadata"):
                if md.get("key") == "extruder":
                    try:
                        idx = int(md.get("value", "1")) - 1
                    except ValueError:
                        continue
                    if 0 <= idx < len(pal) and pal[idx]:
                        out[oid] = pal[idx]
                    break
    except Exception:  # noqa: BLE001
        pass
    return out


def _load_model(zf: zipfile.ZipFile, name: str, obj_colors: dict | None = None):
    root = ET.fromstring(zf.read(name))
    objects = {}
    for o in root.iter(CORE + "object"):
        oid = o.get("id")
        if oid is not None:
            objects[oid] = o
    verts, tris, cols = [], [], []
    base = 0
    mats: dict = {}
    for bm in root.iter(CORE + "basematerials"):
        mid = bm.get("id", "")
        mats[mid] = [_hex_rgb(b.get("displaycolor")) for b in bm.iter(CORE + "base")]

    sub_fast_cache: dict[str, tuple[str, np.ndarray, np.ndarray] | None] = {}
    sub_dom_cache: dict[str, dict[str, ET.Element]] = {}

    def add_mesh(obj: ET.Element, mat: np.ndarray, depth: int = 0,
                 fb: tuple | None = None):
        nonlocal base
        if depth > 8:
            return
        mesh = _mesh_of(obj, mats, fb)
        if mesh is not None:
            v, t, col_arr = mesh
            h = np.hstack([v, np.ones((len(v), 1))])
            v2 = (mat @ h.T).T[:, :3]
            verts.append(v2)
            tris.append(t + base)
            cols.append(col_arr)
            base += len(v)
            return
        for comp in obj.iter(CORE + "component"):
            cid = comp.get("objectid")
            if cid is None:
                continue
            cpath = comp.get(PROD + "path")
            sub_name = name
            sub_objects = objects
            if cpath:
                sub_name = cpath.lstrip("/")
                if not mats:
                    if sub_name not in sub_fast_cache:
                        try:
                            raw_sub = zf.read(sub_name)
                        except KeyError:
                            sub_fast_cache[sub_name] = None
                            continue
                        fast_res = _try_fast_single_mesh(raw_sub)
                        sub_fast_cache[sub_name] = fast_res
                        if fast_res is None:
                            sub_root = ET.fromstring(raw_sub)
                            sub_dom_cache[sub_name] = {x.get("id"): x for x in sub_root.iter(CORE + "object")}
                    fast_res = sub_fast_cache[sub_name]
                    if fast_res is not None and fast_res[0] == cid:
                        _oid, v, t = fast_res
                        cf = (obj_colors or {}).get(cid) or (obj_colors or {}).get(obj.get("id", ""))
                        col_arr = np.empty((len(t), 3), dtype=np.uint8)
                        col_arr[:] = cf or (128, 140, 165)
                        h = np.hstack([v, np.ones((len(v), 1))])
                        v2 = ((mat @ _matrix(comp.get("transform"))) @ h.T).T[:, :3]
                        verts.append(v2)
                        tris.append(t + base)
                        cols.append(col_arr)
                        base += len(v)
                        continue
                    sub_objects = sub_dom_cache.get(sub_name, {})
                else:
                    if sub_name not in sub_dom_cache:
                        try:
                            sub_root = ET.fromstring(zf.read(sub_name))
                        except KeyError:
                            continue
                        sub_dom_cache[sub_name] = {x.get("id"): x for x in sub_root.iter(CORE + "object")}
                    sub_objects = sub_dom_cache[sub_name]
            target = sub_objects.get(cid)
            if target is None and not cpath:
                # 有些导出不带 p:path：到其它 .model 里找这个 object id
                for other in zf.namelist():
                    if other.lower().endswith(".model") and other != sub_name:
                        try:
                            r = ET.fromstring(zf.read(other))
                        except Exception:  # noqa: BLE001
                            continue
                        cand = {x.get("id"): x for x in r.iter(CORE + "object")}
                        if cid in cand:
                            target = cand[cid]
                            break
            if target is not None:
                cf = (obj_colors or {}).get(cid) or (obj_colors or {}).get(obj.get("id", ""))
                add_mesh(target, mat @ _matrix(comp.get("transform")), depth + 1, cf)

    # build item 优先；没有 build 就把所有 object 都画
    items = list(root.iter(CORE + "item"))
    if items:
        for it in items:
            oid = it.get("objectid")
            if oid in objects:
                add_mesh(objects[oid], _matrix(it.get("transform")),
                         fb=(obj_colors or {}).get(oid))
    else:
        for o in objects.values():
            add_mesh(o, np.eye(4), fb=(obj_colors or {}).get(o.get("id", "")))
    if not verts:
        return None
    all_tris = np.vstack(tris)
    all_cols = np.vstack(cols) if cols else None
    colors = all_cols if (all_cols is not None and len(all_cols) == len(all_tris)) else None
    return np.vstack(verts), all_tris, colors


def load_3mf(path: str | Path):
    """返回 (verts Nx3, tris Mx3, color|None)。"""
    path = Path(path)
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        model = next((n for n in names if n.lower().endswith(".model")), None)
        if model is None:
            raise ValueError("3MF 里没有 .model 文件")
        out = _load_model(zf, model, _slicer_colors(zf))
    if out is None:
        raise ValueError("3MF 里没有可用的网格")
    return out


def load_stl(path: str | Path):
    """二进制/ASCII STL -> (verts, tris, None)。"""
    data = Path(path).read_bytes()
    if data[:5].lower() == b"solid" and b"facet" in data[:2000].lower():
        verts, tris = [], []
        cur = []
        for line in data.decode("ascii", "ignore").splitlines():
            s = line.strip().split()
            if len(s) == 4 and s[0] == "vertex":
                cur.append(tuple(float(x) for x in s[1:]))
                if len(cur) == 3:
                    i = len(verts)
                    verts.extend(cur)
                    tris.append((i, i + 1, i + 2))
                    cur = []
        if not verts:
            raise ValueError("空 STL")
        return np.asarray(verts, dtype=np.float64), np.asarray(tris, dtype=np.int64), None
    n = struct.unpack_from("<I", data, 80)[0]
    rec = np.frombuffer(data, dtype=np.uint8, count=n * 50, offset=84).reshape(n, 50)
    f = rec[:, 12:48].copy().view("<f4").reshape(n, 3, 3).astype(np.float64)
    v = f.reshape(-1, 3)
    t = np.arange(len(v), dtype=np.int64).reshape(-1, 3)
    return v, t, None


def decimate(verts: np.ndarray, tris: np.ndarray, max_tris: int = 4000,
             colors: np.ndarray | None = None):
    """顶点聚类抽稀：O(N) 计数哈希合并顶点 + 子采样预估网格粒度，删退化三角形。"""
    if len(tris) <= max_tris:
        return (verts, tris) if colors is None else (verts, tris, colors)
    lo, hi = verts.min(0), verts.max(0)
    span = np.maximum(hi - lo, 1e-9)
    norm_v = (verts - lo) / span
    grids = (64, 48, 40, 32, 24, 20, 16, 12, 10, 8, 6)

    start_idx = 0
    if len(tris) > 40_000:
        step = max(1, len(tris) // 20_000)
        sub_norms = norm_v[tris[::step]]
        start_idx = len(grids) - 1
        for gi, g in enumerate(grids):
            q_sub = np.clip(np.round(sub_norms * g), 0, g).astype(np.int32)
            q0, q1, q2 = q_sub[:, 0], q_sub[:, 1], q_sub[:, 2]
            alive = int(((q0 != q1).any(1) & (q1 != q2).any(1) & (q0 != q2).any(1)).sum())
            if alive * step <= max_tris * 1.25:
                start_idx = max(0, gi - 1) if alive * step > max_tris * 0.9 else gi
                break

    centro = verts
    t2 = tris
    ok = np.ones(len(tris), dtype=bool)
    vx, vy, vz = verts[:, 0], verts[:, 1], verts[:, 2]
    for g in grids[start_idx:]:
        q = np.clip(np.round(norm_v * g), 0, g).astype(np.int64)
        base = int(g) + 1
        flat = (q[:, 0] * base + q[:, 1]) * base + q[:, 2]
        counts = np.bincount(flat)
        uniq_ids = np.flatnonzero(counts)
        k = len(uniq_ids)
        lut = np.empty(len(counts), dtype=np.int32)
        lut[uniq_ids] = np.arange(k, dtype=np.int32)
        inv = lut[flat]
        cnt = counts[uniq_ids].astype(np.float64)
        centro = np.column_stack((
            np.bincount(inv, weights=vx, minlength=k) / cnt,
            np.bincount(inv, weights=vy, minlength=k) / cnt,
            np.bincount(inv, weights=vz, minlength=k) / cnt,
        ))
        t2 = inv[tris]
        ok = (t2[:, 0] != t2[:, 1]) & (t2[:, 1] != t2[:, 2]) & (t2[:, 0] != t2[:, 2])
        t2 = t2[ok]
        if len(t2) <= max_tris * 1.3:
            break

    if colors is not None:
        return centro, t2.astype(np.int64), colors[ok]
    return centro, t2.astype(np.int64)


def normalize(verts: np.ndarray) -> np.ndarray:
    """居中 + 最长边缩放到 1.0。"""
    lo, hi = verts.min(0), verts.max(0)
    c = (lo + hi) / 2.0
    s = float(np.max(hi - lo))
    if s <= 1e-9:
        s = 1.0
    return (verts - c) / s


def load_mesh(path: str | Path, max_tris: int = 8000):
    """按扩展名载入，返回 (verts, tris, colors)（已抽稀、归一化）。"""
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".3mf":
        v, t, c = load_3mf(p)
    elif ext == ".stl":
        v, t, c = load_stl(p)
    else:
        raise ValueError(f"不支持的格式: {ext}")
    v = normalize(v)
    if c is not None and len(c) == len(t):
        v, t, c = decimate(v, t, max_tris, c)
    else:
        v, t = decimate(v, t, max_tris)
        c = None
    return v, t, c


def write_mesh_cache(cpath: str | Path, v: np.ndarray, t: np.ndarray, c: np.ndarray | None) -> None:
    """Atomically write decimated mesh arrays to an uncompressed .npz cache file."""
    cp = Path(cpath)
    cp.parent.mkdir(parents=True, exist_ok=True)
    tmp = cp.with_name(f".{cp.stem}.{os.getpid()}.{threading.get_ident()}.tmp.npz")
    payload = {"v": np.asarray(v, dtype=np.float32), "t": np.asarray(t, dtype=np.int32)}
    if c is not None and len(c) == len(t):
        payload["c"] = np.asarray(c, dtype=np.uint8)
    with tmp.open("wb") as fp:
        np.savez(fp, **payload)
    tmp.replace(cp)


def build_mesh_cache_file(path: str, cpath_str: str, max_tris: int) -> tuple[str, str | None]:
    """Top-level picklable worker entry for ProcessPoolExecutor (zero Qt/GIL overhead)."""
    cpath = Path(cpath_str)
    if cpath.exists():
        return cpath_str, None
    try:
        v, t, c = load_mesh(path, max_tris=max_tris)
        write_mesh_cache(cpath, v, t, c)
        return cpath_str, None
    except Exception as exc:  # noqa: BLE001
        return cpath_str, str(exc)
