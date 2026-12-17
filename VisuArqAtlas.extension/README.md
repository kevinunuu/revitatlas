# VisuArq: Atlas v1.1 para Autodesk Revit (pyRevit)

Extensión de entorno urbano, topografía 3D y contexto GIS nativo para **Autodesk Revit 2022–2026** (IronPython 2.7.12 / .NET 4.8 y .NET 8).

## Arquitectura 100% Nativa dentro de Revit
- **Ventanas WPF modales nativas** (`ShowDialog()` con propietario Revit) — sin navegadores externos, sin WebView2, sin CefSharp y sin servidor HTTP local.
- **Motor GIS nativo en IronPython / .NET** (`lib/atlas/gis_engine.py`):
  - Buscador geográfico Nominatim (OSM).
  - Mapa interactivo WPF con tiles Satélite (Esri), Calles (OSM) y Topo (OpenTopoMap), zoom y arrastre.
  - Elevación DEM (AWS Terrarium PNG) con suavizado, exageración Z, curvas de nivel (Marching Squares) y estratos escalonados.
  - Textura satelital Esri World Imagery recortada al área del proyecto.
  - Vectores urbanos OSM (Overpass multimirror): edificios (`OST_GenericModel`), red vial con veredas y puentes 3D, cuerpos de agua, áreas verdes y vegetación (`OST_Planting`).
- **21 Presets visuales** en 5 grupos con aplicación en vivo (`style_applier.py`) y respaldo/restauración del cielo de la vista 3D.
- **Plantación Vegetal**: 8 especies Atlas + familias `.rfa` (`OST_Planting`), distribución orgánica, en matriz o lineal, con deshacer en un clic.
- **Herramientas de sitio**: Explanar y Limpiar Lote, Análisis de Pendientes, Rosa de los Vientos (Norte Real), Auditoría BIM y Limpiar Entorno.

## Instalación
1. Descomprimí `VisuArqAtlas_pyRevit_v0.7_WPF.zip`.
2. Reemplazá completamente la carpeta `VisuArqAtlas.extension` dentro de:
   `%APPDATA%\pyRevit\Extensions\VisuArqAtlas.extension`
3. En Revit, pulsá **pyRevit → Reload** (o reiniciá Revit).
4. Abrí la pestaña **VisuArq Atlas** en el Ribbon.
