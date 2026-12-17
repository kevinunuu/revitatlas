# -*- coding: utf-8 -*-
"""Gestión de materiales nativos de Revit (Sombreado, Colores Coherentes, Realista y textura satelital)."""
from __future__ import division

import base64
import os
import tempfile
import time

from atlas.compat import HAS_REVIT, DB, m_to_ft, get_element_name
from atlas.config import hex_to_rgb

_SOLID_PATTERN_CACHE = {}
_BASE_APPEARANCE_CACHE = {}

_COLOR_PROP_CANDIDATES = (
    'generic_diffuse',
    'surface_albedo',
    'wallpaint_color',
    'ceramic_color',
    'concrete_color',
    'masonry_color',
    'plasticvinyl_color',
    'wood_tint_color',
    'metal_color',
)


def make_revit_color(r, g, b):
    """Construye DB.Color compatible con IronPython 2.7 / .NET 4.8 y .NET 8 (System.Byte)."""
    ri = max(0, min(255, int(r)))
    gi = max(0, min(255, int(g)))
    bi = max(0, min(255, int(b)))
    try:
        from System import Byte
        return DB.Color(Byte(ri), Byte(gi), Byte(bi))
    except Exception:
        return DB.Color(ri, gi, bi)


def _find_solid_fill_pattern_id(doc):
    key = id(doc)
    if key in _SOLID_PATTERN_CACHE:
        return _SOLID_PATTERN_CACHE[key]
    for fp in DB.FilteredElementCollector(doc).OfClass(DB.FillPatternElement):
        pat = fp.GetFillPattern()
        if pat is not None and pat.IsSolidFill:
            _SOLID_PATTERN_CACHE[key] = fp.Id
            return fp.Id
    return DB.ElementId.InvalidElementId


def _has_generic_diffuse(aa):
    try:
        asset = aa.GetRenderingAsset()
        if asset is not None and asset.FindByName('generic_diffuse') is not None:
            return True
    except Exception:
        pass
    return False


def _find_base_appearance_asset(doc):
    """Busca un AppearanceAssetElement con esquema Generic ('generic_diffuse') para garantizar color RGB en Realista."""
    key = id(doc)
    if key in _BASE_APPEARANCE_CACHE:
        aa = doc.GetElement(_BASE_APPEARANCE_CACHE[key])
        if aa is not None:
            return aa

    # 1. Buscar en el documento un AppearanceAsset que realmente tenga generic_diffuse
    first_any = None
    for aa in DB.FilteredElementCollector(doc).OfClass(DB.AppearanceAssetElement):
        if first_any is None:
            first_any = aa
        if _has_generic_diffuse(aa):
            _BASE_APPEARANCE_CACHE[key] = aa.Id
            return aa

    # 2. Si ninguno en el documento es Generic, crear uno desde la librería integrada de Revit
    try:
        lib_assets = doc.Application.GetAssets(DB.Visual.AssetType.Appearance)
        for a in lib_assets:
            if a.FindByName('generic_diffuse') is not None:
                created = DB.AppearanceAssetElement.Create(doc, 'VA_Atlas_Base_Generic', a)
                if created is not None:
                    _BASE_APPEARANCE_CACHE[key] = created.Id
                    return created
    except Exception:
        pass

    if first_any is not None:
        _BASE_APPEARANCE_CACHE[key] = first_any.Id
    return first_any


def _set_appearance_color(doc, mat, asset_name, color, alpha=1.0):
    """Sincroniza el AppearanceAssetElement (vista Realista / Enscape) con el color RGB exacto."""
    try:
        base_asset = _find_base_appearance_asset(doc)
        if base_asset is None:
            return
        target = None
        if mat.AppearanceAssetId is not None and mat.AppearanceAssetId != DB.ElementId.InvalidElementId:
            cur = doc.GetElement(mat.AppearanceAssetId)
            if cur is not None and get_element_name(cur) == asset_name and _has_generic_diffuse(cur):
                target = cur
        if target is None:
            for aa in DB.FilteredElementCollector(doc).OfClass(DB.AppearanceAssetElement):
                if get_element_name(aa) == asset_name:
                    target = aa
                    break
        if target is None:
            target = base_asset.Duplicate(asset_name)

        with DB.Visual.AppearanceAssetEditScope(doc) as scope:
            editable = scope.Start(target.Id)
            color_set = False
            for pname in _COLOR_PROP_CANDIDATES:
                prop = editable.FindByName(pname)
                if prop is not None:
                    try:
                        prop.RemoveConnectedAsset()
                    except Exception:
                        pass
                    try:
                        prop.SetValueAsColor(color)
                        color_set = True
                        break
                    except Exception:
                        pass
            if not color_set:
                # Fallback: buscar cualquier propiedad DoubleArray4d de color
                try:
                    for idx in range(editable.Size):
                        p = editable.Get(idx)
                        if p is not None and hasattr(p, 'SetValueAsColor'):
                            p.SetValueAsColor(color)
                            break
                except Exception:
                    pass
            transp = editable.FindByName('generic_transparency')
            if transp is not None:
                try:
                    transp.Value = max(0.0, min(0.95, 1.0 - float(alpha)))
                except Exception:
                    pass
            scope.Commit(True)

        mat.AppearanceAssetId = target.Id
    except Exception:
        pass


def find_material_by_name(doc, name):
    if not HAS_REVIT or doc is None:
        return None
    for m in DB.FilteredElementCollector(doc).OfClass(DB.Material):
        if get_element_name(m) == name:
            return m
    return None


