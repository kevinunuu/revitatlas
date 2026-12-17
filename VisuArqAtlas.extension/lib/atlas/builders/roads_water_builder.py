# -*- coding: utf-8 -*-
"""Constructor 3D definitivo de red vial, veredas, camineros, puentes, áreas verdes y agua acoplados exactamente al relieve (TessellatedShapeBuilder + DirectShape)."""
from __future__ import division

import math

from atlas.compat import (
    HAS_REVIT, DB, m_to_ft, ft_to_m, make_xyz, category_id, to_net_list,
    has_toposolid, build_curve_loop_from_2d, clean_ring_2d, polygon_signed_area_2d,
    get_element_name
)
from atlas.config import style_extras, tag_atlas_element
from atlas.materials import ensure_material
from atlas.revit_bridge import get_level_element_by_z
from atlas.poly_boolean import union_polygons, subtract_polygons


def _sample_terrain_z_local(terrain, x, y, fallback_z=0.0):
    if not isinstance(terrain, dict) or not terrain.get('elevs'):
        return float(fallback_z)
    elevs = terrain['elevs']
    ny = len(elevs)
    nx = len(elevs[0]) if ny > 0 else 0
    if nx < 2 or ny < 2:
        return float(fallback_z)
    x_min = float(terrain.get('x_min', -100.0))
    x_max = float(terrain.get('x_max', 100.0))
    y_min = float(terrain.get('y_min', -100.0))
    y_max = float(terrain.get('y_max', 100.0))
    fx = max(0.0, min(1.0, (x - x_min) / max(x_max - x_min, 1e-6)))
    fy = max(0.0, min(1.0, (y - y_min) / max(y_max - y_min, 1e-6)))
    cx = fx * (nx - 1)
    cy = fy * (ny - 1)
    c0 = int(math.floor(cx))
    r0 = int(math.floor(cy))
    c1 = min(nx - 1, c0 + 1)
    r1 = min(ny - 1, r0 + 1)
    tx = cx - c0
    ty = cy - r0
    v00 = float(elevs[r0][c0])
    v01 = float(elevs[r0][c1])
    v10 = float(elevs[r1][c0])
    v11 = float(elevs[r1][c1])
    return (v00 * (1.0 - tx) + v01 * tx) * (1.0 - ty) + (v10 * (1.0 - tx) + v11 * tx) * ty


def _sample_terrain_z_max(terrain, x, y, fallback_z=0.0, pad_m=2.0):
    """Muestrea la cota máxima local en radio pad_m para que la malla 3D nunca sea cortada por triángulos convexos del Toposolid."""
    zc = _sample_terrain_z_local(terrain, x, y, fallback_z)
    if pad_m <= 0.0:
        return zc
    d = pad_m * 0.7071
    return max(
        zc,
        _sample_terrain_z_local(terrain, x + pad_m, y, zc),
        _sample_terrain_z_local(terrain, x - pad_m, y, zc),
        _sample_terrain_z_local(terrain, x, y + pad_m, zc),
        _sample_terrain_z_local(terrain, x, y - pad_m, zc),
        _sample_terrain_z_local(terrain, x + d, y + d, zc),
        _sample_terrain_z_local(terrain, x - d, y + d, zc),
        _sample_terrain_z_local(terrain, x + d, y - d, zc),
        _sample_terrain_z_local(terrain, x - d, y - d, zc)
    )


class _TopoVertexSampler(object):
    """Muestreador espacial rápido basado en los vértices REALES del DB.Toposolid (SlabShapeVertices, 100% seguro sin get_Geometry)."""
    def __init__(self, host_topo, terrain, z_shift_m=0.0, bucket_m=28.0):
        self.bucket_m = float(bucket_m)
        self.grid = {}
        self.pts = []
        if not HAS_REVIT or host_topo is None:
            return
        try:
            ed = host_topo.GetSlabShapeEditor()
            if ed is None:
                return
            verts = ed.SlabShapeVertices
            if verts is None:
                return
            inv_b = 1.0 / self.bucket_m
            for v in verts:
                try:
                    px = ft_to_m(v.Position.X)
                    py = ft_to_m(v.Position.Y)
                    pz = ft_to_m(v.Position.Z)
                except Exception:
                    continue
                z_dem = _sample_terrain_z_local(terrain, px, py, fallback_z=pz - z_shift_m) + z_shift_m
                bias = pz - z_dem
                item = (px, py, pz, bias)
                self.pts.append(item)
                key = (int(math.floor(px * inv_b)), int(math.floor(py * inv_b)))
                self.grid.setdefault(key, []).append(item)
        except Exception:
            pass

    def sample_z(self, x, y, z_dem_max, pad_m=2.0):
        if not self.pts:
            return z_dem_max
        bx = int(math.floor(x / self.bucket_m))
        by = int(math.floor(y / self.bucket_m))
        near = []
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                lst = self.grid.get((bx + dx, by + dy))
                if lst:
                    for px, py, pz, bias in lst:
                        d2 = (px - x) * (px - x) + (py - y) * (py - y)
                        near.append((d2, pz, bias))
        if not near:
            return z_dem_max
        near.sort(key=lambda t: t[0])
        top_k = near[:6]
        w_sum = 0.0
        b_sum = 0.0
        z_local_max = z_dem_max
        r2_pad = max(pad_m, 3.0) ** 2
        for d2, pz, bias in top_k:
            w = 1.0 / (d2 + 1.0)
            w_sum += w
            b_sum += w * bias
            if d2 <= r2_pad and pz > z_local_max:
                z_local_max = pz
        avg_bias = (b_sum / w_sum) if w_sum > 0.0 else 0.0
        # Limitar bias a ±1.5 m para evitar cualquier arrastre anómalo
        if avg_bias > 1.5:
            avg_bias = 1.5
        elif avg_bias < -1.5:
            avg_bias = -1.5
        return max(z_dem_max, z_dem_max + avg_bias)


def _sample_surface_z(terrain, x, y, fallback_z=0.0, pad_m=2.0, z_shift_m=0.0, topo_sampler=None):
    z_dem = _sample_terrain_z_max(terrain, x, y, fallback_z, pad_m=pad_m) + z_shift_m
    if topo_sampler is not None:
        try:
            return topo_sampler.sample_z(x, y, z_dem, pad_m=pad_m)
        except Exception:
            return z_dem
    return z_dem


# ------------------------------------------------------------------ Geometría 2D pura (recorte convexo + triangulación ear-clip)
def _clip_poly_to_convex(subject_poly, clip_ccw):
    if not subject_poly or len(subject_poly) < 3:
        return []
    output = [(float(p[0]), float(p[1])) for p in subject_poly]
    n_clip = len(clip_ccw)
    for i in range(n_clip):
        if not output:
            return []
        ax, ay = clip_ccw[i]
        bx, by = clip_ccw[(i + 1) % n_clip]
        ex, ey = bx - ax, by - ay

        def _inside(p):
            return (ex * (p[1] - ay) - ey * (p[0] - ax)) >= -1e-7

        def _intersect(p1, p2):
            dx, dy = p2[0] - p1[0], p2[1] - p1[1]
            denom = dx * ey - dy * ex
            if abs(denom) < 1e-12:
                return p2
            t = max(0.0, min(1.0, ((ax - p1[0]) * ey - (ay - p1[1]) * ex) / denom))
            return (p1[0] + t * dx, p1[1] + t * dy)

        inp = output
        output = []
        s = inp[-1]
        s_in = _inside(s)
        for e in inp:
            e_in = _inside(e)
            if e_in:
                if not s_in:
                    output.append(_intersect(s, e))
                output.append(e)
            elif s_in:
                output.append(_intersect(s, e))
            s = e
            s_in = e_in
    return output


