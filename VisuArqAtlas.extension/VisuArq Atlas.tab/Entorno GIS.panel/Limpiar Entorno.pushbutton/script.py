# -*- coding: utf-8 -*-
__title__ = 'Limpiar\nEntorno'
__author__ = 'VisuArq'
__doc__ = 'Elimina todos los elementos del entorno VisuArq: Atlas activo.'

from pyrevit import revit, forms
from Autodesk.Revit import DB
from atlas.revit_bridge import remove_site_elements, find_active_site_id

doc = revit.doc
site_id = find_active_site_id(doc)
if not site_id:
    forms.alert(u'No se encontró ningún entorno VisuArq: Atlas en este modelo.', title=u'VisuArq: Atlas')
else:
    ok = forms.alert(
        u'¿Eliminar todos los elementos del entorno Atlas activo (%s)?' % site_id,
        title=u'VisuArq: Atlas — Limpiar Entorno',
        yes=True, no=True
    )
    if ok:
        t = DB.Transaction(doc, u'VisuArq: Atlas — Limpiar Entorno')
        t.Start()
        try:
            n = remove_site_elements(doc, site_id=site_id)
            t.Commit()
            forms.alert(u'Se eliminaron %d elementos de VisuArq: Atlas.' % n, title=u'VisuArq: Atlas')
        except Exception as exc:
            if t.HasStarted() and not t.HasEnded():
                t.RollBack()
            forms.alert(u'Error limpiando entorno: %s' % str(exc), title=u'VisuArq: Atlas')
