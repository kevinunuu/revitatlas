# -*- coding: utf-8 -*-
"""Capa de compatibilidad para Autodesk Revit 2022–2026 (IronPython 2.7.12 / .NET 4.8 y .NET 8)."""
from __future__ import division

import math

try:
    import clr
    from Autodesk.Revit import DB
    from System.Collections.Generic import List
    HAS_REVIT = True
except Exception:
    DB = None
    List = None
    HAS_REVIT = False

M_TO_FT = 1.0 / 0.3048
FT_TO_M = 0.3048
SQFT_TO_SQM = 0.09290304


def m_to_ft(meters):
    return float(meters) * M_TO_FT


def ft_to_m(feet):
    return float(feet) * FT_TO_M


def revit_year(doc_or_app):
    """Devuelve el año entero de Revit (2022..2026) o 0 si no está disponible."""
    try:
        app = getattr(doc_or_app, 'Application', doc_or_app)
        return int(getattr(app, 'VersionNumber', 0))
    except Exception:
        return 0


def has_toposolid(doc_or_app=None):
    """True en Revit 2024–2026 donde existe DB.Toposolid."""
    if not HAS_REVIT:
        return False
    if doc_or_app is not None and revit_year(doc_or_app) >= 2024:
        return hasattr(DB, 'Toposolid')
    return hasattr(DB, 'Toposolid')


def elem_id_int(eid):
    """Compatible con Revit 2022–2023 (.IntegerValue) y 2024–2026 (.Value)."""
    if eid is None:
        return -1
    if hasattr(eid, 'Value'):
        return int(eid.Value)
    if hasattr(eid, 'IntegerValue'):
        return int(eid.IntegerValue)
    try:
        return int(eid)
    except Exception:
        return -1


def make_element_id(int_val):
    if not HAS_REVIT:
        return int_val
    try:
        from System import Int64
        return DB.ElementId(Int64(int_val))
    except Exception:
        return DB.ElementId(int(int_val))


def category_id(bic):
    if not HAS_REVIT:
        return bic
    return DB.ElementId(bic)


def to_net_list(py_iterable, item_type=None):
    """Convierte una secuencia Python en System.Collections.Generic.List<T>."""
    if not HAS_REVIT:
        return list(py_iterable)
    if item_type is None:
        return list(py_iterable)
    net_list = List[item_type]()
    for item in py_iterable:
        net_list.Add(item)
    return net_list


def make_xyz(x_m, y_m, z_m=0.0):
    """Crea un DB.XYZ desde coordenadas en metros."""
    return DB.XYZ(m_to_ft(x_m), m_to_ft(y_m), m_to_ft(z_m))


def make_xyz_ft(x_ft, y_ft, z_ft=0.0):
    return DB.XYZ(float(x_ft), float(y_ft), float(z_ft))


def add_slab_shape_point(editor, xyz):
    """Revit 2024–2026 usa AddPoint; Revit 2022–2023 usa DrawPoint."""
    if hasattr(editor, 'AddPoint'):
        return editor.AddPoint(xyz)
    return editor.DrawPoint(xyz)


def clean_ring_2d(pts, min_dist_m=0.05):
    """Limpia vértices duplicados consecutivos o cerrados en un anillo 2D [[x, y], ...]."""
    if not pts:
        return []
    out = []
    for p in pts:
        x = float(p[0])
        y = float(p[1])
        if not out or math.hypot(x - out[-1][0], y - out[-1][1]) > min_dist_m:
            out.append((x, y))
    if len(out) > 1 and math.hypot(out[0][0] - out[-1][0], out[0][1] - out[-1][1]) <= min_dist_m:
        out.pop()
    return out


def polygon_signed_area_2d(pts):
    """Área con signo (>0 CCW, <0 CW) de un polígono 2D."""
    n = len(pts)
    if n < 3:
        return 0.0
    area = 0.0
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        area += (x0 * y1 - x1 * y0)
    return 0.5 * area


def build_curve_loop_from_2d(pts_m, z_m=0.0, ccw=True, min_seg_m=0.01):
    """Construye un DB.CurveLoop cerrado en el plano Z desde puntos 2D en metros."""
    cleaned = clean_ring_2d(pts_m, min_dist_m=min_seg_m)
    if len(cleaned) < 3:
        return None
    area = polygon_signed_area_2d(cleaned)
    if abs(area) < 1e-4:
        return None
    if ccw and area < 0.0:
        cleaned = list(reversed(cleaned))
    elif (not ccw) and area > 0.0:
        cleaned = list(reversed(cleaned))

    z_ft = m_to_ft(z_m)
    loop = DB.CurveLoop()
    n = len(cleaned)
    for i in range(n):
        p0 = cleaned[i]
        p1 = cleaned[(i + 1) % n]
        a = DB.XYZ(m_to_ft(p0[0]), m_to_ft(p0[1]), z_ft)
        b = DB.XYZ(m_to_ft(p1[0]), m_to_ft(p1[1]), z_ft)
        if a.DistanceTo(b) < 0.003:
            continue
        loop.Append(DB.Line.CreateBound(a, b))
    if loop.NumberOfCurves() < 3:
        return None
    return loop


def get_active_3d_view(doc):
    """Devuelve la vista 3D activa o la primera vista 3D no plantilla del proyecto."""
    if not HAS_REVIT or doc is None:
        return None
    av = getattr(doc, 'ActiveView', None)
    if av is not None and isinstance(av, DB.View3D) and not av.IsTemplate:
        return av
    col = DB.FilteredElementCollector(doc).OfClass(DB.View3D)
    for v in col:
        if not v.IsTemplate and not v.IsPerspective:
            return v
    for v in DB.FilteredElementCollector(doc).OfClass(DB.View3D):
        if not v.IsTemplate:
            return v
    return None


def get_element_name(elem):
    """Obtiene el nombre seguro de cualquier Element o ElementType (ToposolidType, FamilySymbol, etc.) en IronPython."""
    if elem is None:
        return ''
    if HAS_REVIT:
        try:
            return DB.Element.Name.GetValue(elem) or ''
        except Exception:
            pass
        try:
            return DB.Element.Name.__get__(elem) or ''
        except Exception:
            pass
        try:
            p = elem.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
            if p is not None:
                val = p.AsString()
                if val:
                    return val
        except Exception:
            pass
    try:
        return getattr(elem, 'Name', '') or ''
    except Exception:
        return ''
