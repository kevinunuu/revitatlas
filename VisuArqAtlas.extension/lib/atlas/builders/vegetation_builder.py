# -*- coding: utf-8 -*-
"""Constructor de vegetación 3D (8 especies del catálogo v1.1) mediante DirectShape en OST_Planting.

Construye cada ejemplar con TessellatedShapeBuilder directamente transformado (traslación, rotación Z y escala)
directamente mediante DirectShape.CreateElement (100% estable en Revit 2022–2026).
"""
from __future__ import division

import math

from atlas.compat import HAS_REVIT, DB, make_xyz, category_id, to_net_list
from atlas.config import style_extras, scale_hex, tag_atlas_element
from atlas.materials import ensure_material

SPECIES_CATALOG = {
    'broadleaf': {
        'label': u'Lapacho / Copa Ancha',
        'base_h': 7.5, 'model_h': 6.0, 'crown_r': 2.6, 'symbol_r': 2.3,
        'default_hex': '#3F8F55', 'preview_rgb': [63, 143, 85], 'sink_m': 0.18,
        'bim_cat': 'tree_broadleaf'
    },
    'jacaranda': {
        'label': u'Jacarandá / Florido',
        'base_h': 8.2, 'model_h': 6.0, 'crown_r': 2.9, 'symbol_r': 2.6,
        'default_hex': '#7C5CBF', 'preview_rgb': [124, 92, 191], 'sink_m': 0.18,
        'bim_cat': 'tree_jacaranda'
    },
    'pindo': {
        'label': u'Palmera Pindó',
        'base_h': 9.0, 'model_h': 5.8, 'crown_r': 2.3, 'symbol_r': 1.9,
        'default_hex': '#4A9C5D', 'preview_rgb': [74, 156, 93], 'sink_m': 0.18,
        'bim_cat': 'tree_pindo_palm'
    },
    'palm_low': {
        'label': u'Palmera Baja',
        'base_h': 4.0, 'model_h': 3.2, 'crown_r': 1.9, 'symbol_r': 1.6,
        'default_hex': '#5CA65A', 'preview_rgb': [92, 166, 90], 'sink_m': 0.12,
        'bim_cat': 'tree_palm_low'
    },
    'pine': {
        'label': u'Pino / Araucaria',
        'base_h': 9.5, 'model_h': 6.0, 'crown_r': 2.0, 'symbol_r': 1.7,
        'default_hex': '#2F6E49', 'preview_rgb': [47, 110, 73], 'sink_m': 0.18,
        'bim_cat': 'tree_pine'
    },
    'cypress': {
        'label': u'Ciprés Columnar',
        'base_h': 8.0, 'model_h': 6.0, 'crown_r': 1.1, 'symbol_r': 1.0,
        'default_hex': '#2E5E3E', 'preview_rgb': [46, 94, 62], 'sink_m': 0.16,
        'bim_cat': 'tree_cypress'
    },
    'bush': {
        'label': u'Arbusto Orgánico',
        'base_h': 1.5, 'model_h': 1.5, 'crown_r': 1.1, 'symbol_r': 0.9,
        'default_hex': '#4E8F52', 'preview_rgb': [78, 143, 82], 'sink_m': 0.08,
        'bim_cat': 'shrub_bush'
    },
    'grass_tuft': {
        'label': u'Gramínea / Macizo',
        'base_h': 0.85, 'model_h': 0.85, 'crown_r': 0.65, 'symbol_r': 0.55,
        'default_hex': '#78A85A', 'preview_rgb': [120, 168, 90], 'sink_m': 0.05,
        'bim_cat': 'shrub_grass'
    }
}


def species_catalog_list():
    out = []
    for sp_id in ['broadleaf', 'jacaranda', 'pindo', 'palm_low', 'pine', 'cypress', 'bush', 'grass_tuft']:
        info = dict(SPECIES_CATALOG[sp_id])
        info['id'] = sp_id
        out.append(info)
    return out


def _add_tri(builder, a, b, c, mat_id):
    if a.DistanceTo(b) < 0.004 or b.DistanceTo(c) < 0.004 or c.DistanceTo(a) < 0.004:
        return
    try:
        builder.AddFace(DB.TessellatedFace(to_net_list([a, b, c], DB.XYZ), mat_id))
    except Exception:
        pass


def _xf_xyz(lx, ly, lz, ox, oy, oz, sc, ca, sa):
    rx = (lx * ca - ly * sa) * sc + ox
    ry = (lx * sa + ly * ca) * sc + oy
    rz = lz * sc + oz
    return make_xyz(rx, ry, rz)


