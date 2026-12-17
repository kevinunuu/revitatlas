# -*- coding: utf-8 -*-
__title__ = 'Plantación\nVegetal'
__author__ = 'VisuArq'
__doc__ = 'Abre la ventana nativa de Plantación Vegetal de VisuArq: Atlas dentro de Revit.'

import traceback
from pyrevit import HOST_APP, forms

try:
    from atlas import app
    app.launch_vegetation_panel(HOST_APP.uiapp)
except Exception as exc:
    forms.alert(
        u'No se pudo abrir Plantación Vegetal:\n\n%s\n\n%s' % (exc, traceback.format_exc()),
        title=u'VisuArq: Atlas — Error'
    )
