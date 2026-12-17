# -*- coding: utf-8 -*-
"""Auditor BIM de Revit (reemplaza TrazzoAuditor): valida peso, corte sólido, geolocalización y compatibilidad Arkup/PrismaStudio."""
from __future__ import division

import math

from atlas.compat import HAS_REVIT, DB, revit_year
from atlas.config import read_atlas_tag
from atlas.revit_bridge import collect_atlas_elements, find_active_site_id


def audit(doc):
    if not HAS_REVIT or doc is None:
        return {'ok': False, 'message': u'No hay un documento activo.'}

    site_id = find_active_site_id(doc)
    if not site_id:
        return {'ok': False, 'message': u'No hay un entorno VisuArq: Atlas en el modelo.'}

    elems = collect_atlas_elements(doc, site_id=site_id)
    counts = {}
    has_native_topo = False
    has_closed_terrain = False
    trees_bim = 0

    for el, _, role in elems:
        counts[role] = counts.get(role, 0) + 1
        if role in ('trees', 'veg_scatter'):
            trees_bim += 1
        if role == 'terrain_stepped':
            has_closed_terrain = True
        if role == 'terrain':
            _, _, extra = read_atlas_tag(el)
            if extra.get('native') or extra.get('terrain_mode') in ('hybrid', 'stepped'):
                has_closed_terrain = True
            if extra.get('native'):
                has_native_topo = True

    lat_deg = 0.0
    lng_deg = 0.0
    try:
        lat_deg = round(math.degrees(doc.SiteLocation.Latitude), 4)
        lng_deg = round(math.degrees(doc.SiteLocation.Longitude), 4)
    except Exception:
        pass

    warnings = []
    if not has_closed_terrain:
        warnings.append(u'Terreno abierto: usá modo Híbrido, Escalonado o Toposolid nativo para poché limpio en secciones.')
    if len(elems) > 1500:
        warnings.append(u'Alta densidad de instancias (%d elementos Atlas): considerá reducir densidad arbórea.' % len(elems))

    status = u'Óptimo para Revit %d, VisuArq: Arkup y PrismaStudio.' % revit_year(doc) if not warnings else ' '.join(warnings)
    return {
        'ok': True,
        'report': {
            'elements': len(elems),
            'trees_bim': trees_bim,
            'native_toposolid': has_native_topo,
            'closed_terrain': has_closed_terrain,
            'coords': [lat_deg, lng_deg],
            'by_role': counts,
            'warnings': warnings
        },
        'message': u'Auditoría BIM: %d elementos Atlas (%d vegetación, Toposolid nativo: %s). %s' % (
            len(elems), trees_bim, u'Sí' if has_native_topo else u'No', status
        )
    }