def _add_frustum(builder, cx, cy, z0, z1, r0, r1, segs, mat_id, ox, oy, oz, sc, ca, sa):
    bot = []
    top = []
    for i in range(segs):
        ang = 2.0 * math.pi * i / float(segs)
        c_a, s_a = math.cos(ang), math.sin(ang)
        bot.append(_xf_xyz(cx + c_a * r0, cy + s_a * r0, z0, ox, oy, oz, sc, ca, sa))
        top.append(_xf_xyz(cx + c_a * r1, cy + s_a * r1, z1, ox, oy, oz, sc, ca, sa))
    for i in range(segs):
        j = (i + 1) % segs
        _add_tri(builder, bot[i], bot[j], top[j], mat_id)
        _add_tri(builder, bot[i], top[j], top[i], mat_id)
    cb = _xf_xyz(cx, cy, z0, ox, oy, oz, sc, ca, sa)
    ct = _xf_xyz(cx, cy, z1, ox, oy, oz, sc, ca, sa)
    for i in range(segs):
        j = (i + 1) % segs
        _add_tri(builder, ct, top[i], top[j], mat_id)
        _add_tri(builder, cb, bot[j], bot[i], mat_id)


def _add_foliage_cluster(builder, cx, cy, cz, rx, rz, mat_id, ox, oy, oz, sc, ca, sa, segs=6):
    _add_frustum(builder, cx, cy, cz - rz, cz - rz * 0.2, rx * 0.45, rx, segs, mat_id, ox, oy, oz, sc, ca, sa)
    _add_frustum(builder, cx, cy, cz - rz * 0.2, cz + rz * 0.45, rx, rx * 0.85, segs, mat_id, ox, oy, oz, sc, ca, sa)
    _add_frustum(builder, cx, cy, cz + rz * 0.45, cz + rz, rx * 0.85, rx * 0.25, segs, mat_id, ox, oy, oz, sc, ca, sa)


def _ensure_foliage_materials(doc, canopy_hex, template, cfg):
    ex = style_extras(cfg)
    shades = ex.get('tree_shades') or [0.84, 0.94, 1.04, 1.14]
    prefix = 'VA_Atlas_Maq' if template == 'maqueta' else 'VA_Atlas_Copa'
    mats = []
    for i in range(4):
        name = '%s_%d_v3_%s' % (prefix, i, template)
        hx = scale_hex(canopy_hex, shades[i])
        mats.append(ensure_material(doc, name, hx, 1.0, True))
    trunk_hex = '#D1D5DB' if template == 'maqueta' else ex.get('trunk', '#6B4F3A')
    mat_trunk = ensure_material(doc, 'VA_Atlas_Tronco_%s' % template, trunk_hex, 1.0, True)
    return (mats, mat_trunk)


def ensure_species_type(doc, species, template, canopy_hex, cfg):
    """Prepara y cachea los materiales de la especie (sin crear DirectShapeType/Library)."""
    sp = species if species in SPECIES_CATALOG else 'broadleaf'
    sp_hex = canopy_hex
    if sp == 'jacaranda' and template != 'maqueta':
        sp_hex = SPECIES_CATALOG['jacaranda']['default_hex']
    mats, mat_trunk = _ensure_foliage_materials(doc, sp_hex, template, cfg)
    return {'species': sp, 'template': template, 'mats': mats, 'mat_trunk': mat_trunk}


