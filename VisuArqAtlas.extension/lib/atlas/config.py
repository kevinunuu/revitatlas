# -*- coding: utf-8 -*-
"""Configuración, 21 presets en 5 categorías, persistencia en ExtensibleStorage y caché en disco."""
from __future__ import division

import codecs
import copy
import json
import os
import tempfile

from atlas import SCHEMA_GUID, SCHEMA_NAME
from atlas.compat import HAS_REVIT, DB

DEFAULT_CONFIG = {
    'lat': -27.3306,
    'lng': -55.8667,
    'place_name': u'Encarnación, Paraguay',
    'shape': 'square',
    'radius_m': 250,
    'rect_ratio': 1.60,
    'rect_angle_deg': 0.0,
    'north_deg': 0.0,
    'sync_geo': True,
    'align_kubo_z': True,
    'replace_existing': False,
    'target_level_z_m': 0.0,
    'layers': {
        'terrain': True,
        'contours': True,
        'satellite': False,
        'buildings': True,
        'overture': True,
        'roads': True,
        'sidewalks': True,
        'water': True,
        'green_areas': True,
        'trees': True,
        'chm_canopy': True
    },
    'overture_url': 'https://overturemaps-tiles-us-west-2-beta.s3.amazonaws.com/2025-02-19/buildings.pmtiles',
    'terrain_mode': 'smooth',
    'terrain_coloring': 'solid',
    'terrain_ramp': [],
    'grid_res': 36,
    'contour_step_m': 1.0,
    'contour_labels': False,
    'contour_labels_msnm': False,
    'plinth_m': 3.0,
    'z_exaggeration': 1.0,
    'smooth_passes': 1,
    'step_clean_edges': True,
    'building_default_h': 6.0,
    'building_skirt_m': 2.5,
    'building_opacity': 1.0,
    'roof_shapes': True,
    'tree_template': 'regional',
    'tree_density': 0.60,
    'pad_z_m': 0.0,
    'pad_margin_m': 1.0,
    'pad_depth_m': 4.0,
    'preset': 'natural',
    'style_base': 'natural',
    'apply_env': True,
    'colors': {
        'terrain': '#5E8B57',
        'terrain_top': '#78A66E',
        'contours': '#334155',
        'buildings': '#FFFFFF',
        'roads': '#4B5563',
        'sidewalks': '#CBD5E1',
        'footpaths': '#C28E62',
        'water': '#60A5FA',
        'green_areas': '#6E9F63',
        'trees': '#2F6F3E'
    }
}

STYLE_GROUPS = [
    {'id': 'foto', 'title': u'Fotográficos'},
    {'id': 'arte', 'title': u'Ilustración y Artísticos'},
    {'id': 'natural', 'title': u'Cartografía Natural'},
    {'id': 'maqueta', 'title': u'Maquetas Físicas'},
    {'id': 'tecnico', 'title': u'Técnico'}
]


def _mk_preset(name, cat, desc, terrain, c, ex=None, env=None):
    if terrain == 'satellite':
        coloring = 'satellite'
    elif terrain == 'slope':
        coloring = 'slope'
    elif isinstance(terrain, list):
        coloring = 'elevation'
    else:
        coloring = 'solid'
    ramp = list(terrain) if isinstance(terrain, list) else []
    return {
        'name': name,
        'category': cat,
        'desc': desc,
        'terrain_coloring': coloring,
        'terrain_ramp': ramp,
        'satellite': (coloring == 'satellite'),
        'building_opacity': 1.0,
        'colors': {
            'terrain': c[0], 'terrain_top': c[1], 'contours': c[2], 'buildings': c[3],
            'roads': c[4], 'sidewalks': c[5], 'footpaths': c[6], 'water': c[7],
            'green_areas': c[8], 'trees': c[9]
        },
        'extras': ex or {},
        'env': env or {}
    }


