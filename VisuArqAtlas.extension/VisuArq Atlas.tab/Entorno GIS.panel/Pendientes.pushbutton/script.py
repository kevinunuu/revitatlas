# -*- coding: utf-8 -*-
__title__ = 'Análisis\nPendientes'
__author__ = 'VisuArq'
__doc__ = 'Colorea el terreno Atlas por rangos de pendiente y muestra el porcentaje de área.'

from pyrevit import revit, forms
from Autodesk.Revit import DB
from atlas.tools import slope_analyzer

doc = revit.doc
t = DB.Transaction(doc, u'VisuArq: Atlas — Análisis de Pendientes')
t.Start()
try:
    res = slope_analyzer.analyze_existing(doc)
    if res.get('ok'):
        t.Commit()
    else:
        t.RollBack()
    forms.alert(res.get('message', u'Análisis finalizado.'), title=u'VisuArq: Atlas — Pendientes')
except Exception as exc:
    if t.HasStarted() and not t.HasEnded():
        t.RollBack()
    forms.alert(u'Error analizando pendientes: %s' % str(exc), title=u'VisuArq: Atlas')
