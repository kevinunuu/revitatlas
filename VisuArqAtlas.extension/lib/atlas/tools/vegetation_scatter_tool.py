# -*- coding: utf-8 -*-
"""Herramienta Plantación Vegetal v1.1 para Revit: siembra por superficie, área o recorrido lineal con familias .rfa o 8 especies Atlas."""
from __future__ import division

import math
import random

from atlas.compat import (
    HAS_REVIT, DB, ft_to_m, m_to_ft, make_xyz, to_net_list, get_active_3d_view
)
from atlas.config import load_config, tag_atlas_element
from atlas.builders.vegetation_builder import (
    SPECIES_CATALOG, species_catalog_list, ensure_species_type, place_tree_instance
)
from atlas.revit_bridge import find_active_site_id, get_level_element_by_z

_STATE = {
    'mode': 'selected_surface',
    'target_points': [],
    'target_polylines': [],
    'target_area_poly': [],
    'preview_items': [],
    'last_planted_ids': []
}


def default_veg_config():
    return {
        'mode': 'selected_surface',
        'distribution': 'organic',
        'density_per_100m2': 4.0,
        'min_spacing_m': 3.0,
        'linear_spacing_m': 6.0,
        'linear_offset_m': 0.0,
        'linear_both_sides': False,
        'scale_min': 0.85,
        'scale_max': 1.25,
        'seed': 42,
        'template': 'regional',
        'use_custom_family': False,
        'custom_family_id': None,
        'species_weights': {'broadleaf': 1.0, 'jacaranda': 0.5, 'pindo': 0.5}
    }


def list_planting_families(doc):
    """Lista las familias .rfa de categoría OST_Planting cargadas en el proyecto (interoperable con Arkup)."""
    if not HAS_REVIT or doc is None:
        return []
    out = []
    col = DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_Planting).OfClass(DB.FamilySymbol)
    for sym in col:
        try:
            fam_name = sym.Family.Name if sym.Family is not None else ''
            sym_name = DB.Element.Name.__get__(sym)
            label = '%s : %s' % (fam_name, sym_name) if fam_name else sym_name
            out.append({'id': sym.Id.ToString(), 'name': label})
        except Exception:
            continue
    out.sort(key=lambda x: x['name'])
    return out


def init_payload(doc):
    from atlas import EXTENSION_VERSION
    comps = list_planting_families(doc)
    return {
        'ok': True,
        'version': EXTENSION_VERSION,
        'species_catalog': species_catalog_list(),
        'components': comps,
        'custom_components': comps,
        'default_config': default_veg_config(),
        'can_undo': len(_STATE['last_planted_ids']) > 0
    }


def _make_raycaster(doc):
    if not HAS_REVIT or doc is None:
        return None
    view3d = get_active_3d_view(doc)
    if view3d is None:
        return None
    try:
        cats = to_net_list([
            DB.BuiltInCategory.OST_Topography,
            DB.BuiltInCategory.OST_Floors,
            DB.BuiltInCategory.OST_Site
        ], DB.BuiltInCategory)
        flt = DB.ElementMulticategoryFilter(cats)
        return DB.ReferenceIntersector(flt, DB.FindReferenceTarget.Face, view3d)
    except Exception:
        return None


def _project_z_raycast(intersector, x_m, y_m, fallback_z_m=0.0):
    if intersector is None:
        return fallback_z_m
    try:
        origin = make_xyz(x_m, y_m, 250.0)
        res = intersector.FindNearest(origin, DB.XYZ(0.0, 0.0, -1.0))
        if res is not None:
            pt = res.GetReference().GlobalPoint
            return ft_to_m(pt.Z)
    except Exception:
        pass
    return fallback_z_m


def _sample_organic_in_bbox(xmin, xmax, ymin, ymax, count, min_spacing, seed, filter_fn=None):
    rng = random.Random(int(seed or 42))
    cell = max(min_spacing, 0.5)
    grid = {}
    pts = []
    max_tries = max(count * 18, 200)
    for _ in range(max_tries):
        if len(pts) >= count:
            break
        x = rng.uniform(xmin, xmax)
        y = rng.uniform(ymin, ymax)
        if filter_fn is not None and not filter_fn(x, y):
            continue
        gx, gy = int(math.floor(x / cell)), int(math.floor(y / cell))
        ok = True
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for ox, oy in grid.get((gx + dx, gy + dy), ()):
                    if math.hypot(x - ox, y - oy) < min_spacing:
                        ok = False
                        break
                if not ok:
                    break
            if not ok:
                break
        if ok:
            grid.setdefault((gx, gy), []).append((x, y))
            pts.append((x, y))
    return pts


