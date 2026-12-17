# -*- coding: utf-8 -*-
__title__ = 'Atlas\nGIS'
__author__ = 'VisuArq'
__doc__ = 'Abre la ventana nativa de VisuArq: Atlas v1.1 (Entorno GIS y Topografía 3D) dentro de Revit.'

import traceback
from pyrevit import HOST_APP, forms

try:
    from atlas import app
    app.launch_atlas_panel(HOST_APP.uiapp)
except Exception as exc:
    forms.alert(
        u'No se pudo abrir VisuArq: Atlas:\n\n%s\n\n%s' % (exc, traceback.format_exc()),
        title=u'VisuArq: Atlas — Error'
    )