PRESETS = {
    # FOTOGRÁFICOS
    'satelital': _mk_preset(
        u'Satelital Fotorrealista', 'foto',
        u'Textura satelital real con volúmenes claros y agua translúcida.',
        'satellite',
        ['#94A88B', '#DCE4D3', '#F8FAFC', '#F1F5F9', '#475569', '#D8DEE6', '#CFC8BC', '#2F73B5', '#5E8F54', '#3F7A4E'],
        {'roofs': '#E2E6EC', 'markings': '#F8FAFC', 'bridge_concrete': '#CBD5E1', 'bridge_rail': '#8892A0',
         'water_alpha': 0.80, 'zocalo': '#7A8570', 'trunk': '#6B4F3A'},
        {'sky': '#BBD6F0', 'bg': '#E6EDF5'}
    ),
    'sat_blanco': _mk_preset(
        u'Satelital · Volúmenes Blancos', 'foto',
        u'Satélite apagado bajo masas blancas puras, estilo lámina de proyecto.',
        'satellite',
        ['#94A88B', '#DCE4D3', '#FFFFFF', '#FFFFFF', '#3A4250', '#E5E7EB', '#CBD0D8', '#4A8FC4', '#6FA066', '#4F8A58'],
        {'roofs': '#F5F7FA', 'markings': '#F8FAFC', 'bridge_concrete': '#E5E7EB', 'bridge_rail': '#6B7480',
         'water_alpha': 0.76, 'zocalo': '#6D7566', 'trunk': '#7A6048'},
        {'sky': '#CFE3F5', 'bg': '#EEF4FA'}
    ),
    # ILUSTRACIÓN Y ARTÍSTICOS
    'acuarela': _mk_preset(
        u'Acuarela Suave', 'arte',
        u'Pasteles translúcidos sobre papel cálido, edificios crema y techos terracota.',
        ['#CFE0C3', '#E3E8C2', '#F0E4BE', '#EBCFB0'],
        ['#CFE0C3', '#EBCFB0', '#B8A58F', '#FBF3E6', '#B9B5C4', '#EFE9DD', '#E5DCCB', '#9CC9E3', '#BBD9A8', '#8DBA85'],
        {'roofs': '#EFC9B8', 'markings': '#FFFFFF', 'bridge_concrete': '#E8E1D4', 'bridge_rail': '#C98E7B',
         'water_alpha': 0.78, 'zocalo': '#C9B79C', 'trunk': '#9C7F68', 'tree_shades': [0.90, 0.97, 1.04, 1.10]},
        {'sky': '#F6EFE2', 'bg': '#FBF6EC'}
    ),
    'blueprint': _mk_preset(
        u'Cianotipo Blueprint', 'arte',
        u'Plano azul de ingeniería: todo en tonos cian y blanco, con perfiles marcados.',
        ['#0F3A78', '#1752A3', '#2268C4', '#3B82E6'],
        ['#0F3A78', '#3B82E6', '#7FB0FF', '#E6F0FF', '#0B2E66', '#2B63B8', '#2F6FCB', '#071F4A', '#1C5BB0', '#9CC3FF'],
        {'roofs': '#BBD4FF', 'markings': '#BBD4FF', 'bridge_concrete': '#8DB6F2', 'bridge_rail': '#E6F0FF',
         'water_alpha': 0.90, 'zocalo': '#0A2D63', 'trunk': '#6FA0E8', 'tree_shades': [0.78, 0.92, 1.05, 1.20]},
        {'sky': '#0B2B63', 'bg': '#0B2B63', 'profiles': True, 'profile_w': 2}
    ),
    'tinta_papel': _mk_preset(
        u'Tinta y Papel', 'arte',
        u'Dibujo de líneas sobre papel: masas blancas y perfiles de tinta.',
        'solid',
        ['#F4F1EA', '#F4F1EA', '#8A8478', '#FFFFFF', '#E3DFD6', '#F9F7F2', '#F1EEE6', '#DDE9F0', '#EAEFE0', '#E9EDE4'],
        {'roofs': '#FFFFFF', 'markings': '#FFFFFF', 'bridge_concrete': '#F2EFE8', 'bridge_rail': '#B5AFA3',
         'water_alpha': 0.90, 'zocalo': '#E4DFD3', 'trunk': '#BDB6A8', 'tree_shades': [0.90, 0.95, 1.00, 1.05]},
        {'sky': '#FFFFFF', 'bg': '#FFFFFF', 'profiles': True, 'profile_w': 2}
    ),
    'atardecer': _mk_preset(
        u'Atardecer Cálido', 'arte',
        u'Luz dorada y terracotas cálidos sobre terreno ámbar y agua cobriza.',
        ['#C9966E', '#DBA97B', '#E9BE8E', '#F3D6AE'],
        ['#C9966E', '#F3D6AE', '#7C4D33', '#FBF0DF', '#6E5855', '#DFC6AD', '#D4B79B', '#7B8FA6', '#8C9B63', '#6D7E4E'],
        {'roofs': '#E4B18C', 'markings': '#FDF4E3', 'bridge_concrete': '#D8C1A8', 'bridge_rail': '#8F6248',
         'water_alpha': 0.82, 'zocalo': '#9A6F50', 'trunk': '#6B4834'},
        {'sky': '#F2B880', 'bg': '#FCE3C2'}
    ),
    'noche': _mk_preset(
        u'Noche Urbana', 'arte',
        u'Escena nocturna en pizarra y azul profundo con volúmenes iluminados.',
        ['#141E30', '#1E2D45', '#293D5C', '#384F73'],
        ['#141E30', '#384F73', '#607BA3', '#334155', '#0F172A', '#1E293B', '#28364A', '#0A192F', '#1F3A3D', '#2D5250'],
        {'roofs': '#475569', 'markings': '#FBBF24', 'bridge_concrete': '#3B4C66', 'bridge_rail': '#94A3B8',
         'water_alpha': 0.90, 'zocalo': '#0D1524', 'trunk': '#27303F', 'tree_shades': [0.75, 0.90, 1.05, 1.20]},
        {'sky': '#0F172A', 'bg': '#1E293B'}
    ),
    'nordico': _mk_preset(
        u'Nórdico Minimal', 'arte',
        u'Paleta escandinava fría y limpia en grises piedra, pino y celeste suave.',
        ['#D9E0DC', '#E4E9E6', '#EEF1EF', '#F6F8F7'],
        ['#D9E0DC', '#F6F8F7', '#82918B', '#FFFFFF', '#7E8C94', '#DCE2E5', '#CFD6D9', '#9DC0D4', '#A6BEA9', '#6B8B77'],
        {'roofs': '#EBF0F2', 'markings': '#FFFFFF', 'bridge_concrete': '#CFD7DC', 'bridge_rail': '#7B8A92',
         'water_alpha': 0.84, 'zocalo': '#B8C2BD', 'trunk': '#8B857B'},
        {'sky': '#E4ECF0', 'bg': '#F2F6F8'}
    ),
    'retro_sepia': _mk_preset(
        u'Atlas Retro Sepia', 'arte',
        u'Cartografía histórica en tonos pergamino, sepia y tinta marrón.',
        ['#CBB896', '#D9C8A8', '#E5D7BC', '#EFE4CE'],
        ['#CBB896', '#EFE4CE', '#7B664A', '#F7EEDB', '#8C785E', '#D8C7A9', '#CEBA99', '#9CB2B8', '#A9B084', '#7C875A'],
        {'roofs': '#DFCAA5', 'markings': '#F7EEDB', 'bridge_concrete': '#C9B596', 'bridge_rail': '#786145',
         'water_alpha': 0.85, 'zocalo': '#A6906F', 'trunk': '#6E583D'},
        {'sky': '#EDE2CA', 'bg': '#F6EFE0', 'profiles': True, 'profile_w': 1}
    ),
    'pastel_moderno': _mk_preset(
        u'Pastel Moderno', 'arte',
        u'Estética editorial contemporánea con verdes menta, coral suave y lavanda.',
        ['#D8E8DC', '#E7EED5', '#F4E8D5', '#F7DDD4'],
        ['#D8E8DC', '#F7DDD4', '#8A9A90', '#FFFBF7', '#949AB0', '#E8E7F0', '#DFDCE8', '#A4D4E6', '#B3DBBA', '#78B58F'],
        {'roofs': '#F4C9BC', 'markings': '#FFFFFF', 'bridge_concrete': '#E2E0EC', 'bridge_rail': '#9FA5BC',
         'water_alpha': 0.82, 'zocalo': '#C4D2C7', 'trunk': '#A58E80'},
        {'sky': '#EDF4F7', 'bg': '#F9FBFD'}
    ),
    # CARTOGRAFÍA NATURAL
    'natural_valle': _mk_preset(
        u'Valle y Bosque', 'natural',
        u'Gradiente hipsométrico verde valle a lomas doradas, estilo mapa físico.',
        ['#6E9D62', '#8BB572', '#B4C986', '#D9D49E'],
        ['#6E9D62', '#D9D49E', '#4A6144', '#F1EFE9', '#525B64', '#D2D6CE', '#C9C4B4', '#3B82B8', '#5B8F52', '#3A6E44'],
        {'roofs': '#DCD7CC', 'markings': '#F8FAFC', 'bridge_concrete': '#CBD2D6', 'bridge_rail': '#76828C',
         'water_alpha': 0.80, 'zocalo': '#5D7A52', 'trunk': '#6B4F3A'},
        {'sky': '#C4DEF2', 'bg': '#EBF3F8'}
    ),
    'natural_selva': _mk_preset(
        u'Selva y Río', 'natural',
        u'Verdes subtropicales intensos y tierra colorada del Alto Paraná / Misiones.',
        ['#4F7D4C', '#699457', '#8AA867', '#B58963'],
        ['#4F7D4C', '#B58963', '#365234', '#F4EFE8', '#4A525A', '#CFC8BD', '#BC8A66', '#2C6E91', '#447A42', '#2D5E38'],
        {'roofs': '#D58968', 'dirt': '#B36647', 'markings': '#F8FAFC', 'bridge_concrete': '#C7C2B9',
         'bridge_rail': '#736C63', 'water_alpha': 0.82, 'zocalo': '#8C4E37', 'trunk': '#5E422E'},
        {'sky': '#BFDDF0', 'bg': '#E6F1F7'}
    ),
    'natural_costa': _mk_preset(
        u'Costa y Dunas', 'natural',
        u'Arena dorada, vegetación costera y agua turquesa clara.',
        ['#E2D1A7', '#D6C99E', '#B4C28E', '#88A677'],
        ['#E2D1A7', '#88A677', '#8F8263', '#FAF7F0', '#646D75', '#E5DEC9', '#DDD2B6', '#3CA8B8', '#7FA66D', '#528056'],
        {'roofs': '#EDE6D8', 'markings': '#FFFFFF', 'bridge_concrete': '#DDD7C8', 'bridge_rail': '#8A877D',
         'water_alpha': 0.78, 'zocalo': '#BFA97E', 'trunk': '#7D6348'},
        {'sky': '#C9E8F5', 'bg': '#EFF8FC'}
    ),
    'natural_montana': _mk_preset(
        u'Sierra y Piedra', 'natural',
        u'Rampa de valle verde a roca gris y cumbres nevadas.',
        ['#6F8E65', '#9A9B83', '#ABA9A0', '#E2E4E6'],
        ['#6F8E65', '#E2E4E6', '#54585C', '#EFECE6', '#4E555E', '#CFD2D4', '#BEBBAE', '#3F7BA6', '#60825B', '#3E5E46'],
        {'roofs': '#D6D3CC', 'markings': '#F8FAFC', 'bridge_concrete': '#C4C7CA', 'bridge_rail': '#6E757D',
         'water_alpha': 0.82, 'zocalo': '#6B6E70', 'trunk': '#5E4B3C'},
        {'sky': '#C9DCEE', 'bg': '#EAEFF4'}
    ),
    'natural_otono': _mk_preset(
        u'Bosque Otoñal', 'natural',
        u'Tonos ocre, ámbar y follaje cobrizo sobre terreno musgo.',
        ['#7D8C5B', '#A89E5E', '#C9975B', '#B87249'],
        ['#7D8C5B', '#B87249', '#61523A', '#F5EFE6', '#57534E', '#D6CCC0', '#C9B9A6', '#4E7D96', '#949A5E', '#C4733B'],
        {'roofs': '#DFC9B4', 'markings': '#FAF5EE', 'bridge_concrete': '#CFC5B8', 'bridge_rail': '#7A6B5C',
         'water_alpha': 0.82, 'zocalo': '#7A6348', 'trunk': '#5C4030'},
        {'sky': '#E4D8C7', 'bg': '#F5EFE6'}
    ),
    # MAQUETAS FÍSICAS
    'concurso': _mk_preset(
        u'Maqueta Blanca (Concurso)', 'maqueta',
        u'Maqueta arquitectónica blanca pura con grises sutiles para concursos.',
        ['#E2E6EA', '#EEF1F4', '#F8FAFC'],
        ['#E2E6EA', '#F8FAFC', '#94A3B8', '#FFFFFF', '#B6BDC7', '#E6E9EE', '#DDE1E7', '#B8D4EA', '#DCE4DC', '#CFD6DD'],
        {'roofs': '#FFFFFF', 'markings': '#F8FAFC', 'bridge_concrete': '#E2E6EB', 'bridge_rail': '#9CA3AF',
         'water_alpha': 0.88, 'zocalo': '#D5DAE0', 'trunk': '#C5CBD3', 'tree_shades': [0.92, 0.96, 1.00, 1.04]},
        {'sky': '#F1F5F9', 'bg': '#F8FAFC'}
    ),
    'madera': _mk_preset(
        u'Maqueta Madera / Kraft', 'maqueta',
        u'Cartón madera y balsa con edificios marfil y agua gris azulada.',
        ['#B39268', '#CAA97E', '#DEC49D', '#ECDBBE'],
        ['#B39268', '#ECDBBE', '#6B5439', '#FAF6EE', '#7E6548', '#D4BE9B', '#C9B08A', '#88AAB8', '#AE9A74', '#C4B193'],
        {'roofs': '#F2EBD9', 'markings': '#FAF6EE', 'bridge_concrete': '#D1BA97', 'bridge_rail': '#7A6246',
         'water_alpha': 0.86, 'zocalo': '#9A7C55', 'trunk': '#8B7050', 'tree_shades': [0.88, 0.95, 1.02, 1.08]},
        {'sky': '#EFE6D5', 'bg': '#F7F2E8'}
    ),
    'carton_gris': _mk_preset(
        u'Cartón Gris (Chipboard)', 'maqueta',
        u'Maqueta de taller en cartón gris prensado y masas blanco hueso.',
        ['#8E9296', '#A3A7AB', '#B8BCBF', '#CDD0D3'],
        ['#8E9296', '#CDD0D3', '#52565A', '#F5F4F0', '#63676B', '#B8BBC0', '#AAAEB3', '#7A93A6', '#98A198', '#A8ACB0'],
        {'roofs': '#EAE8E1', 'markings': '#F5F4F0', 'bridge_concrete': '#B0B4B8', 'bridge_rail': '#64686C',
         'water_alpha': 0.88, 'zocalo': '#767A7E', 'trunk': '#787C80', 'tree_shades': [0.88, 0.95, 1.02, 1.08]},
        {'sky': '#E2E4E6', 'bg': '#F0F1F2'}
    ),
    'terracota': _mk_preset(
        u'Arcilla / Terracota', 'maqueta',
        u'Maqueta cerámica en tonos arcilla, ocre y edificios crema.',
        ['#B87456', '#C98A6B', '#DBA587', '#EBC3A8'],
        ['#B87456', '#EBC3A8', '#6E4230', '#FAF3EB', '#7D5748', '#D9B6A2', '#CFA790', '#7B9AA8', '#A68E71', '#C29D84'],
        {'roofs': '#F2E1D0', 'markings': '#FAF3EB', 'bridge_concrete': '#D4B09B', 'bridge_rail': '#7A5241',
         'water_alpha': 0.86, 'zocalo': '#995D44', 'trunk': '#825744', 'tree_shades': [0.88, 0.95, 1.02, 1.08]},
        {'sky': '#F2E5DC', 'bg': '#FAF3EE'}
    ),
    # TÉCNICO
    'trazzo': _mk_preset(
        u'Técnico BIM / Lámina', 'tecnico',
        u'Alto contraste técnico para plantas, cortes y láminas en Revit / PrismaStudio.',
        'solid',
        ['#E2E8F0', '#F1F5F9', '#334155', '#FFFFFF', '#64748B', '#CBD5E1', '#D8DFE8', '#93C5FD', '#C7DEC7', '#64748B'],
        {'roofs': '#F8FAFC', 'markings': '#FFFFFF', 'bridge_concrete': '#CBD5E1', 'bridge_rail': '#475569',
         'water_alpha': 0.85, 'zocalo': '#CBD5E1', 'trunk': '#64748B', 'tree_shades': [0.88, 0.96, 1.04, 1.12]},
        {'sky': '#FFFFFF', 'bg': '#FFFFFF', 'profiles': True, 'profile_w': 1}
    ),
    'pendientes': _mk_preset(
        u'Análisis de Pendientes', 'tecnico',
        u'Colorea el terreno en 4 rangos de inclinación (<5%, 5-15%, 15-25%, >25%).',
        'slope',
        ['#22C55E', '#EF4444', '#111827', '#E2E8F0', '#475569', '#CBD5E1', '#D1D5DB', '#38BDF8', '#94A3B8', '#64748B'],
        {'roofs': '#CBD5E1', 'markings': '#FFFFFF', 'bridge_concrete': '#CBD5E1', 'bridge_rail': '#475569',
         'water_alpha': 0.85, 'zocalo': '#94A3B8', 'trunk': '#64748B'},
        {'sky': '#F1F5F9', 'bg': '#F8FAFC'}
    )
}


