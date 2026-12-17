# -*- coding: utf-8 -*-
"""Aplicador de estilos en vivo (21 presets): actualiza materiales, ToposolidType y ambiente de vista 3D sin reconstruir geometría."""
from __future__ import division

import re

from atlas.compat import HAS_REVIT, DB, get_active_3d_view, get_element_name
from atlas.config import (
    style_for, style_extras, hex_to_rgb, scale_hex, sample_ramp,
    load_env_backup, save_env_backup
)
from atlas.materials import ensure_material, ensure_satellite_material, make_revit_color
from atlas.revit_bridge import collect_atlas_elements


def _update_toposolid_type_material(tt, mat_id):
    if tt is None or mat_id is None or mat_id == DB.ElementId.InvalidElementId:
        return
    try:
        cs = tt.GetCompoundStructure()
        if cs is not None and cs.LayerCount > 0:
            for idx in range(cs.LayerCount):
                cs.SetMaterialId(idx, mat_id)
            tt.SetCompoundStructure(cs)
    except Exception:
        pass


def _apply_materials(doc, cfg, sat_b64=None, site_id='default'):
    colors = cfg.get('colors') or {}
    ex = style_extras(cfg)
    st = style_for(cfg)
    opacity = max(0.2, min(1.0, float(cfg.get('building_opacity', 1.0))))

    ensure_material(doc, 'VA_Atlas_Edificios', colors.get('buildings', '#F1F5F9'), opacity)
    ensure_material(doc, 'VA_Atlas_Edificios_Techo', ex.get('roofs', colors.get('buildings', '#F1F5F9')), opacity)
    ensure_material(doc, 'VA_Atlas_Calles', colors.get('roads', '#4B5563'), 1.0)
    ensure_material(doc, 'VA_Atlas_CallesTierra', ex.get('dirt', '#9C7E63'), 1.0)
    ensure_material(doc, 'VA_Atlas_Veredas', colors.get('sidewalks', '#CBD5E1'), 1.0)
    ensure_material(doc, 'VA_Atlas_Camineros', colors.get('footpaths', colors.get('sidewalks', '#D6D3CD')), 1.0)
    ensure_material(doc, 'VA_Atlas_Cantero', ex.get('median', colors.get('green_areas', '#6E9F63')), 1.0)
    ensure_material(doc, 'VA_Atlas_Senal_Blanca', ex.get('markings', '#F8FAFC'), 1.0)
    ensure_material(doc, 'VA_Atlas_AreasVerdes', colors.get('green_areas', '#6E9F63'), 1.0)
    ensure_material(doc, 'VA_Atlas_Agua', colors.get('water', '#60A5FA'), ex.get('water_alpha', 0.85))
    ensure_material(doc, 'VA_Atlas_Puente_Hormigon', ex.get('bridge_concrete', '#CBD5E1'), 1.0)
    ensure_material(doc, 'VA_Atlas_Puente_Baranda', ex.get('bridge_rail', '#8892A0'), 1.0)
    ensure_material(doc, 'VA_Atlas_Curvas', colors.get('contours', '#334155'), 1.0)
    ensure_material(doc, 'VA_Atlas_Zocalo', ex.get('zocalo', colors.get('terrain', '#CBD5E1')), 1.0)
    ensure_material(doc, 'VA_Atlas_Explanacion', ex.get('pad', '#E2E8F0'), 1.0)
    ter_mat = ensure_material(doc, 'VA_Atlas_Terreno', colors.get('terrain', '#D6DDD2'), 1.0)

    # Recolorear rampas hipsométricas, estratos y vegetación existentes en el proyecto
    ramp = cfg.get('terrain_ramp') or st.get('terrain_ramp') or []
    hex_bot = colors.get('terrain', '#D6DDD2')
    hex_top = colors.get('terrain_top', hex_bot)

    canopy_hex = colors.get('trees', '#3F6F4E')
    shades = ex.get('tree_shades') or [0.84, 0.94, 1.04, 1.14]
    trunk_hex = ex.get('trunk', '#6B4F3A')

    for m in DB.FilteredElementCollector(doc).OfClass(DB.Material):
        nm = get_element_name(m)
        me = re.match(r'^VA_Atlas_Elev_(\d+)$', nm)
        if me:
            band = max(0, min(11, int(me.group(1))))
            hx = sample_ramp(ramp, band / 11.0, hex_bot, hex_top)
            ensure_material(doc, nm, hx, 1.0)
            continue
        ms = re.match(r'^VA_Atlas_Estrato_(\d+)$', nm)
        if ms:
            idx = int(ms.group(1))
            t = min(1.0, idx / 12.0)
            hx = sample_ramp(ramp, t, hex_bot, hex_top)
            ensure_material(doc, nm, hx, 1.0)
            continue
        mv = re.match(r'^VA_Atlas_(?:Copa|Maq)_(\d)', nm)
        if mv:
            idx = max(0, min(3, int(mv.group(1))))
            hx = scale_hex(canopy_hex, shades[idx])
            ensure_material(doc, nm, hx, 1.0)
            continue
        if nm.startswith('VA_Atlas_Tronco_'):
            ensure_material(doc, nm, trunk_hex, 1.0)

    target_ter_mat = ter_mat
    if cfg.get('terrain_coloring') == 'satellite' and sat_b64 and len(sat_b64) > 200:
        import math as _m
        _r = float(cfg.get('radius_m', 250.0))
        if str(cfg.get('shape', 'square')) == 'rectangle':
            _ratio = max(1.0, float(cfg.get('rect_ratio', 1.6)))
            _w_m = 2.0 * _r * _m.sqrt(_ratio)
            _h_m = 2.0 * _r / _m.sqrt(_ratio)
        else:
            _w_m = 2.0 * _r
            _h_m = 2.0 * _r
        sat_mat = ensure_satellite_material(doc, sat_b64, _w_m, _h_m, site_id=site_id)
        if sat_mat is not None:
            target_ter_mat = sat_mat


    # Sincronizar materiales en los FloorType nativos de Atlas (calles, veredas, camineros, áreas verdes, agua)
    try:
        fl_map = {
            'VA_Atlas_Floor_Calles': ensure_material(doc, 'VA_Atlas_Calles', colors.get('roads', '#4B5563'), 1.0),
            'VA_Atlas_Floor_Tierra': ensure_material(doc, 'VA_Atlas_CallesTierra', ex.get('dirt', '#9C7E63'), 1.0),
            'VA_Atlas_Floor_Veredas': ensure_material(doc, 'VA_Atlas_Veredas', colors.get('sidewalks', '#CBD5E1'), 1.0),
            'VA_Atlas_Floor_Camineros': ensure_material(doc, 'VA_Atlas_Camineros', colors.get('footpaths', colors.get('sidewalks', '#D6D3CD')), 1.0),
            'VA_Atlas_Floor_AreasVerdes': ensure_material(doc, 'VA_Atlas_AreasVerdes', colors.get('green_areas', '#6E9F63'), 1.0),
            'VA_Atlas_Floor_Agua': ensure_material(doc, 'VA_Atlas_Agua', colors.get('water', '#60A5FA'), ex.get('water_alpha', 0.88)),
            'VA_Atlas_Floor_Arroyo': ensure_material(doc, 'VA_Atlas_Agua', colors.get('water', '#60A5FA'), ex.get('water_alpha', 0.88)),
        }
        for ft in DB.FilteredElementCollector(doc).OfClass(DB.FloorType):
            fnm = get_element_name(ft)
            fmat = fl_map.get(fnm)
            if fmat is not None:
                _update_toposolid_type_material(ft, fmat.Id)
    except Exception:
        pass

    # Sincronizar el material en TODOS los ToposolidType de Atlas (todas las capas)
    try:
        if hasattr(DB, 'ToposolidType') and target_ter_mat is not None:
            updated_ids = set()
            topo_surf_map = {
                'VA_Atlas_Topo_Calles': ensure_material(doc, 'VA_Atlas_Calles', colors.get('roads', '#4B5563'), 1.0),
                'VA_Atlas_Topo_Tierra': ensure_material(doc, 'VA_Atlas_CallesTierra', ex.get('dirt', '#9C7E63'), 1.0),
                'VA_Atlas_Topo_Veredas': ensure_material(doc, 'VA_Atlas_Veredas', colors.get('sidewalks', '#CBD5E1'), 1.0),
                'VA_Atlas_Topo_Camineros': ensure_material(doc, 'VA_Atlas_Camineros', colors.get('footpaths', '#C28E62'), 1.0),
                'VA_Atlas_Topo_AreasVerdes': ensure_material(doc, 'VA_Atlas_AreasVerdes', colors.get('green_areas', '#6E9F63'), 1.0),
            }
            for tt in DB.FilteredElementCollector(doc).OfClass(DB.ToposolidType):
                tnm = get_element_name(tt)
                if tnm.startswith('VA_Atlas_Toposolid_'):
                    _update_toposolid_type_material(tt, target_ter_mat.Id)
                    updated_ids.add(tt.Id.ToString())
                elif tnm in topo_surf_map:
                    _update_toposolid_type_material(tt, topo_surf_map[tnm].Id)
                    updated_ids.add(tt.Id.ToString())
            for elem, _, _ in collect_atlas_elements(doc, role='terrain'):
                if hasattr(DB, 'Toposolid') and isinstance(elem, DB.Toposolid):
                    tid = elem.GetTypeId()
                    if tid is not None and tid.ToString() not in updated_ids:
                        tt = doc.GetElement(tid)
                        _update_toposolid_type_material(tt, target_ter_mat.Id)
            # Sincronizar material de instancia en subdivisiones nativas de Toposolid (roads, sidewalks, footpaths, green_areas)
            role_mat_map = {
                'roads': topo_surf_map['VA_Atlas_Topo_Calles'],
                'roads_dirt': topo_surf_map['VA_Atlas_Topo_Tierra'],
                'sidewalks': topo_surf_map['VA_Atlas_Topo_Veredas'],
                'footpaths': topo_surf_map['VA_Atlas_Topo_Camineros'],
                'green_areas': topo_surf_map['VA_Atlas_Topo_AreasVerdes'],
            }
            for r_key, r_mat in role_mat_map.items():
                if r_mat is None:
                    continue
                for elem, _, _ in collect_atlas_elements(doc, role=r_key):
                    if hasattr(DB, 'Toposolid') and isinstance(elem, DB.Toposolid):
                        try:
                            pm = elem.get_Parameter(DB.BuiltInParameter.TOPOSOLID_SUBDIVIDE_MATERIAL)
                            if pm is not None and not pm.IsReadOnly:
                                pm.Set(r_mat.Id)
                        except Exception:
                            pass
    except Exception:
        pass


