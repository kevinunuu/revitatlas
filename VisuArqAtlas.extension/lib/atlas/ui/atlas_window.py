# -*- coding: utf-8 -*-
"""Ventana WPF 100% nativa de estética CAD/BIM profesional para VisuArq: Atlas v1.1.

Características:
- Mapa interactivo 60fps: arrastre fluido por TranslateTransform + descarga asíncrona de tiles en hilos .NET.
- Descarga GIS en segundo plano (DEM + Satélite + OSM en paralelo) sin congelar la UI.
- Barra de navegación segmentada, tarjetas técnicas 1px, grilla de propiedades densa y 21 presets.
"""
from __future__ import division

import math

from atlas import EXTENSION_NAME, EXTENSION_VERSION
from atlas.compat import DB
from atlas.config import (
    PRESETS, STYLE_GROUPS, load_config, save_config,
    save_raw_cache, load_raw_cache, has_disk_cache,
    deep_dup, unicode_str, safe_json_dumps
)
from atlas.revit_bridge import project_levels, find_active_site_id, remove_site_elements
from atlas.builders import style_applier
from atlas.tools import site_pad_tool, slope_analyzer, north_rose_builder, bim_auditor
from atlas import gis_engine

_TILE_MEM_CACHE = {}
_TILE_IN_FLIGHT = set()


def _set_owner(win):
    try:
        from System import IntPtr
        from System.Diagnostics import Process
        from System.Windows.Interop import WindowInteropHelper
        hwnd = Process.GetCurrentProcess().MainWindowHandle
        if hwnd is not None and hwnd != IntPtr.Zero:
            WindowInteropHelper(win).Owner = hwnd
    except Exception:
        pass


def _hex_brush(hex_str, opacity=1.0):
    from System import Byte
    from System.Windows.Media import SolidColorBrush, Color
    s = str(hex_str or '#FFFFFF').strip().lstrip('#')
    b = SolidColorBrush(Color.FromRgb(Byte(int(s[0:2], 16)), Byte(int(s[2:4], 16)), Byte(int(s[4:6], 16))))
    if opacity < 1.0:
        b.Opacity = float(opacity)
    return b


def _download_tile_frozen(url):
    if url in _TILE_MEM_CACHE:
        return _TILE_MEM_CACHE[url]
    try:
        from System.IO import MemoryStream
        from System.Windows.Media.Imaging import BitmapImage, BitmapCacheOption
        raw = gis_engine.http_get_bytes(url, timeout_ms=6000)
        ms = MemoryStream(raw)
        bi = BitmapImage()
        bi.BeginInit()
        bi.CacheOption = BitmapCacheOption.OnLoad
        bi.StreamSource = ms
        bi.EndInit()
        bi.Freeze()
        ms.Dispose()
        if len(_TILE_MEM_CACHE) > 160:
            _TILE_MEM_CACHE.clear()
        _TILE_MEM_CACHE[url] = bi
        return bi
    except Exception:
        return None