def _sample_linear(polylines, spacing_m, offset_m=0.0, both_sides=False):
    spacing = max(float(spacing_m), 0.5)
    out = []
    for pl in polylines:
        if len(pl) < 2:
            continue
        acc = 0.0
        next_d = 0.0
        for i in range(len(pl) - 1):
            x0, y0, z0 = pl[i]
            x1, y1, z1 = pl[i + 1]
            dx, dy = x1 - x0, y1 - y0
            seg = math.hypot(dx, dy)
            if seg < 0.05:
                continue
            nx, ny = -dy / seg, dx / seg
            while next_d <= acc + seg:
                t = (next_d - acc) / seg
                px = x0 + dx * t
                py = y0 + dy * t
                pz = z0 + (z1 - z0) * t
                sides = [offset_m, -offset_m] if (both_sides and abs(offset_m) > 0.05) else [offset_m]
                for s_off in sides:
                    out.append((px + nx * s_off, py + ny * s_off, pz))
                next_d += spacing
            acc += seg
    return out


def capture_selection(uidoc, payload):
    """Captura selección actual en Revit (superficies o líneas/aristas) para sembrar vegetación."""
    if not HAS_REVIT or uidoc is None or uidoc.Document is None:
        return {'ok': False, 'message': u'No hay documento activo.'}
    doc = uidoc.Document
    mode = (payload or {}).get('mode', 'selected_surface')
    sel_ids = list(uidoc.Selection.GetElementIds())
    if not sel_ids:
        return {
            'ok': False,
            'message': u'Seleccioná primero en Revit un terreno/suelo (modo superficie) o líneas de modelo (modo lineal).'
        }

    _STATE['mode'] = mode
    _STATE['target_polylines'] = []
    _STATE['target_area_poly'] = []

    if mode == 'linear':
        pls = []
        for eid in sel_ids:
            el = doc.GetElement(eid)
            crv = getattr(el, 'GeometryCurve', None)
            if crv is not None:
                tess = crv.Tessellate()
                pl = [(ft_to_m(p.X), ft_to_m(p.Y), ft_to_m(p.Z)) for p in tess]
                if len(pl) >= 2:
                    pls.append(pl)
        if not pls:
            return {'ok': False, 'message': u'No se encontraron curvas/líneas en la selección.'}
        _STATE['target_polylines'] = pls
        return {
            'ok': True,
            'mode': 'linear',
            'count': len(pls),
            'message': u'Capturadas %d líneas de recorrido para plantación.' % len(pls)
        }

    # Superficie / Área: calcular bounding box conjunto en metros
    xmin, ymin, xmax, ymax, z_avg = 1e9, 1e9, -1e9, -1e9, 0.0
    n_bb = 0
    for eid in sel_ids:
        el = doc.GetElement(eid)
        if el is None:
            continue
        bb = el.get_BoundingBox(None)
        if bb is None:
            continue
        xmin = min(xmin, ft_to_m(bb.Min.X))
        ymin = min(ymin, ft_to_m(bb.Min.Y))
        xmax = max(xmax, ft_to_m(bb.Max.X))
        ymax = max(ymax, ft_to_m(bb.Max.Y))
        z_avg += ft_to_m(bb.Max.Z)
        n_bb += 1

    if n_bb == 0 or xmax <= xmin or ymax <= ymin:
        return {'ok': False, 'message': u'Los elementos seleccionados no tienen un área válida.'}

    z_avg /= float(n_bb)
    _STATE['target_area_poly'] = [
        (xmin, ymin, z_avg), (xmax, ymin, z_avg), (xmax, ymax, z_avg), (xmin, ymax, z_avg)
    ]
    area_m2 = (xmax - xmin) * (ymax - ymin)
    return {
        'ok': True,
        'mode': mode,
        'area_m2': round(area_m2, 1),
        'message': u'Área capturada: %.1f m². Configurá densidad/especies y pulsá Plantar.' % area_m2
    }


