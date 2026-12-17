# -*- coding: utf-8 -*-
"""Constructor de edificios de contexto en sólidos B-Rep limpios (OST_GenericModel) sin líneas triangulares."""
from __future__ import division

from atlas.compat import (
    HAS_REVIT, DB, m_to_ft, category_id, to_net_list, build_curve_loop_from_2d
)
from atlas.config import style_extras, tag_atlas_element
from atlas.materials import ensure_material


def build(doc, payload, cfg, site_id, z_shift_m=0.0):
    """Construye los edificios de contexto como sólidos B-Rep extruidos (sin aristas triangulares)."""
    if not HAS_REVIT or doc is None:
        return 0
    buildings = payload.get('buildings')
    if not isinstance(buildings, list) or not buildings:
        return 0

    colors = cfg.get('colors') or {}
    opacity = max(0.2, min(1.0, float(cfg.get('building_opacity', 1.0))))
    skirt_m = max(float(cfg.get('building_skirt_m', 2.5)), 0.5)
    default_h = max(float(cfg.get('building_default_h', 6.0)), 3.0)

    mat_walls = ensure_material(doc, 'VA_Atlas_Edificios', colors.get('buildings', '#F1F5F9'), opacity, True)
    solid_opts = DB.SolidOptions(mat_walls.Id, DB.ElementId.InvalidElementId)

    batch_size = 60
    built_count = 0

    for b_start in range(0, len(buildings), batch_size):
        chunk = buildings[b_start:b_start + batch_size]
        solids = []

        for b in chunk:
            ring = b.get('pts') or []
            if len(ring) < 3:
                continue
            z_min = float(b.get('z_min', 0.0)) + z_shift_m
            h_m = float(b.get('height_m', 0.0))
            if h_m < 1.5:
                h_m = default_h

            z_bot = z_min - skirt_m
            total_h = h_m + skirt_m
            if total_h < 0.5:
                continue

            loop = build_curve_loop_from_2d(ring, z_m=z_bot, ccw=True)
            if loop is None:
                continue
            try:
                solid = DB.GeometryCreationUtilities.CreateExtrusionGeometry(
                    to_net_list([loop], DB.CurveLoop),
                    DB.XYZ.BasisZ,
                    m_to_ft(total_h),
                    solid_opts
                )
                if solid is not None and solid.Volume > 0.01:
                    solids.append(solid)
                    built_count += 1
            except Exception:
                continue

        if not solids:
            continue

        ds = DB.DirectShape.CreateElement(doc, category_id(DB.BuiltInCategory.OST_GenericModel))
        ds.Name = 'Atlas_Edificios_%02d' % ((b_start // batch_size) + 1)
        ds.SetShape(to_net_list(solids, DB.GeometryObject))
        tag_atlas_element(ds, site_id, 'buildings', {'count': len(solids)})

    return built_count