def deep_dup(obj):
    return copy.deepcopy(obj)


def deep_merge(base, override):
    if not isinstance(override, dict):
        return base
    for k, v in override.items():
        if isinstance(base.get(k), dict) and isinstance(v, dict):
            base[k] = deep_merge(base[k], v)
        else:
            base[k] = copy.deepcopy(v)
    return base


def hex_to_rgb(hex_str, fallback=(214, 221, 210)):
    s = str(hex_str or '').strip().lstrip('#')
    if len(s) == 6:
        try:
            return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
        except Exception:
            pass
    return fallback


def rgb_to_hex(r, g, b):
    r = max(0, min(255, int(round(r))))
    g = max(0, min(255, int(round(g))))
    b = max(0, min(255, int(round(b))))
    return '#%02X%02X%02X' % (r, g, b)


def lerp_hex(hex_a, hex_b, t):
    t = max(0.0, min(1.0, float(t)))
    ra, ga, ba = hex_to_rgb(hex_a)
    rb, gb, bb = hex_to_rgb(hex_b)
    return rgb_to_hex(ra + (rb - ra) * t, ga + (gb - ga) * t, ba + (bb - ba) * t)


def sample_ramp(ramp, t, fallback_a='#D6DDD2', fallback_b='#E9EDE6'):
    if not ramp or not isinstance(ramp, list):
        return lerp_hex(fallback_a, fallback_b, t)
    if len(ramp) == 1:
        return ramp[0]
    t = max(0.0, min(1.0, float(t)))
    scaled = t * (len(ramp) - 1)
    idx = int(scaled)
    if idx >= len(ramp) - 1:
        return ramp[-1]
    frac = scaled - idx
    return lerp_hex(ramp[idx], ramp[idx + 1], frac)