def _build_samples(doc, cfg):
    mode = _STATE.get('mode', 'selected_surface')
    seed = int(cfg.get('seed', 42))
    rng = random.Random(seed)
    weights_map = cfg.get('species_weights') or {'broadleaf': 1.0}
    species_pool = [(k, max(0.0, float(v))) for k, v in weights_map.items() if float(v) > 0.0 and k in SPECIES_CATALOG]
    if not species_pool:
        species_pool = [('broadleaf', 1.0)]
    total_w = sum(w for _, w in species_pool)

    def _pick_species():
        r = rng.uniform(0.0, total_w)
        acc = 0.0
        for sp, w in species_pool:
            acc += w
            if r <= acc:
                return sp
        return species_pool[-1][0]

    raw_pts = []
    if mode == 'linear' and _STATE['target_polylines']:
        raw_pts = _sample_linear(
            _STATE['target_polylines'],
            cfg.get('linear_spacing_m', 6.0),
            cfg.get('linear_offset_m', 0.0),
            bool(cfg.get('linear_both_sides', False))
        )
    elif _STATE['target_area_poly']:
        xs = [p[0] for p in _STATE['target_area_poly']]
        ys = [p[1] for p in _STATE['target_area_poly']]
        z_fb = _STATE['target_area_poly'][0][2]
        xmin, xmax, ymin, ymax = min(xs), max(xs), min(ys), max(ys)
        area_m2 = max((xmax - xmin) * (ymax - ymin), 1.0)
        dens = max(0.2, float(cfg.get('density_per_100m2', 4.0)))
        target_n = max(1, min(600, int(round((area_m2 / 100.0) * dens))))
        min_sp = max(0.5, float(cfg.get('min_spacing_m', 3.0)))

        raycaster = _make_raycaster(doc)
        if cfg.get('distribution') == 'grid':
            step = max(min_sp, math.sqrt(area_m2 / float(target_n)))
            x = xmin + step * 0.5
            while x <= xmax:
                y = ymin + step * 0.5
                while y <= ymax:
                    z = _project_z_raycast(raycaster, x, y, z_fb)
                    raw_pts.append((x, y, z))
                    y += step
                x += step
        else:
            xy_pts = _sample_organic_in_bbox(xmin, xmax, ymin, ymax, target_n, min_sp, seed)
            for x, y in xy_pts:
                z = _project_z_raycast(raycaster, x, y, z_fb)
                raw_pts.append((x, y, z))

    smin = max(0.3, float(cfg.get('scale_min', 0.85)))
    smax = max(smin, float(cfg.get('scale_max', 1.25)))
    items = []
    for x, y, z in raw_pts:
        sp = _pick_species()
        base_h = float(SPECIES_CATALOG[sp]['base_h'])
        h = base_h * rng.uniform(smin, smax)
        rot = rng.uniform(0.0, 2.0 * math.pi)
        items.append({'x': x, 'y': y, 'z': z, 'species': sp, 'h': h, 'rot': rot})
    return items


def update_preview(doc, cfg):
    items = _build_samples(doc, cfg or default_veg_config())
    _STATE['preview_items'] = items
    return {
        'ok': True,
        'count': len(items),
        'message': u'Vista previa calculada: %d ejemplares listos para plantar.' % len(items)
    }


def plant(doc, cfg):
    """Planta los ejemplares en Revit usando las 8 especies Atlas o una Familia .rfa de OST_Planting."""
    if not HAS_REVIT or doc is None:
        return {'ok': False, 'message': u'No hay documento activo.'}
    cfg = cfg or default_veg_config()
    items = _STATE['preview_items'] or _build_samples(doc, cfg)
    if not items:
        return {'ok': False, 'message': u'Capturá primero una superficie o recorrido antes de plantar.'}

    atlas_cfg = load_config(doc)
    site_id = find_active_site_id(doc) or 'veg_manual'
    template = str(cfg.get('template', 'regional'))
    canopy_hex = (atlas_cfg.get('colors') or {}).get('trees', '#3F6F4E')

    custom_sym = None
    if cfg.get('use_custom_family') and cfg.get('custom_family_id'):
        for sym in DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_Planting).OfClass(DB.FamilySymbol):
            if sym.Id.ToString() == str(cfg.get('custom_family_id')):
                custom_sym = sym
                if not custom_sym.IsActive:
                    custom_sym.Activate()
                    doc.Regenerate()
                break

    type_cache = {}
    created_ids = []
    lvl = get_level_element_by_z(doc, 0.0)

    for it in items:
        try:
            if custom_sym is not None:
                pt = make_xyz(it['x'], it['y'], it['z'])
                inst = doc.Create.NewFamilyInstance(pt, custom_sym, lvl, DB.Structure.StructuralType.NonStructural)
                axis = DB.Line.CreateBound(pt, pt.Add(DB.XYZ.BasisZ))
                DB.ElementTransformUtils.RotateElement(doc, inst.Id, axis, float(it['rot']))
                tag_atlas_element(inst, site_id, 'veg_scatter', {'custom': True})
                created_ids.append(inst.Id)
            else:
                sp = it['species']
                if sp not in type_cache:
                    type_cache[sp] = ensure_species_type(doc, sp, template, canopy_hex, atlas_cfg)
                ds = place_tree_instance(
                    doc, type_cache[sp], it['x'], it['y'], it['z'], it['h'], sp, it['rot'], site_id, role='veg_scatter'
                )
                created_ids.append(ds.Id)
        except Exception:
            continue

    _STATE['last_planted_ids'] = created_ids
    _STATE['preview_items'] = []
    return {
        'ok': True,
        'planted': len(created_ids),
        'can_undo': len(created_ids) > 0,
        'message': u'Se plantaron %d ejemplares en Revit.' % len(created_ids)
    }


def undo_last(doc):
    if not HAS_REVIT or doc is None:
        return {'ok': False, 'message': u'No hay documento activo.'}
    ids = _STATE.get('last_planted_ids') or []
    if not ids:
        return {'ok': False, 'message': u'No hay una plantación reciente para deshacer.'}
    valid_ids = [eid for eid in ids if doc.GetElement(eid) is not None]
    if valid_ids:
        doc.Delete(to_net_list(valid_ids, DB.ElementId))
    _STATE['last_planted_ids'] = []
    return {
        'ok': True,
        'removed': len(valid_ids),
        'can_undo': False,
        'message': u'Última plantación deshecha (%d ejemplares eliminados).' % len(valid_ids)
    }
