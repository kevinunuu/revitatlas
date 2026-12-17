# -*- coding: utf-8 -*-
__title__ = 'Explanar\nLote'
__author__ = 'VisuArq'
__doc__ = 'Explana y limpia el lote seleccionado en Revit.'

from pyrevit import revit, forms
from Autodesk.Revit import DB
from atlas.config import load_config
from atlas.tools import site_pad_tool

doc = revit.doc
uidoc = revit.uidoc
cfg = load_config(doc)

t = DB.Transaction(doc, u'VisuArq: Atlas — Explanar Lote')
t.Start()
try:
    res = site_pad_tool.apply_to_selection(uidoc, cfg)
    if res.get('ok'):
        t.Commit()
    else:
        t.RollBack()
    forms.alert(res.get('message', u'Operación finalizada.'), title=u'VisuArq: Atlas — Explanar Lote')
except Exception as exc:
    if t.HasStarted() and not t.HasEnded():
        t.RollBack()
    forms.alert(u'Error al explanar lote: %s' % str(exc), title=u'VisuArq: Atlas')