def scale_hex(hex_str, factor):
    r, g, b = hex_to_rgb(hex_str)
    f = float(factor)
    return rgb_to_hex(r * f, g * f, b * f)


def style_for(cfg):
    if not isinstance(cfg, dict):
        return PRESETS['satelital']
    key = str(cfg.get('preset') or cfg.get('style_base') or 'satelital')
    return PRESETS.get(key) or PRESETS.get(str(cfg.get('style_base') or 'satelital')) or PRESETS['satelital']


def style_extras(cfg):
    st = style_for(cfg)
    ex = dict(st.get('extras') or {})
    colors = (cfg.get('colors') or {}) if isinstance(cfg, dict) else {}
    defaults = {
        'roofs': colors.get('buildings', '#E2E8F0'),
        'dirt': '#9C7E63',
        'median': colors.get('green_areas', '#6E9F63'),
        'markings': '#F8FAFC',
        'bridge_concrete': '#CBD5E1',
        'bridge_rail': '#8892A0',
        'water_alpha': 0.85,
        'zocalo': colors.get('terrain', '#CBD5E1'),
        'pad': '#E2E8F0',
        'trunk': '#6B4F3A',
        'tree_shades': [0.84, 0.94, 1.04, 1.14]
    }
    for k, v in defaults.items():
        if k not in ex or ex[k] is None:
            ex[k] = v
    return ex