def show_atlas_window(uiapp, import_fn):
    """Abre la ventana WPF modal de VisuArq: Atlas directamente dentro de Revit."""
    import clr
    clr.AddReference('PresentationFramework')
    clr.AddReference('PresentationCore')
    clr.AddReference('WindowsBase')

    from System import Action
    from System.Threading import Thread, ThreadStart
    from System.Windows import (
        Window, WindowStartupLocation, Thickness, HorizontalAlignment,
        VerticalAlignment, GridLength, GridUnitType, FontWeights, Point,
        Visibility, TextWrapping, CornerRadius
    )
    from System.Windows.Controls import (
        Grid, RowDefinition, ColumnDefinition, StackPanel, DockPanel, Dock,
        ScrollViewer, TextBlock, TextBox, Button, CheckBox, ComboBox,
        ComboBoxItem, Slider, Border, Canvas, Image, ListBox, ListBoxItem,
        Orientation, ProgressBar, ScrollBarVisibility
    )
    from System.Windows.Input import Key, Cursors
    from System.Windows.Shapes import Polygon, Ellipse, Line
    from System.Windows.Media import PointCollection, Stretch, TranslateTransform, FontFamily

    uidoc = uiapp.ActiveUIDocument
    doc = uidoc.Document
    cfg = load_config(doc)
    levels = project_levels(doc)

    state = {
        'zoom': 15,
        'basemap': 'sat',  # sat | osm | topo
        'dragging': False,
        'drag_start': None,
        'drag_lat': float(cfg.get('lat', -27.3306)),
        'drag_lng': float(cfg.get('lng', -55.8667)),
        'map_gen': 0,
        'busy': False,
        'closed': False
    }

    # Paleta CAD/BIM sobria + identidad VisuArq
    B_BG = _hex_brush('#ECEFF3')
    B_SURFACE = _hex_brush('#FFFFFF')
    B_SUBTLE = _hex_brush('#F8FAFC')
    B_BORDER = _hex_brush('#D0D7DE')
    B_DIVIDER = _hex_brush('#E5E7EB')
    B_OLIVE = _hex_brush('#4F5D3A')
    B_OLIVE_SUB = _hex_brush('#DCE4D3')
    B_BLUE = _hex_brush('#0F62FE')
    B_TEXT = _hex_brush('#111827')
    B_LABEL = _hex_brush('#4B5563')
    B_MUTED = _hex_brush('#6B7280')
    B_WHITE = _hex_brush('#FFFFFF')
    B_RED = _hex_brush('#B91C1C')
    B_TAB_IDLE = _hex_brush('#E2E8F0')
    FONT_UI = FontFamily('Segoe UI')

    win = Window()
    win.Title = u'%s v%s — Entorno GIS y Topografía 3D' % (EXTENSION_NAME, EXTENSION_VERSION)
    win.Width = 560
    win.Height = 760
    win.MinWidth = 500
    win.MinHeight = 640
    win.WindowStartupLocation = WindowStartupLocation.CenterOwner
    win.Background = B_BG
    win.FontFamily = FONT_UI
    _set_owner(win)

    root = Grid()
    root.RowDefinitions.Add(RowDefinition(Height=GridLength.Auto))  # Header
    root.RowDefinitions.Add(RowDefinition(Height=GridLength.Auto))  # Nav Bar
    root.RowDefinitions.Add(RowDefinition(Height=GridLength(1, GridUnitType.Star)))  # Content
    root.RowDefinitions.Add(RowDefinition(Height=GridLength.Auto))  # Footer
    win.Content = root

    # ---------------- Header ----------------
    hdr = Border(Background=B_OLIVE, Padding=Thickness(14, 10, 14, 10))
    hdr_dp = DockPanel()
    badge = Border(Background=_hex_brush('#3B462B'), CornerRadius=CornerRadius(3), Padding=Thickness(7, 2, 7, 2), VerticalAlignment=VerticalAlignment.Center)
    badge.Child = TextBlock(Text=u'v%s · WPF NATIVO' % EXTENSION_VERSION, Foreground=B_OLIVE_SUB, FontSize=10, FontWeight=FontWeights.SemiBold)
    DockPanel.SetDock(badge, Dock.Right)
    hdr_dp.Children.Add(badge)

    hsp = StackPanel()
    hsp.Children.Add(TextBlock(Text=u'VisuArq: Atlas', Foreground=B_WHITE, FontSize=15, FontWeight=FontWeights.Bold))
    hsp.Children.Add(TextBlock(Text=u'Entorno Urbano, Topografía 3D y Contexto GIS en Revit', Foreground=B_OLIVE_SUB, FontSize=11))
    hdr_dp.Children.Add(hsp)
    hdr.Child = hdr_dp
    Grid.SetRow(hdr, 0)
    root.Children.Add(hdr)

    # ---------------- Helpers CAD/BIM ----------------
    def _sec_hdr(title):
        tb = TextBlock(
            Text=title.upper(),
            FontSize=10,
            FontWeight=FontWeights.Bold,
            Foreground=B_MUTED,
            Margin=Thickness(0, 6, 0, 5)
        )
        return tb

    def _card(content_el, pad=(10, 8), margin=(0, 0, 0, 8)):
        b = Border(
            Background=B_SURFACE,
            BorderBrush=B_BORDER,
            BorderThickness=Thickness(1),
            CornerRadius=CornerRadius(4),
            Padding=Thickness(pad[0], pad[1], pad[0], pad[1]),
            Margin=Thickness(margin[0], margin[1], margin[2], margin[3])
        )
        b.Child = content_el
        return b

    def _lbl(text, bold=False, muted=False, size=11.5):
        tb = TextBlock(Text=text, FontSize=size, VerticalAlignment=VerticalAlignment.Center)
        tb.Foreground = B_MUTED if muted else (B_TEXT if bold else B_LABEL)
        if bold:
            tb.FontWeight = FontWeights.SemiBold
        return tb

    def _btn(text, bg=None, fg=None, pad=(10, 5), margin=(0, 0, 6, 0), bold=False):
        b = Button(
            Content=text,
            Padding=Thickness(pad[0], pad[1], pad[0], pad[1]),
            Margin=Thickness(margin[0], margin[1], margin[2], margin[3]),
            BorderBrush=B_BORDER,
            BorderThickness=Thickness(1),
            FontSize=11.5,
            Cursor=Cursors.Hand
        )
        b.Background = bg if bg is not None else B_SURFACE
        b.Foreground = fg if fg is not None else B_TEXT
        if bold:
            b.FontWeight = FontWeights.SemiBold
        return b

    def _input(val, width=90):
        return TextBox(
            Text=unicode_str(val),
            Width=width,
            Height=26,
            Padding=Thickness(6, 3, 6, 3),
            Background=B_SUBTLE,
            BorderBrush=B_BORDER,
            BorderThickness=Thickness(1),
            Foreground=B_TEXT,
            FontSize=11.5,
            VerticalContentAlignment=VerticalAlignment.Center
        )

    def _prop_row(parent_sp, label_txt, control_el, unit_txt=None):
        g = Grid(Margin=Thickness(0, 2, 0, 2), Height=26)
        g.ColumnDefinitions.Add(ColumnDefinition(Width=GridLength(1.4, GridUnitType.Star)))
        g.ColumnDefinitions.Add(ColumnDefinition(Width=GridLength(1.0, GridUnitType.Star)))
        lbl = _lbl(label_txt)
        Grid.SetColumn(lbl, 0)
        g.Children.Add(lbl)
        if unit_txt:
            rp = StackPanel(Orientation=Orientation.Horizontal, HorizontalAlignment=HorizontalAlignment.Right)
            rp.Children.Add(control_el)
            u = _lbl(u' ' + unit_txt, muted=True, size=11)
            u.Width = 28
            rp.Children.Add(u)
            Grid.SetColumn(rp, 1)
            g.Children.Add(rp)
        else:
            control_el.HorizontalAlignment = HorizontalAlignment.Right
            Grid.SetColumn(control_el, 1)
            g.Children.Add(control_el)
        parent_sp.Children.Add(g)

    def _run_tx(tx_name, fn):
        t = DB.Transaction(doc, tx_name)
        t.Start()
        try:
            res = fn()
            t.Commit()
            return res
        except Exception:
            if t.HasStarted() and not t.HasEnded():
                t.RollBack()
            raise

    # ---------------- Segmented Navigation Bar ----------------
    nav_wrap = Border(Background=B_SURFACE, BorderBrush=B_BORDER, BorderThickness=Thickness(0, 0, 0, 1), Padding=Thickness(10, 6, 10, 6))
    nav_grid = Grid()
    tab_defs = [
        ('loc', u'Ubicación'),
        ('layers', u'Capas'),
        ('terrain', u'Terreno'),
        ('tools', u'Herramientas')
    ]
    nav_btns = {}
    pages = {}
    content_host = Grid(Margin=Thickness(10, 8, 10, 6))
    Grid.SetRow(content_host, 2)
    root.Children.Add(content_host)

    for idx, (tid, tlabel) in enumerate(tab_defs):
        nav_grid.ColumnDefinitions.Add(ColumnDefinition(Width=GridLength(1, GridUnitType.Star)))
        nb = Button(
            Content=tlabel,
            Height=28,
            Margin=Thickness(2, 0, 2, 0),
            BorderThickness=Thickness(1),
            FontSize=11.5,
            FontWeight=FontWeights.SemiBold,
            Cursor=Cursors.Hand
        )
        Grid.SetColumn(nb, idx)
        nav_grid.Children.Add(nb)
        nav_btns[tid] = nb

        sv = ScrollViewer(VerticalScrollBarVisibility=ScrollBarVisibility.Auto, Visibility=Visibility.Collapsed)
        sp = StackPanel(Margin=Thickness(0, 0, 4, 0))
        sv.Content = sp
        content_host.Children.Add(sv)
        pages[tid] = (sv, sp)

    nav_wrap.Child = nav_grid
    Grid.SetRow(nav_wrap, 1)
    root.Children.Add(nav_wrap)

    def _select_tab(active_id):
        for tid, nb in nav_btns.items():
            is_act = (tid == active_id)
            nb.Background = B_OLIVE if is_act else B_TAB_IDLE
            nb.Foreground = B_WHITE if is_act else B_TEXT
            nb.BorderBrush = B_OLIVE if is_act else B_BORDER
            pages[tid][0].Visibility = Visibility.Visible if is_act else Visibility.Collapsed

    for tid, _ in tab_defs:
        nav_btns[tid].Click += (lambda k: (lambda s, e: _select_tab(k)))(tid)

    # ---------------- Footer (Status + ProgressBar + Buttons) ----------------
    footer_border = Border(Background=B_SURFACE, BorderBrush=B_BORDER, BorderThickness=Thickness(0, 1, 0, 0), Padding=Thickness(12, 8, 12, 10))
    footer_sp = StackPanel()
    status_tb = TextBlock(
        Text=u'Listo. Elegí la ubicación en el mapa y pulsá "Importar a Revit".',
        FontSize=11,
        Foreground=B_LABEL,
        TextWrapping=TextWrapping.Wrap,
        Margin=Thickness(0, 0, 0, 4)
    )
    prog_bar = ProgressBar(Height=4, IsIndeterminate=True, Visibility=Visibility.Collapsed, Foreground=B_BLUE, Background=B_DIVIDER, BorderThickness=Thickness(0), Margin=Thickness(0, 0, 0, 6))
    footer_sp.Children.Add(status_tb)
    footer_sp.Children.Add(prog_bar)

    btn_row = DockPanel()
    btn_close = _btn(u'Cerrar', pad=(12, 6), margin=(6, 0, 0, 0))
    btn_import = _btn(u'Importar a Revit', bg=B_BLUE, fg=B_WHITE, pad=(16, 6), margin=(6, 0, 0, 0), bold=True)
    btn_import.BorderBrush = B_BLUE
    btn_restyle = _btn(u'Reconstruir Caché', pad=(10, 6), margin=(0, 0, 0, 0))
    btn_restyle.IsEnabled = has_disk_cache()
    DockPanel.SetDock(btn_close, Dock.Right)
    DockPanel.SetDock(btn_import, Dock.Right)
    DockPanel.SetDock(btn_restyle, Dock.Left)
    btn_row.Children.Add(btn_close)
    btn_row.Children.Add(btn_import)
    btn_row.Children.Add(btn_restyle)
    footer_sp.Children.Add(btn_row)
    footer_border.Child = footer_sp
    Grid.SetRow(footer_border, 3)
    root.Children.Add(footer_border)

    def _set_status(msg, is_error=False):
        def _apply():
            if state['closed']:
                return
            status_tb.Text = unicode_str(msg)
            status_tb.Foreground = B_RED if is_error else B_LABEL
        try:
            win.Dispatcher.BeginInvoke(Action(_apply))
        except Exception:
            pass

    def _set_busy(flag):
        state['busy'] = bool(flag)
        prog_bar.Visibility = Visibility.Visible if flag else Visibility.Collapsed
        btn_import.IsEnabled = not flag
        btn_restyle.IsEnabled = (not flag) and has_disk_cache()

    # ============================================================== PAGE 1: UBICACIÓN Y MAPA 60FPS
    sp_loc = pages['loc'][1]

    # Card 1: Búsqueda + Mapa
    loc_card_sp = StackPanel()
    loc_card_sp.Children.Add(_sec_hdr(u'Búsqueda y Encuadre del Sitio'))

    search_row = DockPanel(Margin=Thickness(0, 0, 0, 6))
    btn_search = _btn(u'Buscar', bg=B_OLIVE, fg=B_WHITE, pad=(14, 4), margin=(6, 0, 0, 0), bold=True)
    btn_search.BorderBrush = B_OLIVE
    DockPanel.SetDock(btn_search, Dock.Right)
    txt_search = TextBox(
        Text=unicode_str(cfg.get('place_name', u'Encarnación, Paraguay')),
        Height=28,
        Padding=Thickness(8, 4, 8, 4),
        Background=B_SUBTLE,
        BorderBrush=B_BORDER,
        BorderThickness=Thickness(1),
        Foreground=B_TEXT,
        FontSize=11.5,
        VerticalContentAlignment=VerticalAlignment.Center
    )
    search_row.Children.Add(btn_search)
    search_row.Children.Add(txt_search)
    loc_card_sp.Children.Add(search_row)

    lst_search = ListBox(MaxHeight=95, Visibility=Visibility.Collapsed, Margin=Thickness(0, 0, 0, 6), BorderBrush=B_BORDER)
    loc_card_sp.Children.Add(lst_search)

    # Toolbar del mapa
    map_bar = DockPanel(Margin=Thickness(0, 0, 0, 5))
    lbl_coords = _lbl(u'', muted=True, size=10.5)
    DockPanel.SetDock(lbl_coords, Dock.Right)
    map_bar.Children.Add(lbl_coords)

    bm_sp = StackPanel(Orientation=Orientation.Horizontal)
    btn_sat = _btn(u'Satélite', pad=(9, 3), margin=(0, 0, 4, 0))
    btn_osm = _btn(u'Calles', pad=(9, 3), margin=(0, 0, 4, 0))
    btn_topo = _btn(u'Topo', pad=(9, 3), margin=(0, 0, 8, 0))
    btn_zin = _btn(u'+', pad=(8, 3), margin=(0, 0, 3, 0), bold=True)
    btn_zout = _btn(u'-', pad=(9, 3), margin=(0, 0, 0, 0), bold=True)
    for w in (btn_sat, btn_osm, btn_topo, btn_zin, btn_zout):
        bm_sp.Children.Add(w)
    map_bar.Children.Add(bm_sp)
    loc_card_sp.Children.Add(map_bar)

    # Viewport del mapa con 2 capas (tile_layer con TranslateTransform + overlay_layer)
    MAP_W, MAP_H = 500, 240
    map_border = Border(
        BorderBrush=B_BORDER,
        BorderThickness=Thickness(1),
        CornerRadius=CornerRadius(3),
        Height=MAP_H,
        Width=MAP_W,
        ClipToBounds=True,
        Background=_hex_brush('#CBD5E1'),
        Cursor=Cursors.SizeAll
    )
    map_root = Grid(Width=MAP_W, Height=MAP_H, ClipToBounds=True)
    tile_layer = Canvas(Width=MAP_W, Height=MAP_H, Background=_hex_brush('#CBD5E1'))
    tile_xform = TranslateTransform(0.0, 0.0)
    tile_layer.RenderTransform = tile_xform
    overlay_layer = Canvas(Width=MAP_W, Height=MAP_H, IsHitTestVisible=False)
    map_root.Children.Add(tile_layer)
    map_root.Children.Add(overlay_layer)
    map_border.Child = map_root
    loc_card_sp.Children.Add(map_border)

    hint_tb = _lbl(u'Arrastrá el mapa con fluidez · Rueda o +/− para zoom', muted=True, size=10)
    hint_tb.Margin = Thickness(0, 4, 0, 0)
    loc_card_sp.Children.Add(hint_tb)
    sp_loc.Children.Add(_card(loc_card_sp))

    # Card 2: Parámetros geométricos del encuadre
    geo_sp = StackPanel()
    geo_sp.Children.Add(_sec_hdr(u'Geometría y Georreferencia'))

    coord_grid = Grid(Margin=Thickness(0, 2, 0, 4))
    for _ in range(3):
        coord_grid.ColumnDefinitions.Add(ColumnDefinition(Width=GridLength(1, GridUnitType.Star)))

    def _mini_field(title, ctrl, col_idx):
        p = StackPanel(Margin=Thickness(0 if col_idx == 0 else 6, 0, 0, 0))
        p.Children.Add(_lbl(title, muted=True, size=10))
        ctrl.Margin = Thickness(0, 2, 0, 0)
        p.Children.Add(ctrl)
        Grid.SetColumn(p, col_idx)
        coord_grid.Children.Add(p)

    txt_lat = _input(round(float(cfg.get('lat', -27.3306)), 6), width=145)
    txt_lng = _input(round(float(cfg.get('lng', -55.8667)), 6), width=145)
    cmb_shape = ComboBox(Height=26, FontSize=11.5)
    for sid, slab in [('square', u'Cuadrado'), ('rectangle', u'Rectángulo'), ('circle', u'Círculo')]:
        ci = ComboBoxItem(Content=slab, Tag=sid)
        cmb_shape.Items.Add(ci)
        if sid == str(cfg.get('shape', 'square')):
            cmb_shape.SelectedItem = ci
    if cmb_shape.SelectedItem is None:
        cmb_shape.SelectedIndex = 0

    _mini_field(u'LATITUD', txt_lat, 0)
    _mini_field(u'LONGITUD', txt_lng, 1)
    _mini_field(u'FORMA DE RECORTE', cmb_shape, 2)
    geo_sp.Children.Add(coord_grid)

    # Radio + Norte
    rad_grid = Grid(Margin=Thickness(0, 4, 0, 4))
    rad_grid.ColumnDefinitions.Add(ColumnDefinition(Width=GridLength(2.2, GridUnitType.Star)))
    rad_grid.ColumnDefinitions.Add(ColumnDefinition(Width=GridLength(1.0, GridUnitType.Star)))

    rad_left = StackPanel()
    lbl_rad = _lbl(u'Radio de cobertura: %d m' % int(cfg.get('radius_m', 250)), bold=True, size=11)
    sld_rad = Slider(Minimum=50, Maximum=600, Value=float(cfg.get('radius_m', 250)), TickFrequency=25, IsSnapToTickEnabled=True, Margin=Thickness(0, 3, 12, 0))
    rad_left.Children.Add(lbl_rad)
    rad_left.Children.Add(sld_rad)
    Grid.SetColumn(rad_left, 0)
    rad_grid.Children.Add(rad_left)

    north_right = StackPanel()
    north_right.Children.Add(_lbl(u'NORTE REAL (°)', muted=True, size=10))
    txt_north = _input(float(cfg.get('north_deg', 0.0)), width=120)
    txt_north.HorizontalAlignment = HorizontalAlignment.Left
    txt_north.Margin = Thickness(0, 2, 0, 0)
    north_right.Children.Add(txt_north)
    Grid.SetColumn(north_right, 1)
    rad_grid.Children.Add(north_right)
    geo_sp.Children.Add(rad_grid)

    # Opciones de proyecto Revit
    chk_geo = CheckBox(Content=u'Sincronizar ubicación geográfica y Norte Real en Revit', IsChecked=bool(cfg.get('sync_geo', True)), Margin=Thickness(0, 4, 0, 3), FontSize=11.5)
    chk_replace = CheckBox(Content=u'Reemplazar entorno Atlas anterior al importar', IsChecked=bool(cfg.get('replace_existing', False)), Margin=Thickness(0, 2, 0, 5), FontSize=11.5)
    geo_sp.Children.Add(chk_geo)
    geo_sp.Children.Add(chk_replace)

    lvl_dp = DockPanel(Margin=Thickness(0, 2, 0, 0))
    chk_lvl = CheckBox(Content=u'Alinear cota Z=0 al nivel:', IsChecked=bool(cfg.get('align_kubo_z', True)), VerticalAlignment=VerticalAlignment.Center, Margin=Thickness(0, 0, 8, 0), FontSize=11.5)
    cmb_lvl = ComboBox(Height=26, FontSize=11.5)
    for lv in levels:
        cmb_lvl.Items.Add(ComboBoxItem(Content=u'%s (%.2f m)' % (lv['name'], lv['z_m']), Tag=float(lv['z_m'])))
    if cmb_lvl.Items.Count > 0:
        cmb_lvl.SelectedIndex = 0
    DockPanel.SetDock(chk_lvl, Dock.Left)
    lvl_dp.Children.Add(chk_lvl)
    lvl_dp.Children.Add(cmb_lvl)
    geo_sp.Children.Add(lvl_dp)

    sp_loc.Children.Add(_card(geo_sp))

    # ---------------- Lógica del Mapa 60fps ----------------
    def _update_basemap_buttons():
        bm = state['basemap']
        for key, b in [('sat', btn_sat), ('osm', btn_osm), ('topo', btn_topo)]:
            is_act = (key == bm)
            b.Background = B_OLIVE if is_act else B_SURFACE
            b.Foreground = B_WHITE if is_act else B_TEXT
            b.BorderBrush = B_OLIVE if is_act else B_BORDER

    def _get_lat_lng():
        try:
            return (float(txt_lat.Text.replace(',', '.')), float(txt_lng.Text.replace(',', '.')))
        except Exception:
            return (-27.3306, -55.8667)

    def _draw_overlay():
        overlay_layer.Children.Clear()
        lat, lng = _get_lat_lng()
        z = state['zoom']
        lbl_coords.Text = u'%.4f, %.4f · Z%d' % (lat, lng, z)

        cx_px = MAP_W * 0.5
        cy_px = MAP_H * 0.5
        r_m = float(sld_rad.Value)
        m_per_px = (156543.03392 * math.cos(math.radians(lat))) / float(2 ** z)
        rx_px = max(8.0, min(MAP_W * 0.48, r_m / max(m_per_px, 0.01)))
        shp = cmb_shape.SelectedItem.Tag if cmb_shape.SelectedItem is not None else 'square'
        stroke = B_BLUE
        fill_b = _hex_brush('#0F62FE', 0.16)

        if shp == 'circle':
            el = Ellipse(Width=rx_px * 2.0, Height=rx_px * 2.0, Stroke=stroke, StrokeThickness=2.0, Fill=fill_b)
            Canvas.SetLeft(el, cx_px - rx_px)
            Canvas.SetTop(el, cy_px - rx_px)
            overlay_layer.Children.Add(el)
        else:
            hx_px = rx_px * math.sqrt(1.6) if shp == 'rectangle' else rx_px
            hy_px = rx_px / math.sqrt(1.6) if shp == 'rectangle' else rx_px
            poly = Polygon(Stroke=stroke, StrokeThickness=2.0, Fill=fill_b)
            pc = PointCollection()
            pc.Add(Point(cx_px - hx_px, cy_px - hy_px))
            pc.Add(Point(cx_px + hx_px, cy_px - hy_px))
            pc.Add(Point(cx_px + hx_px, cy_px + hy_px))
            pc.Add(Point(cx_px - hx_px, cy_px + hy_px))
            poly.Points = pc
            overlay_layer.Children.Add(poly)

        l1 = Line(X1=cx_px - 6, Y1=cy_px, X2=cx_px + 6, Y2=cy_px, Stroke=_hex_brush('#EF4444'), StrokeThickness=1.8)
        l2 = Line(X1=cx_px, Y1=cy_px - 6, X2=cx_px, Y2=cy_px + 6, Stroke=_hex_brush('#EF4444'), StrokeThickness=1.8)
        overlay_layer.Children.Add(l1)
        overlay_layer.Children.Add(l2)

    def _tile_url(bm, z, tx, ty):
        if bm == 'sat':
            return 'https://services.arcgisonline.com/arcgis/rest/services/World_Imagery/MapServer/tile/%d/%d/%d' % (z, ty, tx)
        if bm == 'topo':
            return 'https://tile.opentopomap.org/%d/%d/%d.png' % (z, tx, ty)
        return 'https://tile.openstreetmap.org/%d/%d/%d.png' % (z, tx, ty)

    def _refresh_tiles_async():
        state['map_gen'] += 1
        gen = state['map_gen']
        tile_xform.X = 0.0
        tile_xform.Y = 0.0
        tile_layer.Children.Clear()
        _draw_overlay()

        lat, lng = _get_lat_lng()
        z = state['zoom']
        bm = state['basemap']
        fx = gis_engine.lng2tile_x(lng, z)
        fy = gis_engine.lat2tile_y(lat, z)
        tx_c = int(math.floor(fx))
        ty_c = int(math.floor(fy))
        off_x = (fx - tx_c) * 256.0
        off_y = (fy - ty_c) * 256.0
        cx_px = MAP_W * 0.5
        cy_px = MAP_H * 0.5

        missing = []
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                tx, ty = tx_c + dx, ty_c + dy
                url = _tile_url(bm, z, tx, ty)
                left = cx_px - off_x + dx * 256.0
                top = cy_px - off_y + dy * 256.0
                bi = _TILE_MEM_CACHE.get(url)
                if bi is not None:
                    im = Image(Source=bi, Width=256, Height=256, Stretch=Stretch.Fill)
                    Canvas.SetLeft(im, left)
                    Canvas.SetTop(im, top)
                    tile_layer.Children.Add(im)
                else:
                    missing.append((url, left, top))

        if not missing:
            return

        def _bg_load():
            for url, left, top in missing:
                if state['closed'] or state['map_gen'] != gen:
                    return
                bi = _download_tile_frozen(url)
                if bi is None or state['closed'] or state['map_gen'] != gen:
                    continue
                def _make_add(b_img, lx, ty_p):
                    def _add():
                        if state['closed'] or state['map_gen'] != gen:
                            return
                        im = Image(Source=b_img, Width=256, Height=256, Stretch=Stretch.Fill)
                        Canvas.SetLeft(im, lx)
                        Canvas.SetTop(im, ty_p)
                        tile_layer.Children.Add(im)
                    return _add
                try:
                    win.Dispatcher.BeginInvoke(Action(_make_add(bi, left, top)))
                except Exception:
                    return

        t = Thread(ThreadStart(_bg_load))
        t.IsBackground = True
        t.Start()

    def _on_map_down(s, e):
        state['dragging'] = True
        state['drag_start'] = e.GetPosition(map_root)
        lat, lng = _get_lat_lng()
        state['drag_lat'] = lat
        state['drag_lng'] = lng
        map_root.CaptureMouse()

    def _on_map_move(s, e):
        if not state['dragging']:
            return
        p1 = e.GetPosition(map_root)
        p0 = state['drag_start']
        # Traslación fluida en GPU (60fps, cero descargas mientras arrastrás)
        tile_xform.X = p1.X - p0.X
        tile_xform.Y = p1.Y - p0.Y

    def _on_map_up(s, e):
        if not state['dragging']:
            return
        state['dragging'] = False
        map_root.ReleaseMouseCapture()
        p1 = e.GetPosition(map_root)
        p0 = state['drag_start']
        dx = p1.X - p0.X
        dy = p1.Y - p0.Y
        if abs(dx) > 2 or abs(dy) > 2:
            z = state['zoom']
            fx = gis_engine.lng2tile_x(state['drag_lng'], z) - dx / 256.0
            fy = gis_engine.lat2tile_y(state['drag_lat'], z) - dy / 256.0
            txt_lng.Text = str(round(gis_engine.tile2lng(fx, z), 6))
            txt_lat.Text = str(round(gis_engine.tile2lat(fy, z), 6))
            _refresh_tiles_async()
        else:
            tile_xform.X = 0.0
            tile_xform.Y = 0.0

    def _on_map_wheel(s, e):
        e.Handled = True
        if e.Delta > 0 and state['zoom'] < 18:
            state['zoom'] += 1
            _refresh_tiles_async()
        elif e.Delta < 0 and state['zoom'] > 4:
            state['zoom'] -= 1
            _refresh_tiles_async()

    map_root.MouseLeftButtonDown += _on_map_down
    map_root.MouseMove += _on_map_move
    map_root.MouseLeftButtonUp += _on_map_up
    map_root.MouseWheel += _on_map_wheel

    def _set_bm(bm):
        state['basemap'] = bm
        _update_basemap_buttons()
        _refresh_tiles_async()

    btn_sat.Click += lambda s, e: _set_bm('sat')
    btn_osm.Click += lambda s, e: _set_bm('osm')
    btn_topo.Click += lambda s, e: _set_bm('topo')
    btn_zin.Click += lambda s, e: (state.__setitem__('zoom', min(18, state['zoom'] + 1)), _refresh_tiles_async())
    btn_zout.Click += lambda s, e: (state.__setitem__('zoom', max(4, state['zoom'] - 1)), _refresh_tiles_async())
    # Slider y forma SOLO redibujan el overlay (instantáneo, cero lag)
    sld_rad.ValueChanged += lambda s, e: (setattr(lbl_rad, 'Text', u'Radio de cobertura: %d m' % int(sld_rad.Value)), _draw_overlay())
    cmb_shape.SelectionChanged += lambda s, e: _draw_overlay()

    def _on_search(s, e):
        q = unicode_str(txt_search.Text)
        _set_status(u'Buscando "%s"...' % q)
        def _bg():
            try:
                hits = gis_engine.search_nominatim(q)
                def _ui():
                    if state['closed']:
                        return
                    lst_search.Items.Clear()
                    if not hits:
                        lst_search.Visibility = Visibility.Collapsed
                        _set_status(u'No se encontraron resultados.', True)
                        return
                    for h in hits:
                        lst_search.Items.Add(ListBoxItem(Content=h['name'], Tag=h))
                    lst_search.Visibility = Visibility.Visible
                    _set_status(u'Seleccioná un resultado de la lista.')
                win.Dispatcher.BeginInvoke(Action(_ui))
            except Exception as exc:
                _set_status(u'Error buscando ubicación: %s' % unicode_str(exc), True)
        t = Thread(ThreadStart(_bg))
        t.IsBackground = True
        t.Start()

    def _on_search_keydown(s, e):
        if e.Key == Key.Return:
            _on_search(s, e)

    def _on_pick_hit(s, e):
        it = lst_search.SelectedItem
        if it is None or it.Tag is None:
            return
        h = it.Tag
        txt_search.Text = h['name']
        txt_lat.Text = str(round(h['lat'], 6))
        txt_lng.Text = str(round(h['lng'], 6))
        lst_search.Visibility = Visibility.Collapsed
        _refresh_tiles_async()
        _set_status(u'Centrado en %s' % h['name'])

    btn_search.Click += _on_search
    txt_search.KeyDown += _on_search_keydown
    lst_search.SelectionChanged += _on_pick_hit

    # ============================================================== PAGE 2: CAPAS
    sp_ly = pages['layers'][1]
    ly_card_sp = StackPanel()
    ly_card_sp.Children.Add(_sec_hdr(u'Capas BIM a Generar en Revit'))

    layers_cfg = cfg.get('layers') or {}
    chk_layers = {}
    layer_items = [
        ('terrain', u'Terreno 3D (Toposolid en Revit 2024–2026 / malla en 2022–2023)'),
        ('satellite', u'Imagen satelital sobre terreno (opcional)'),
        ('contours', u'Curvas de nivel vectoriales'),
        ('buildings', u'Edificios de contexto (OST_GenericModel)'),
        ('roads', u'Red vial (asfalto, tierra, camineros y puentes 3D)'),
        ('sidewalks', u'Veredas perimetrales'),
        ('green_areas', u'Áreas verdes urbanas (parques y plazas)'),
        ('water', u'Cuerpos de agua y arroyos'),
        ('trees', u'Vegetación 3D (OST_Planting)')
    ]
    for k, label in layer_items:
        cb = CheckBox(Content=label, IsChecked=bool(layers_cfg.get(k, True)), Margin=Thickness(0, 4, 0, 4), FontSize=11.5)
        chk_layers[k] = cb
        ly_card_sp.Children.Add(cb)
    sp_ly.Children.Add(_card(ly_card_sp))

    bld_sp = StackPanel()
    bld_sp.Children.Add(_sec_hdr(u'Parámetros de Edificios'))
    txt_bh = _input(cfg.get('building_default_h', 6.0), width=75)
    txt_bsk = _input(cfg.get('building_skirt_m', 2.5), width=75)
    chk_roofs = CheckBox(Content=u'Generar techos inclinados cuando OSM lo indique', IsChecked=bool(cfg.get('roof_shapes', True)), Margin=Thickness(0, 6, 0, 2), FontSize=11.5)
    _prop_row(bld_sp, u'Altura por defecto (sin dato OSM)', txt_bh, u'm')
    _prop_row(bld_sp, u'Faldón / cimentación en pendiente', txt_bsk, u'm')
    bld_sp.Children.Add(chk_roofs)
    sp_ly.Children.Add(_card(bld_sp))

    # ============================================================== PAGE 3: TERRENO
    sp_tr = pages['terrain'][1]
    tr_sp = StackPanel()
    tr_sp.Children.Add(_sec_hdr(u'Modo de Topografía'))
    cmb_tmode = ComboBox(Height=28, Margin=Thickness(0, 2, 0, 8), FontSize=11.5)
    for mid, mlab in [
        ('smooth', u'Natural Suave (Toposolid / Malla)'),
        ('hybrid', u'Híbrido con Zócalo Cerrado'),
        ('stepped', u'Escalonado de Maqueta (Estratos sólidos)')
    ]:
        ci = ComboBoxItem(Content=mlab, Tag=mid)
        cmb_tmode.Items.Add(ci)
        if mid == str(cfg.get('terrain_mode', 'smooth')):
            cmb_tmode.SelectedItem = ci
    if cmb_tmode.SelectedItem is None:
        cmb_tmode.SelectedIndex = 0
    tr_sp.Children.Add(cmb_tmode)
    sp_tr.Children.Add(_card(tr_sp))

    tr_num = StackPanel()
    tr_num.Children.Add(_sec_hdr(u'Resolución y Suavizado DEM'))
    txt_grid = _input(cfg.get('grid_res', 36), width=75)
    txt_step = _input(cfg.get('contour_step_m', 1.0), width=75)
    txt_plinth = _input(cfg.get('plinth_m', 3.0), width=75)
    txt_zexag = _input(cfg.get('z_exaggeration', 1.0), width=75)
    txt_smooth = _input(cfg.get('smooth_passes', 1), width=75)
    _prop_row(tr_num, u'Resolución de grilla (16–64)', txt_grid, u'pts')
    _prop_row(tr_num, u'Intervalo de curvas / estratos', txt_step, u'm')
    _prop_row(tr_num, u'Profundidad de zócalo base', txt_plinth, u'm')
    _prop_row(tr_num, u'Exageración vertical Z', txt_zexag, u'x')
    _prop_row(tr_num, u'Pasadas de suavizado Gaussiano', txt_smooth, u'pas')
    sp_tr.Children.Add(_card(tr_num))

    # ============================================================== PAGE 5: HERRAMIENTAS
    sp_tl = pages['tools'][1]
    pad_sp = StackPanel()
    pad_sp.Children.Add(_sec_hdr(u'Explanar y Limpiar Lote (Selección Actual)'))
    txt_pad_z = _input(cfg.get('pad_z_m', 0.0), width=75)
    txt_pad_m = _input(cfg.get('pad_margin_m', 1.0), width=75)
    txt_pad_d = _input(cfg.get('pad_depth_m', 4.0), width=75)
    _prop_row(pad_sp, u'Cota Z de explanación', txt_pad_z, u'm')
    _prop_row(pad_sp, u'Margen perimetral de limpieza', txt_pad_m, u'm')
    _prop_row(pad_sp, u'Profundidad de corte', txt_pad_d, u'm')
    btn_pad = _btn(u'Explanar Lote Seleccionado', bg=B_OLIVE, fg=B_WHITE, pad=(12, 6), margin=(0, 8, 0, 0), bold=True)
    btn_pad.BorderBrush = B_OLIVE
    pad_sp.Children.Add(btn_pad)
    sp_tl.Children.Add(_card(pad_sp))

    util_sp = StackPanel()
    util_sp.Children.Add(_sec_hdr(u'Análisis y Utilidades del Sitio'))
    btn_slopes = _btn(u'Analizar Pendientes (<5%, 5-15%, 15-25%, >25%)', margin=(0, 2, 0, 4))
    btn_north = _btn(u'Insertar Rosa de los Vientos (Norte Real)', margin=(0, 2, 0, 4))
    btn_audit = _btn(u'Auditar Entorno BIM (Revit / Arkup / PrismaStudio)', margin=(0, 2, 0, 4))
    btn_clear = _btn(u'Limpiar Entorno Atlas Activo', bg=B_RED, fg=B_WHITE, margin=(0, 6, 0, 0), bold=True)
    btn_clear.BorderBrush = B_RED
    for b in (btn_slopes, btn_north, btn_audit, btn_clear):
        util_sp.Children.Add(b)

    txt_tool_out = TextBox(
        IsReadOnly=True,
        TextWrapping=TextWrapping.Wrap,
        Height=95,
        Margin=Thickness(0, 8, 0, 0),
        Padding=Thickness(6, 4, 6, 4),
        Background=B_SUBTLE,
        BorderBrush=B_BORDER,
        FontSize=11
    )
    util_sp.Children.Add(txt_tool_out)
    sp_tl.Children.Add(_card(util_sp))

    # ---------------- Recolectar configuración ----------------
    def _read_cfg():
        out = deep_dup(cfg)
        lat, lng = _get_lat_lng()
        out['lat'] = lat
        out['lng'] = lng
        out['place_name'] = unicode_str(txt_search.Text)
        out['shape'] = cmb_shape.SelectedItem.Tag if cmb_shape.SelectedItem is not None else 'square'
        out['radius_m'] = int(sld_rad.Value)
        try:
            out['north_deg'] = float(txt_north.Text.replace(',', '.'))
        except Exception:
            pass
        out['sync_geo'] = bool(chk_geo.IsChecked)
        out['replace_existing'] = bool(chk_replace.IsChecked)
        out['align_kubo_z'] = bool(chk_lvl.IsChecked)
        if cmb_lvl.SelectedItem is not None:
            out['target_level_z_m'] = float(cmb_lvl.SelectedItem.Tag)
        for k, cb in chk_layers.items():
            out['layers'][k] = bool(cb.IsChecked)
        try:
            out['building_default_h'] = float(txt_bh.Text.replace(',', '.'))
            out['building_skirt_m'] = float(txt_bsk.Text.replace(',', '.'))
            out['grid_res'] = int(float(txt_grid.Text.replace(',', '.')))
            out['contour_step_m'] = float(txt_step.Text.replace(',', '.'))
            out['plinth_m'] = float(txt_plinth.Text.replace(',', '.'))
            out['z_exaggeration'] = float(txt_zexag.Text.replace(',', '.'))
            out['smooth_passes'] = int(float(txt_smooth.Text.replace(',', '.')))
            out['pad_z_m'] = float(txt_pad_z.Text.replace(',', '.'))
            out['pad_margin_m'] = float(txt_pad_m.Text.replace(',', '.'))
            out['pad_depth_m'] = float(txt_pad_d.Text.replace(',', '.'))
        except Exception:
            pass
        out['roof_shapes'] = bool(chk_roofs.IsChecked)
        out['terrain_mode'] = cmb_tmode.SelectedItem.Tag if cmb_tmode.SelectedItem is not None else 'smooth'
        out['apply_env'] = False
        out['preset'] = 'default_clean'
        out['style_base'] = 'default_clean'
        out['sat_opt_v02'] = True
        out['terrain_coloring'] = 'satellite' if bool((out.get('layers') or {}).get('satellite', False)) else 'solid'
        out['terrain_ramp'] = []
        out['colors'] = {
            'terrain': '#5E8B57',
            'buildings': '#FFFFFF',
            'green_areas': '#6E9F63',
            'roads': '#4B5563',
            'sidewalks': '#CBD5E1',
            'footpaths': '#C28E62',
            'water': '#60A5FA',
            'trees': '#2F6F3E',
            'contours': '#374151'
        }
        return out

    # ---------------- Acciones ----------------
    def _on_pad(s, e):
        c = _read_cfg()
        try:
            res = _run_tx(u'VisuArq: Atlas — Explanar Lote', lambda: site_pad_tool.apply_to_selection(uidoc, c))
            txt_tool_out.Text = res.get('message', u'')
            _set_status(res.get('message', u''), not res.get('ok'))
        except Exception as exc:
            _set_status(u'Error explanando lote: %s' % unicode_str(exc), True)

    def _on_slopes(s, e):
        try:
            res = _run_tx(u'VisuArq: Atlas — Pendientes', lambda: slope_analyzer.analyze_existing(doc))
            txt_tool_out.Text = res.get('message', u'')
            _set_status(res.get('message', u''), not res.get('ok'))
        except Exception as exc:
            _set_status(u'Error analizando pendientes: %s' % unicode_str(exc), True)

    def _on_north(s, e):
        c = _read_cfg()
        try:
            res = _run_tx(u'VisuArq: Atlas — Norte Real', lambda: north_rose_builder.insert(doc, c.get('north_deg', 0.0), c.get('radius_m', 250.0), c.get('target_level_z_m', 0.0)))
            txt_tool_out.Text = res.get('message', u'')
            _set_status(res.get('message', u''), not res.get('ok'))
        except Exception as exc:
            _set_status(u'Error insertando norte: %s' % unicode_str(exc), True)

    def _on_audit(s, e):
        res = bim_auditor.audit(doc)
        txt_tool_out.Text = res.get('message', u'')
        _set_status(res.get('message', u''), not res.get('ok'))

    def _on_clear(s, e):
        try:
            n = _run_tx(u'VisuArq: Atlas — Limpiar Entorno', lambda: remove_site_elements(doc))
            msg = u'Entorno eliminado (%d elementos).' % n if n > 0 else u'No había entorno Atlas activo.'
            txt_tool_out.Text = msg
            _set_status(msg)
        except Exception as exc:
            _set_status(u'Error limpiando entorno: %s' % unicode_str(exc), True)

    btn_pad.Click += _on_pad
    btn_slopes.Click += _on_slopes
    btn_north.Click += _on_north
    btn_audit.Click += _on_audit
    btn_clear.Click += _on_clear

    # Importación asíncrona (descarga paralela en segundo plano -> transacción en hilo principal)
    def _on_import(s, e):
        if state['busy']:
            return
        c = _read_cfg()
        _set_busy(True)
        _set_status(u'Descargando DEM, satélite y vectores OSM en paralelo...')

        def _bg_download():
            try:
                payload = gis_engine.run_full_gis_download(c, status_cb=lambda m: _set_status(m))
                try:
                    raw_osm = payload.get('_raw_osm') or {'elements': []}
                    if len(raw_osm.get('elements') or []) > 0:
                        save_raw_cache(safe_json_dumps({
                            'bb': payload['bb'],
                            'terrain': payload['terrain'],
                            'sat_b64': payload['satellite_jpg'],
                            'osm': raw_osm
                        }))
                except Exception:
                    pass

                def _finish_on_revit_thread():
                    if state['closed']:
                        return
                    try:
                        status_tb.Text = u'Construyendo geometría BIM en Revit...'
                        res = import_fn(doc, payload)
                        try:
                            uidoc.RefreshActiveView()
                        except Exception:
                            pass
                        _set_status(res.get('message', u'Importación completada.'), not res.get('ok'))
                    except Exception as exc:
                        _set_status(u'Error construyendo en Revit: %s' % unicode_str(exc), True)
                    finally:
                        _set_busy(False)

                win.Dispatcher.BeginInvoke(Action(_finish_on_revit_thread))
            except Exception as exc:
                def _err():
                    if not state['closed']:
                        _set_status(u'Error descargando datos GIS: %s' % unicode_str(exc), True)
                        _set_busy(False)
                win.Dispatcher.BeginInvoke(Action(_err))

        t = Thread(ThreadStart(_bg_download))
        t.IsBackground = True
        t.Start()

    def _on_restyle(s, e):
        if state['busy']:
            return
        c = _read_cfg()
        _set_busy(True)
        try:
            raw = load_raw_cache()
            if not raw or 'terrain' not in raw:
                _set_status(u'No hay caché GIS válido en disco.', True)
                return
            status_tb.Text = u'Reconstruyendo entorno desde caché local...'
            payload = gis_engine.build_payload_from_raw(c, raw['bb'], raw['terrain'], raw.get('sat_b64', ''), raw.get('osm', {'elements': []}))
            payload['replace_active'] = True
            res = import_fn(doc, payload)
            _set_status(res.get('message', u'Entorno reconstruido.'), not res.get('ok'))
        except Exception as exc:
            _set_status(u'Error reconstruyendo desde caché: %s' % unicode_str(exc), True)
        finally:
            _set_busy(False)

    btn_import.Click += _on_import
    btn_restyle.Click += _on_restyle
    btn_close.Click += lambda s, e: win.Close()

    def _on_closed(s, e):
        state['closed'] = True

    win.Closed += _on_closed
    _select_tab('loc')
    _update_basemap_buttons()
    win.Loaded += lambda s, e: _refresh_tiles_async()
    win.ShowDialog()