def _tri_area2(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _pt_in_tri(p, a, b, c):
    a1 = _tri_area2(a, b, p)
    a2 = _tri_area2(b, c, p)
    a3 = _tri_area2(c, a, p)
    return (a1 >= -1e-7 and a2 >= -1e-7 and a3 >= -1e-7)


def _ear_clip_2d(ring):
    """Triangula cualquier polígono 2D simple (convexo o cóncavo) en triángulos CCW."""
    pts = clean_ring_2d(ring, min_dist_m=0.08)
    n = len(pts)
    if n < 3:
        return []
    if polygon_signed_area_2d(pts) < 0.0:
        pts = list(reversed(pts))
    if n == 3:
        return [(pts[0], pts[1], pts[2])]

    idxs = list(range(n))
    tris = []
    guard = n * n + 10
    while len(idxs) > 3 and guard > 0:
        guard -= 1
        ear_found = False
        m = len(idxs)
        for i in range(m):
            i_prev = idxs[(i - 1) % m]
            i_curr = idxs[i]
            i_next = idxs[(i + 1) % m]
            a, b, c = pts[i_prev], pts[i_curr], pts[i_next]
            if _tri_area2(a, b, c) <= 1e-6:
                continue
            blocked = False
            for j in range(m):
                ij = idxs[j]
                if ij == i_prev or ij == i_curr or ij == i_next:
                    continue
                if _pt_in_tri(pts[ij], a, b, c):
                    blocked = True
                    break
            if not blocked:
                tris.append((a, b, c))
                idxs.pop(i)
                ear_found = True
                break
        if not ear_found:
            # Fallback abanico seguro si el polígono tiene auto-cruce leve
            p0 = pts[idxs[0]]
            for k in range(1, len(idxs) - 1):
                if abs(_tri_area2(p0, pts[idxs[k]], pts[idxs[k + 1]])) > 1e-6:
                    tris.append((p0, pts[idxs[k]], pts[idxs[k + 1]]))
            break
    if len(idxs) == 3:
        a, b, c = pts[idxs[0]], pts[idxs[1]], pts[idxs[2]]
        if abs(_tri_area2(a, b, c)) > 1e-6:
            tris.append((a, b, c))
    return tris


def _subdivide_and_triangulate_poly(ring_2d, cell_m=10.0):
    """Divide polígonos grandes con una grilla convexa cell_m x cell_m y triangula cada celda para seguir exactamente las curvas del terreno."""
    cleaned = clean_ring_2d(ring_2d, min_dist_m=0.10)
    if len(cleaned) < 3:
        return [], []
    xs = [p[0] for p in cleaned]
    ys = [p[1] for p in cleaned]
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    if (x1 - x0) <= cell_m * 1.35 and (y1 - y0) <= cell_m * 1.35:
        return _ear_clip_2d(cleaned), cleaned

    # Subdividir bordes largos del contorno exterior para que la falda perimetral también siga el relieve
    skirt_ring = []
    nc = len(cleaned)
    for i in range(nc):
        a = cleaned[i]
        b = cleaned[(i + 1) % nc]
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        subs = max(1, int(math.ceil(L / cell_m)))
        for s in range(subs):
            f = float(s) / float(subs)
            skirt_ring.append((a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f))

    tris = []
    nx_c = min(24, max(1, int(math.ceil((x1 - x0) / cell_m))))
    ny_c = min(24, max(1, int(math.ceil((y1 - y0) / cell_m))))
    dx = (x1 - x0) / float(nx_c)
    dy = (y1 - y0) / float(ny_c)
    for r in range(ny_c):
        cy0 = y0 + r * dy
        cy1 = cy0 + dy
        for c in range(nx_c):
            cx0 = x0 + c * dx
            cx1 = cx0 + dx
            cell = [(cx0, cy0), (cx1, cy0), (cx1, cy1), (cx0, cy1)]
            sub = _clip_poly_to_convex(cleaned, cell)
            if len(sub) >= 3:
                tris.extend(_ear_clip_2d(sub))
    if not tris:
        tris = _ear_clip_2d(cleaned)
    return tris, skirt_ring


# ------------------------------------------------------------------ Constructores TessellatedShapeBuilder 3D
def _add_tri_face(builder, a, b, c, mat_id):
    try:
        if a.DistanceTo(b) < 1e-4 or b.DistanceTo(c) < 1e-4 or c.DistanceTo(a) < 1e-4:
            return False
        builder.AddFace(DB.TessellatedFace(to_net_list([a, b, c], DB.XYZ), mat_id))
        return True
    except Exception:
        return False


def _add_tri_oriented(builder, a, b, c, mat_id, want_up=True):
    """Garantiza orientación CCW (+Z arriba) o CW (-Z abajo) para que Revit nunca sombree una malla en negro."""
    cz = (b.X - a.X) * (c.Y - a.Y) - (b.Y - a.Y) * (c.X - a.X)
    if want_up:
        if cz < 0.0:
            b, c = c, b
    else:
        if cz > 0.0:
            b, c = c, b
    return _add_tri_face(builder, a, b, c, mat_id)


def _add_quad_face(builder, a, b, c, d, mat_id):
    try:
        builder.AddFace(DB.TessellatedFace(to_net_list([a, b, c, d], DB.XYZ), mat_id))
        return True
    except Exception:
        pass
    ok1 = _add_tri_face(builder, a, b, c, mat_id)
    ok2 = _add_tri_face(builder, a, c, d, mat_id)
    return ok1 or ok2


def _build_tessellated_objs(add_faces_fn, is_solid=True):
    builder = DB.TessellatedShapeBuilder()
    builder.OpenConnectedFaceSet(bool(is_solid))
    count = add_faces_fn(builder)
    builder.CloseConnectedFaceSet()
    if count <= 0:
        return []
    builder.Target = DB.TessellatedShapeBuilderTarget.AnyGeometry
    builder.Fallback = DB.TessellatedShapeBuilderFallback.Mesh
    try:
        builder.Build()
        objs = builder.GetBuildResult().GetGeometricalObjects()
        return list(objs) if objs is not None else []
    except Exception:
        return []


def _append_outline_curves(outline_curves, pts_xyz, closed=False):
    if outline_curves is None or not pts_xyz or len(pts_xyz) < 2:
        return
    n = len(pts_xyz)
    rng = range(n) if closed else range(n - 1)
    for i in rng:
        a = pts_xyz[i]
        b = pts_xyz[(i + 1) % n]
        try:
            if a.DistanceTo(b) > 0.02:
                outline_curves.append(DB.Line.CreateBound(a, b))
        except Exception:
            continue


def _build_draped_ribbon_objs(left_2d, right_2d, terrain, z_lift_m, thick_m, z_shift_m, topo_sampler, pad_m, top_mat_id, side_mat_id, outline_curves=None):
    """Construye una cinta vial 3D cerrada acoplada punto a punto a las curvas reales del Toposolid."""
    n = min(len(left_2d), len(right_2d))
    if n < 2:
        return []

    lt, rt, lb, rb = [], [], [], []
    lt_edge, rt_edge = [], []
    for i in range(n):
        lx, ly = float(left_2d[i][0]), float(left_2d[i][1])
        rx, ry = float(right_2d[i][0]), float(right_2d[i][1])
        zl = _sample_surface_z(terrain, lx, ly, pad_m=pad_m, z_shift_m=z_shift_m, topo_sampler=topo_sampler) + z_lift_m
        zr = _sample_surface_z(terrain, rx, ry, pad_m=pad_m, z_shift_m=z_shift_m, topo_sampler=topo_sampler) + z_lift_m
        lt.append(make_xyz(lx, ly, zl))
        rt.append(make_xyz(rx, ry, zr))
        lb.append(make_xyz(lx, ly, zl - thick_m))
        rb.append(make_xyz(rx, ry, zr - thick_m))
        if outline_curves is not None:
            lt_edge.append(make_xyz(lx, ly, zl + 0.015))
            rt_edge.append(make_xyz(rx, ry, zr + 0.015))
    if outline_curves is not None:
        _append_outline_curves(outline_curves, lt_edge, closed=False)
        _append_outline_curves(outline_curves, rt_edge, closed=False)

    def _emit(builder):
        fc = 0
        # Tapas de inicio y fin
        if _add_quad_face(builder, rt[0], lt[0], lb[0], rb[0], side_mat_id):
            fc += 1
        if _add_quad_face(builder, lt[-1], rt[-1], rb[-1], lb[-1], side_mat_id):
            fc += 1
        for i in range(n - 1):
            # Cara superior con normal estrictamente +Z (nunca invertida/negra)
            if _add_tri_oriented(builder, lt[i], rt[i], rt[i + 1], top_mat_id, want_up=True):
                fc += 1
            if _add_tri_oriented(builder, lt[i], rt[i + 1], lt[i + 1], top_mat_id, want_up=True):
                fc += 1
            # Cara inferior con normal estrictamente -Z
            if _add_tri_oriented(builder, lb[i], lb[i + 1], rb[i + 1], side_mat_id, want_up=False):
                fc += 1
            if _add_tri_oriented(builder, lb[i], rb[i + 1], rb[i], side_mat_id, want_up=False):
                fc += 1
            # Faldas laterales hacia afuera
            if _add_quad_face(builder, lt[i], lt[i + 1], lb[i + 1], lb[i], side_mat_id):
                fc += 1
            if _add_quad_face(builder, rb[i], rb[i + 1], rt[i + 1], rt[i], side_mat_id):
                fc += 1
        return fc

    return _build_tessellated_objs(_emit, is_solid=False)


def _build_draped_poly_objs(ring_2d, terrain, z_lift_m, thick_m, z_shift_m, topo_sampler, pad_m, top_mat_id, side_mat_id, flat_z_m=None, cell_m=14.0, outline_curves=None):
    """Construye un sólido/malla 3D de un polígono arbitrario (parque, cancha, calle recortada o espejo de agua) acoplado al relieve."""
    if not ring_2d or len(ring_2d) < 3:
        return []
    if flat_z_m is not None:
        tris = _ear_clip_2d(ring_2d)
        skirt = clean_ring_2d(ring_2d, min_dist_m=0.10)
    else:
        tris, skirt = _subdivide_and_triangulate_poly(ring_2d, cell_m=cell_m)
    if not tris:
        return []

    z_cache = {}
    def _z_at(px, py):
        if flat_z_m is not None:
            return float(flat_z_m) + z_lift_m + z_shift_m
        key = (round(px, 2), round(py, 2))
        zv = z_cache.get(key)
        if zv is None:
            zv = _sample_surface_z(terrain, px, py, pad_m=pad_m, z_shift_m=z_shift_m, topo_sampler=topo_sampler) + z_lift_m
            z_cache[key] = zv
        return zv

    def _emit(builder):
        fc = 0
        for a, b, c in tris:
            za = _z_at(a[0], a[1])
            zb = _z_at(b[0], b[1])
            zc = _z_at(c[0], c[1])
            pa = make_xyz(a[0], a[1], za)
            pb = make_xyz(b[0], b[1], zb)
            pc = make_xyz(c[0], c[1], zc)
            if _add_tri_oriented(builder, pa, pb, pc, top_mat_id, want_up=True):
                fc += 1
            if thick_m > 0.05:
                pab = make_xyz(a[0], a[1], za - thick_m)
                pbb = make_xyz(b[0], b[1], zb - thick_m)
                pcb = make_xyz(c[0], c[1], zc - thick_m)
                if _add_tri_oriented(builder, pcb, pbb, pab, side_mat_id, want_up=False):
                    fc += 1
        if thick_m > 0.05 and len(skirt) >= 3:
            ns = len(skirt)
            for i in range(ns):
                p0 = skirt[i]
                p1 = skirt[(i + 1) % ns]
                z0 = _z_at(p0[0], p0[1])
                z1 = _z_at(p1[0], p1[1])
                t0 = make_xyz(p0[0], p0[1], z0)
                t1 = make_xyz(p1[0], p1[1], z1)
                b0 = make_xyz(p0[0], p0[1], z0 - thick_m)
                b1 = make_xyz(p1[0], p1[1], z1 - thick_m)
                if _add_quad_face(builder, t0, b0, b1, t1, side_mat_id):
                    fc += 1
        return fc

    if outline_curves is not None and len(skirt) >= 3:
        perim_xyz = [make_xyz(p[0], p[1], _z_at(p[0], p[1]) + 0.015) for p in skirt]
        _append_outline_curves(outline_curves, perim_xyz, closed=True)
    return _build_tessellated_objs(_emit, is_solid=False)


def _extrude_poly_2d(ring_2d, z_top_m, thickness_m, solid_opts):
    if not ring_2d or len(ring_2d) < 3:
        return None
    z_bot = float(z_top_m) - float(thickness_m)
    loop = build_curve_loop_from_2d(ring_2d, z_m=z_bot, ccw=True, min_seg_m=0.15)
    if loop is None:
        return None
    try:
        s = DB.GeometryCreationUtilities.CreateExtrusionGeometry(
            to_net_list([loop], DB.CurveLoop),
            DB.XYZ.BasisZ,
            m_to_ft(max(float(thickness_m), 0.15)),
            solid_opts
        )
        if s is not None and s.Volume > 1e-4:
            return s
    except Exception:
        pass
    return None


# ------------------------------------------------------------------ Puentes 3D
def _build_sloped_bridge_deck(pts_raw, half_w, deck_thick, z_shift_m, deck_mat_id, side_mat_id):
    n = len(pts_raw)
    if n < 2:
        return None

    left_top, right_top, left_bot, right_bot = [], [], [], []
    for i in range(n):
        x, y, z = float(pts_raw[i][0]), float(pts_raw[i][1]), float(pts_raw[i][2]) + z_shift_m
        if i == 0:
            dx, dy = float(pts_raw[1][0]) - x, float(pts_raw[1][1]) - y
            L = max(math.hypot(dx, dy), 1e-6)
            nx, ny = -dy / L, dx / L
        elif i == n - 1:
            dx, dy = x - float(pts_raw[n - 2][0]), y - float(pts_raw[n - 2][1])
            L = max(math.hypot(dx, dy), 1e-6)
            nx, ny = -dy / L, dx / L
        else:
            dx0, dy0 = x - float(pts_raw[i - 1][0]), y - float(pts_raw[i - 1][1])
            L0 = max(math.hypot(dx0, dy0), 1e-6)
            n0x, n0y = -dy0 / L0, dx0 / L0
            dx1, dy1 = float(pts_raw[i + 1][0]) - x, float(pts_raw[i + 1][1]) - y
            L1 = max(math.hypot(dx1, dy1), 1e-6)
            n1x, n1y = -dy1 / L1, dx1 / L1
            mx, my = n0x + n1x, n0y + n1y
            mL = math.hypot(mx, my)
            if mL < 1e-4:
                nx, ny = n0x, n0y
            else:
                mx /= mL
                my /= mL
                sc = min(1.6, 1.0 / max(mx * n0x + my * n0y, 0.6))
                nx, ny = mx * sc, my * sc

        left_top.append(make_xyz(x + nx * half_w, y + ny * half_w, z))
        right_top.append(make_xyz(x - nx * half_w, y - ny * half_w, z))
        left_bot.append(make_xyz(x + nx * half_w, y + ny * half_w, z - deck_thick))
        right_bot.append(make_xyz(x - nx * half_w, y - ny * half_w, z - deck_thick))

    def _emit(builder):
        fc = 0
        if _add_quad_face(builder, right_top[0], left_top[0], left_bot[0], right_bot[0], side_mat_id):
            fc += 1
        if _add_quad_face(builder, left_top[-1], right_top[-1], right_bot[-1], left_bot[-1], side_mat_id):
            fc += 1
        for i in range(n - 1):
            if _add_tri_oriented(builder, left_top[i], right_top[i], right_top[i + 1], deck_mat_id, want_up=True):
                fc += 1
            if _add_tri_oriented(builder, left_top[i], right_top[i + 1], left_top[i + 1], deck_mat_id, want_up=True):
                fc += 1
            if _add_tri_oriented(builder, left_bot[i], left_bot[i + 1], right_bot[i + 1], side_mat_id, want_up=False):
                fc += 1
            if _add_tri_oriented(builder, left_bot[i], right_bot[i + 1], right_bot[i], side_mat_id, want_up=False):
                fc += 1
            if _add_quad_face(builder, left_top[i], left_top[i + 1], left_bot[i + 1], left_bot[i], side_mat_id):
                fc += 1
            if _add_quad_face(builder, right_bot[i], right_bot[i + 1], right_top[i + 1], right_top[i], side_mat_id):
                fc += 1
        return fc

    return _build_tessellated_objs(_emit, is_solid=False)


def _build_bridges(doc, bridges, cfg, mat_asph, mat_sw, site_id, z_shift_m=0.0, waters=None, terrain=None, topo_sampler=None):
    if not isinstance(bridges, list) or not bridges:
        return 0
    ex = style_extras(cfg)
    mat_conc = ensure_material(doc, 'VA_Atlas_Puente_Hormigon', ex.get('bridge_concrete', '#CBD5E1'), 1.0)
    opts_conc = DB.SolidOptions(mat_conc.Id, DB.ElementId.InvalidElementId)

    geom_objs = []
    count = 0
    for br in bridges:
        pts_raw = br.get('pts') or []
        if len(pts_raw) < 2:
            continue
        is_foot = bool(br.get('is_footway'))
        half_w = max(float(br.get('width_m', 6.0)), 1.8) * 0.5
        deck_mat = mat_sw if is_foot else mat_asph
        deck_thick = 0.45 if is_foot else 0.55
        road_lift = 0.14 if is_foot else 0.22

        # Extender ligeramente los estribos (1.5 m) para soldar sin salto con la calzada
        pts_work = [list(p) for p in pts_raw]
        if len(pts_work) >= 2:
            dx0, dy0 = pts_work[1][0] - pts_work[0][0], pts_work[1][1] - pts_work[0][1]
            L0 = math.hypot(dx0, dy0)
            if L0 > 0.5:
                pts_work[0][0] -= (dx0 / L0) * 1.4
                pts_work[0][1] -= (dy0 / L0) * 1.4
            dx1, dy1 = pts_work[-1][0] - pts_work[-2][0], pts_work[-1][1] - pts_work[-2][1]
            L1 = math.hypot(dx1, dy1)
            if L1 > 0.5:
                pts_work[-1][0] += (dx1 / L1) * 1.4
                pts_work[-1][1] += (dy1 / L1) * 1.4

        max_w_surf = None
        if isinstance(waters, list):
            for w in waters:
                if isinstance(w, dict) and w.get('kind') != 'stream':
                    zw_s = float(w.get('z', 0.0)) + 0.85
                    if max_w_surf is None or zw_s > max_w_surf:
                        max_w_surf = zw_s

        adj_pts = []
        n_p = len(pts_work)
        for i_p, p in enumerate(pts_work):
            px, py = float(p[0]), float(p[1])
            z_g = float(p[3]) if len(p) > 3 else (float(p[2]) - 1.0)
            # Cota exacta de la calzada en tierra (mismo muestreador que Atlas_Calzadas)
            if terrain is not None:
                z_road_here = _sample_surface_z(terrain, px, py, fallback_z=z_g, pad_m=2.0, z_shift_m=0.0, topo_sampler=topo_sampler) + road_lift
            else:
                z_road_here = z_g + road_lift
            t_span = float(i_p) / float(max(n_p - 1, 1))
            # Rampa suave (0 en los estribos en tierra, 1 en el centro sobre el agua) -> empalme 0.00 m con la calle!
            ramp = min(1.0, min(t_span, 1.0 - t_span) / 0.18)
            ramp_s = ramp * ramp * (3.0 - 2.0 * ramp)
            z_d = max(float(p[2]), z_road_here)
            if max_w_surf is not None:
                z_target_water = max_w_surf + 2.0 + math.sin(math.pi * t_span) * 0.65
                if z_g <= max_w_surf + 0.6:
                    z_d = z_road_here + (max(z_target_water, z_road_here) - z_road_here) * ramp_s
            else:
                # Si el extremo está en tierra, anclarlo exactamente a la cota de la calle
                if i_p == 0 or i_p == n_p - 1:
                    z_d = z_road_here
            adj_pts.append([px, py, z_d, z_g])

        if len(adj_pts) >= 3:
            for _pass in range(2):
                for i_p in range(1, len(adj_pts) - 1):
                    avg_z = 0.25 * adj_pts[i_p - 1][2] + 0.5 * adj_pts[i_p][2] + 0.25 * adj_pts[i_p + 1][2]
                    if avg_z > adj_pts[i_p][2]:
                        adj_pts[i_p][2] = avg_z

        pts_raw = adj_pts
        deck_objs = _build_sloped_bridge_deck(pts_raw, half_w, deck_thick, z_shift_m, deck_mat.Id, mat_conc.Id)
        if deck_objs:
            geom_objs.extend(deck_objs)
            count += 1

        for i in range(1, len(pts_raw) - 1):
            p = pts_raw[i]
            x, y = float(p[0]), float(p[1])
            z_top = float(p[2]) + z_shift_m
            z_g = (float(p[3]) if len(p) > 3 else (z_top - 1.0)) + z_shift_m
            clearance = (z_top - deck_thick) - z_g
            if clearance > 0.6:
                ph = clearance + 1.8
                pw = min(0.55, half_w * 0.35)
                pquad = [(x - pw, y - pw), (x + pw, y - pw), (x + pw, y + pw), (x - pw, y + pw)]
                ps = _extrude_poly_2d(pquad, z_top - deck_thick + 0.05, ph, opts_conc)
                if ps is not None:
                    geom_objs.append(ps)

    if not geom_objs:
        return 0
    ds = DB.DirectShape.CreateElement(doc, category_id(DB.BuiltInCategory.OST_GenericModel))
    ds.Name = 'Atlas_Puentes_3D'
    ds.SetShape(to_net_list(geom_objs, DB.GeometryObject))
    tag_atlas_element(ds, site_id, 'bridge_deck', {'bridges': count})
    return count




# ------------------------------------------------------------------ Constructor nativo DB.Toposolid sin líneas triangulares (Revit 2024-2026)
def _ensure_surface_toposolid_type(doc, type_name, mat_id, thickness_m=22.0):
    """Crea o reutiliza un ToposolidType con 1 capa variable gruesa y SIN curvas de nivel (cero líneas interiores en todos los estilos visuales)."""
    if not HAS_REVIT or not hasattr(DB, 'ToposolidType'):
        return None
    existing = None
    first_any = None
    for tt in DB.FilteredElementCollector(doc).OfClass(DB.ToposolidType):
        if first_any is None:
            first_any = tt
        if get_element_name(tt) == type_name:
            existing = tt
            break
    if existing is None:
        if first_any is None:
            return None
        try:
            existing = first_any.Duplicate(type_name)
        except Exception:
            existing = first_any

    thick_ft = m_to_ft(max(float(thickness_m), 12.0))
    use_mat = mat_id if (mat_id is not None and mat_id != DB.ElementId.InvalidElementId) else DB.ElementId.InvalidElementId
    try:
        layer = DB.CompoundStructureLayer(thick_ft, DB.MaterialFunctionAssignment.Structure, use_mat)
        cs_new = DB.CompoundStructure.CreateSimpleCompoundStructure(to_net_list([layer], DB.CompoundStructureLayer))
        cs_new.VariableLayerIndex = 0
        existing.SetCompoundStructure(cs_new)
    except Exception:
        try:
            cs = existing.GetCompoundStructure()
            if cs is not None and cs.LayerCount > 0:
                for idx in range(cs.LayerCount):
                    if use_mat != DB.ElementId.InvalidElementId:
                        cs.SetMaterialId(idx, use_mat)
                cs.SetLayerWidth(cs.LayerCount - 1, thick_ft)
                cs.VariableLayerIndex = cs.LayerCount - 1
                existing.SetCompoundStructure(cs)
        except Exception:
            pass

    # Desactivar TODAS las curvas de nivel en este ToposolidType -> superficie 100% limpia con solo borde exterior
    try:
        if hasattr(existing, 'GetContourSetting'):
            cset = existing.GetContourSetting()
            if cset is not None:
                for citem in list(cset.GetContourSettingItems()):
                    try:
                        cset.DisableItem(citem)
                    except Exception:
                        try:
                            cset.RemoveItem(citem)
                        except Exception:
                            pass
                if hasattr(existing, 'SetContourSettting'):
                    existing.SetContourSettting(cset)
                elif hasattr(existing, 'SetContourSetting'):
                    existing.SetContourSetting(cset)
    except Exception:
        pass

    return existing


def _deflect_collinear_ring(ring_2d, eps_m=0.015):
    """Aplica micro-deflexión imperceptible (±1.5 cm) a vértices colineales para que Revit conserve todos los vértices de borde en calles rectas."""
    pts = clean_ring_2d(ring_2d, min_dist_m=0.15)
    n = len(pts)
    if n < 4:
        return pts
    out = list(pts)
    for i in range(n):
        a = pts[i - 1]
        b = pts[i]
        c = pts[(i + 1) % n]
        abx, aby = b[0] - a[0], b[1] - a[1]
        bcx, bcy = c[0] - b[0], c[1] - b[1]
        La, Lb = math.hypot(abx, aby), math.hypot(bcx, bcy)
        if La > 0.2 and Lb > 0.2:
            sin_a = abs(abx * bcy - aby * bcx) / (La * Lb)
            if sin_a < 0.01:
                nx, ny = -abx, aby
                nx, ny = -aby / La, abx / La
                sign = 1.0 if (i % 2 == 1) else -1.0
                out[i] = (b[0] + nx * eps_m * sign, b[1] + ny * eps_m * sign)
    return out


def _subdivide_ring_edges(ring_2d, max_seg_m=8.0):
    pts = clean_ring_2d(ring_2d, min_dist_m=0.15)
    n = len(pts)
    if n < 3:
        return pts
    out = []
    for i in range(n):
        a = pts[i]
        b = pts[(i + 1) % n]
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        subs = max(1, int(math.ceil(L / max_seg_m)))
        for s in range(subs):
            f = float(s) / float(subs)
            out.append((a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f))
    return _deflect_collinear_ring(out, eps_m=0.015)


def _point_in_ring(px, py, ring):
    inside = False
    n = len(ring)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / ((yj - yi) if abs(yj - yi) > 1e-12 else 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _pt_seg_dist2_local(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    if l2 < 1e-9:
        return (px - ax) ** 2 + (py - ay) ** 2
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
    qx, qy = ax + t * dx, ay + t * dy
    return (px - qx) ** 2 + (py - qy) ** 2


def _interior_grid_pts(ring_2d, step_m=10.0, min_edge_m=1.2, max_pts=64):
    xs = [p[0] for p in ring_2d]
    ys = [p[1] for p in ring_2d]
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    if (x1 - x0) < min_edge_m * 2.5 or (y1 - y0) < min_edge_m * 2.5:
        return []
    n = len(ring_2d)
    min_d2 = min_edge_m * min_edge_m
    pts = []
    yy = y0 + step_m * 0.5
    while yy < y1 - min_edge_m and len(pts) < max_pts:
        xx = x0 + step_m * 0.5
        while xx < x1 - min_edge_m and len(pts) < max_pts:
            if _point_in_ring(xx, yy, ring_2d):
                too_near = False
                for i in range(n):
                    a = ring_2d[i]
                    b = ring_2d[(i + 1) % n]
                    if _pt_seg_dist2_local(xx, yy, a[0], a[1], b[0], b[1]) < min_d2:
                        too_near = True
                        break
                if not too_near:
                    pts.append((xx, yy))
            xx += step_m
        yy += step_m
    return pts


def _build_subdivision_clip_poly(terrain, shape='square'):
    """Polígono convexo CCW ligeramente interior al borde de host_topo para que CreateSubDivision nunca sea rechazado por tocar/salir del contorno."""
    if not isinstance(terrain, dict):
        return None
    x_min = float(terrain.get('x_min', -100.0))
    x_max = float(terrain.get('x_max', 100.0))
    y_min = float(terrain.get('y_min', -100.0))
    y_max = float(terrain.get('y_max', 100.0))
    cx = 0.5 * (x_min + x_max)
    cy = 0.5 * (y_min + y_max)
    rx = max(0.5 * (x_max - x_min), 2.0)
    ry = max(0.5 * (y_max - y_min), 2.0)
    if str(shape) == 'circle':
        segs = 48
        return [
            (cx + math.cos(2.0 * math.pi * i / float(segs)) * rx * 0.980,
             cy + math.sin(2.0 * math.pi * i / float(segs)) * ry * 0.980)
            for i in range(segs)
        ]
    ins = min(2.5, 0.02 * min(rx, ry))
    return [
        (x_min + ins, y_min + ins),
        (x_max - ins, y_min + ins),
        (x_max - ins, y_max - ins),
        (x_min + ins, y_max - ins)
    ]


def _configure_subdivision(sub, mat_id, sub_height_m):
    """Configura altura sobre el terreno, material y desactiva curvas de nivel en una subdivisión nativa de DB.Toposolid."""
    if sub is None:
        return
    try:
        p_h = sub.get_Parameter(DB.BuiltInParameter.TOPOSOLID_SUBDIVIDE_HEIGHT)
        if p_h is not None and not p_h.IsReadOnly:
            p_h.Set(m_to_ft(float(sub_height_m)))
    except Exception:
        pass
    try:
        if mat_id is not None and mat_id != DB.ElementId.InvalidElementId:
            p_m = sub.get_Parameter(DB.BuiltInParameter.TOPOSOLID_SUBDIVIDE_MATERIAL)
            if p_m is not None and not p_m.IsReadOnly:
                p_m.Set(mat_id)
    except Exception:
        pass
    for pname in ('TOPOSOLID_SUBDIVIDE_INHERIT_CONTOUR', 'TOPOSOLID_SUBDIVIDE_INHERIT_CONTOURS'):
        try:
            bip = getattr(DB.BuiltInParameter, pname, None)
            if bip is not None:
                p_c = sub.get_Parameter(bip)
                if p_c is not None and not p_c.IsReadOnly:
                    p_c.Set(0)
        except Exception:
            pass


def _create_host_subdivision(doc, host_topo, tt, mat_id, outer_ring, hole_rings, sub_height_m, lvl_z_m, site_id, role, sub_clip_ccw=None):
    """Crea una subdivisión nativa sobre host_topo: 100% acoplada a la superficie 3D real, cero ModifySubElement, cero líneas triangulares, cero bloques debajo del terreno."""
    if host_topo is None or not outer_ring or len(outer_ring) < 3:
        return None
    clipped_outer = _clip_poly_to_convex(outer_ring, sub_clip_ccw) if sub_clip_ccw else list(outer_ring)
    clipped_outer = clean_ring_2d(clipped_outer, min_dist_m=0.18)
    if len(clipped_outer) < 3 or abs(polygon_signed_area_2d(clipped_outer)) < 0.25:
        return None
    outer_loop = build_curve_loop_from_2d(clipped_outer, z_m=lvl_z_m, ccw=True, min_seg_m=0.18)
    if outer_loop is None:
        return None

    loops_py = [outer_loop]
    for hr in (hole_rings or []):
        if not hr or len(hr) < 3:
            continue
        ch = _clip_poly_to_convex(hr, sub_clip_ccw) if sub_clip_ccw else list(hr)
        ch = clean_ring_2d(ch, min_dist_m=0.18)
        if len(ch) < 3 or abs(polygon_signed_area_2d(ch)) < 0.30:
            continue
        # Verificar que el centroide del hueco esté dentro del contorno exterior recortado
        hcx = sum(p[0] for p in ch) / float(len(ch))
        hcy = sum(p[1] for p in ch) / float(len(ch))
        if not _point_in_ring(hcx, hcy, clipped_outer):
            continue
        h_loop = build_curve_loop_from_2d(ch, z_m=lvl_z_m, ccw=False, min_seg_m=0.18)
        if h_loop is not None:
            loops_py.append(h_loop)

    loops_net = to_net_list(loops_py, DB.CurveLoop)
    sub = None
    if tt is not None:
        try:
            sub = host_topo.CreateSubDivision(doc, tt.Id, loops_net)
        except Exception:
            sub = None
    if sub is None:
        try:
            sub = host_topo.CreateSubDivision(doc, loops_net)
        except Exception:
            sub = None
    if sub is None:
        return None

    _configure_subdivision(sub, mat_id, sub_height_m)
    tag_atlas_element(sub, site_id, role, {'native_subdivision': True, 'sub_height_m': float(sub_height_m)})
    return sub


# ------------------------------------------------------------------ Constructor unificado ultrarrápido (Subdivisiones nativas de Toposolid)
def _create_direct_shape(doc, bic, name, geom_objs, site_id, role, meta_count):
    if not geom_objs:
        return 0
    ds = DB.DirectShape.CreateElement(doc, category_id(bic))
    ds.Name = name
    ds.SetShape(to_net_list(geom_objs, DB.GeometryObject))
    tag_atlas_element(ds, site_id, role, {'count': meta_count, 'draped_3d': True})
    return meta_count


def build_all_surface_layers(doc, payload, cfg, site_id, z_shift_m=0.0, host_topo=None, do_roads=True, do_green=True, do_water=True):
    """Construye vías, veredas, camineros y áreas verdes como Subdivisiones nativas de host_topo (100% acopladas al relieve, cero líneas triangulares, cero ModifySubElement)."""
    if not HAS_REVIT or doc is None:
        return 0
    colors = cfg.get('colors') or {}
    ex = style_extras(cfg)
    terrain = payload.get('terrain') or {}
    shape = str(cfg.get('shape', 'square'))
    topo_sampler = _TopoVertexSampler(host_topo, terrain, z_shift_m=z_shift_m) if host_topo is not None else None
    lvl = get_level_element_by_z(doc, z_shift_m)
    lvl_z_m = ft_to_m(lvl.Elevation) if lvl is not None else 0.0

    use_subdiv = bool(
        has_toposolid(doc)
        and host_topo is not None
        and hasattr(host_topo, 'CreateSubDivision')
    )
    if use_subdiv:
        try:
            doc.Regenerate()
        except Exception:
            pass
    sub_clip_ccw = _build_subdivision_clip_poly(terrain, shape=shape) if use_subdiv else None
    roads_built = 0

    # --- 1. Red vial (calzadas, veredas sobre calzadas, camineros, tierra) ---
    if do_roads:
        mat_asph = ensure_material(doc, 'VA_Atlas_Calles', colors.get('roads', '#4B5563'), 1.0)
        mat_dirt = ensure_material(doc, 'VA_Atlas_CallesTierra', ex.get('dirt', '#9C7E63'), 1.0)
        mat_sw = ensure_material(doc, 'VA_Atlas_Veredas', colors.get('sidewalks', '#CBD5E1'), 1.0)
        mat_fp = ensure_material(doc, 'VA_Atlas_Camineros', colors.get('footpaths', '#C28E62'), 1.0)
        roads_polys = payload.get('roads_polys') or {}

        # Recolectar polígonos de calzadas para recortar veredas en cruces y rotondas
        paved_raw_rings = [it.get('pts') for it in (roads_polys.get('paved') or []) if len(it.get('pts') or []) >= 3]

        # Jerarquía exacta de alturas sobre el Toposolid (Sub-divide Height):
        #   Veredas (+0.36 m) > Calzadas (+0.22 m) > Tierra (+0.16 m) > Camineros (+0.14 m) > Áreas verdes (+0.06 m)
        layer_specs = [
            ('paved', 'VA_Atlas_Topo_Calles', 'Atlas_Calzadas', 'roads', mat_asph, 0.22, 0.65, 2.0),
            ('sidewalks', 'VA_Atlas_Topo_Veredas', 'Atlas_Veredas', 'sidewalks', mat_sw, 0.36, 0.75, 2.0),
            ('dirt', 'VA_Atlas_Topo_Tierra', 'Atlas_CallesTierra', 'roads_dirt', mat_dirt, 0.16, 0.60, 2.0),
            ('footpaths', 'VA_Atlas_Topo_Camineros', 'Atlas_Camineros', 'footpaths', mat_fp, 0.14, 0.50, 1.5),
        ]
        for key, tt_name, ds_name, role, mat, sub_h_m, thick_m, pad_m in layer_specs:
            plist = roads_polys.get(key) or []
            if not plist:
                continue
            tt = _ensure_surface_toposolid_type(doc, tt_name, mat.Id, thickness_m=1.0) if use_subdiv else None
            fb_geom_objs = []
            fb_count = 0

            raw_rings = [it.get('pts') for it in plist if len(it.get('pts') or []) >= 3]

            # Unión booleana 2D por capa (elimina costuras en rotondas, cruces y camineros)
            # En veredas, además resta las calzadas para eliminar fragmentos dentro de cruces
            merged_shapes = []
            if use_subdiv and raw_rings:
                try:
                    if key == 'sidewalks' and paved_raw_rings:
                        merged_shapes = subtract_polygons(raw_rings, paved_raw_rings, min_outer_area=1.2, min_hole_area=0.35)
                    else:
                        min_oa = 0.25 if key == 'footpaths' else 0.35
                        min_ha = 0.30 if key == 'footpaths' else 0.45
                        merged_shapes = union_polygons(raw_rings, min_outer_area=min_oa, min_hole_area=min_ha)
                except Exception:
                    merged_shapes = []

            if merged_shapes and use_subdiv:
                merged_ok = 0
                for shp in merged_shapes:
                    outer = shp.get('outer') or []
                    holes = shp.get('holes') or []
                    if len(outer) < 3:
                        continue
                    sub_elem = _create_host_subdivision(
                        doc, host_topo, tt, mat.Id, outer, holes,
                        sub_h_m, lvl_z_m, site_id, role, sub_clip_ccw=sub_clip_ccw
                    )
                    if sub_elem is not None:
                        roads_built += 1
                        merged_ok += 1
                    else:
                        # Fallback seguro: si Revit rechaza un loop unido con huecos, subdividir las piezas individuales de esa zona
                        oxs = [p[0] for p in outer]
                        oys = [p[1] for p in outer]
                        ox0, ox1, oy0, oy1 = min(oxs), max(oxs), min(oys), max(oys)
                        for item in plist:
                            ipts = item.get('pts') or []
                            if len(ipts) < 3:
                                continue
                            ixs = [p[0] for p in ipts]
                            iys = [p[1] for p in ipts]
                            if max(ixs) < ox0 - 0.5 or min(ixs) > ox1 + 0.5 or max(iys) < oy0 - 0.5 or min(iys) > oy1 + 0.5:
                                continue
                            sub_ind = _create_host_subdivision(
                                doc, host_topo, tt, mat.Id, ipts, [],
                                sub_h_m, lvl_z_m, site_id, role, sub_clip_ccw=sub_clip_ccw
                            )
                            if sub_ind is not None:
                                roads_built += 1
                                merged_ok += 1
                            else:
                                strip = item.get('strip')
                                objs = []
                                if isinstance(strip, dict) and strip.get('left') and strip.get('right'):
                                    objs = _build_draped_ribbon_objs(
                                        strip['left'], strip['right'],
                                        terrain, sub_h_m, thick_m, z_shift_m,
                                        topo_sampler, pad_m, mat.Id, mat.Id
                                    )
                                if not objs:
                                    objs = _build_draped_poly_objs(
                                        ipts, terrain, sub_h_m, thick_m, z_shift_m,
                                        topo_sampler, pad_m, mat.Id, mat.Id, cell_m=10.0
                                    )
                                if objs:
                                    fb_geom_objs.extend(objs)
                                    fb_count += 1
                if merged_ok == 0 and fb_count == 0:
                    merged_shapes = []

            if not merged_shapes:
                for item in plist:
                    strip = item.get('strip')
                    pts2d = item.get('pts') or []
                    sub_elem = None
                    if use_subdiv and len(pts2d) >= 3:
                        sub_elem = _create_host_subdivision(
                            doc, host_topo, tt, mat.Id, pts2d, [],
                            sub_h_m, lvl_z_m, site_id, role, sub_clip_ccw=sub_clip_ccw
                        )
                    if sub_elem is not None:
                        roads_built += 1
                    else:
                        objs = []
                        if isinstance(strip, dict) and strip.get('left') and strip.get('right'):
                            objs = _build_draped_ribbon_objs(
                                strip['left'], strip['right'],
                                terrain, sub_h_m, thick_m, z_shift_m,
                                topo_sampler, pad_m, mat.Id, mat.Id
                            )
                        if not objs and len(pts2d) >= 3:
                            objs = _build_draped_poly_objs(
                                pts2d, terrain, sub_h_m, thick_m, z_shift_m,
                                topo_sampler, pad_m, mat.Id, mat.Id, cell_m=10.0
                            )
                        if objs:
                            fb_geom_objs.extend(objs)
                            fb_count += 1
            if fb_geom_objs:
                roads_built += _create_direct_shape(
                    doc, DB.BuiltInCategory.OST_Roads, ds_name, fb_geom_objs, site_id, role, fb_count
                )

        bridges = payload.get('bridges') or []
        if bridges:
            roads_built += _build_bridges(doc, bridges, cfg, mat_asph, mat_sw, site_id, z_shift_m, waters=(payload.get('water') or []), terrain=terrain, topo_sampler=topo_sampler)

    # --- 2. Áreas verdes (Subdivisiones nativas de host_topo sin líneas triangulares) ---
    if do_green:
        polys = payload.get('green_areas_polys') or []
        if polys:
            mat_g = ensure_material(doc, 'VA_Atlas_AreasVerdes', colors.get('green_areas', '#6E9F63'), 1.0)
            tt_g = _ensure_surface_toposolid_type(doc, 'VA_Atlas_Topo_AreasVerdes', mat_g.Id, thickness_m=1.0) if use_subdiv else None
            fb_geom_objs = []
            fb_count = 0
            green_raw = [it.get('pts') for it in polys if len(it.get('pts') or []) >= 3]
            green_merged = []
            if use_subdiv and green_raw:
                try:
                    green_merged = union_polygons(green_raw, min_outer_area=1.0, min_hole_area=0.50)
                except Exception:
                    green_merged = []
            if not green_merged:
                green_merged = [{'outer': r, 'holes': []} for r in green_raw]

            for shp in green_merged:
                pts2d = shp.get('outer') or []
                holes = shp.get('holes') or []
                if len(pts2d) < 3:
                    continue
                sub_elem = None
                if use_subdiv:
                    sub_elem = _create_host_subdivision(
                        doc, host_topo, tt_g, mat_g.Id, pts2d, holes,
                        0.06, lvl_z_m, site_id, 'green_areas', sub_clip_ccw=sub_clip_ccw
                    )
                if sub_elem is None:
                    objs = _build_draped_poly_objs(
                        pts2d, terrain, 0.06, 0.50, z_shift_m,
                        topo_sampler, 1.5, mat_g.Id, mat_g.Id, cell_m=14.0
                    )
                    if objs:
                        fb_geom_objs.extend(objs)
                        fb_count += 1
            if fb_geom_objs:
                _create_direct_shape(
                    doc, DB.BuiltInCategory.OST_Site, 'Atlas_AreasVerdes', fb_geom_objs, site_id, 'green_areas', fb_count
                )

    # --- 3. Agua (espejos planos limpios sin líneas interiores + arroyos acoplados fuera del río) ---
    if do_water:
        waters = payload.get('water') or []
        if waters:
            mat_w = ensure_material(doc, 'VA_Atlas_Agua', colors.get('water', '#60A5FA'), ex.get('water_alpha', 0.88))
            solid_opts = DB.SolidOptions(mat_w.Id, DB.ElementId.InvalidElementId)
            geom_objs = []
            w_count = 0
            water_rings = [w.get('pts') for w in waters if isinstance(w, dict) and w.get('kind') != 'stream' and len(w.get('pts') or []) >= 3]

            def _in_water_ring(px, py):
                for _rg in water_rings:
                    _ins = False
                    _n = len(_rg)
                    _j = _n - 1
                    for _i in range(_n):
                        _xi, _yi = float(_rg[_i][0]), float(_rg[_i][1])
                        _xj, _yj = float(_rg[_j][0]), float(_rg[_j][1])
                        if ((_yi > py) != (_yj > py)) and (px < (_xj - _xi) * (py - _yi) / ((_yj - _yi) if abs(_yj - _yi) > 1e-12 else 1e-12) + _xi):
                            _ins = not _ins
                        _j = _i
                    if _ins:
                        return True
                return False

            for w in waters:
                if not isinstance(w, dict):
                    continue
                if w.get('kind') == 'stream':
                    pts_raw = w.get('pts') or []
                    half_w = max(float(w.get('width_m', 3.5)) * 0.5, 1.5)
                    cur_l, cur_r = [], []
                    for i in range(len(pts_raw) - 1):
                        p0, p1 = pts_raw[i], pts_raw[i + 1]
                        x0, y0 = float(p0[0]), float(p0[1])
                        x1, y1 = float(p1[0]), float(p1[1])
                        if water_rings and _in_water_ring(0.5 * (x0 + x1), 0.5 * (y0 + y1)):
                            if len(cur_l) >= 2:
                                objs = _build_draped_ribbon_objs(cur_l, cur_r, terrain, 0.14, 0.45, z_shift_m, topo_sampler, 1.0, mat_w.Id, mat_w.Id)
                                if objs:
                                    geom_objs.extend(objs)
                                    w_count += 1
                            cur_l, cur_r = [], []
                            continue
                        dx, dy = x1 - x0, y1 - y0
                        seg = math.hypot(dx, dy)
                        if seg < 0.3:
                            continue
                        nx, ny = -dy / seg, dx / seg
                        if not cur_l:
                            cur_l.append((x0 + nx * half_w, y0 + ny * half_w))
                            cur_r.append((x0 - nx * half_w, y0 - ny * half_w))
                        cur_l.append((x1 + nx * half_w, y1 + ny * half_w))
                        cur_r.append((x1 - nx * half_w, y1 - ny * half_w))
                    if len(cur_l) >= 2:
                        objs = _build_draped_ribbon_objs(cur_l, cur_r, terrain, 0.14, 0.45, z_shift_m, topo_sampler, 1.0, mat_w.Id, mat_w.Id)
                        if objs:
                            geom_objs.extend(objs)
                            w_count += 1
                else:
                    ring = w.get('pts') or []
                    if len(ring) < 3:
                        continue
                    z_w = float(w.get('z', 0.0))
                    s = _extrude_poly_2d(ring, z_w + 0.85 + z_shift_m, 1.40, solid_opts)
                    if s is not None:
                        geom_objs.append(s)
                        w_count += 1
                    else:
                        objs = _build_draped_poly_objs(
                            ring, terrain, 0.85, 1.40, z_shift_m,
                            None, 0.0, mat_w.Id, mat_w.Id, flat_z_m=z_w
                        )
                        if objs:
                            geom_objs.extend(objs)
                            w_count += 1
            if geom_objs:
                _create_direct_shape(
                    doc, DB.BuiltInCategory.OST_Site, 'Atlas_Agua', geom_objs, site_id, 'water', w_count
                )

    return roads_built


# Wrappers de compatibilidad
def build_roads(doc, payload, cfg, site_id, z_shift_m=0.0, host_topo=None):
    return build_all_surface_layers(doc, payload, cfg, site_id, z_shift_m=z_shift_m, host_topo=host_topo, do_roads=True, do_green=False, do_water=False)


def build_green_areas(doc, payload, cfg, site_id, z_shift_m=0.0, host_topo=None):
    return build_all_surface_layers(doc, payload, cfg, site_id, z_shift_m=z_shift_m, host_topo=host_topo, do_roads=False, do_green=True, do_water=False)


def build_water(doc, payload, cfg, site_id, z_shift_m=0.0, host_topo=None):
    return build_all_surface_layers(doc, payload, cfg, site_id, z_shift_m=z_shift_m, host_topo=host_topo, do_roads=False, do_green=False, do_water=True)
