# -*- coding: utf-8 -*-
"""Ventana WPF 100% nativa de estética CAD/BIM para VisuArq: Atlas — Plantación Vegetal v1.1."""
from __future__ import division

from atlas import EXTENSION_VERSION
from atlas.compat import DB
from atlas.config import unicode_str
from atlas.builders.vegetation_builder import species_catalog_list
from atlas.tools import vegetation_scatter_tool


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


def _hex_brush(hex_str):
    from System import Byte
    from System.Windows.Media import SolidColorBrush, Color
    s = str(hex_str or '#FFFFFF').strip().lstrip('#')
    return SolidColorBrush(Color.FromRgb(Byte(int(s[0:2], 16)), Byte(int(s[2:4], 16)), Byte(int(s[4:6], 16))))


def show_vegetation_window(uiapp):
    """Abre la ventana WPF modal de Plantación Vegetal directamente dentro de Revit."""
    import clr
    clr.AddReference('PresentationFramework')
    clr.AddReference('PresentationCore')
    clr.AddReference('WindowsBase')

    from System.Windows import (
        Window, WindowStartupLocation, Thickness, HorizontalAlignment,
        VerticalAlignment, GridLength, GridUnitType, FontWeights,
        TextWrapping, CornerRadius
    )
    from System.Windows.Controls import (
        Grid, RowDefinition, ColumnDefinition, StackPanel, DockPanel, Dock,
        ScrollViewer, TextBlock, TextBox, Button, CheckBox, ComboBox,
        ComboBoxItem, Border, Orientation
    )
    from System.Windows.Input import Cursors
    from System.Windows.Media import FontFamily

    uidoc = uiapp.ActiveUIDocument
    doc = uidoc.Document
    cfg = vegetation_scatter_tool.default_veg_config()
    families = vegetation_scatter_tool.list_planting_families(doc)
    catalog = species_catalog_list()

    B_BG = _hex_brush('#ECEFF3')
    B_SURFACE = _hex_brush('#FFFFFF')
    B_SUBTLE = _hex_brush('#F8FAFC')
    B_BORDER = _hex_brush('#D0D7DE')
    B_OLIVE = _hex_brush('#4F5D3A')
    B_OLIVE_SUB = _hex_brush('#DCE4D3')
    B_GREEN = _hex_brush('#2E6F40')
    B_TEXT = _hex_brush('#111827')
    B_LABEL = _hex_brush('#4B5563')
    B_MUTED = _hex_brush('#6B7280')
    B_WHITE = _hex_brush('#FFFFFF')
    B_RED = _hex_brush('#B91C1C')

    win = Window()
    win.Title = u'VisuArq: Atlas v%s — Plantación Vegetal' % EXTENSION_VERSION
    win.Width = 480
    win.Height = 690
    win.MinWidth = 430
    win.MinHeight = 560
    win.WindowStartupLocation = WindowStartupLocation.CenterOwner
    win.Background = B_BG
    win.FontFamily = FontFamily('Segoe UI')
    _set_owner(win)

    grid = Grid()
    grid.RowDefinitions.Add(RowDefinition(Height=GridLength.Auto))
    grid.RowDefinitions.Add(RowDefinition(Height=GridLength(1, GridUnitType.Star)))
    grid.RowDefinitions.Add(RowDefinition(Height=GridLength.Auto))
    win.Content = grid

    # Header
    hdr = Border(Background=B_OLIVE, Padding=Thickness(14, 10, 14, 10))
    hsp = StackPanel()
    hsp.Children.Add(TextBlock(Text=u'Plantación Vegetal · VisuArq: Atlas', Foreground=B_WHITE, FontSize=14, FontWeight=FontWeights.Bold))
    hsp.Children.Add(TextBlock(Text=u'8 especies Atlas + Familias .rfa (OST_Planting) · Superficie o Recorrido', Foreground=B_OLIVE_SUB, FontSize=11))
    hdr.Child = hsp
    Grid.SetRow(hdr, 0)
    grid.Children.Add(hdr)

    # Helpers
    def _sec(title):
        return TextBlock(Text=title.upper(), FontSize=10, FontWeight=FontWeights.Bold, Foreground=B_MUTED, Margin=Thickness(0, 2, 0, 6))

    def _card(child):
        b = Border(
            Background=B_SURFACE,
            BorderBrush=B_BORDER,
            BorderThickness=Thickness(1),
            CornerRadius=CornerRadius(4),
            Padding=Thickness(10, 8, 10, 8),
            Margin=Thickness(0, 0, 0, 8)
        )
        b.Child = child
        return b

    def _lbl(txt, muted=False, size=11.5):
        return TextBlock(Text=txt, FontSize=size, Foreground=B_MUTED if muted else B_LABEL, VerticalAlignment=VerticalAlignment.Center)

    def _btn(txt, bg=None, fg=None, bold=False, margin=(0, 0, 6, 0)):
        b = Button(
            Content=txt,
            Padding=Thickness(12, 6, 12, 6),
            Margin=Thickness(margin[0], margin[1], margin[2], margin[3]),
            BorderBrush=bg if bg is not None else B_BORDER,
            BorderThickness=Thickness(1),
            Background=bg if bg is not None else B_SURFACE,
            Foreground=fg if fg is not None else B_TEXT,
            FontSize=11.5,
            Cursor=Cursors.Hand
        )
        if bold:
            b.FontWeight = FontWeights.SemiBold
        return b

    def _input(val):
        return TextBox(
            Text=str(val),
            Width=70,
            Height=25,
            Padding=Thickness(6, 2, 6, 2),
            Background=B_SUBTLE,
            BorderBrush=B_BORDER,
            BorderThickness=Thickness(1),
            Foreground=B_TEXT,
            FontSize=11.5,
            VerticalContentAlignment=VerticalAlignment.Center
        )

    def _prop_row(parent_sp, label_txt, ctrl, unit_txt):
        g = Grid(Margin=Thickness(0, 2, 0, 2), Height=26)
        g.ColumnDefinitions.Add(ColumnDefinition(Width=GridLength(1.4, GridUnitType.Star)))
        g.ColumnDefinitions.Add(ColumnDefinition(Width=GridLength(1.0, GridUnitType.Star)))
        l = _lbl(label_txt)
        Grid.SetColumn(l, 0)
        g.Children.Add(l)
        rp = StackPanel(Orientation=Orientation.Horizontal, HorizontalAlignment=HorizontalAlignment.Right)
        rp.Children.Add(ctrl)
        u = _lbl(u' ' + unit_txt, muted=True, size=10.5)
        u.Width = 44
        rp.Children.Add(u)
        Grid.SetColumn(rp, 1)
        g.Children.Add(rp)
        parent_sp.Children.Add(g)

    # Scrollable body
    sv = ScrollViewer(Padding=Thickness(10, 8, 10, 6))
    sp = StackPanel()
    sv.Content = sp
    Grid.SetRow(sv, 1)
    grid.Children.Add(sv)

    # Card 1: Origen
    c1 = StackPanel()
    c1.Children.Add(_sec(u'1 · Origen y Geometría en Revit'))
    cmb_mode = ComboBox(Height=27, Margin=Thickness(0, 0, 0, 6), FontSize=11.5)
    for mid, mlab in [
        ('selected_surface', u'Superficie / Área seleccionada (Toposolid, Suelo, Sitio)'),
        ('linear', u'Recorrido lineal (Líneas de Modelo seleccionadas)')
    ]:
        cmb_mode.Items.Add(ComboBoxItem(Content=mlab, Tag=mid))
    cmb_mode.SelectedIndex = 0
    c1.Children.Add(cmb_mode)

    btn_capture = _btn(u'Capturar Selección Actual en Revit', bg=B_OLIVE, fg=B_WHITE, bold=True, margin=(0, 0, 0, 4))
    c1.Children.Add(btn_capture)
    lbl_target = _lbl(u'Seleccioná un terreno/suelo o líneas en Revit y pulsá Capturar.', muted=True, size=11)
    lbl_target.TextWrapping = TextWrapping.Wrap
    c1.Children.Add(lbl_target)
    sp.Children.Add(_card(c1))

    # Card 2: Especies (en 2 columnas limpias)
    c2 = StackPanel()
    c2.Children.Add(_sec(u'2 · Biblioteca Vegetal (8 Especies Atlas)'))
    sp_grid = Grid()
    sp_grid.ColumnDefinitions.Add(ColumnDefinition(Width=GridLength(1, GridUnitType.Star)))
    sp_grid.ColumnDefinitions.Add(ColumnDefinition(Width=GridLength(1, GridUnitType.Star)))
    sp_checks = {}
    default_on = set(['broadleaf', 'jacaranda', 'pindo'])
    for idx, item in enumerate(catalog):
        row = idx // 2
        col = idx % 2
        if col == 0:
            sp_grid.RowDefinitions.Add(RowDefinition(Height=GridLength.Auto))
        cb = CheckBox(
            Content=u'%s (%.1fm)' % (item['label'], item['base_h']),
            IsChecked=(item['id'] in default_on),
            Margin=Thickness(0, 3, 6, 3),
            FontSize=11
        )
        Grid.SetRow(cb, row)
        Grid.SetColumn(cb, col)
        sp_grid.Children.Add(cb)
        sp_checks[item['id']] = cb
    c2.Children.Add(sp_grid)

    chk_custom = CheckBox(Content=u'Usar Familia .rfa de Plantación cargada en Revit:', IsChecked=False, Margin=Thickness(0, 8, 0, 4), FontSize=11.5)
    c2.Children.Add(chk_custom)
    cmb_fam = ComboBox(Height=26, FontSize=11.5)
    for f in families:
        cmb_fam.Items.Add(ComboBoxItem(Content=f['name'], Tag=f['id']))
    if cmb_fam.Items.Count > 0:
        cmb_fam.SelectedIndex = 0
    c2.Children.Add(cmb_fam)
    sp.Children.Add(_card(c2))

    # Card 3: Distribución y escala
    c3 = StackPanel()
    c3.Children.Add(_sec(u'3 · Distribución, Densidad y Escala'))
    cmb_dist = ComboBox(Height=26, Margin=Thickness(0, 0, 0, 6), FontSize=11.5)
    cmb_dist.Items.Add(ComboBoxItem(Content=u'Orgánica (Natural con espaciado mínimo)', Tag='organic'))
    cmb_dist.Items.Add(ComboBoxItem(Content=u'En matriz (Grilla regular)', Tag='grid'))
    cmb_dist.SelectedIndex = 0
    c3.Children.Add(cmb_dist)

    txt_dens = _input(cfg['density_per_100m2'])
    txt_minsp = _input(cfg['min_spacing_m'])
    txt_lstep = _input(cfg['linear_spacing_m'])
    txt_loff = _input(cfg['linear_offset_m'])
    txt_smin = _input(cfg['scale_min'])
    txt_smax = _input(cfg['scale_max'])

    _prop_row(c3, u'Densidad de plantación', txt_dens, u'/100m²')
    _prop_row(c3, u'Separación mínima', txt_minsp, u'm')
    _prop_row(c3, u'Paso en recorrido lineal', txt_lstep, u'm')
    _prop_row(c3, u'Desfase lateral lineal', txt_loff, u'm')
    _prop_row(c3, u'Escala mínima', txt_smin, u'x')
    _prop_row(c3, u'Escala máxima', txt_smax, u'x')

    chk_both = CheckBox(Content=u'Plantar a ambos lados del recorrido lineal', IsChecked=False, Margin=Thickness(0, 6, 0, 0), FontSize=11.5)
    c3.Children.Add(chk_both)
    sp.Children.Add(_card(c3))

    # Footer
    footer_b = Border(Background=B_SURFACE, BorderBrush=B_BORDER, BorderThickness=Thickness(0, 1, 0, 0), Padding=Thickness(12, 8, 12, 10))
    footer = StackPanel()
    status_tb = TextBlock(Text=u'Listo para plantar.', FontSize=11, Foreground=B_LABEL, Margin=Thickness(0, 0, 0, 6), TextWrapping=TextWrapping.Wrap)
    footer.Children.Add(status_tb)
    brow = DockPanel()
    btn_close = _btn(u'Cerrar', margin=(6, 0, 0, 0))
    btn_plant = _btn(u'Plantar en Revit', bg=B_GREEN, fg=B_WHITE, bold=True, margin=(6, 0, 0, 0))
    btn_undo = _btn(u'Deshacer Última', margin=(0, 0, 0, 0))
    DockPanel.SetDock(btn_close, Dock.Right)
    DockPanel.SetDock(btn_plant, Dock.Right)
    DockPanel.SetDock(btn_undo, Dock.Left)
    brow.Children.Add(btn_close)
    brow.Children.Add(btn_plant)
    brow.Children.Add(btn_undo)
    footer.Children.Add(brow)
    footer_b.Child = footer
    Grid.SetRow(footer_b, 2)
    grid.Children.Add(footer_b)

    def _read_veg_cfg():
        out = vegetation_scatter_tool.default_veg_config()
        out['mode'] = cmb_mode.SelectedItem.Tag if cmb_mode.SelectedItem is not None else 'selected_surface'
        out['distribution'] = cmb_dist.SelectedItem.Tag if cmb_dist.SelectedItem is not None else 'organic'
        weights = {}
        for sid, cb in sp_checks.items():
            if bool(cb.IsChecked):
                weights[sid] = 1.0
        out['species_weights'] = weights or {'broadleaf': 1.0}
        out['use_custom_family'] = bool(chk_custom.IsChecked)
        if cmb_fam.SelectedItem is not None:
            out['custom_family_id'] = cmb_fam.SelectedItem.Tag
        try:
            out['density_per_100m2'] = float(txt_dens.Text.replace(',', '.'))
            out['min_spacing_m'] = float(txt_minsp.Text.replace(',', '.'))
            out['linear_spacing_m'] = float(txt_lstep.Text.replace(',', '.'))
            out['linear_offset_m'] = float(txt_loff.Text.replace(',', '.'))
            out['scale_min'] = float(txt_smin.Text.replace(',', '.'))
            out['scale_max'] = float(txt_smax.Text.replace(',', '.'))
        except Exception:
            pass
        out['linear_both_sides'] = bool(chk_both.IsChecked)
        return out

    def _on_capture(s, e):
        c = _read_veg_cfg()
        res = vegetation_scatter_tool.capture_selection(uidoc, {'mode': c['mode']})
        lbl_target.Text = res.get('message', u'')
        status_tb.Text = res.get('message', u'')
        status_tb.Foreground = B_TEXT if res.get('ok') else B_RED

    def _on_plant(s, e):
        c = _read_veg_cfg()
        if not vegetation_scatter_tool._STATE['target_area_poly'] and not vegetation_scatter_tool._STATE['target_polylines']:
            cap = vegetation_scatter_tool.capture_selection(uidoc, {'mode': c['mode']})
            if not cap.get('ok'):
                status_tb.Text = cap.get('message', u'')
                status_tb.Foreground = B_RED
                return
        # Calcular puntos y raycast ANTES de abrir la transacción
        try:
            vegetation_scatter_tool.update_preview(doc, c)
        except Exception as exc:
            status_tb.Text = u'Error calculando puntos: %s' % unicode_str(exc)
            status_tb.Foreground = B_RED
            return

        t = DB.Transaction(doc, u'VisuArq: Atlas — Plantación Vegetal')
        t.Start()
        try:
            res = vegetation_scatter_tool.plant(doc, c)
            if res.get('ok'):
                t.Commit()
            else:
                t.RollBack()
            status_tb.Text = res.get('message', u'')
            status_tb.Foreground = B_TEXT if res.get('ok') else B_RED
        except Exception as exc:
            if t.HasStarted() and not t.HasEnded():
                t.RollBack()
            status_tb.Text = u'Error plantando: %s' % unicode_str(exc)
            status_tb.Foreground = B_RED

    def _on_undo(s, e):
        t = DB.Transaction(doc, u'VisuArq: Atlas — Deshacer Plantación')
        t.Start()
        try:
            res = vegetation_scatter_tool.undo_last(doc)
            if res.get('ok'):
                t.Commit()
            else:
                t.RollBack()
            status_tb.Text = res.get('message', u'')
            status_tb.Foreground = B_TEXT if res.get('ok') else B_RED
        except Exception as exc:
            if t.HasStarted() and not t.HasEnded():
                t.RollBack()
            status_tb.Text = u'Error al deshacer: %s' % unicode_str(exc)
            status_tb.Foreground = B_RED

    btn_capture.Click += _on_capture
    btn_plant.Click += _on_plant
    btn_undo.Click += _on_undo
    btn_close.Click += lambda s, e: win.Close()

    try:
        if len(list(uidoc.Selection.GetElementIds())) > 0:
            cap = vegetation_scatter_tool.capture_selection(uidoc, {'mode': 'selected_surface'})
            if cap.get('ok'):
                lbl_target.Text = cap.get('message', u'')
    except Exception:
        pass

    win.ShowDialog()
