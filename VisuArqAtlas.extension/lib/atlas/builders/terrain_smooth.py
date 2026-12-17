# -*- coding: utf-8 -*-
"""Constructor de terreno nativo editable (DB.Toposolid en Revit 2024–2026 con contorno circular/rectangular real)."""
from __future__ import division

import math

from atlas.compat import (
    HAS_REVIT, DB, m_to_ft, ft_to_m, make_xyz, category_id, to_net_list,
    has_toposolid, build_curve_loop_from_2d, add_slab_shape_point, get_element_name
)
from atlas.config import (
    style_for, sample_ramp, tag_atlas_element
)
from atlas.materials import ensure_material, ensure_satellite_material
from atlas.revit_bridge import get_level_element_by_z


def _point_in_poly_2d(px, py, ring):
    inside = False
    n = len(ring)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = float(ring[i][0]), float(ring[i][1])
        xj, yj = float(ring[j][0]), float(ring[j][1])
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / ((yj - yi) if abs(yj - yi) > 1e-12 else 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _prepare_water_masks(waters):
    masks = []
    if not isinstance(waters, list):
        return masks
    for w in waters:
        if not isinstance(w, dict) or w.get('kind') == 'stream':
            continue
        ring = w.get('pts') or []
        if len(ring) < 3:
            continue
        xs = [float(p[0]) for p in ring]
        ys = [float(p[1]) for p in ring]
        # Espejo de agua está en z_w + 0.85 m -> sumergir topografía a z_surface - 1.80 m
        z_surface = float(w.get('z', 0.0)) + 0.85
        masks.append((min(xs), max(xs), min(ys), max(ys), ring, z_surface))
    return masks


def _clamp_under_water(px, py, pz_raw, water_masks):
    """Si (px, py) cae dentro de un cuerpo de agua (o en su orilla inmediata), deprime la topografía 2,50 m bajo el espejo."""
    if not water_masks:
        return pz_raw
    z_out = pz_raw
    for x0, x1, y0, y1, ring, z_surf in water_masks:
        if (x0 - 2.0) <= px <= (x1 + 2.0) and (y0 - 2.0) <= py <= (y1 + 2.0):
            if _point_in_poly_2d(px, py, ring):
                z_bed = z_surf - 2.50
                if z_out > z_bed:
                    z_out = z_bed
    return z_out


def _sample_grid_z(elevs, nx, ny, x_min, x_max, y_min, y_max, x, y):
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


def _ensure_toposolid_type(doc, type_name, mat_id, thickness_m=15.0):
    """Obtiene o duplica un ToposolidType con 1 capa variable gruesa para evitar el error 'demasiado fino'."""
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
        existing = first_any.Duplicate(type_name)

    thick_ft = m_to_ft(max(float(thickness_m), 12.0))
    use_mat = mat_id if (mat_id is not None and mat_id != DB.ElementId.InvalidElementId) else DB.ElementId.InvalidElementId
    applied = False
    try:
        # 1 capa estructural variable gruesa -> nunca falla por 'sólido topográfico demasiado fino'
        layer = DB.CompoundStructureLayer(thick_ft, DB.MaterialFunctionAssignment.Structure, use_mat)
        cs_new = DB.CompoundStructure.CreateSimpleCompoundStructure(to_net_list([layer], DB.CompoundStructureLayer))
        cs_new.VariableLayerIndex = 0
        existing.SetCompoundStructure(cs_new)
        applied = True
    except Exception:
        applied = False

    if not applied:
        try:
            cs = existing.GetCompoundStructure()
            if cs is not None and cs.LayerCount > 0:
                for idx in range(cs.LayerCount):
                    if use_mat != DB.ElementId.InvalidElementId:
                        cs.SetMaterialId(idx, use_mat)
                last_idx = cs.LayerCount - 1
                cs.SetLayerWidth(last_idx, thick_ft)
                try:
                    cs.VariableLayerIndex = last_idx
                except Exception:
                    pass
                existing.SetCompoundStructure(cs)
        except Exception:
            pass
    try:
        doc.Regenerate()
    except Exception:
        pass
    return existing


def _build_toposolid_boundary_loop(shape, x_min, x_max, y_min, y_max, z_m):
    """Construye un CurveLoop limpio de 48 lados (círculo) o 4 lados (cuadrado/rect) para que todos los vértices del borde tomen su cota real sin dientes de sierra."""
    cx = 0.5 * (x_min + x_max)
    cy = 0.5 * (y_min + y_max)
    rx = max(0.5 * (x_max - x_min), 1.0)
    ry = max(0.5 * (y_max - y_min), 1.0)

    if shape == 'circle':
        segs = 48
        outline = [
            (cx + math.cos(2.0 * math.pi * i / float(segs)) * rx,
             cy + math.sin(2.0 * math.pi * i / float(segs)) * ry)
            for i in range(segs)
        ]
    else:
        outline = [(x_min, y_min), (x_max, y_min), (x_max, y_max), (x_min, y_max)]

    return build_curve_loop_from_2d(outline, z_m=z_m, ccw=True)


def _build_native_toposolid(doc, grid, shape, cfg, mat, site_id, z_shift_m=0.0, water_polys=None):
    """Crea un DB.Toposolid 100% nativo y editable en Revit 2024–2026 directamente desde puntos 3D convexos (CERO ModifySubElement, CERO muros en el borde)."""
    if not has_toposolid(doc):
        return None
    elevs = grid.get('elevs') or []
    ny = len(elevs)
    nx = len(elevs[0]) if ny > 0 else 0
    if nx < 2 or ny < 2:
        return None

    x_min = float(grid.get('x_min', -100.0))
    x_max = float(grid.get('x_max', 100.0))
    y_min = float(grid.get('y_min', -100.0))
    y_max = float(grid.get('y_max', 100.0))
    cx = 0.5 * (x_min + x_max)
    cy = 0.5 * (y_min + y_max)
    rx = max(0.5 * (x_max - x_min), 1.0)
    ry = max(0.5 * (y_max - y_min), 1.0)

    lvl = get_level_element_by_z(doc, z_shift_m)
    if lvl is None:
        return None
    lvl_z_m = ft_to_m(lvl.Elevation)
    water_masks = _prepare_water_masks(water_polys)

    loop = _build_toposolid_boundary_loop(shape, x_min, x_max, y_min, y_max, lvl_z_m)
    if loop is None:
        return None

    def _target_z(px, py):
        return _clamp_under_water(
            px, py,
            _sample_grid_z(elevs, nx, ny, x_min, x_max, y_min, y_max, px, py),
            water_masks
        ) + z_shift_m

    # Deduplicación unificada en XY (tolerancia 0.5 m) para rim + interior
    all_pts = []
    interior_pts = []
    seen_all = set()

    def _add_unique(px, py, pz, is_rim=False):
        k = (int(round(px * 2.0)), int(round(py * 2.0)))
        if k in seen_all:
            return
        seen_all.add(k)
        pt = make_xyz(px, py, pz)
        all_pts.append(pt)
        if not is_rim:
            interior_pts.append(pt)

    # 1. Borde exterior exacto (1.000 * radio) + anillo de transición (0.955 * radio)
    if shape == 'circle':
        for i in range(48):
            ang = 2.0 * math.pi * i / 48.0
            px = cx + math.cos(ang) * rx
            py = cy + math.sin(ang) * ry
            _add_unique(px, py, _target_z(px, py), is_rim=True)
        for i in range(48):
            ang = 2.0 * math.pi * i / 48.0
            px = cx + math.cos(ang) * rx * 0.955
            py = cy + math.sin(ang) * ry * 0.955
            _add_unique(px, py, _target_z(px, py), is_rim=False)
    else:
        for i in range(16):
            t = float(i) / 15.0
            for px, py in [
                (x_min + t * (x_max - x_min), y_min),
                (x_min + t * (x_max - x_min), y_max),
                (x_min, y_min + t * (y_max - y_min)),
                (x_max, y_min + t * (y_max - y_min))
            ]:
                _add_unique(px, py, _target_z(px, py), is_rim=True)

    # 2. Grilla interior densa (~30x30) para seguir fielmente las pendientes bajo las calles
    step_r = max(1, ny // 32)
    step_c = max(1, nx // 32)
    dx = (x_max - x_min) / float(nx - 1)
    dy = (y_max - y_min) / float(ny - 1)
    for r in range(1, ny - 1, step_r):
        y = y_min + r * dy
        for c in range(1, nx - 1, step_c):
            x = x_min + c * dx
            if shape == 'circle':
                if ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2 > 0.87:
                    continue
            else:
                if x <= x_min + 2.0 or x >= x_max - 2.0 or y <= y_min + 2.0 or y >= y_max - 2.0:
                    continue
            _add_unique(x, y, _clamp_under_water(x, y, float(elevs[r][c]), water_masks) + z_shift_m, is_rim=False)

    if len(all_pts) < 3:
        return None

    # Espesor seguro de la capa variable calculado sobre TODOS los puntos (borde + interior)
    z_vals_m = [ft_to_m(p.Z) for p in all_pts]
    z_min_p = min(z_vals_m)
    z_max_p = max(z_vals_m)
    req_thick_m = max(24.0, (z_max_p - z_min_p) + 18.0, abs(lvl_z_m - z_min_p) + 18.0)

    tt_name = 'VA_Atlas_Toposolid_%s' % site_id
    mat_id = mat.Id if mat is not None else DB.ElementId.InvalidElementId
    topo_type = _ensure_toposolid_type(doc, tt_name, mat_id, thickness_m=req_thick_m)
    if topo_type is None:
        return None

    loops_net = to_net_list([loop], DB.CurveLoop)
    topo = None
    strat_used = 'none'

    # Estrategia 0 (DEFINITIVA): Toposolid.Create(doc, IList<XYZ>, typeId, lvlId) con resolución explícita de sobrecarga .NET
    try:
        all_pts_net = to_net_list(all_pts, DB.XYZ)
        try:
            from System.Collections.Generic import IList
            create_pts_fn = DB.Toposolid.Create.Overloads[DB.Document, IList[DB.XYZ], DB.ElementId, DB.ElementId]
            topo = create_pts_fn(doc, all_pts_net, topo_type.Id, lvl.Id)
        except Exception:
            topo = DB.Toposolid.Create(doc, all_pts_net, topo_type.Id, lvl.Id)
        if topo is not None:
            strat_used = 'pts_direct'
            # Verificar si Revit aplicó algún desfase vertical respecto a z_target y compensarlo en TOPOSOLID_HEIGHTABOVELEVEL_PARAM
            try:
                doc.Regenerate()
                ed_chk = topo.GetSlabShapeEditor()
                if ed_chk is not None and ed_chk.SlabShapeVertices is not None:
                    diffs = []
                    cnt = 0
                    for v in ed_chk.SlabShapeVertices:
                        vx = ft_to_m(v.Position.X)
                        vy = ft_to_m(v.Position.Y)
                        vz = ft_to_m(v.Position.Z)
                        diffs.append(vz - _target_z(vx, vy))
                        cnt += 1
                        if cnt >= 24:
                            break
                    if diffs:
                        diffs.sort()
                        med_err = diffs[len(diffs) // 2]
                        if abs(med_err) > 0.20:
                            p_h = topo.get_Parameter(DB.BuiltInParameter.TOPOSOLID_HEIGHTABOVELEVEL_PARAM)
                            if p_h is not None and not p_h.IsReadOnly:
                                p_h.Set(p_h.AsDouble() - m_to_ft(med_err))
                                doc.Regenerate()
            except Exception:
                pass
    except Exception:
        topo = None

    # Estrategia 1 (fallback solo si Estrategia 0 falló): Toposolid.Create con CurveLoop + calibración afín + verificación
    if topo is None:
        try:
            pts_net = to_net_list(interior_pts if len(interior_pts) >= 3 else all_pts, DB.XYZ)
            topo = DB.Toposolid.Create(doc, loops_net, pts_net, topo_type.Id, lvl.Id)
            if topo is not None:
                strat_used = 'loops_pts'
                try:
                    doc.Regenerate()
                    ed = topo.GetSlabShapeEditor()
                    if ed is not None:
                        if not ed.IsEnabled:
                            ed.Enable()
                            doc.Regenerate()
                            ed = topo.GetSlabShapeEditor()
                        if ed is not None and ed.IsEnabled and ed.SlabShapeVertices is not None:
                            def _is_rim(bx, by):
                                if shape == 'circle':
                                    return math.hypot((bx - cx) / max(rx, 1.0), (by - cy) / max(ry, 1.0)) >= 0.992
                                return (abs(bx - x_min) < 0.4 or abs(bx - x_max) < 0.4 or abs(by - y_min) < 0.4 or abs(by - y_max) < 0.4)

                            rim_targets = []
                            for bv in ed.SlabShapeVertices:
                                bx = ft_to_m(bv.Position.X)
                                by = ft_to_m(bv.Position.Y)
                                if _is_rim(bx, by):
                                    bz = _target_z(bx, by)
                                    cur_z = ft_to_m(bv.Position.Z)
                                    if abs(bz - cur_z) > 0.08:
                                        rim_targets.append((bx, by, bz, cur_z))

                            if rim_targets:
                                bx0, by0, bz0, cz0 = rim_targets[0]
                                mode = 'delta'
                                scale = 1.0
                                base_offset = lvl_z_m
                                for bv in ed.SlabShapeVertices:
                                    if abs(ft_to_m(bv.Position.X) - bx0) < 0.05 and abs(ft_to_m(bv.Position.Y) - by0) < 0.05:
                                        try:
                                            ed.ModifySubElement(bv, m_to_ft(1.0))
                                        except Exception:
                                            pass
                                        break
                                doc.Regenerate()
                                ed = topo.GetSlabShapeEditor()
                                z1 = None
                                if ed is not None and ed.IsEnabled and ed.SlabShapeVertices is not None:
                                    for bv in ed.SlabShapeVertices:
                                        if abs(ft_to_m(bv.Position.X) - bx0) < 0.05 and abs(ft_to_m(bv.Position.Y) - by0) < 0.05:
                                            z1 = ft_to_m(bv.Position.Z)
                                            try:
                                                ed.ModifySubElement(bv, m_to_ft(0.5))
                                            except Exception:
                                                pass
                                            break
                                doc.Regenerate()
                                ed = topo.GetSlabShapeEditor()
                                if ed is not None and ed.IsEnabled and ed.SlabShapeVertices is not None:
                                    if z1 is not None:
                                        for bv in ed.SlabShapeVertices:
                                            if abs(ft_to_m(bv.Position.X) - bx0) < 0.05 and abs(ft_to_m(bv.Position.Y) - by0) < 0.05:
                                                z2 = ft_to_m(bv.Position.Z)
                                                dz2 = z2 - z1
                                                if dz2 > 0.10:
                                                    mode = 'delta'
                                                    scale = dz2 / 0.5
                                                elif dz2 < -0.10:
                                                    mode = 'abs'
                                                    scale = (z1 - z2) / 0.5
                                                    base_offset = z2 - 0.5 * scale
                                                break
                                    if abs(scale) < 0.1 or abs(scale) > 10.0:
                                        scale = 1.0
                                    for _pass in range(2):
                                        if _pass > 0:
                                            doc.Regenerate()
                                            ed = topo.GetSlabShapeEditor()
                                            if ed is None or not ed.IsEnabled or ed.SlabShapeVertices is None:
                                                break
                                        for bv in ed.SlabShapeVertices:
                                            bx = ft_to_m(bv.Position.X)
                                            by = ft_to_m(bv.Position.Y)
                                            if _is_rim(bx, by):
                                                bz = _target_z(bx, by)
                                                cur_z = ft_to_m(bv.Position.Z)
                                                if abs(bz - cur_z) > 0.06:
                                                    val_m = ((bz - cur_z) / scale) if mode == 'delta' else ((bz - base_offset) / scale)
                                                    try:
                                                        ed.ModifySubElement(bv, m_to_ft(val_m))
                                                    except Exception:
                                                        continue
                except Exception:
                    pass
        except Exception:
            topo = None

    # Estrategia 2 (fallback final): Toposolid plano + SlabShapeEditor
    if topo is None:
        try:
            topo = DB.Toposolid.Create(doc, loops_net, topo_type.Id, lvl.Id)
            if topo is not None:
                strat_used = 'flat_editor'
                doc.Regenerate()
                editor = topo.GetSlabShapeEditor()
                if editor is not None:
                    editor.Enable()
                    doc.Regenerate()
                    editor = topo.GetSlabShapeEditor()
                    for pt in all_pts:
                        try:
                            add_slab_shape_point(editor, pt)
                        except Exception:
                            continue
        except Exception:
            topo = None

    if topo is None:
        return None

    tag_atlas_element(topo, site_id, 'terrain', {
        'terrain_mode': cfg.get('terrain_mode', 'smooth'),
        'terrain_coloring': cfg.get('terrain_coloring', 'solid'),
        'native': True,
        'strategy': strat_used,
        'toposolid_type': tt_name
    })
    return topo

def _resolve_tri_material_id(doc, p0, p1, p2, z_min, z_max, coloring, ramp, colors, cache):
    if coloring == 'slope':
        ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
        nx = uy * vz - uz * vy
        ny = uz * vx - ux * vz
        nz = ux * vy - uy * vx
        nz_abs = max(abs(nz), 1e-4)
        slope_pct = (math.hypot(nx, ny) / nz_abs) * 100.0
        if slope_pct < 5.0:
            key, hx = ('VA_Atlas_Pend_0_5', '#22C55E')
        elif slope_pct < 15.0:
            key, hx = ('VA_Atlas_Pend_5_15', '#EAB308')
        elif slope_pct < 25.0:
            key, hx = ('VA_Atlas_Pend_15_25', '#F97316')
        else:
            key, hx = ('VA_Atlas_Pend_25+', '#EF4444')
        if key not in cache:
            cache[key] = ensure_material(doc, key, hx, 1.0).Id
        return cache[key]

    if coloring == 'elevation':
        zc = (p0[2] + p1[2] + p2[2]) / 3.0
        span = max(z_max - z_min, 0.5)
        t = max(0.0, min(1.0, (zc - z_min) / span))
        band = int(round(t * 11.0))
        key = 'VA_Atlas_Elev_%02d' % band
        if key not in cache:
            hx = sample_ramp(ramp, band / 11.0, colors.get('terrain', '#D6DDD2'), colors.get('terrain_top', '#E9EDE6'))
            cache[key] = ensure_material(doc, key, hx, 1.0).Id
        return cache[key]

    return cache['solid']


def _build_directshape_terrain(doc, grid, shape, cfg, mat_solid, coloring, ramp, site_id, z_shift_m=0.0):
    """Fallback exclusivo para Revit 2022–2023 (donde no existe DB.Toposolid)."""
    colors = cfg.get('colors') or {}
    z_min = float(grid.get('z_min', 0.0)) + z_shift_m
    z_max = float(grid.get('z_max', 1.0)) + z_shift_m
    mode = str(cfg.get('terrain_mode', 'smooth'))

    elevs = grid.get('elevs') or []
    ny = len(elevs)
    nx = len(elevs[0]) if ny > 0 else 0
    if nx < 2 or ny < 2:
        return None
    x_min = float(grid.get('x_min', -100.0))
    x_max = float(grid.get('x_max', 100.0))
    y_min = float(grid.get('y_min', -100.0))
    y_max = float(grid.get('y_max', 100.0))

    verts = []
    tris = []
    if shape == 'circle':
        cx = 0.5 * (x_min + x_max)
        cy = 0.5 * (y_min + y_max)
        rx = 0.5 * (x_max - x_min)
        ry = 0.5 * (y_max - y_min)
        rings = 14
        segs = 48
        zc = _sample_grid_z(elevs, nx, ny, x_min, x_max, y_min, y_max, cx, cy) + z_shift_m
        verts.append((cx, cy, zc))
        ring_idx = []
        for ri in range(rings):
            frac = float(ri + 1) / float(rings)
            row_i = []
            for si in range(segs):
                ang = 2.0 * math.pi * si / float(segs)
                x = cx + math.cos(ang) * rx * frac
                y = cy + math.sin(ang) * ry * frac
                z = _sample_grid_z(elevs, nx, ny, x_min, x_max, y_min, y_max, x, y) + z_shift_m
                row_i.append(len(verts))
                verts.append((x, y, z))
            ring_idx.append(row_i)
        for si in range(segs):
            sn = (si + 1) % segs
            tris.append((0, ring_idx[0][si], ring_idx[0][sn]))
        for ri in range(rings - 1):
            for si in range(segs):
                sn = (si + 1) % segs
                p00, p10 = ring_idx[ri][si], ring_idx[ri + 1][si]
                p11, p01 = ring_idx[ri + 1][sn], ring_idx[ri][sn]
                tris.append((p00, p10, p11))
                tris.append((p00, p11, p01))
    else:
        dx = (x_max - x_min) / float(nx - 1)
        dy = (y_max - y_min) / float(ny - 1)
        for r in range(ny):
            y = y_min + r * dy
            for c in range(nx):
                x = x_min + c * dx
                verts.append((x, y, float(elevs[r][c]) + z_shift_m))
        for r in range(ny - 1):
            for c in range(nx - 1):
                p00 = r * nx + c
                p10 = r * nx + (c + 1)
                p11 = (r + 1) * nx + (c + 1)
                p01 = (r + 1) * nx + c
                tris.append((p00, p10, p11))
                tris.append((p00, p11, p01))

    mat_cache = {'solid': mat_solid.Id if mat_solid is not None else DB.ElementId.InvalidElementId}
    builder = DB.TessellatedShapeBuilder()
    builder.OpenConnectedFaceSet(False)
    xyz_cache = [make_xyz(v[0], v[1], v[2]) for v in verts]
    n_v = len(verts)
    for i0, i1, i2 in tris:
        if i0 >= n_v or i1 >= n_v or i2 >= n_v or i0 == i1 or i1 == i2 or i2 == i0:
            continue
        a, b, c = xyz_cache[i0], xyz_cache[i1], xyz_cache[i2]
        if a.DistanceTo(b) < 0.005 or b.DistanceTo(c) < 0.005 or c.DistanceTo(a) < 0.005:
            continue
        mid = _resolve_tri_material_id(doc, verts[i0], verts[i1], verts[i2], z_min, z_max, coloring, ramp, colors, mat_cache)
        try:
            builder.AddFace(DB.TessellatedFace(to_net_list([a, b, c], DB.XYZ), mid))
        except Exception:
            continue

    builder.CloseConnectedFaceSet()
    builder.Target = DB.TessellatedShapeBuilderTarget.AnyGeometry
    builder.Fallback = DB.TessellatedShapeBuilderFallback.Mesh
    builder.Build()
    res = builder.GetBuildResult()

    ds = DB.DirectShape.CreateElement(doc, category_id(DB.BuiltInCategory.OST_Topography))
    ds.Name = 'Atlas_Terreno'
    ds.SetShape(res.GetGeometricalObjects())
    tag_atlas_element(ds, site_id, 'terrain', {'terrain_mode': mode, 'terrain_coloring': coloring, 'native': False})
    return ds


def build(doc, payload, cfg, site_id, z_shift_m=0.0):
    """En Revit 2024–2026 genera SIEMPRE un DB.Toposolid nativo editable para todos los estilos."""
    if not HAS_REVIT or doc is None:
        return None
    grid = payload.get('terrain')
    if not isinstance(grid, dict) or not grid.get('elevs'):
        return None

    shape = str(cfg.get('shape', 'square'))
    colors = cfg.get('colors') or {}
    st = style_for(cfg)
    coloring = str(cfg.get('terrain_coloring') or st.get('terrain_coloring') or 'solid')
    ramp = cfg.get('terrain_ramp') or st.get('terrain_ramp') or []
    sat_b64 = payload.get('satellite_jpg') or ''

    x_min = float(grid.get('x_min', -100.0))
    x_max = float(grid.get('x_max', 100.0))
    y_min = float(grid.get('y_min', -100.0))
    y_max = float(grid.get('y_max', 100.0))

    if coloring == 'satellite' and len(sat_b64) > 200:
        mat = ensure_satellite_material(doc, sat_b64, x_max - x_min, y_max - y_min, site_id=site_id)
    else:
        mat = ensure_material(doc, 'VA_Atlas_Terreno', colors.get('terrain', '#E2E6DC'), 1.0)

    # En Revit 2024–2026 SIEMPRE construir Toposolid nativo editable (sin importar el preset visual)
    if has_toposolid(doc):
        topo = _build_native_toposolid(doc, grid, shape, cfg, mat, site_id, z_shift_m=z_shift_m, water_polys=(payload.get('water') or []))
        if topo is not None:
            return topo

    return _build_directshape_terrain(doc, grid, shape, cfg, mat, coloring, ramp, site_id, z_shift_m=z_shift_m)


def build_contours(doc, payload, cfg, site_id, z_shift_m=0.0):
    """Construye curvas de nivel vectoriales solo en Revit 2022–2023 (Toposolid 2024+ ya genera curvas nativas)."""
    if not HAS_REVIT or doc is None:
        return 0
    if has_toposolid(doc):
        return 0

    contours = payload.get('contours')
    if not isinstance(contours, list) or not contours:
        return 0

    curves = []
    z_offset = 0.04
    for c in contours:
        pts_raw = c.get('pts') or []
        if len(pts_raw) < 2:
            continue
        z = float(c.get('z', 0.0)) + z_offset + z_shift_m
        prev = None
        for p in pts_raw:
            cur = make_xyz(p[0], p[1], z)
            if prev is not None and prev.DistanceTo(cur) > 0.02:
                try:
                    curves.append(DB.Line.CreateBound(prev, cur))
                except Exception:
                    pass
            prev = cur

    if not curves:
        return 0

    ds = DB.DirectShape.CreateElement(doc, category_id(DB.BuiltInCategory.OST_Topography))
    ds.Name = 'Atlas_Curvas'
    ds.SetShape(to_net_list(curves, DB.GeometryObject))
    tag_atlas_element(ds, site_id, 'contours', {'count': len(contours)})
    return len(contours)