def apply_env(doc, cfg):
    """Aplica fondo/cielo/horizonte a la vista 3D activa usando System.Byte en DB.Color."""
    if not HAS_REVIT or doc is None:
        return False
    st = style_for(cfg)
    env = st.get('env') or {}
    if not env:
        return False
    view3d = get_active_3d_view(doc)
    if view3d is None:
        return False

    try:
        if load_env_backup(doc) is None:
            cur_bg = view3d.GetBackground()
            backup = {'type': str(cur_bg.Type)}
            save_env_backup(doc, backup)

        sky_hex = env.get('sky')
        bg_hex = env.get('bg') or sky_hex
        if sky_hex:
            sr, sg, sb = hex_to_rgb(sky_hex)
            br, bg, bb = hex_to_rgb(bg_hex)
            vbg = DB.ViewDisplayBackground.CreateGradient(
                make_revit_color(sr, sg, sb),
                make_revit_color(br, bg, bb),
                make_revit_color(br, bg, bb)
            )
            view3d.SetBackground(vbg)
        return True
    except Exception:
        return False


def restore_env(doc):
    """Restaura el fondo original de la vista 3D activa."""
    if not HAS_REVIT or doc is None:
        return False
    backup = load_env_backup(doc)
    if not backup:
        return False
    view3d = get_active_3d_view(doc)
    if view3d is None:
        return False
    try:
        vbg = DB.ViewDisplayBackground.CreateGradient(
            make_revit_color(180, 210, 240),
            make_revit_color(245, 245, 245),
            make_revit_color(220, 220, 220)
        )
        view3d.SetBackground(vbg)
        save_env_backup(doc, None)
        return True
    except Exception:
        return False


