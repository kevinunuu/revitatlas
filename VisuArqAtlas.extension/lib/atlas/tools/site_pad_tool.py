# -*- coding: utf-8 -*-
"""Herramienta Explanar y Limpiar Lote: detecta lote seleccionado, limpia árboles/edificios Atlas y crea plataforma nivelada."""
from __future__ import division

import math

from atlas.compat import (
    HAS_REVIT, DB, ft_to_m, m_to_ft, category_id, to_net_list,
    build_curve_loop_from_2d
)
from atlas.config import style_extras, tag_atlas_element
from atlas.materials import ensure_material
from atlas.revit_bridge import collect_atlas_elements, find_active_site_id


def point_in_poly_2d(x, y, poly):
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        denom = (yj - yi) if abs(yj - yi) > 1e-9 else 1e-9
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / denom + xi):
            inside = not inside
        j = i
    return inside


def expand_polygon_2d(poly, margin_m):
    if not poly or margin_m <= 0.01:
        return list(poly)
    n = float(len(poly))
    cx = sum(p[0] for p in poly) / n
    cy = sum(p[1] for p in poly) / n
    out = []
    for px, py in poly:
        dx, dy = px - cx, py - cy
        d = math.hypot(dx, dy)
        if d > 0.01:
            out.append((px + (dx / d) * margin_m, py + (dy / d) * margin_m))
        else:
            out.append((px, py))
    return out


def _extract_polygon_from_selection(uidoc):
    """Extrae un polígono 2D en metros desde Floor, FilledRegion, PropertyLine o ModelCurves seleccionadas."""
    doc = uidoc.Document
    sel_ids = list(uidoc.Selection.GetElementIds())
    if not sel_ids:
        return None

    # 1) Intentar Floor o FilledRegion (tienen contorno cerrado directo)
    for eid in sel_ids:
        el = doc.GetElement(eid)
        if el is None:
            continue
        if isinstance(el, DB.FilledRegion):
            loops = el.GetBoundaries()
            if loops and loops.Count > 0:
                pts = []
                for crv in loops[0]:
                    p = crv.GetEndPoint(0)
                    pts.append((ft_to_m(p.X), ft_to_m(p.Y)))
                if len(pts) >= 3:
                    return pts
        if isinstance(el, DB.Floor):
            opt = DB.Options()
            geom = el.get_Geometry(opt)
            if geom is not None:
                for gobj in geom:
                    if isinstance(gobj, DB.Solid) and gobj.Faces.Size > 0:
                        for face in gobj.Faces:
                            if isinstance(face, DB.PlanarFace) and face.FaceNormal.Z > 0.7:
                                edges = face.GetEdgesAsCurveLoops()
                                if edges and edges.Count > 0:
                                    pts = []
                                    for crv in edges[0]:
                                        p = crv.GetEndPoint(0)
                                        pts.append((ft_to_m(p.X), ft_to_m(p.Y)))
                                    if len(pts) >= 3:
                                        return pts

    # 2) Intentar curvas seleccionadas (ModelCurve / DetailCurve / PropertyLine)
    segs = []
    for eid in sel_ids:
        el = doc.GetElement(eid)
        if el is None:
            continue
        crv = getattr(el, 'GeometryCurve', None)
        if crv is not None:
            p0, p1 = crv.GetEndPoint(0), crv.GetEndPoint(1)
            segs.append(((ft_to_m(p0.X), ft_to_m(p0.Y)), (ft_to_m(p1.X), ft_to_m(p1.Y))))

    if len(segs) >= 3:
        chain = [segs[0][0], segs[0][1]]
        used = set([0])
        for _ in range(len(segs)):
            last = chain[-1]
            found_idx = -1
            next_pt = None
            for idx, (a, b) in enumerate(segs):
                if idx in used:
                    continue
                if math.hypot(a[0] - last[0], a[1] - last[1]) < 0.2:
                    found_idx, next_pt = idx, b
                    break
                if math.hypot(b[0] - last[0], b[1] - last[1]) < 0.2:
                    found_idx, next_pt = idx, a
                    break
            if found_idx < 0:
                break
            used.add(found_idx)
            chain.append(next_pt)
        if len(chain) >= 4:
            if math.hypot(chain[0][0] - chain[-1][0], chain[0][1] - chain[-1][1]) < 0.3:
                chain.pop()
            if len(chain) >= 3:
                return chain

    return None


def apply_to_selection(uidoc, cfg):
    """Limpia árboles de Atlas dentro del lote seleccionado y crea una plataforma nivelada."""
    if not HAS_REVIT or uidoc is None or uidoc.Document is None:
        return {'ok': False, 'message': u'No hay un documento activo en Revit.'}
    doc = uidoc.Document
    poly_m = _extract_polygon_from_selection(uidoc)
    if not poly_m or len(poly_m) < 3:
        return {
            'ok': False,
            'message': u'Seleccioná primero el polígono de tu lote (una Región Rellenada, un Suelo o un contorno cerrado de Líneas de Modelo).'
        }

    pad_z_m = float(cfg.get('pad_z_m', 0.0))
    depth_m = max(float(cfg.get('pad_depth_m', 4.0)), 0.5)
    margin_m = max(float(cfg.get('pad_margin_m', 1.0)), 0.0)
    clean_poly = expand_polygon_2d(poly_m, margin_m) if margin_m > 0.05 else poly_m
    site_id = find_active_site_id(doc) or 'default'

    # Eliminar árboles y explanación previa dentro del polígono
    to_delete = []
    removed_trees = 0
    for elem, _, role in collect_atlas_elements(doc, site_id=site_id):
        if role == 'site_pad':
            to_delete.append(elem.Id)
        elif role in ('trees', 'veg_scatter'):
            bb = elem.get_BoundingBox(None)
            if bb is not None:
                cx = ft_to_m(0.5 * (bb.Min.X + bb.Max.X))
                cy = ft_to_m(0.5 * (bb.Min.Y + bb.Max.Y))
                if point_in_poly_2d(cx, cy, clean_poly):
                    to_delete.append(elem.Id)
                    removed_trees += 1

    if to_delete:
        doc.Delete(to_net_list(to_delete, DB.ElementId))

    ex = style_extras(cfg)
    mat_pad = ensure_material(doc, 'VA_Atlas_Explanacion', ex.get('pad', '#E2E8F0'), 1.0, True)
    loop = build_curve_loop_from_2d(poly_m, z_m=pad_z_m - depth_m, ccw=True)
    if loop is None:
        return {'ok': False, 'message': u'El contorno seleccionado no forma un polígono válido.'}

    opts = DB.SolidOptions(mat_pad.Id, DB.ElementId.InvalidElementId)
    solid = DB.GeometryCreationUtilities.CreateExtrusionGeometry(
        to_net_list([loop], DB.CurveLoop),
        DB.XYZ.BasisZ,
        m_to_ft(depth_m),
        opts
    )
    ds = DB.DirectShape.CreateElement(doc, category_id(DB.BuiltInCategory.OST_Site))
    ds.Name = 'Atlas_Explanacion_Lote'
    ds.SetShape(to_net_list([solid], DB.GeometryObject))
    tag_atlas_element(ds, site_id, 'site_pad', {'z_m': round(pad_z_m, 2)})

    return {
        'ok': True,
        'message': u'Lote explanado a %.2f m. Árboles despejados: %d.' % (pad_z_m, removed_trees)
    }