def _build_species_geometry(species, template, mats, mat_trunk, ox, oy, oz, sc, rot_rad):
    builder = DB.TessellatedShapeBuilder()
    builder.OpenConnectedFaceSet(False)
    m0, m1, m2, m3 = mats[0].Id, mats[1].Id, mats[2].Id, mats[3].Id
    mt = mat_trunk.Id
    ca, sa = math.cos(rot_rad), math.sin(rot_rad)

    if species in ('broadleaf', 'jacaranda'):
        _add_frustum(builder, 0, 0, -0.2, 2.5, 0.24, 0.16, 6, mt, ox, oy, oz, sc, ca, sa)
        if template == 'maqueta':
            _add_frustum(builder, 0, 0, 2.0, 5.8, 2.0, 1.9, 8, m1, ox, oy, oz, sc, ca, sa)
        else:
            _add_foliage_cluster(builder, 0.0, 0.0, 4.3, 2.2, 1.7, m1, ox, oy, oz, sc, ca, sa, 6)
            _add_foliage_cluster(builder, 1.0, 0.6, 3.8, 1.4, 1.1, m2, ox, oy, oz, sc, ca, sa, 6)
            _add_foliage_cluster(builder, -0.9, -0.5, 4.1, 1.5, 1.2, m0, ox, oy, oz, sc, ca, sa, 6)
            _add_foliage_cluster(builder, -0.4, 0.9, 4.7, 1.2, 1.0, m3, ox, oy, oz, sc, ca, sa, 6)
    elif species == 'pindo':
        _add_frustum(builder, 0, 0, -0.2, 4.7, 0.18, 0.12, 6, mt, ox, oy, oz, sc, ca, sa)
        _add_frustum(builder, 0, 0, 4.4, 5.3, 0.35, 2.2, 7, m1, ox, oy, oz, sc, ca, sa)
        _add_frustum(builder, 0, 0, 5.3, 5.8, 2.2, 0.4, 7, m2, ox, oy, oz, sc, ca, sa)
    elif species == 'palm_low':
        _add_frustum(builder, 0, 0, -0.15, 1.4, 0.18, 0.14, 6, mt, ox, oy, oz, sc, ca, sa)
        _add_frustum(builder, 0, 0, 1.2, 2.6, 0.3, 1.9, 7, m1, ox, oy, oz, sc, ca, sa)
        _add_frustum(builder, 0, 0, 2.6, 3.2, 1.9, 0.35, 7, m3, ox, oy, oz, sc, ca, sa)
    elif species == 'pine':
        _add_frustum(builder, 0, 0, -0.2, 1.9, 0.20, 0.14, 6, mt, ox, oy, oz, sc, ca, sa)
        _add_frustum(builder, 0, 0, 1.5, 3.5, 1.9, 0.85, 7, m0, ox, oy, oz, sc, ca, sa)
        _add_frustum(builder, 0, 0, 3.1, 4.8, 1.4, 0.55, 7, m1, ox, oy, oz, sc, ca, sa)
        _add_frustum(builder, 0, 0, 4.4, 6.0, 0.95, 0.12, 7, m2, ox, oy, oz, sc, ca, sa)
    elif species == 'cypress':
        _add_frustum(builder, 0, 0, -0.2, 0.9, 0.14, 0.12, 6, mt, ox, oy, oz, sc, ca, sa)
        _add_frustum(builder, 0, 0, 0.7, 3.5, 0.85, 1.05, 7, m0, ox, oy, oz, sc, ca, sa)
        _add_frustum(builder, 0, 0, 3.5, 6.0, 1.05, 0.15, 7, m2, ox, oy, oz, sc, ca, sa)
    elif species == 'bush':
        _add_foliage_cluster(builder, 0.0, 0.0, 0.7, 1.0, 0.75, m1, ox, oy, oz, sc, ca, sa, 6)
        _add_foliage_cluster(builder, 0.45, 0.3, 0.55, 0.65, 0.55, m2, ox, oy, oz, sc, ca, sa, 6)
    else:  # grass_tuft
        _add_frustum(builder, 0, 0, -0.05, 0.55, 0.25, 0.65, 6, m2, ox, oy, oz, sc, ca, sa)
        _add_frustum(builder, 0, 0, 0.55, 0.85, 0.65, 0.15, 6, m3, ox, oy, oz, sc, ca, sa)

    builder.CloseConnectedFaceSet()
    builder.Target = DB.TessellatedShapeBuilderTarget.AnyGeometry
    builder.Fallback = DB.TessellatedShapeBuilderFallback.Mesh
    builder.Build()
    return builder.GetBuildResult().GetGeometricalObjects()


def place_tree_instance(doc, sp_bundle, x_m, y_m, z_m, height_m, species, rot_rad, site_id, role='trees'):
    """Crea un DirectShape OST_Planting directamente en posición, rotación y escala (100% estable en Revit 2022–2026)."""
    info = SPECIES_CATALOG.get(species) or SPECIES_CATALOG['broadleaf']
    model_h = float(info.get('model_h', 6.0))
    sink_m = float(info.get('sink_m', 0.18))
    scale = max(0.25, float(height_m) / max(model_h, 0.5))

    geom = _build_species_geometry(
        sp_bundle['species'],
        sp_bundle['template'],
        sp_bundle['mats'],
        sp_bundle['mat_trunk'],
        float(x_m),
        float(y_m),
        float(z_m) - sink_m,
        scale,
        float(rot_rad)
    )
    ds = DB.DirectShape.CreateElement(doc, category_id(DB.BuiltInCategory.OST_Planting))
    ds.SetShape(geom)
    ds.Name = 'Atlas_%s' % info['bim_cat']
    tag_atlas_element(ds, site_id, role, {'species': species, 'h': round(float(height_m), 2)})
    return ds


def build(doc, payload, cfg, site_id, z_shift_m=0.0):
    """Construye todos los árboles del sitio GIS en OST_Planting."""
    if not HAS_REVIT or doc is None:
        return 0
    trees = payload.get('trees')
    if not isinstance(trees, list) or not trees:
        return 0

    template = str(cfg.get('tree_template', 'regional'))
    colors = cfg.get('colors') or {}
    canopy_hex = colors.get('trees', '#3F6F4E')

    type_cache = {}
    placed = 0
    for idx, tr in enumerate(trees):
        x = float(tr.get('x', 0.0))
        y = float(tr.get('y', 0.0))
        z = float(tr.get('z', 0.0)) + z_shift_m
        h = max(1.2, min(24.0, float(tr.get('h', 6.0))))
        sp = str(tr.get('species') or 'broadleaf')
        if sp not in SPECIES_CATALOG:
            sp = 'broadleaf'
        if sp not in type_cache:
            type_cache[sp] = ensure_species_type(doc, sp, template, canopy_hex, cfg)
        rot_rad = ((idx * 73) % 360) * math.pi / 180.0
        try:
            place_tree_instance(doc, type_cache[sp], x, y, z, h, sp, rot_rad, site_id, role='trees')
            placed += 1
        except Exception:
            continue
    return placed