def _hide_floor_interior_lines(doc):
    """Oculta las líneas interiores de triangulación (SlabShapeEditor) en calles, veredas y áreas verdes para superficies limpias."""
    if not HAS_REVIT or doc is None:
        return
    bics = []
    for attr in ('OST_FloorsInteriorEdges', 'OST_FloorsSplitLines', 'OST_ToposolidFoldingLines', 'OST_ToposolidSplitLines'):
        bic = getattr(DB.BuiltInCategory, attr, None)
        if bic is not None:
            bics.append(DB.ElementId(bic))
    if not bics:
        return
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
            vt = v.ViewType
            if vt in (DB.ViewType.ThreeD, DB.ViewType.FloorPlan, DB.ViewType.Site, DB.ViewType.CeilingPlan):
                views.append(v)
    except Exception:
        pass
    seen_ids = set()
    for v in views:
        try:
            vid = v.Id.Value if hasattr(v.Id, 'Value') else v.Id.IntegerValue
        except Exception:
            vid = id(v)
        if vid in seen_ids:
            continue
        seen_ids.add(vid)
        for cid in bics:
            try:
                if v.CanCategoryBeHidden(cid):
                    v.SetCategoryHidden(cid, True)
            except Exception:
                continue




def _hide_directshape_mesh_lines(doc, cfg, site_id=None):
    """Iguala el color de las aristas de triangulación de calles, veredas, camineros, áreas verdes y agua al color de su superficie para que sean 100% invisibles."""
    if not HAS_REVIT or doc is None:
        return
    colors = (cfg or {}).get('colors') or {}
    ex = style_extras(cfg or {})
    role_hex = {
        'roads': colors.get('roads', '#4B5563'),
        'sidewalks': colors.get('sidewalks', '#CBD5E1'),
        'footpaths': colors.get('footpaths', '#C28E62'),
        'roads_dirt': ex.get('dirt', '#9C7E63'),
        'green_areas': colors.get('green_areas', '#6E9F63'),
        'water': colors.get('water', '#60A5FA'),
        'road_outlines': '#334155',
    }
    target_elems = []
    try:
        for elem, sid, role in collect_atlas_elements(doc):
            if site_id and sid and sid != site_id:
                continue
            if role in role_hex and isinstance(elem, DB.DirectShape):
                target_elems.append((elem.Id, role_hex[role]))
    except Exception:
        return
    if not target_elems:
        return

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

    ogs_by_hex = {}
    for hx in set(h for _, h in target_elems):
        try:
            r, g, b = hex_to_rgb(hx)
            ogs = DB.OverrideGraphicSettings()
            ogs.SetProjectionLineColor(make_revit_color(r, g, b))
            ogs.SetProjectionLineWeight(1)
            ogs_by_hex[hx] = ogs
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
        for eid, hx in target_elems:
            ogs = ogs_by_hex.get(hx)
            if ogs is not None:
                try:
                    v.SetElementOverrides(eid, ogs)
                except Exception:
                    continue


def apply_style(doc, cfg, sat_b64=None, site_id='default'):
    """Punto de entrada principal de re-estilo instantáneo sin reconstruir geometría."""
    if not HAS_REVIT or doc is None:
        return {'ok': False, 'message': u'No hay documento activo.'}
    st = style_for(cfg)
    _apply_materials(doc, cfg, sat_b64=sat_b64, site_id=site_id)
    _hide_floor_interior_lines(doc)
    _hide_directshape_mesh_lines(doc, cfg, site_id=site_id)
    env_ok = False
    if cfg.get('apply_env', True) is not False:
        env_ok = apply_env(doc, cfg)
    try:
        doc.Regenerate()
    except Exception:
        pass
    return {
        'ok': True,
        'style': st.get('name', u'Personalizado'),
        'env': env_ok,
        'message': u'Estilo "%s" aplicado en vivo sobre materiales y Toposolid.' % st.get('name', u'Personalizado')
    }
