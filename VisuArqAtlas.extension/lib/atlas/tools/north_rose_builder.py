# -*- coding: utf-8 -*-
"""Generador de Rosa de los Vientos orientada al Norte Real en OST_Site."""
from __future__ import division

import math

from atlas.compat import HAS_REVIT, DB, make_xyz, category_id, to_net_list
from atlas.config import tag_atlas_element
from atlas.materials import ensure_material
from atlas.revit_bridge import collect_atlas_elements, find_active_site_id


def insert(doc, north_deg=0.0, radius_m=250.0, z_m=0.2):
    if not HAS_REVIT or doc is None:
        return {'ok': False, 'message': u'No hay un documento activo.'}

    site_id = find_active_site_id(doc) or 'default'
    prev = collect_atlas_elements(doc, site_id=site_id, role='north_rose')
    if prev:
        doc.Delete(to_net_list([e.Id for e, _, _ in prev], DB.ElementId))

    mat_dark = ensure_material(doc, 'VA_Atlas_Norte_Dark', '#111827', 1.0, True)
    mat_light = ensure_material(doc, 'VA_Atlas_Norte_Light', '#FFFFFF', 1.0, True)

    offset = max(float(radius_m) + 18.0, 25.0)
    cx, cy = -offset, -offset
    r = 8.0
    ang = -math.radians(float(north_deg))
    ca, sa = math.cos(ang), math.sin(ang)

    def _pt(lx, ly, dz=0.0):
        wx = cx + lx * ca - ly * sa
        wy = cy + lx * sa + ly * ca
        return make_xyz(wx, wy, float(z_m) + dz)

    builder = DB.TessellatedShapeBuilder()
    builder.OpenConnectedFaceSet(False)
    o = _pt(0.0, 0.0, 0.05)
    pn = _pt(0.0, r * 1.15, 0.05)
    pe = _pt(r * 0.35, -r * 0.15, 0.05)
    pw = _pt(-r * 0.35, -r * 0.15, 0.05)
    builder.AddFace(DB.TessellatedFace(to_net_list([o, pn, pe], DB.XYZ), mat_dark.Id))
    builder.AddFace(DB.TessellatedFace(to_net_list([o, pw, pn], DB.XYZ), mat_light.Id))

    # Aro exterior en segmentos
    segs = 32
    r_in = r * 0.86
    for i in range(segs):
        a0 = 2.0 * math.pi * i / float(segs)
        a1 = 2.0 * math.pi * (i + 1) / float(segs)
        p0 = _pt(math.cos(a0) * r_in, math.sin(a0) * r_in)
        p1 = _pt(math.cos(a0) * r, math.sin(a0) * r)
        p2 = _pt(math.cos(a1) * r, math.sin(a1) * r)
        p3 = _pt(math.cos(a1) * r_in, math.sin(a1) * r_in)
        builder.AddFace(DB.TessellatedFace(to_net_list([p0, p1, p2], DB.XYZ), mat_dark.Id))
        builder.AddFace(DB.TessellatedFace(to_net_list([p0, p2, p3], DB.XYZ), mat_dark.Id))

    builder.CloseConnectedFaceSet()
    builder.Target = DB.TessellatedShapeBuilderTarget.AnyGeometry
    builder.Fallback = DB.TessellatedShapeBuilderFallback.Mesh
    builder.Build()
    res = builder.GetBuildResult()

    ds = DB.DirectShape.CreateElement(doc, category_id(DB.BuiltInCategory.OST_Site))
    ds.Name = 'Atlas_Norte_Real'
    ds.SetShape(res.GetGeometricalObjects())
    tag_atlas_element(ds, site_id, 'north_rose', {'north_deg': round(float(north_deg), 1)})

    return {
        'ok': True,
        'message': u'Rosa de los vientos insertada en Revit (Norte %.1f°).' % float(north_deg)
    }