def cache_file_path():
    return os.path.join(tempfile.gettempdir(), 'visuarq_atlas_raw_cache.json')


def has_disk_cache():
    p = cache_file_path()
    try:
        return os.path.exists(p) and os.path.getsize(p) > 10
    except Exception:
        return False


def _escape_json_str(s):
    out = ['"']
    for ch in s:
        o = ord(ch)
        if ch == '"':
            out.append('\\"')
        elif ch == '\\':
            out.append('\\\\')
        elif ch == '\b':
            out.append('\\b')
        elif ch == '\f':
            out.append('\\f')
        elif ch == '\n':
            out.append('\\n')
        elif ch == '\r':
            out.append('\\r')
        elif ch == '\t':
            out.append('\\t')
        elif o < 0x20 or o > 0x7e:
            out.append('\\u%04x' % o)
        else:
            out.append(ch)
    out.append('"')
    return ''.join(out)


def safe_json_dumps(obj):
    """Serializador JSON 100% ASCII puro en Python (evita el bug de codec 0xf3 de json.dumps en IronPython 2.7 / .NET 8)."""
    if obj is None:
        return 'null'
    if isinstance(obj, bool):
        return 'true' if obj else 'false'
    if isinstance(obj, int):
        return str(obj)
    if isinstance(obj, float):
        if obj != obj or obj == float('inf') or obj == float('-inf'):
            return '0'
        return repr(obj)
    try:
        is_str = isinstance(obj, basestring)
    except NameError:
        is_str = isinstance(obj, str)
    if is_str:
        return _escape_json_str(obj)
    if isinstance(obj, (list, tuple)):
        return '[' + ','.join(safe_json_dumps(x) for x in obj) + ']'
    if isinstance(obj, dict):
        items = []
        for k, v in obj.items():
            items.append(_escape_json_str(unicode_str(k)) + ':' + safe_json_dumps(v))
        return '{' + ','.join(items) + '}'
    return _escape_json_str(unicode_str(obj))


