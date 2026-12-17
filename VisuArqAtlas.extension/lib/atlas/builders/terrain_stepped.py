# -*- coding: utf-8 -*-
"""Constructor de terreno escalonado por estratos sólidos con huecos (modo Maqueta Física)."""
from __future__ import division

import math

from atlas.compat import (
    HAS_REVIT, DB, m_to_ft, category_id, to_net_list, build_curve_loop_from_2d
)
from atlas.config import style_for, sample_ramp, tag_atlas_element
from atlas.materials import ensure_material


def _build_base_outline(x_min, x_max, y_min, y_max, shape):
    if shape == 'circle':
        cx = 0.5 * (x_min + x_max)
        cy = 0.5 * (y_min + y_max)
        rx = 0.5 * (x_max - x_min)
        ry = 0.5 * (y_max - y_min)
        segs = 48
        return [
            (cx + math.cos(2.0 * math.pi * i / segs) * rx,
             cy + math.sin(2.0 * math.pi * i / segs) * ry)
            for i in range(segs)
        ]
    return [(x_min, y_min), (x_max, y_min), (x_max, y_max), (x_min, y_max)]


def _extrude_loops(loops, height_m, mat_id):
    if not loops or height_m <= 0.01:
        return None
    opts = DB.SolidOptions(mat_id, DB.ElementId.InvalidElementId)
    try:
        return DB.GeometryCreationUtilities.CreateExtrusionGeometry(
            to_net_list(loops, DB.CurveLoop),
            DB.XYZ.BasisZ,
            m_to_ft(height_m),
            opts
        )
    except Exception:
        return None


def build(doc, payload, cfg, site_id, z_shift_m=0.0):
    """Construye el zócalo base y cada estrato escalonado como DirectShape (OST_Topography)."""
    if not HAS_REVIT or doc is None:
        return 0
    stepped = payload.get('stepped_layers')
    grid = payload.get('terrain')
    if not isinstance(stepped, list) or not stepped or not isinstance(grid, dict):
        return 0

    x_min = float(grid.get('x_min', -100.0))
    x_max = float(grid.get('x_max', 100.0))
    y_min = float(grid.get('y_min', -100.0))
    y_max = float(grid.get('y_max', 100.0))
    z_min = float(grid.get('z_min', 0.0))
    shape = str(cfg.get('shape', 'square'))
    step_m = max(float(cfg.get('contour_step_m', 1.0)), 0.25)
    plinth_m = max(float(cfg.get('plinth_m', 3.0)), 0.5)
    colors = cfg.get('colors') or {}
    st = style_for(cfg)
    ramp = cfg.get('terrain_ramp') or st.get('terrain_ramp') or []
    hex_bot = colors.get('terrain', '#E5E7EB')
    hex_top = colors.get('terrain_top', hex_bot)

    created = 0

    # 1. Zócalo base sólido
    first_z = float(stepped[0].get('z', z_min))
    base_z = z_min - plinth_m
    base_thick = max(first_z - base_z, plinth_m)
    if base_thick > 0.05:
        mat_base = ensure_material(doc, 'VA_Atlas_Estrato_00', sample_ramp(ramp, 0.0, hex_bot, hex_top), 1.0, True)
        loop = build_curve_loop_from_2d(_build_base_outline(x_min, x_max, y_min, y_max, shape), z_m=base_z + z_shift_m, ccw=True)
        if loop is not None:
            solid = _extrude_loops([loop], base_thick, mat_base.Id)
            if solid is not None:
                ds = DB.DirectShape.CreateElement(doc, category_id(DB.BuiltInCategory.OST_Topography))
                ds.Name = 'Estrato_00_Zocalo'
                ds.SetShape(to_net_list([solid], DB.GeometryObject))
                tag_atlas_element(ds, site_id, 'terrain_stepped', {'index': 0})
                created += 1

    # 2. Estratos escalonados por cota (con soporte de huecos)
    total = max(len(stepped) - 1, 1)
    for idx, layer_data in enumerate(stepped):
        rings = layer_data.get('rings') or []
        if not rings:
            continue
        z_bottom = float(layer_data.get('z', 0.0)) + z_shift_m
        t = float(idx) / float(total)
        mat_name = 'VA_Atlas_Estrato_%02d' % (idx + 1)
        mat = ensure_material(doc, mat_name, sample_ramp(ramp, t, hex_bot, hex_top), 1.0, True)

        outers = []
        holes = []
        for r_obj in rings:
            if isinstance(r_obj, dict):
                pts = r_obj.get('pts') or []
                is_hole = bool(r_obj.get('hole'))
            elif isinstance(r_obj, list):
                pts = r_obj
                is_hole = False
            else:
                continue
            loop = build_curve_loop_from_2d(pts, z_m=z_bottom, ccw=(not is_hole), min_seg_m=0.10)
            if loop is None:
                continue
            if is_hole:
                holes.append(loop)
            else:
                outers.append(loop)

        if not outers:
            continue

        solids = []
        # Intento 1: extrusión combinada con huecos
        s_all = _extrude_loops(outers + holes, step_m, mat.Id)
        if s_all is not None:
            solids.append(s_all)
        else:
            # Fallback resiliente: extruir cada anillo exterior individualmente
            for oloop in outers:
                s_one = _extrude_loops([oloop], step_m, mat.Id)
                if s_one is not None:
                    solids.append(s_one)

        if solids:
            ds = DB.DirectShape.CreateElement(doc, category_id(DB.BuiltInCategory.OST_Topography))
            ds.Name = 'Estrato_%02d_%.1fm' % (idx + 1, z_bottom)
            ds.SetShape(to_net_list(solids, DB.GeometryObject))
            tag_atlas_element(ds, site_id, 'terrain_stepped', {'index': idx + 1, 'z': round(z_bottom, 2)})
            created += 1

    return created
