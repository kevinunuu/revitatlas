# -*- coding: utf-8 -*-
"""Orquestador central de VisuArq: Atlas para Revit (100% WPF nativo dentro de Revit, sin WebView2 ni navegador)."""
from __future__ import division

import time
import os
import tempfile

def _trace(step_msg):
    try:
        p = os.path.join(tempfile.gettempdir(), 'visuarq_atlas_trace.log')
        with open(p, 'a') as fh:
            fh.write('[%.2f] %s\n' % (time.time(), step_msg))
            fh.flush()
    except Exception:
        pass


from atlas.compat import HAS_REVIT, DB
from atlas.config import (
    unicode_str, load_config, save_config, save_site_meta
)
from atlas.revit_bridge import (
    sync_geolocation, find_active_site_id, remove_site_elements
)
from atlas.builders import (
    terrain_smooth, terrain_stepped, buildings_builder,
    roads_water_builder, vegetation_builder, style_applier
)


if HAS_REVIT:
    class _AtlasFailurePreprocessor(DB.IFailuresPreprocessor):
        def PreprocessFailures(self, failuresAccessor):
            try:
                fms = failuresAccessor.GetFailureMessages()
                for fm in fms:
                    sev = fm.GetSeverity()
                    if sev == DB.FailureSeverity.Warning:
                        failuresAccessor.DeleteWarning(fm)
                    elif sev == DB.FailureSeverity.Error:
                        if fm.HasResolutions():
                            failuresAccessor.ResolveFailure(fm)
                            return DB.FailureProcessingResult.ProceedWithCommit
            except Exception:
                pass
            return DB.FailureProcessingResult.Continue


def _run_in_transaction(doc, name, fn):
    if not HAS_REVIT or doc is None:
        return fn()
    t = DB.Transaction(doc, name)
    t.Start()
    try:
        opts = t.GetFailureHandlingOptions()
        opts.SetFailuresPreprocessor(_AtlasFailurePreprocessor())
        opts.SetClearAfterRollback(True)
        t.SetFailureHandlingOptions(opts)
    except Exception:
        pass
    try:
        res = fn()
        t.Commit()
        return res
    except Exception:
        if t.HasStarted() and not t.HasEnded():
            t.RollBack()
        raise


def _handle_import_site(doc, payload):
    _trace('ENTER_IMPORT')
    if not isinstance(payload, dict):
        return {'ok': False, 'message': u'Payload GIS inválido.'}
    cfg = payload.get('config') or load_config(doc)
    replace_active = bool(payload.get('replace_active')) or bool(cfg.get('replace_existing'))
    prev_site = find_active_site_id(doc) if replace_active else None
    site_id = prev_site if prev_site else ('site_%d' % (int(time.time()) % 1000000))

    z_shift_m = 0.0
    if cfg.get('align_kubo_z', True):
        z_shift_m = float(cfg.get('target_level_z_m', 0.0))

    def _build():
        save_config(doc, cfg)
        if prev_site:
            remove_site_elements(doc, site_id=prev_site)

        if cfg.get('sync_geo', True):
            eff_north = float(cfg.get('north_deg', 0.0))
            if str(cfg.get('shape', 'square')) != 'circle':
                eff_north += float(cfg.get('rect_angle_deg', 0.0))
            sync_geolocation(
                doc,
                cfg.get('lat', -27.3306),
                cfg.get('lng', -55.8667),
                eff_north,
                cfg.get('place_name', u'')
            )

        layers = cfg.get('layers') or {}
        stats = {
            'buildings': 0,
            'trees': 0,
            'contours': 0,
            'stepped': 0,
            'roads': 0,
            'overture': int(payload.get('overture_count', 0)),
            'canopy_source': unicode_str(payload.get('canopy_source', 'OSM'))
        }

        host_topo = None
        _trace('START_TERRAIN')
        if layers.get('terrain', True):
            if str(cfg.get('terrain_mode', 'smooth')) == 'stepped':
                stats['stepped'] = terrain_stepped.build(doc, payload, cfg, site_id, z_shift_m=z_shift_m)
            else:
                host_topo = terrain_smooth.build(doc, payload, cfg, site_id, z_shift_m=z_shift_m)

        _trace('START_CONTOURS')
        if layers.get('contours', True) and str(cfg.get('terrain_mode', 'smooth')) != 'stepped':
            stats['contours'] = terrain_smooth.build_contours(doc, payload, cfg, site_id, z_shift_m=z_shift_m)

        _trace('START_BUILDINGS')
        if layers.get('buildings', True):
            stats['buildings'] = buildings_builder.build(doc, payload, cfg, site_id, z_shift_m=z_shift_m)

        _trace('START_ROADS_WATER')
        if layers.get('roads', True) or layers.get('green_areas', True) or layers.get('water', True):
            stats['roads'] = roads_water_builder.build_all_surface_layers(
                doc, payload, cfg, site_id,
                z_shift_m=z_shift_m,
                host_topo=host_topo,
                do_roads=bool(layers.get('roads', True)),
                do_green=bool(layers.get('green_areas', True)),
                do_water=bool(layers.get('water', True))
            )

        _trace('START_TREES')
        if layers.get('trees', True):
            stats['trees'] = vegetation_builder.build(doc, payload, cfg, site_id, z_shift_m=z_shift_m)

        # Sincronizar todos los materiales, ToposolidType y ambiente del preset elegido
        _trace('START_STYLE')
        style_applier.apply_style(doc, cfg, sat_b64=payload.get('satellite_jpg'), site_id=site_id)

        z_origin = 0.0
        if isinstance(payload.get('terrain'), dict):
            z_origin = round(float(payload['terrain'].get('z_origin_m', 0.0)), 2)

        meta = {
            'site_id': site_id,
            'place_name': cfg.get('place_name', u''),
            'lat': cfg.get('lat', 0.0),
            'lng': cfg.get('lng', 0.0),
            'z_origin_m': z_origin,
            'stats': stats
        }
        _trace('DONE_BUILD')
        save_site_meta(doc, meta)
        st_note = (u' · %d estratos' % stats['stepped']) if stats['stepped'] > 0 else u''
        osm_diag = unicode_str(payload.get('osm_diag', ''))
        if stats['buildings'] == 0 and stats['roads'] == 0 and osm_diag:
            msg = u'Solo terreno (OSM falló: %s)' % osm_diag
        else:
            msg = u'Generado en Revit: %d edificios, %d vías, %d árboles%s.' % (
                stats['buildings'], stats['roads'], stats['trees'], st_note
            )
        return {
            'ok': True,
            'meta': meta,
            'message': msg
        }

    return _run_in_transaction(doc, u'VisuArq: Atlas — Generar Entorno GIS', _build)


def launch_atlas_panel(uiapp):
    """Abre la ventana WPF nativa de VisuArq: Atlas dentro de Revit."""
    from atlas.ui.atlas_window import show_atlas_window
    return show_atlas_window(uiapp, _handle_import_site)


def launch_vegetation_panel(uiapp):
    """Abre la ventana WPF nativa de Plantación Vegetal dentro de Revit."""
    from atlas.ui.vegetation_window import show_vegetation_window
    return show_vegetation_window(uiapp)