def save_raw_cache(raw_json_str):
    p = cache_file_path()
    try:
        from System.IO import File
        from System.Text import Encoding
        File.WriteAllText(p, raw_json_str, Encoding.UTF8)
        return True
    except Exception:
        with codecs.open(p, 'w', 'utf-8') as f:
            f.write(raw_json_str)
        return True


def load_raw_cache():
    p = cache_file_path()
    if not has_disk_cache():
        return None
    try:
        from System.IO import File
        from System.Text import Encoding
        txt = File.ReadAllText(p, Encoding.UTF8)
    except Exception:
        with codecs.open(p, 'r', 'utf-8') as f:
            txt = f.read()
    return json.loads(txt)


# ------------------------------------------------------------------ ExtensibleStorage (Revit)
def _get_or_create_schema():
    if not HAS_REVIT:
        return None
    from System import Guid, String as NetString
    guid = Guid(SCHEMA_GUID)
    schema = DB.ExtensibleStorage.Schema.Lookup(guid)
    if schema is not None:
        return schema
    sb = DB.ExtensibleStorage.SchemaBuilder(guid)
    sb.SetReadAccessLevel(DB.ExtensibleStorage.AccessLevel.Public)
    sb.SetWriteAccessLevel(DB.ExtensibleStorage.AccessLevel.Public)
    sb.SetSchemaName(SCHEMA_NAME)
    sb.SetDocumentation('VisuArq: Atlas v1.1 metadata and configuration storage')
    sb.AddSimpleField('config_json', NetString)
    sb.AddSimpleField('site_meta_json', NetString)
    sb.AddSimpleField('env_backup_json', NetString)
    sb.AddSimpleField('atlas_site_id', NetString)
    sb.AddSimpleField('atlas_role', NetString)
    sb.AddSimpleField('atlas_extra', NetString)
    return sb.Finish()


