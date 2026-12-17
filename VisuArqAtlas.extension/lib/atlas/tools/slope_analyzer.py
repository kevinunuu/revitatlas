# -*- coding: utf-8 -*-
"""Analizador de pendientes en vivo: calcula distribución real sobre tierra firme (<5%, 5-15%, 15-25%, >25%) y genera 4 capas limpias sin líneas triangulares."""
from __future__ import division

import math

from atlas.compat import HAS_REVIT, DB, SQFT_TO_SQM, m_to_ft, category_id, to_net_list
from atlas.config import tag_atlas_element, hex_to_rgb
from atlas.materials import ensure_material, make_revit_color
from atlas.revit_bridge import collect_atlas_elements, find_active_site_id


SLOPE_BANDS = [
    ('flat',  'Atlas_Pendiente_0_5',   'VA_Atlas_Pend_0_5',   '#22C55E'),
    ('mod',   'Atlas_Pendiente_5_15',  'VA_Atlas_Pend_5_15',  '#EAB308'),
    ('steep', 'Atlas_Pendiente_15_25', 'VA_Atlas_Pend_15_25', '#F97316'),
    ('high',  'Atlas_Pendiente_25+',   'VA_Atlas_Pend_25+',   '#EF4444'),
]


def classify_slope_pct(nx, ny, nz):
    nz_abs = max(abs(nz), 1e-4)
    pct = (math.hypot(nx, ny) / nz_abs) * 100.0
    if pct < 5.0:
        return ('flat', pct)
    if pct < 15.0:
        return ('mod', pct)
    if pct < 25.0:
        return ('steep', pct)
    return ('high', pct)


def _extract_triangles_from_element(elem):
    tris = []
    opt = DB.Options()
    opt.DetailLevel = DB.ViewDetailLevel.Medium
    geom = elem.get_Geometry(opt)
    if geom is None:
        return tris

    def _walk(g_enum):
        for gobj in g_enum:
            if isinstance(gobj, DB.Mesh):
                for i in range(gobj.NumTriangles):
                    tri = gobj.get_Triangle(i)
                    tris.append((tri.get_Vertex(0), tri.get_Vertex(1), tri.get_Vertex(2)))
            elif isinstance(gobj, DB.Solid):
                for face in gobj.Faces:
                    # Solo caras con normal superior positiva (descarta tapa inferior plana y faldones verticales)
                    try:
                        bbox_uv = face.GetBoundingBox()
                        mid_uv = DB.UV(
                            0.5 * (bbox_uv.Min.U + bbox_uv.Max.U),
                            0.5 * (bbox_uv.Min.V + bbox_uv.Max.V)
                        )
                        fn = face.ComputeNormal(mid_uv)
                        if fn is not None and fn.Z <= 0.05:
                            continue
                    except Exception:
                        pass
                    mesh = face.Triangulate()
                    if mesh is not None:
                        for i in range(mesh.NumTriangles):
                            tri = mesh.get_Triangle(i)
                            tris.append((tri.get_Vertex(0), tri.get_Vertex(1), tri.get_Vertex(2)))
            elif isinstance(gobj, DB.GeometryInstance):
                _walk(gobj.GetInstanceGeometry())

    _walk(geom)
    return tris


def _find_solid_fill_pattern_id(doc):
    try:
        for fp in DB.FilteredElementCollector(doc).OfClass(DB.FillPatternElement):
            pat = fp.GetFillPattern()
            if pat is not None and pat.IsSolidFill:
                return fp.Id
    except Exception:
        pass
    return DB.ElementId.InvalidElementId


def _apply_clean_band_overrides(doc, elem_color_pairs):
    """Iguala el color de las aristas de cada banda de pendiente a su color de relleno para eliminar el ruido de triángulos."""
    if not elem_color_pairs:
        return
    solid_id = _find_solid_fill_pattern_id(doc)
    views = []
    try:
        if doc.ActiveView is not None and not doc.ActiveView.IsTemplate:
            views.append(doc.ActiveView)
    except Exception:
        pass
    try:
        for v in DB.FilteredElementCollector(doc).OfClass(DB.View):
            if v is None or v.IsTemplate:
                continue
            if v.ViewType in (DB.ViewType.ThreeD, DB.ViewType.FloorPlan, DB.ViewType.Site, DB.ViewType.CeilingPlan):
                views.append(v)
    except Exception:
        pass

    ogs_list = []
    for eid, hx in elem_color_pairs:
        try:
            r, g, b = hex_to_rgb(hx)
            col = make_revit_color(r, g, b)
            ogs = DB.OverrideGraphicSettings()
            ogs.SetProjectionLineColor(col)
            ogs.SetProjectionLineWeight(1)
            if solid_id != DB.ElementId.InvalidElementId:
                if hasattr(ogs, 'SetSurfaceForegroundPatternId'):
                    ogs.SetSurfaceForegroundPatternId(solid_id)
                    ogs.SetSurfaceForegroundPatternColor(col)
                elif hasattr(ogs, 'SetProjectionFillPatternId'):
                    ogs.SetProjectionFillPatternId(solid_id)
                    ogs.SetProjectionFillColor(col)
            ogs.SetSurfaceTransparency(12)
            ogs_list.append((eid, ogs))
        except Exception:
            continue

    seen_vids = set()
    for v in views:
        try:
            vid = v.Id.Value if hasattr(v.Id, 'Value') else v.Id.IntegerValue
        except Exception:
            vid = id(v)
        if vid in seen_vids:
            continue
        seen_vids.add(vid)
        for eid, ogs in ogs_list:
            try:
                v.SetElementOverrides(eid, ogs)
            except Exception:
                continue


