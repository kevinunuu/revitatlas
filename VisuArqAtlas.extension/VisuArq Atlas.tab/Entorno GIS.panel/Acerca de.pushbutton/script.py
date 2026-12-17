# -*- coding: utf-8 -*-
__title__ = 'Diagnóstico\ny Acerca de'
__author__ = 'VisuArq'
__doc__ = 'Auditoría BIM e información de VisuArq: Atlas para Revit.'

from pyrevit import revit, forms
from atlas import EXTENSION_NAME, EXTENSION_VERSION
from atlas.compat import revit_year, has_toposolid
from atlas.tools import bim_auditor

doc = revit.doc
aud = bim_auditor.audit(doc)
lines = [
    u'%s v%s (pyRevit)' % (EXTENSION_NAME, EXTENSION_VERSION),
    u'Revit detectado: %d · Toposolid nativo: %s' % (revit_year(doc), u'Sí' if has_toposolid(doc) else u'No'),
    u'',
    aud.get('message', u'Sin datos de auditoría.'),
    u'',
    u'VisuArq © 2026 · @visuarqui'
]
forms.alert('\n'.join(lines), title=u'VisuArq: Atlas — Diagnóstico BIM')
