# -*- coding: utf-8 -*-
"""Puente nativo con Revit: niveles, geolocalización, Norte Real y registro de sitios Atlas."""
from __future__ import division

import math

from atlas.compat import HAS_REVIT, DB, ft_to_m, to_net_list
from atlas.config import read_atlas_tag


def project_levels(doc):
    """Lista los niveles nativos de Revit ordenados por elevación en metros."""
    if not HAS_REVIT or doc is None:
        return [{'name': u'Nivel 1 (0.00 m)', 'z_m': 0.0}]
    lvls = []
    for lvl in DB.FilteredElementCollector(doc).OfClass(DB.Level):
        try:
            z_m = round(ft_to_m(lvl.Elevation), 3)
            lvls.append({'name': lvl.Name, 'z_m': z_m, 'id': lvl.Id})
        except Exception:
            continue
    lvls.sort(key=lambda x: x['z_m'])
    if not lvls:
        return [{'name': u'Nivel 1', 'z_m': 0.0}]
    return [{'name': x['name'], 'z_m': x['z_m']} for x in lvls]


def get_level_element_by_z(doc, target_z_m=0.0):
    """Encuentra el DB.Level más cercano a target_z_m."""
    if not HAS_REVIT or doc is None:
        return None
    best = None
    best_dist = 1e12
    for lvl in DB.FilteredElementCollector(doc).OfClass(DB.Level):
        d = abs(ft_to_m(lvl.Elevation) - float(target_z_m))
        if d < best_dist:
            best_dist = d
            best = lvl
    return best


def active_view_level_z_m(doc):
    if not HAS_REVIT or doc is None:
        return 0.0
    try:
        av = doc.ActiveView
        if av is not None and getattr(av, 'GenLevel', None) is not None:
            return round(ft_to_m(av.GenLevel.Elevation), 3)
    except Exception:
        pass
    lvls = project_levels(doc)
    return lvls[0]['z_m'] if lvls else 0.0


def status_payload(doc):
    """Estado del puente Revit (reemplaza KuboBridge.status_payload manteniendo compatibilidad con panel.html)."""
    lvls = project_levels(doc)
    return {
        'kubo_connected': True,
        'trazzo_connected': True,
        'host_app': 'Revit',
        'active_level_z_m': active_view_level_z_m(doc),
        'levels': lvls
    }


def sync_geolocation(doc, lat, lng, north_deg=0.0, place_name=''):
    """Sincroniza SiteLocation (lat, lng, zona horaria, lugar) y ángulo del Norte Real en Revit."""
    if not HAS_REVIT or doc is None:
        return False
    try:
        site_loc = doc.SiteLocation
        site_loc.Latitude = math.radians(float(lat))
        site_loc.Longitude = math.radians(float(lng))
        tz = round(float(lng) / 15.0)
        try:
            site_loc.TimeZone = float(tz)
        except Exception:
            pass
        if place_name:
            try:
                site_loc.PlaceName = place_name
            except Exception:
                pass
    except Exception:
        pass

    try:
        proj_loc = doc.ActiveProjectLocation
        pos = proj_loc.GetProjectPosition(DB.XYZ.Zero)
        new_pos = DB.ProjectPosition(
            pos.EastWest,
            pos.NorthSouth,
            pos.Elevation,
            math.radians(float(north_deg))
        )
        proj_loc.SetProjectPosition(DB.XYZ.Zero, new_pos)
    except Exception:
        pass
    return True


def collect_atlas_elements(doc, site_id=None, role=None):
    """Recolecta todos los elementos de Revit etiquetados por VisuArq: Atlas."""
    if not HAS_REVIT or doc is None:
        return []
    found = []
    # Categorías posibles usadas por Atlas
    classes = [DB.DirectShape, DB.ModelCurve, DB.FamilyInstance, DB.Floor]
    if hasattr(DB, 'Toposolid'):
        classes.append(DB.Toposolid)
    if hasattr(DB.Architecture, 'TopographySurface'):
        classes.append(DB.Architecture.TopographySurface)
    if hasattr(DB.Architecture, 'BuildingPad'):
        classes.append(DB.Architecture.BuildingPad)

    seen = set()
    for cls in classes:
        try:
            for elem in DB.FilteredElementCollector(doc).OfClass(cls).WhereElementIsNotElementType():
                eid_key = elem.Id.ToString()
                if eid_key in seen:
                    continue
                s_id, r_name, _ = read_atlas_tag(elem)
                if not s_id and not r_name:
                    continue
                if site_id is not None and s_id != site_id:
                    continue
                if role is not None and r_name != role:
                    continue
                seen.add(eid_key)
                found.append((elem, s_id, r_name))
        except Exception:
            continue
    return found


def list_site_ids(doc):
    """Lista los site_id activos presentes en el documento."""
    ids = []
    for _, s_id, _ in collect_atlas_elements(doc):
        if s_id and s_id not in ids:
            ids.append(s_id)
    return ids


def find_active_site_id(doc):
    """Devuelve el último site_id importado (o None si no hay ninguno)."""
    ids = list_site_ids(doc)
    return ids[-1] if ids else None


def remove_site_elements(doc, site_id=None):
    """Elimina todos los elementos de un sitio Atlas (o del sitio activo si site_id es None)."""
    if not HAS_REVIT or doc is None:
        return 0
    target = site_id or find_active_site_id(doc)
    if not target:
        return 0
    elems = collect_atlas_elements(doc, site_id=target)
    if not elems:
        return 0
    ids = to_net_list([e.Id for e, _, _ in elems], DB.ElementId)
    doc.Delete(ids)
    return len(elems)