def _get_water_surface_z_ft(doc, site_id):
    """Obtiene la cota superior del espejo de agua activo para excluir el lecho sumergido del análisis de pendientes."""
    z_max = None
    try:
        for we, _, _ in collect_atlas_elements(doc, site_id=site_id, role='water'):
            bb = we.get_BoundingBox(None)
            if bb is not None:
                if z_max is None or bb.Max.Z > z_max:
                    z_max = bb.Max.Z
    except Exception:
        pass
    return z_max


def analyze_existing(doc):
    """Analiza solo la superficie superior en tierra firme del terreno Atlas activo, calcula áreas reales y crea 4 capas limpias por rango."""
    if not HAS_REVIT or doc is None:
        return {'ok': False, 'message': u'No hay un documento activo.'}

    site_id = find_active_site_id(doc)
    if not site_id:
        return {'ok': False, 'message': u'Importá primero un entorno VisuArq: Atlas.'}

    terrains = collect_atlas_elements(doc, site_id=site_id, role='terrain')
    if not terrains:
        return {
            'ok': False,
            'message': u'El análisis de pendientes requiere un terreno Atlas activo.'
        }

    # Eliminar capas previas de pendientes si existen
    prev_overlays = collect_atlas_elements(doc, site_id=site_id, role='slope_overlay')
    if prev_overlays:
        doc.Delete(to_net_list([e.Id for e, _, _ in prev_overlays], DB.ElementId))

    mats = {}
    builders = {}
    counts = {}
    areas = {}
    for key, _, mat_name, hx in SLOPE_BANDS:
        mats[key] = ensure_material(doc, mat_name, hx, 1.0, True).Id
        b = DB.TessellatedShapeBuilder()
        b.OpenConnectedFaceSet(False)
        builders[key] = b
        counts[key] = 0
        areas[key] = 0.0

    # Excluir lecho sumergido bajo espejos de agua (el lecho está deprimido -2.50 m bajo el agua)
    water_z_ft = _get_water_surface_z_ft(doc, site_id)
    water_cutoff_ft = (water_z_ft - m_to_ft(0.35)) if water_z_ft is not None else None

    # Elevar +0.16 m sobre el terreno (por encima de áreas verdes +0.12 m, por debajo de calles +0.28 m y edificios)
    lift = DB.XYZ(0.0, 0.0, m_to_ft(0.16))
    total_area = 0.0

    for elem, _, _ in terrains:
        for p0, p1, p2 in _extract_triangles_from_element(elem):
            u = p1.Subtract(p0)
            v = p2.Subtract(p0)
            cross = u.CrossProduct(v)
            mag = cross.GetLength()
            if mag < 1e-5:
                continue
            n = cross.Divide(mag)
            # Solo caras superiores mirando hacia +Z (NUNCA la tapa inferior plana n.Z = -1 ni faldones verticales)
            if n.Z <= 0.05:
                continue
            # Excluir triángulos sumergidos bajo el agua
            if water_cutoff_ft is not None:
                z_mid = (p0.Z + p1.Z + p2.Z) / 3.0
                if z_mid < water_cutoff_ft:
                    continue

            area_m2 = (0.5 * mag) * SQFT_TO_SQM
            bucket, _ = classify_slope_pct(n.X, n.Y, n.Z)
            areas[bucket] += area_m2
            total_area += area_m2
            try:
                builders[bucket].AddFace(DB.TessellatedFace(
                    to_net_list([p0.Add(lift), p1.Add(lift), p2.Add(lift)], DB.XYZ),
                    mats[bucket]
                ))
                counts[bucket] += 1
            except Exception:
                continue

    created_pairs = []
    for key, ds_name, _, hx in SLOPE_BANDS:
        if counts[key] <= 0:
            continue
        try:
            b = builders[key]
            b.CloseConnectedFaceSet()
            b.Target = DB.TessellatedShapeBuilderTarget.AnyGeometry
            b.Fallback = DB.TessellatedShapeBuilderFallback.Mesh
            b.Build()
            objs = b.GetBuildResult().GetGeometricalObjects()
            if objs is not None and len(list(objs)) > 0:
                ds = DB.DirectShape.CreateElement(doc, category_id(DB.BuiltInCategory.OST_Topography))
                ds.Name = ds_name
                ds.SetShape(objs)
                tag_atlas_element(ds, site_id, 'slope_overlay', {'band': key, 'tris': counts[key], 'area_m2': round(areas[key], 1)})
                created_pairs.append((ds.Id, hx))
        except Exception:
            continue

    _apply_clean_band_overrides(doc, created_pairs)

    denom = total_area if total_area > 0.01 else 1.0
    pcts = {
        'flat': round(areas['flat'] / denom * 100.0, 1),
        'mod': round(areas['mod'] / denom * 100.0, 1),
        'steep': round(areas['steep'] / denom * 100.0, 1),
        'high': round(areas['high'] / denom * 100.0, 1)
    }
    ha_str = u'%.2f ha' % (total_area / 10000.0) if total_area >= 10000.0 else u'%.0f m²' % total_area
    return {
        'ok': True,
        'pcts': pcts,
        'area_m2': round(total_area, 1),
        'message': u'Pendientes (%s tierra firme): %.1f%% (<5%%) | %.1f%% (5-15%%) | %.1f%% (15-25%%) | %.1f%% (>25%%).' % (
            ha_str, pcts['flat'], pcts['mod'], pcts['steep'], pcts['high']
        )
    }