def _read_field(elem, field_name):
    if not HAS_REVIT or elem is None:
        return ''
    try:
        schema = _get_or_create_schema()
        if schema is None:
            return ''
        ent = elem.GetEntity(schema)
        if ent is None or not ent.IsValid():
            return ''
        from System import String as NetString
        return ent.Get[NetString](field_name) or ''
    except Exception:
        return ''


def _write_fields(elem, updates):
    if not HAS_REVIT or elem is None:
        return False
    try:
        schema = _get_or_create_schema()
        if schema is None:
            return False
        ent = elem.GetEntity(schema)
        if ent is None or not ent.IsValid():
            ent = DB.ExtensibleStorage.Entity(schema)
        for k, v in updates.items():
            from System import String as NetString
            ent.Set[NetString](k, '' if v is None else unicode_str(v))
        elem.SetEntity(ent)
        return True
    except Exception:
        return False


def unicode_str(val):
    if val is None:
        return u''
    try:
        if isinstance(val, basestring):
            return val
    except NameError:
        if isinstance(val, str):
            return val
    try:
        return u'%s' % val
    except Exception:
        return ''


def tag_atlas_element(elem, site_id, role, extra=None):
    """Etiqueta cualquier elemento generado por Atlas en ExtensibleStorage + Comments."""
    if not HAS_REVIT or elem is None:
        return
    extra_json = safe_json_dumps(extra) if isinstance(extra, dict) else (extra or '')
    _write_fields(elem, {
        'atlas_site_id': site_id,
        'atlas_role': role,
        'atlas_extra': extra_json
    })
    try:
        p = elem.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
        if p is not None and not p.IsReadOnly:
            p.Set('VA_ATLAS|%s|%s' % (site_id, role))
    except Exception:
        pass