def ensure_material(doc, name, hex_str, alpha=1.0, use_solid_surface=False):
    """Crea o actualiza un material Revit con color exacto en Sombreado, Colores Coherentes y Realista."""
    if not HAS_REVIT or doc is None:
        return None
    mat = find_material_by_name(doc, name)
    if mat is None:
        mat_id = DB.Material.Create(doc, name)
        mat = doc.GetElement(mat_id)
    r, g, b = hex_to_rgb(hex_str)
    color = make_revit_color(r, g, b)
    mat.Color = color
    transp = int(round((1.0 - max(0.05, min(1.0, float(alpha)))) * 100.0))
    mat.Transparency = max(0, min(95, transp))
    mat.UseRenderAppearanceForShading = False

    # Limpiar patrones de superficie que aplanan el sombreado 3D y aplicar relleno sólido en corte
    try:
        solid_id = _find_solid_fill_pattern_id(doc)
        inv = DB.ElementId.InvalidElementId
        mat.SurfaceForegroundPatternId = inv
        mat.SurfaceBackgroundPatternId = inv
        if solid_id != inv:
            mat.CutForegroundPatternId = solid_id
            mat.CutForegroundPatternColor = color
    except Exception:
        pass

    # Sincronizar AppearanceAsset para modo Realista y motores de render (Enscape / Twinmotion)
    _set_appearance_color(doc, mat, 'VA_Asset_' + name, color, alpha=alpha)
    return mat


def save_satellite_jpg_to_disk(sat_b64, site_id='default'):
    """Decodifica el data-URI/base64 satelital y lo guarda en %TEMP% para Revit."""
    if not sat_b64:
        return None
    data = sat_b64
    if 'base64,' in data:
        data = data.split('base64,', 1)[1]
    try:
        raw = base64.b64decode(data)
    except Exception:
        return None
    if not raw or len(raw) < 500:
        return None
    folder = os.path.join(tempfile.gettempdir(), 'visuarq_atlas_textures')
    if not os.path.exists(folder):
        try:
            os.makedirs(folder)
        except Exception:
            folder = tempfile.gettempdir()
    fname = 'va_atlas_sat_%s_%d.jpg' % (site_id, int(time.time()) % 100000)
    path = os.path.join(folder, fname)
    with open(path, 'wb') as f:
        f.write(raw)
    return path


def ensure_satellite_material(doc, sat_b64, width_m, height_m, site_id='default'):
    """Crea un material Revit con mapa satelital en AppearanceAssetElement a escala real."""
    if not HAS_REVIT or doc is None:
        return None
    img_path = save_satellite_jpg_to_disk(sat_b64, site_id=site_id)
    if not img_path or not os.path.exists(img_path):
        return None

    mat_name = 'VA_Atlas_Satelite_%s' % site_id
    mat = ensure_material(doc, mat_name, '#C8D3BC', alpha=1.0, use_solid_surface=False)
    if mat is None:
        return None

    try:
        base_asset = _find_base_appearance_asset(doc)
        if base_asset is None:
            return mat

        asset_name = 'VA_Atlas_SatAsset_%s' % site_id
        target_asset = None
        for aa in DB.FilteredElementCollector(doc).OfClass(DB.AppearanceAssetElement):
            if get_element_name(aa) == asset_name:
                target_asset = aa
                break
        if target_asset is None:
            target_asset = base_asset.Duplicate(asset_name)

        with DB.Visual.AppearanceAssetEditScope(doc) as scope:
            editable = scope.Start(target_asset.Id)
            diffuse = editable.FindByName('generic_diffuse')
            if diffuse is not None:
                connected = diffuse.GetSingleConnectedAsset()
                if connected is None:
                    diffuse.AddConnectedAsset('UnifiedBitmap')
                    connected = diffuse.GetSingleConnectedAsset()
                if connected is not None:
                    bmp = connected.FindByName('unifiedbitmap_Bitmap')
                    if bmp is not None:
                        bmp.Value = img_path
                    def _set_dist_prop(prop, meters_val):
                        if prop is None:
                            return
                        ft_val = m_to_ft(meters_val)
                        try:
                            if hasattr(prop, 'GetUnitTypeId'):
                                prop.Value = DB.UnitUtils.ConvertFromInternalUnits(ft_val, prop.GetUnitTypeId())
                                return
                        except Exception:
                            pass
                        try:
                            prop.Value = ft_val * 12.0
                        except Exception:
                            pass

                    w_m = max(float(width_m), 1.0)
                    h_m = max(float(height_m), 1.0)
                    _set_dist_prop(connected.FindByName('texture_RealWorldScaleX'), w_m)
                    _set_dist_prop(connected.FindByName('texture_RealWorldScaleY'), h_m)
                    _set_dist_prop(connected.FindByName('texture_RealWorldOffsetX'), -0.5 * w_m)
                    _set_dist_prop(connected.FindByName('texture_RealWorldOffsetY'), -0.5 * h_m)
                    for rname in ('texture_URepeat', 'texture_VRepeat'):
                        try:
                            rp = connected.FindByName(rname)
                            if rp is not None:
                                rp.Value = False
                        except Exception:
                            pass
            scope.Commit(True)

        mat.AppearanceAssetId = target_asset.Id
        mat.UseRenderAppearanceForShading = False
    except Exception:
        pass
    return mat