def read_atlas_tag(elem):
    """Devuelve (site_id, role, extra_dict) si el elemento pertenece a Atlas; si no, (None, None, {})."""
    if not HAS_REVIT or elem is None:
        return (None, None, {})
    site_id = _read_field(elem, 'atlas_site_id')
    role = _read_field(elem, 'atlas_role')
    extra_raw = _read_field(elem, 'atlas_extra')
    if site_id or role:
        extra = {}
        if extra_raw:
            try:
                extra = json.loads(extra_raw)
            except Exception:
                extra = {}
        return (site_id, role, extra)
    try:
        p = elem.get_Parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
        if p is not None:
            txt = p.AsString() or ''
            if txt.startswith('VA_ATLAS|'):
                parts = txt.split('|')
                if len(parts) >= 3:
                    return (parts[1], parts[2], {})
    except Exception:
        pass
    return (None, None, {})


def load_config(doc):
    if not HAS_REVIT or doc is None:
        return deep_dup(DEFAULT_CONFIG)
    raw = _read_field(doc.ProjectInformation, 'config_json')
    if not raw:
        return deep_dup(DEFAULT_CONFIG)
    try:
        parsed = json.loads(raw)
        merged = deep_merge(deep_dup(DEFAULT_CONFIG), parsed)
        if not parsed.get('sat_opt_v02'):
            if isinstance(merged.get('layers'), dict):
                merged['layers']['satellite'] = False
            merged['terrain_coloring'] = 'solid'
            merged['colors'] = deep_dup(DEFAULT_CONFIG['colors'])
        return merged
    except Exception:
        return deep_dup(DEFAULT_CONFIG)


def save_config(doc, cfg):
    if not HAS_REVIT or doc is None or not isinstance(cfg, dict):
        return False
    return _write_fields(doc.ProjectInformation, {'config_json': safe_json_dumps(cfg)})


def load_site_meta(doc):
    if not HAS_REVIT or doc is None:
        return None
    raw = _read_field(doc.ProjectInformation, 'site_meta_json')
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


def save_site_meta(doc, meta):
    if not HAS_REVIT or doc is None or not isinstance(meta, dict):
        return False
    return _write_fields(doc.ProjectInformation, {'site_meta_json': safe_json_dumps(meta)})


def load_env_backup(doc):
    if not HAS_REVIT or doc is None:
        return None
    raw = _read_field(doc.ProjectInformation, 'env_backup_json')
    if not raw:
        return None
    try:
        return json.loads(raw)
    except Exception:
        return None


def save_env_backup(doc, data):
    if not HAS_REVIT or doc is None:
        return False
    txt = '' if data is None else safe_json_dumps(data)
    return _write_fields(doc.ProjectInformation, {'env_backup_json': txt})
