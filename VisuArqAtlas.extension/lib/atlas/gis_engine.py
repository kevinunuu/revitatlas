# -*- coding: utf-8 -*-
"""Motor GIS 100% nativo en IronPython 2.7 / .NET con recorte geométrico exacto y descargas paralelas.

Incluye:
- Recorte exacto Sutherland-Hodgman (polígonos) y Cyrus-Beck (polilíneas) contra cuadrado, rectángulo o círculo (48 lados).
- Ensamblado de relaciones multipolígono OSM (ríos, embalses y lagos como Embalse Arroyo Poti'y / Río Paraná).
- Generación de polígonos limpios para extrusión B-Rep en Revit (cero aristas triangulares).
"""
from __future__ import division

import json
import math
import random

try:
    import clr
    clr.AddReference('System')
    clr.AddReference('System.Drawing')
    from System import Uri, Convert
    from System.Net import HttpWebRequest, ServicePointManager, SecurityProtocolType
    from System.IO import MemoryStream, StreamReader
    from System.Drawing import Bitmap, Graphics, Rectangle, GraphicsUnit
    from System.Drawing.Imaging import ImageFormat
    from System.Text import Encoding
    from System.Threading import Thread, ThreadStart
    HAS_DOTNET_NET = True
    try:
        ServicePointManager.Expect100Continue = False
        ServicePointManager.DefaultConnectionLimit = 16
        try:
            # TLS 1.2 (3072) | TLS 1.3 (12288) en .NET 8 / Windows 11
            ServicePointManager.SecurityProtocol = SecurityProtocolType(3072 | 12288)
        except Exception:
            ServicePointManager.SecurityProtocol = SecurityProtocolType(3072)
    except Exception:
        pass
except Exception:
    HAS_DOTNET_NET = False

try:
    import urllib2 as _urlreq
    from urllib import quote as _urlquote
except ImportError:
    import urllib.request as _urlreq
    from urllib.parse import quote as _urlquote


USER_AGENT = 'VisuArqAtlasRevit/0.3 (https://www.instagram.com/visuarqui/)'
OVERPASS_URLS = [
    'https://lz4.overpass-api.de/api/interpreter',
    'https://overpass-api.de/api/interpreter',
    'https://z.overpass-api.de/api/interpreter',
    'https://maps.mail.ru/osm/tools/overpass/api/interpreter',
    'https://overpass.private.coffee/api/interpreter'
]


def _escape_url_param(text):
    if text is None:
        return ''
    if HAS_DOTNET_NET:
        return Uri.EscapeDataString(text)
    if hasattr(text, 'encode'):
        try:
            return _urlquote(text.encode('utf-8'))
        except Exception:
            pass
    return _urlquote(str(text))


def http_get_bytes(url, timeout_ms=10000):
    if HAS_DOTNET_NET:
        req = HttpWebRequest.Create(url)
        req.Method = 'GET'
        req.UserAgent = USER_AGENT
        req.Timeout = int(timeout_ms)
        req.ReadWriteTimeout = int(timeout_ms)
        resp = req.GetResponse()
        try:
            stream = resp.GetResponseStream()
            ms = MemoryStream()
            try:
                stream.CopyTo(ms)
                return ms.ToArray()
            finally:
                ms.Dispose()
                stream.Dispose()
        finally:
            resp.Close()
    req = _urlreq.Request(url, headers={'User-Agent': USER_AGENT})
    resp = _urlreq.urlopen(req, timeout=timeout_ms / 1000.0)
    return resp.read()


def http_get_text(url, timeout_ms=10000):
    if HAS_DOTNET_NET:
        req = HttpWebRequest.Create(url)
        req.Method = 'GET'
        req.UserAgent = USER_AGENT
        req.Timeout = int(timeout_ms)
        req.ReadWriteTimeout = int(timeout_ms)
        resp = req.GetResponse()
        try:
            sr = StreamReader(resp.GetResponseStream(), Encoding.UTF8)
            try:
                return sr.ReadToEnd()
            finally:
                sr.Dispose()
        finally:
            resp.Close()
    return http_get_bytes(url, timeout_ms).decode('utf-8', 'ignore')


def http_post_form_text(url, form_data_str, timeout_ms=18000):
    if HAS_DOTNET_NET:
        req = HttpWebRequest.Create(url)
        req.Method = 'POST'
        req.UserAgent = USER_AGENT
        req.ContentType = 'application/x-www-form-urlencoded; charset=utf-8'
        req.Timeout = int(timeout_ms)
        req.ReadWriteTimeout = int(timeout_ms)
        data = Encoding.UTF8.GetBytes(form_data_str)
        req.ContentLength = data.Length
        rs = req.GetRequestStream()
        try:
            rs.Write(data, 0, data.Length)
        finally:
            rs.Close()
        resp = req.GetResponse()
        try:
            sr = StreamReader(resp.GetResponseStream(), Encoding.UTF8)
            try:
                return sr.ReadToEnd()
            finally:
                sr.Dispose()
        finally:
            resp.Close()
    req = _urlreq.Request(
        url,
        data=form_data_str.encode('utf-8'),
        headers={'User-Agent': USER_AGENT, 'Content-Type': 'application/x-www-form-urlencoded'}
    )
    return _urlreq.urlopen(req, timeout=timeout_ms / 1000.0).read().decode('utf-8', 'ignore')


def _parallel_fetch(items, worker_fn, max_workers=6):
    results = {}
    if not items:
        return results
    if not HAS_DOTNET_NET or len(items) == 1:
        for it in items:
            try:
                results[it] = worker_fn(it)
            except Exception:
                results[it] = None
        return results
    n_threads = min(max_workers, len(items))
    buckets = [[] for _ in range(n_threads)]
    for idx, it in enumerate(items):
        buckets[idx % n_threads].append(it)
    threads = []
    for bucket in buckets:
        def _make_runner(b):
            def _run():
                for it in b:
                    try:
                        results[it] = worker_fn(it)
                    except Exception:
                        results[it] = None
            return _run
        t = Thread(ThreadStart(_make_runner(bucket)))
        t.IsBackground = True
        t.Start()
        threads.append(t)
    for t in threads:
        t.Join()
    return results


def search_nominatim(query):
    q = (query or u'').strip()
    if not q:
        return []
    url = 'https://nominatim.openstreetmap.org/search?format=json&limit=5&q=' + _escape_url_param(q)
    raw = http_get_text(url, timeout_ms=8000)
    data = json.loads(raw)
    return [
        {'name': item.get('display_name', u''), 'lat': float(item.get('lat', 0.0)), 'lng': float(item.get('lon', 0.0))}
        for item in data
    ]


# ------------------------------------------------------------------ Proyección y Recorte Exacto 2D
def lng2tile_x(lng, z):
    return (float(lng) + 180.0) / 360.0 * (2 ** z)


def lat2tile_y(lat, z):
    rad = math.radians(float(lat))
    return (1.0 - math.log(math.tan(rad) + 1.0 / math.cos(rad)) / math.pi) / 2.0 * (2 ** z)


def tile2lng(x, z):
    return float(x) / float(2 ** z) * 360.0 - 180.0


def tile2lat(y, z):
    n = math.pi - 2.0 * math.pi * float(y) / float(2 ** z)
    return math.degrees(math.atan(0.5 * (math.exp(n) - math.exp(-n))))


def compute_bbox(lat, lng, radius_m, shape='square', rect_ratio=1.6):
    lat = float(lat)
    lng = float(lng)
    r = max(40.0, float(radius_m))
    if shape == 'rectangle':
        ratio = max(1.0, min(3.0, float(rect_ratio or 1.6)))
        hx = r * math.sqrt(ratio)
        hy = r / math.sqrt(ratio)
    else:
        hx = r
        hy = r
    m_per_deg_lat = 111320.0
    m_per_deg_lng = max(111320.0 * math.cos(math.radians(lat)), 1000.0)
    dlat = hy / m_per_deg_lat
    dlng = hx / m_per_deg_lng
    return {
        'lat': lat, 'lng': lng,
        'south': lat - dlat, 'north': lat + dlat,
        'west': lng - dlng, 'east': lng + dlng,
        'hx': hx, 'hy': hy,
        'x_min': -hx, 'x_max': hx,
        'y_min': -hy, 'y_max': hy,
        'm_per_deg_lat': m_per_deg_lat,
        'm_per_deg_lng': m_per_deg_lng
    }


def latlng_to_local(lat, lng, bb, rot_deg=0.0):
    x = (float(lng) - bb['lng']) * bb['m_per_deg_lng']
    y = (float(lat) - bb['lat']) * bb['m_per_deg_lat']
    if abs(rot_deg) > 1e-4:
        a = -math.radians(rot_deg)
        ca, sa = math.cos(a), math.sin(a)
        x, y = (x * ca - y * sa), (x * sa + y * ca)
    return (x, y)


def make_clip_boundary_ccw(bb, shape='square', inset_m=0.5):
    """Construye el polígono convexo CCW de recorte (4 lados o círculo de 48 lados)."""
    hx = max(5.0, bb['hx'] - inset_m)
    hy = max(5.0, bb['hy'] - inset_m)
    if shape == 'circle':
        segs = 48
        return [
            (math.cos(2.0 * math.pi * i / float(segs)) * hx,
             math.sin(2.0 * math.pi * i / float(segs)) * hy)
            for i in range(segs)
        ]
    return [(-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy)]


def clip_polygon_to_convex(subject_poly, clip_poly_ccw):
    """Recorte exacto Sutherland-Hodgman contra un polígono convexo CCW."""
    if not subject_poly or len(subject_poly) < 3:
        return []
    output = list(subject_poly)
    n_clip = len(clip_poly_ccw)
    for i in range(n_clip):
        if not output:
            return []
        ax, ay = clip_poly_ccw[i]
        bx, by = clip_poly_ccw[(i + 1) % n_clip]
        ex, ey = bx - ax, by - ay

        def _inside(p):
            return (ex * (p[1] - ay) - ey * (p[0] - ax)) >= -1e-7

        def _intersect(p1, p2):
            x1, y1 = p1[0], p1[1]
            x2, y2 = p2[0], p2[1]
            dx, dy = x2 - x1, y2 - y1
            denom = dx * ey - dy * ex
            if abs(denom) < 1e-12:
                return p2
            t = ((ax - x1) * ey - (ay - y1) * ex) / denom
            t = max(0.0, min(1.0, t))
            return (x1 + t * dx, y1 + t * dy)

        inp = output
        output = []
        s = inp[-1]
        s_in = _inside(s)
        for e in inp:
            e_in = _inside(e)
            if e_in:
                if not s_in:
                    output.append(_intersect(s, e))
                output.append(e)
            elif s_in:
                output.append(_intersect(s, e))
            s, s_in = e, e_in

    # Limpiar vértices duplicados consecutivos
    clean = []
    for p in output:
        if not clean or math.hypot(p[0] - clean[-1][0], p[1] - clean[-1][1]) > 0.08:
            clean.append(p)
    if len(clean) >= 2 and math.hypot(clean[0][0] - clean[-1][0], clean[0][1] - clean[-1][1]) < 0.08:
        clean.pop()
    return clean if len(clean) >= 3 else []


def clip_segment_to_convex(p0, p1, clip_poly_ccw):
    """Recorte exacto Cyrus-Beck de un segmento 2D contra un polígono convexo CCW."""
    x0, y0 = p0[0], p0[1]
    dx, dy = p1[0] - x0, p1[1] - y0
    t0, t1 = 0.0, 1.0
    n_clip = len(clip_poly_ccw)
    for i in range(n_clip):
        ax, ay = clip_poly_ccw[i]
        bx, by = clip_poly_ccw[(i + 1) % n_clip]
        # Normal hacia adentro (CCW): (-ey, ex)
        nx, ny = -(by - ay), (bx - ax)
        num = -(nx * (x0 - ax) + ny * (y0 - ay))
        den = nx * dx + ny * dy
        if abs(den) < 1e-12:
            if num > 1e-7:
                return None
        else:
            t = num / den
            if den > 0.0:
                if t > t0:
                    t0 = t
            else:
                if t < t1:
                    t1 = t
            if t0 > t1:
                return None
    if t1 - t0 < 1e-4:
        return None
    return ((x0 + t0 * dx, y0 + t0 * dy), (x0 + t1 * dx, y0 + t1 * dy))


def in_site_boundary(x, y, bb, shape='square', margin=0.0):
    hx = bb['hx'] + margin
    hy = bb['hy'] + margin
    if shape == 'circle':
        return (x / max(hx, 1.0)) ** 2 + (y / max(hy, 1.0)) ** 2 <= 1.0
    return (-hx <= x <= hx) and (-hy <= y <= hy)


# ------------------------------------------------------------------ Elevación DEM (AWS Terrarium)
def fetch_elevation_grid(bb, grid_res=36, z_exag=1.0, smooth_passes=1):
    nx = max(12, min(72, int(grid_res)))
    ny = nx
    z_zoom = 14 if max(bb['hx'], bb['hy']) <= 450 else 13

    tx0 = int(math.floor(lng2tile_x(bb['west'], z_zoom)))
    tx1 = int(math.floor(lng2tile_x(bb['east'], z_zoom)))
    ty0 = int(math.floor(lat2tile_y(bb['north'], z_zoom)))
    ty1 = int(math.floor(lat2tile_y(bb['south'], z_zoom)))

    tile_keys = [(tx, ty) for tx in range(tx0, tx1 + 1) for ty in range(ty0, ty1 + 1)]
    raw_map = {}
    if HAS_DOTNET_NET:
        raw_map = _parallel_fetch(
            tile_keys,
            lambda k: http_get_bytes('https://s3.amazonaws.com/elevation-tiles-prod/terrarium/%d/%d/%d.png' % (z_zoom, k[0], k[1]), timeout_ms=10000),
            max_workers=4
        )

    bitmaps = {}
    streams = []
    if HAS_DOTNET_NET:
        for k, raw in raw_map.items():
            if raw is None:
                continue
            try:
                ms = MemoryStream(raw)
                streams.append(ms)
                bitmaps[k] = Bitmap(ms)
            except Exception:
                continue

    def _sample_dem(lat, lng):
        fx = lng2tile_x(lng, z_zoom)
        fy = lat2tile_y(lat, z_zoom)
        tx = int(math.floor(fx))
        ty = int(math.floor(fy))
        bmp = bitmaps.get((tx, ty))
        if bmp is None:
            return 0.0
        px = max(0, min(bmp.Width - 1, int((fx - tx) * bmp.Width)))
        py = max(0, min(bmp.Height - 1, int((fy - ty) * bmp.Height)))
        col = bmp.GetPixel(px, py)
        return (col.R * 256.0 + col.G + col.B / 256.0) - 32768.0

    raw_elevs = []
    for r in range(ny):
        fy = float(r) / float(ny - 1)
        lat = bb['south'] + fy * (bb['north'] - bb['south'])
        row = []
        for c in range(nx):
            fx = float(c) / float(nx - 1)
            lng = bb['west'] + fx * (bb['east'] - bb['west'])
            row.append(_sample_dem(lat, lng))
        raw_elevs.append(row)

    for bmp in bitmaps.values():
        try:
            bmp.Dispose()
        except Exception:
            pass
    for ms in streams:
        try:
            ms.Dispose()
        except Exception:
            pass

    elevs = [list(r) for r in raw_elevs]
    for _ in range(max(0, int(smooth_passes))):
        nxt = [list(r) for r in elevs]
        for r in range(1, ny - 1):
            for c in range(1, nx - 1):
                nxt[r][c] = (
                    elevs[r][c] * 4.0 +
                    elevs[r - 1][c] + elevs[r + 1][c] + elevs[r][c - 1] + elevs[r][c + 1]
                ) / 8.0
        elevs = nxt

    z_origin = elevs[ny // 2][nx // 2]
    z_exag = max(0.5, float(z_exag or 1.0))
    z_min, z_max = 1e9, -1e9
    for r in range(ny):
        for c in range(nx):
            zv = (elevs[r][c] - z_origin) * z_exag
            elevs[r][c] = round(zv, 3)
            if zv < z_min:
                z_min = zv
            if zv > z_max:
                z_max = zv

    return {
        'nx': nx, 'ny': ny,
        'x_min': bb['x_min'], 'x_max': bb['x_max'],
        'y_min': bb['y_min'], 'y_max': bb['y_max'],
        'z_min': z_min, 'z_max': z_max,
        'z_origin_m': round(z_origin, 2),
        'elevs': elevs
    }


def sample_terrain_z(terrain, x, y):
    elevs = terrain['elevs']
    nx, ny = terrain['nx'], terrain['ny']
    fx = max(0.0, min(1.0, (x - terrain['x_min']) / max(terrain['x_max'] - terrain['x_min'], 1e-6)))
    fy = max(0.0, min(1.0, (y - terrain['y_min']) / max(terrain['y_max'] - terrain['y_min'], 1e-6)))
    cx = fx * (nx - 1)
    cy = fy * (ny - 1)
    c0 = int(math.floor(cx))
    r0 = int(math.floor(cy))
    c1 = min(nx - 1, c0 + 1)
    r1 = min(ny - 1, r0 + 1)
    tx, ty = cx - c0, cy - r0
    return (
        (elevs[r0][c0] * (1.0 - tx) + elevs[r0][c1] * tx) * (1.0 - ty) +
        (elevs[r1][c0] * (1.0 - tx) + elevs[r1][c1] * tx) * ty
    )


# ------------------------------------------------------------------ Satélite (Esri World Imagery)
def fetch_satellite_base64(bb):
    if not HAS_DOTNET_NET:
        return ''
    z_zoom = 16 if max(bb['hx'], bb['hy']) <= 350 else 15
    fx0 = lng2tile_x(bb['west'], z_zoom)
    fx1 = lng2tile_x(bb['east'], z_zoom)
    fy0 = lat2tile_y(bb['north'], z_zoom)
    fy1 = lat2tile_y(bb['south'], z_zoom)
    tx0, tx1 = int(math.floor(fx0)), int(math.floor(fx1))
    ty0, ty1 = int(math.floor(fy0)), int(math.floor(fy1))

    if (tx1 - tx0 + 1) > 4 or (ty1 - ty0 + 1) > 4:
        z_zoom -= 1
        fx0 = lng2tile_x(bb['west'], z_zoom)
        fx1 = lng2tile_x(bb['east'], z_zoom)
        fy0 = lat2tile_y(bb['north'], z_zoom)
        fy1 = lat2tile_y(bb['south'], z_zoom)
        tx0, tx1 = int(math.floor(fx0)), int(math.floor(fx1))
        ty0, ty1 = int(math.floor(fy0)), int(math.floor(fy1))

    tile_keys = [(tx, ty) for tx in range(tx0, tx1 + 1) for ty in range(ty0, ty1 + 1)]
    raw_map = _parallel_fetch(
        tile_keys,
        lambda k: http_get_bytes('https://services.arcgisonline.com/arcgis/rest/services/World_Imagery/MapServer/tile/%d/%d/%d' % (z_zoom, k[1], k[0]), timeout_ms=10000),
        max_workers=6
    )

    cols = max(1, tx1 - tx0 + 1)
    rows = max(1, ty1 - ty0 + 1)
    mosaic = Bitmap(cols * 256, rows * 256)
    g = Graphics.FromImage(mosaic)
    got_any = False
    try:
        for (tx, ty), raw in raw_map.items():
            if raw is None:
                continue
            ms = None
            tile_bmp = None
            try:
                ms = MemoryStream(raw)
                tile_bmp = Bitmap(ms)
                g.DrawImage(tile_bmp, (tx - tx0) * 256, (ty - ty0) * 256, 256, 256)
                got_any = True
            except Exception:
                continue
            finally:
                if tile_bmp is not None:
                    try:
                        tile_bmp.Dispose()
                    except Exception:
                        pass
                if ms is not None:
                    try:
                        ms.Dispose()
                    except Exception:
                        pass
    finally:
        g.Dispose()

    if not got_any:
        mosaic.Dispose()
        return ''

    px0 = max(0, int((fx0 - tx0) * 256))
    py0 = max(0, int((fy0 - ty0) * 256))
    pw = max(64, min(mosaic.Width - px0, int((fx1 - fx0) * 256)))
    ph = max(64, min(mosaic.Height - py0, int((fy1 - fy0) * 256)))
    cropped = Bitmap(pw, ph)
    gc = Graphics.FromImage(cropped)
    try:
        gc.DrawImage(mosaic, Rectangle(0, 0, pw, ph), Rectangle(px0, py0, pw, ph), GraphicsUnit.Pixel)
    finally:
        gc.Dispose()
        mosaic.Dispose()

    out_ms = MemoryStream()
    try:
        cropped.Save(out_ms, ImageFormat.Jpeg)
        arr = out_ms.ToArray()
        return 'data:image/jpeg;base64,' + Convert.ToBase64String(arr)
    finally:
        cropped.Dispose()
        out_ms.Dispose()


# ------------------------------------------------------------------ Curvas de nivel y Estratos
def build_contours_ms(terrain, step_m=1.0, clip_poly=None):
    elevs = terrain['elevs']
    nx, ny = terrain['nx'], terrain['ny']
    x_min, x_max = terrain['x_min'], terrain['x_max']
    y_min, y_max = terrain['y_min'], terrain['y_max']
    dx = (x_max - x_min) / float(nx - 1)
    dy = (y_max - y_min) / float(ny - 1)
    step = max(0.25, float(step_m))

    z0 = math.ceil(terrain['z_min'] / step) * step
    z1 = terrain['z_max']
    contours = []
    lvl = z0
    while lvl <= z1:
        is_major = (abs((lvl / (step * 5.0)) - round(lvl / (step * 5.0))) < 0.05)
        for r in range(ny - 1):
            y0 = y_min + r * dy
            y1 = y0 + dy
            for c in range(nx - 1):
                x0 = x_min + c * dx
                x1 = x0 + dx
                v00, v10 = elevs[r][c], elevs[r][c + 1]
                v11, v01 = elevs[r + 1][c + 1], elevs[r + 1][c]
                pts = []
                if (v00 < lvl) != (v10 < lvl):
                    pts.append((x0 + ((lvl - v00) / (v10 - v00)) * dx, y0))
                if (v10 < lvl) != (v11 < lvl):
                    pts.append((x1, y0 + ((lvl - v10) / (v11 - v10)) * dy))
                if (v11 < lvl) != (v01 < lvl):
                    pts.append((x0 + ((lvl - v01) / (v11 - v01)) * dx, y1))
                if (v01 < lvl) != (v00 < lvl):
                    pts.append((x0, y0 + ((lvl - v00) / (v01 - v00)) * dy))
                if len(pts) == 2:
                    p0, p1 = pts[0], pts[1]
                    if clip_poly is not None:
                        clipped = clip_segment_to_convex(p0, p1, clip_poly)
                        if clipped is None:
                            continue
                        p0, p1 = clipped
                    contours.append({'z': round(lvl, 2), 'major': is_major, 'pts': [[p0[0], p0[1]], [p1[0], p1[1]]]})
        lvl += step
    return contours


def build_stepped_layers(terrain, step_m=1.0, shape='square'):
    elevs = terrain['elevs']
    nx, ny = terrain['nx'], terrain['ny']
    x_min, x_max = terrain['x_min'], terrain['x_max']
    y_min, y_max = terrain['y_min'], terrain['y_max']
    dx = (x_max - x_min) / float(nx - 1)
    dy = (y_max - y_min) / float(ny - 1)
    step = max(0.5, float(step_m))
    z0 = math.floor(terrain['z_min'] / step) * step
    z1 = terrain['z_max']

    layers = []
    lvl = z0
    while lvl <= z1 and len(layers) < 28:
        rings = []
        for r in range(ny - 1):
            y0 = y_min + r * dy
            y1 = y0 + dy
            c_start = None
            for c in range(nx - 1):
                avg = 0.25 * (elevs[r][c] + elevs[r][c + 1] + elevs[r + 1][c] + elevs[r + 1][c + 1])
                inside = (avg >= lvl)
                if shape == 'circle':
                    cx = x_min + (c + 0.5) * dx
                    cy = y0 + 0.5 * dy
                    rx = 0.5 * (x_max - x_min)
                    ry = 0.5 * (y_max - y_min)
                    if (cx / max(rx, 1.0)) ** 2 + (cy / max(ry, 1.0)) ** 2 > 1.0:
                        inside = False
                if inside and c_start is None:
                    c_start = c
                elif (not inside) and c_start is not None:
                    x0 = x_min + c_start * dx
                    x1 = x_min + c * dx
                    rings.append({'pts': [[x0, y0], [x1, y0], [x1, y1], [x0, y1]], 'hole': False})
                    c_start = None
            if c_start is not None:
                x0 = x_min + c_start * dx
                x1 = x_min + (nx - 1) * dx
                rings.append({'pts': [[x0, y0], [x1, y0], [x1, y1], [x0, y1]], 'hole': False})
        if rings:
            layers.append({'z': round(lvl, 2), 'rings': rings})
        lvl += step
    return layers


# ------------------------------------------------------------------ Overpass OSM + Ensamblado Multipolígono
def _osm_cache_path(bb, layers_cfg):
    try:
        cdir = os.path.join(tempfile.gettempdir(), 'visuarq_atlas_osm_cache')
        if not os.path.isdir(cdir):
            os.makedirs(cdir)
        key = 'osm_v2_%.4f_%.4f_%.4f_%.4f_%d%d%d%d' % (
            bb['south'], bb['west'], bb['north'], bb['east'],
            1 if layers_cfg.get('buildings', True) else 0,
            1 if layers_cfg.get('roads', True) else 0,
            1 if layers_cfg.get('water', True) else 0,
            1 if (layers_cfg.get('green_areas', True) or layers_cfg.get('trees', True)) else 0
        )
        return os.path.join(cdir, key + '.json')
    except Exception:
        return None


def _query_overpass_once(q, timeout_ms=7000, require_nonempty=True, max_mirrors=5):
    """Consulta rápida con fail-over inmediato (1 GET por mirror, sin doble espera GET+POST)."""
    esc_q = _escape_url_param(q)
    use_get = len(esc_q) < 1900
    form = 'data=' + esc_q
    diag_errs = []
    urls = OVERPASS_URLS[:max(1, int(max_mirrors))]

    for url in urls:
        host = url.split('/')[2]
        txt = None
        last_err = ''
        try:
            if use_get:
                txt = http_get_text(url + '?data=' + esc_q, timeout_ms=timeout_ms)
            else:
                txt = http_post_form_text(url, form, timeout_ms=timeout_ms)
        except Exception as ex:
            last_err = str(ex)
        if not txt:
            diag_errs.append('%s: %s' % (host, last_err[:55]))
            continue
        try:
            data = json.loads(txt)
        except Exception as je:
            diag_errs.append('%s: JSON %s' % (host, str(je)[:40]))
            continue
        if not isinstance(data, dict) or 'elements' not in data:
            diag_errs.append('%s: sin elements' % host)
            continue
        elems = data.get('elements') or []
        remark = str(data.get('remark') or '')
        if require_nonempty and len(elems) == 0:
            diag_errs.append('%s: 0 elem (%s)' % (host, remark[:40] if remark else 'vacío'))
            continue
        if ('timed out' in remark.lower() or 'runtime error' in remark.lower()) and len(elems) == 0:
            diag_errs.append('%s: %s' % (host, remark[:45]))
            continue
        data['_diag'] = ''
        return data
    return {'elements': [], '_diag': ' | '.join(diag_errs[:3])}


def _fetch_osm_map_api(bb, timeout_ms=9000):
    """Descarga directa desde OpenStreetMap API v1.1 (map.json): ~1 segundo, sin cola ni 429 de Overpass."""
    s, w, n, e = bb['south'], bb['west'], bb['north'], bb['east']
    # Solo usar para bboxes compactos (< 0.04 deg^2, aprox radio <= 1800 m)
    if (n - s) * (e - w) > 0.04:
        return None
    url = 'https://api.openstreetmap.org/api/0.6/map.json?bbox=%.6f,%.6f,%.6f,%.6f' % (w, s, e, n)
    try:
        txt = http_get_text(url, timeout_ms=timeout_ms)
        if not txt:
            return None
        data = json.loads(txt)
        if isinstance(data, dict) and isinstance(data.get('elements'), list) and len(data['elements']) > 0:
            data['_diag'] = ''
            return data
    except Exception:
        return None
    return None


def fetch_overpass_osm(bb, layers_cfg):
    # 0. Caché local rápida (60 min) -> re-importaciones instantáneas en 0,05 s
    cpath = _osm_cache_path(bb, layers_cfg)
    if cpath and os.path.isfile(cpath):
        try:
            import time as _t
            if (_t.time() - os.path.getmtime(cpath)) < 3600.0:
                with open(cpath, 'r') as fh:
                    cached = json.loads(fh.read())
                if isinstance(cached, dict) and (cached.get('elements') or []):
                    return cached
        except Exception:
            pass

    s, w, n, e = bb['south'], bb['west'], bb['north'], bb['east']
    bbox_str = '%.6f,%.6f,%.6f,%.6f' % (s, w, n, e)

    # 1. Fuente ultrarrápida primaria: OpenStreetMap API v1.1 map.json (~1-2 segundos, 99.9% uptime)
    res = _fetch_osm_map_api(bb, timeout_ms=9000)

    # 2. Fallback a Overpass (sin regexes lentos ~, timeout 13s) si map.json no estuvo disponible
    if not res or not (res.get('elements') or []):
        parts = []
        if layers_cfg.get('buildings', True):
            parts.append('way["building"](%s);' % bbox_str)
        if layers_cfg.get('roads', True):
            parts.append('way["highway"](%s);' % bbox_str)
        if layers_cfg.get('water', True):
            parts.append('way["natural"="water"](%s);way["waterway"](%s);' % (bbox_str, bbox_str))
        if layers_cfg.get('green_areas', True) or layers_cfg.get('trees', True):
            parts.append('way["leisure"="park"](%s);way["landuse"="grass"](%s);node["natural"="tree"](%s);' % (bbox_str, bbox_str, bbox_str))
        if not parts:
            return {'elements': []}
        q_main = '[out:json][timeout:12];(%s);out body;>;out skel qt;' % ''.join(parts)
        res = _query_overpass_once(q_main, timeout_ms=13000, require_nonempty=True, max_mirrors=4)

    # 3. Complemento liviano para relaciones gigantes de agua (embalses/ríos recortados en servidor)
    if layers_cfg.get('water', True) and isinstance(res, dict):
        try:
            q_water = (
                '[out:json][timeout:6];('
                'relation["natural"="water"](%s);'
                'relation["water"](%s);'
                'relation["waterway"="riverbank"](%s);'
                ');out geom(%s);' % (bbox_str, bbox_str, bbox_str, bbox_str)
            )
            wres = _query_overpass_once(q_water, timeout_ms=9500, require_nonempty=False, max_mirrors=3)
            if isinstance(wres, dict):
                w_elems = wres.get('elements') or []
                if w_elems:
                    res.setdefault('elements', []).extend(w_elems)
        except Exception:
            pass

    # Guardar en caché local si trajo elementos
    if cpath and isinstance(res, dict) and (res.get('elements') or []):
        try:
            with open(cpath, 'w') as fh:
                fh.write(json.dumps(res))
        except Exception:
            pass

    return res


def _assemble_relation_outer_rings(rel, ways_by_id, nodes_by_id, bb, rot_deg, terrain=None):
    """Une los ways 'outer' (tanto por refs como por 'geometry' de out geom(bbox)) en polígonos 2D cerrados."""
    coord_segs = []
    for m in (rel.get('members') or []):
        if m.get('type') != 'way':
            continue
        role = m.get('role', '')
        if role not in ('', 'outer'):
            continue
        # Formato out geom(bbox): Overpass incluye None (null) para nodos fuera del bbox -> dividir en tramos limpios
        geom = m.get('geometry')
        if isinstance(geom, list) and len(geom) >= 2:
            cur_g = []
            for g in geom:
                if isinstance(g, dict) and 'lat' in g and 'lon' in g:
                    cur_g.append(latlng_to_local(float(g['lat']), float(g['lon']), bb, rot_deg))
                else:
                    if len(cur_g) >= 2:
                        coord_segs.append(cur_g)
                    cur_g = []
            if len(cur_g) >= 2:
                coord_segs.append(cur_g)
            continue
        # Formato clásico por ref -> ways_by_id -> nodes_by_id
        nds = ways_by_id.get(m.get('ref'))
        if nds and len(nds) >= 2:
            pts = []
            for nid in nds:
                nd = nodes_by_id.get(nid)
                if nd is not None:
                    pts.append(latlng_to_local(nd[0], nd[1], bb, rot_deg))
            if len(pts) >= 2:
                coord_segs.append(pts)

    def _close_pt(a, b):
        return math.hypot(a[0] - b[0], a[1] - b[1]) < 1.5

    rings = []
    while coord_segs:
        chain = coord_segs.pop(0)
        changed = True
        while changed and not _close_pt(chain[0], chain[-1]):
            changed = False
            for idx, sg in enumerate(coord_segs):
                if _close_pt(sg[0], chain[-1]):
                    chain.extend(sg[1:])
                    coord_segs.pop(idx)
                    changed = True
                    break
                elif _close_pt(sg[-1], chain[-1]):
                    chain.extend(list(reversed(sg))[1:])
                    coord_segs.pop(idx)
                    changed = True
                    break
                elif _close_pt(sg[-1], chain[0]):
                    chain = sg[:-1] + chain
                    coord_segs.pop(idx)
                    changed = True
                    break
                elif _close_pt(sg[0], chain[0]):
                    chain = list(reversed(sg))[:-1] + chain
                    coord_segs.pop(idx)
                    changed = True
                    break

        if len(chain) < 3:
            continue

        # Si la costa de un gran embalse/río quedó abierta por out geom(bbox), cerrarla por el lado de menor cota (el agua)
        if not _close_pt(chain[0], chain[-1]):
            r_far = max(bb['hx'], bb['hy']) * 2.5
            a0 = math.atan2(chain[0][1], chain[0][0])
            a1 = math.atan2(chain[-1][1], chain[-1][0])
            # Probar ambos cierres (arco CCW vs CW) y elegir el que cubre el terreno más bajo (lecho de agua)
            def _make_closed(sign):
                poly = list(chain)
                da = (a0 - a1) % (2.0 * math.pi)
                if sign < 0:
                    da = da - 2.0 * math.pi
                steps = 12
                for k in range(steps + 1):
                    ang = a1 + da * (float(k) / float(steps))
                    poly.append((math.cos(ang) * r_far, math.sin(ang) * r_far))
                return poly

            c_ccw = _make_closed(1)
            c_cw = _make_closed(-1)
            if terrain is not None:
                # Muestrear punto medio hacia afuera de cada arco para ver qué lado es agua (cota más baja)
                am_ccw = a1 + ((a0 - a1) % (2.0 * math.pi)) * 0.5
                am_cw = am_ccw + math.pi
                r_test = min(bb['hx'], bb['hy']) * 0.65
                z_ccw = sample_terrain_z(terrain, math.cos(am_ccw) * r_test, math.sin(am_ccw) * r_test)
                z_cw = sample_terrain_z(terrain, math.cos(am_cw) * r_test, math.sin(am_cw) * r_test)
                chain = c_ccw if z_ccw <= z_cw else c_cw
            else:
                chain = c_ccw

        rings.append(chain)
    return rings


def _simplify_and_subdivide_chain(chain, min_step=2.5, max_step=10.0):
    """Simplifica micro-vértices y subdivide tramos largos para adaptación suave a la pendiente."""
    if len(chain) < 2:
        return chain
    simp = [chain[0]]
    for i in range(1, len(chain) - 1):
        if math.hypot(chain[i][0] - simp[-1][0], chain[i][1] - simp[-1][1]) >= min_step:
            simp.append(chain[i])
    if math.hypot(chain[-1][0] - simp[-1][0], chain[-1][1] - simp[-1][1]) >= 0.5:
        simp.append(chain[-1])
    elif len(simp) == 1:
        simp.append(chain[-1])

    dense = [simp[0]]
    for i in range(len(simp) - 1):
        ax, ay = simp[i]
        bx, by = simp[i + 1]
        L = math.hypot(bx - ax, by - ay)
        subs = max(1, int(math.ceil(L / max_step)))
        for s_i in range(1, subs + 1):
            f = float(s_i) / float(subs)
            dense.append((ax + (bx - ax) * f, ay + (by - ay) * f))
    return dense


def _split_sharp_corners(chain, min_cos=-0.55):
    """Divide una polilínea solo en quiebres muy cerrados (< ~123°) para preservar curvas suaves continuas."""
    if len(chain) < 3:
        return [chain]
    out = []
    cur = [chain[0], chain[1]]
    for i in range(1, len(chain) - 1):
        ax, ay = chain[i][0] - chain[i - 1][0], chain[i][1] - chain[i - 1][1]
        bx, by = chain[i + 1][0] - chain[i][0], chain[i + 1][1] - chain[i][1]
        La = math.hypot(ax, ay)
        Lb = math.hypot(bx, by)
        if La > 1e-4 and Lb > 1e-4:
            cos_a = (ax * bx + ay * by) / (La * Lb)
            if cos_a < min_cos:
                out.append(cur)
                cur = [chain[i], chain[i + 1]]
                continue
        cur.append(chain[i + 1])
    if len(cur) >= 2:
        out.append(cur)
    return out


def _merge_connected_segs(seg_list, tol=0.65):
    """Une tramos consecutivos del mismo ancho en una sola polilínea continua (rotondas y camineros circulares)."""
    if not seg_list:
        return []
    buckets = {}
    for item in seg_list:
        coords = item[0]
        if len(coords) < 2:
            continue
        key = item[1:]
        buckets.setdefault(key, []).append(list(coords))

    merged_out = []
    for key, chains in buckets.items():
        used = [False] * len(chains)
        for i in range(len(chains)):
            if used[i]:
                continue
            used[i] = True
            cur = list(chains[i])
            changed = True
            while changed:
                changed = False
                if len(cur) >= 4 and math.hypot(cur[0][0] - cur[-1][0], cur[0][1] - cur[-1][1]) < tol:
                    break
                for j in range(len(chains)):
                    if used[j]:
                        continue
                    c = chains[j]
                    if math.hypot(cur[-1][0] - c[0][0], cur[-1][1] - c[0][1]) < tol:
                        cur.extend(c[1:])
                        used[j] = True
                        changed = True
                        break
                    if math.hypot(cur[-1][0] - c[-1][0], cur[-1][1] - c[-1][1]) < tol:
                        cur.extend(list(reversed(c))[1:])
                        used[j] = True
                        changed = True
                        break
                    if math.hypot(cur[0][0] - c[-1][0], cur[0][1] - c[-1][1]) < tol:
                        cur = c[:-1] + cur
                        used[j] = True
                        changed = True
                        break
                    if math.hypot(cur[0][0] - c[0][0], cur[0][1] - c[0][1]) < tol:
                        cur = list(reversed(c))[:-1] + cur
                        used[j] = True
                        changed = True
                        break
            merged_out.append((cur,) + key)
    return merged_out


def _compute_chain_normals(chain, is_closed=False, max_miter=1.20):
    """Calcula normales ingletadas suaves (con continuidad cíclica exacta en anillos cerrados)."""
    pts = chain[:-1] if (is_closed and len(chain) >= 4 and math.hypot(chain[0][0] - chain[-1][0], chain[0][1] - chain[-1][1]) < 1.0) else list(chain)
    n = len(pts)
    if n < 2:
        return [], []
    norms = []
    for i in range(n):
        x, y = pts[i]
        if not is_closed and i == 0:
            dx, dy = pts[1][0] - x, pts[1][1] - y
            L = max(math.hypot(dx, dy), 1e-6)
            nx, ny = -dy / L, dx / L
        elif not is_closed and i == n - 1:
            dx, dy = x - pts[n - 2][0], y - pts[n - 2][1]
            L = max(math.hypot(dx, dy), 1e-6)
            nx, ny = -dy / L, dx / L
        else:
            p_prev = pts[(i - 1) % n]
            p_next = pts[(i + 1) % n]
            dx0, dy0 = x - p_prev[0], y - p_prev[1]
            L0 = max(math.hypot(dx0, dy0), 1e-6)
            n0x, n0y = -dy0 / L0, dx0 / L0
            dx1, dy1 = p_next[0] - x, p_next[1] - y
            L1 = max(math.hypot(dx1, dy1), 1e-6)
            n1x, n1y = -dy1 / L1, dx1 / L1
            mx, my = n0x + n1x, n0y + n1y
            mL = math.hypot(mx, my)
            if mL < 1e-4:
                nx, ny = n0x, n0y
            else:
                mx /= mL
                my /= mL
                denom = max(mx * n0x + my * n0y, 0.78)
                sc = min(max_miter, 1.0 / denom)
                nx, ny = mx * sc, my * sc
        norms.append((nx, ny))
    return pts, norms


def _fix_folded_side(side_pts, center_pts):
    """Evita pliegues/corbatines (bow-ties) en el borde interior de curvas cerradas de camineros y rotondas."""
    m = len(side_pts)
    if m < 3:
        return side_pts
    out = list(side_pts)
    for _pass in range(2):
        for i in range(m - 1):
            tx = center_pts[i + 1][0] - center_pts[i][0]
            ty = center_pts[i + 1][1] - center_pts[i][1]
            sx = out[i + 1][0] - out[i][0]
            sy = out[i + 1][1] - out[i][1]
            if (tx * sx + ty * sy) < 0.0:
                mx = 0.5 * (out[i][0] + out[i + 1][0])
                my = 0.5 * (out[i][1] + out[i + 1][1])
                out[i] = (mx, my)
                out[i + 1] = (mx, my)
    return out


def _build_band_polys(chain, d_inner, d_outer, is_closed=False, return_strips=False, extend_ends_m=0.0):
    """Construye 1 o 2 bandas limpias entre offset d_inner y d_outer sin pliegues en curvas cerradas."""
    pts, norms = _compute_chain_normals(chain, is_closed=is_closed, max_miter=1.15)
    n = len(pts)
    if n < 2:
        return []
    if (not is_closed) and extend_ends_m > 0.0 and n >= 2:
        pts = list(pts)
        dx0, dy0 = pts[1][0] - pts[0][0], pts[1][1] - pts[0][1]
        L0 = math.hypot(dx0, dy0)
        if L0 > 0.2:
            pts[0] = (pts[0][0] - (dx0 / L0) * extend_ends_m, pts[0][1] - (dy0 / L0) * extend_ends_m)
        dx1, dy1 = pts[-1][0] - pts[-2][0], pts[-1][1] - pts[-2][1]
        L1 = math.hypot(dx1, dy1)
        if L1 > 0.2:
            pts[-1] = (pts[-1][0] + (dx1 / L1) * extend_ends_m, pts[-1][1] + (dy1 / L1) * extend_ends_m)

    def _make_poly_and_strip(idxs):
        c_pts = [pts[k] for k in idxs]
        a_side = [(pts[k][0] + norms[k][0] * d_outer, pts[k][1] + norms[k][1] * d_outer) for k in idxs]
        b_side = [(pts[k][0] + norms[k][0] * d_inner, pts[k][1] + norms[k][1] * d_inner) for k in idxs]
        a_side = _fix_folded_side(a_side, c_pts)
        b_side = _fix_folded_side(b_side, c_pts)
        poly = a_side + list(reversed(b_side))
        if return_strips:
            return (poly, a_side, b_side)
        return poly

    if is_closed and n >= 4:
        mid = n // 2
        idx_halves = [list(range(0, mid + 1)), list(range(mid, n)) + [0]]
        return [_make_poly_and_strip(idxs) for idxs in idx_halves]
    else:
        return [_make_poly_and_strip(list(range(n)))]


def _polyline_to_ribbon_poly(chain, half_w):
    """Genera UN solo polígono continuo ingletado para toda la polilínea."""
    polys = _build_band_polys(chain, -half_w, half_w, is_closed=False)
    return polys[0] if polys else None


def _road_segments_to_polys(seg_list, clip_poly, terrain, z_lift, thick_m, is_footpath=False, curb_mode=False):
    """Convierte cada vía o vereda OSM en cintas continuas limpias (anillos cerrados con empalme exacto, veredas solo en los bordes)."""
    merged = _merge_connected_segs(seg_list, tol=0.65)
    out = []
    for item in merged:
        coords = item[0]
        if curb_mode:
            inner_hw = float(item[1])
            outer_hw = float(item[2])
            single_side = (len(item) >= 4 and bool(item[3]))
            ref_hw = max(abs(inner_hw), abs(outer_hw))
        else:
            half_w = float(item[1])
            single_side = False
            ref_hw = half_w

        chains = []
        cur = []
        for i in range(len(coords) - 1):
            clipped = clip_segment_to_convex(coords[i], coords[i + 1], clip_poly)
            if clipped is None:
                if len(cur) >= 2:
                    chains.append(cur)
                cur = []
                continue
            (x0, y0), (x1, y1) = clipped
            if not cur:
                cur = [(x0, y0), (x1, y1)]
            else:
                if math.hypot(x0 - cur[-1][0], y0 - cur[-1][1]) < 0.35:
                    cur.append((x1, y1))
                else:
                    if len(cur) >= 2:
                        chains.append(cur)
                    cur = [(x0, y0), (x1, y1)]
        if len(cur) >= 2:
            chains.append(cur)

        for ch in chains:
            is_closed = (len(ch) >= 4 and math.hypot(ch[0][0] - ch[-1][0], ch[0][1] - ch[-1][1]) < 1.5)
            def _emit_strip(ribbon, a_side, b_side):
                m_st = min(len(a_side), len(b_side))
                if m_st < 2:
                    return
                # Dividir en sub-cintas estrictamente dentro del límite: NUNCA caer en triangulación abanico que cruza curvas de camineros
                cur_a, cur_b = [], []
                def _flush_sub(sa, sb):
                    if len(sa) < 2:
                        return
                    poly_sub = sa + list(reversed(sb))
                    zs = [sample_terrain_z(terrain, p[0], p[1]) for p in sa]
                    out.append({
                        'pts': [[p[0], p[1]] for p in poly_sub],
                        'strip': {'left': [[p[0], p[1]] for p in sa], 'right': [[p[0], p[1]] for p in sb]},
                        'z': sum(zs) / float(len(zs)) + z_lift,
                        'z_lift': z_lift,
                        'thick': thick_m
                    })
                for _k in range(m_st):
                    pa, pb = a_side[_k], b_side[_k]
                    in_a = _point_in_ring_2d(pa[0], pa[1], clip_poly)
                    in_b = _point_in_ring_2d(pb[0], pb[1], clip_poly)
                    in_m = _point_in_ring_2d(0.5 * (pa[0] + pb[0]), 0.5 * (pa[1] + pb[1]), clip_poly)
                    if in_a and in_b:
                        cur_a.append(pa)
                        cur_b.append(pb)
                    elif in_m:
                        # Estación en el borde exacto: proyectar extremo saliente al borde interior seguro
                        seg_ab = clip_segment_to_convex(pa, pb, clip_poly)
                        if seg_ab is not None:
                            cur_a.append(seg_ab[0])
                            cur_b.append(seg_ab[1])
                        else:
                            _flush_sub(cur_a, cur_b)
                            cur_a, cur_b = [], []
                    else:
                        _flush_sub(cur_a, cur_b)
                        cur_a, cur_b = [], []
                _flush_sub(cur_a, cur_b)

            if is_closed:
                min_s = 1.4 if is_footpath else 2.5
                max_s = 5.0 if is_footpath else 6.5
                ch_d = _simplify_and_subdivide_chain(ch, min_step=min_s, max_step=max_s)
                if len(ch_d) >= 4:
                    if curb_mode:
                        if single_side:
                            raw_trips = _build_band_polys(ch_d, inner_hw, outer_hw, is_closed=True, return_strips=True)
                        else:
                            raw_trips = _build_band_polys(ch_d, inner_hw, outer_hw, is_closed=True, return_strips=True) + _build_band_polys(ch_d, -outer_hw, -inner_hw, is_closed=True, return_strips=True)
                    else:
                        raw_trips = _build_band_polys(ch_d, -half_w, half_w, is_closed=True, return_strips=True)
                    for ribbon, a_side, b_side in raw_trips:
                        _emit_strip(ribbon, a_side, b_side)
                continue

            min_s = 1.5 if is_footpath else max(2.5, ref_hw * 0.60)
            max_s = 4.5 if is_footpath else 6.0
            sc_dense = _simplify_and_subdivide_chain(ch, min_step=min_s, max_step=max_s)
            for piece in _split_sharp_corners(sc_dense, min_cos=-0.55):
                if len(piece) < 2:
                    continue
                if curb_mode:
                    if single_side:
                        raw_trips = _build_band_polys(piece, inner_hw, outer_hw, is_closed=False, return_strips=True)
                    else:
                        raw_trips = _build_band_polys(piece, inner_hw, outer_hw, is_closed=False, return_strips=True) + _build_band_polys(piece, -outer_hw, -inner_hw, is_closed=False, return_strips=True)
                else:
                    ext_m = 0.0 if is_footpath else 0.35
                    raw_trips = _build_band_polys(piece, -half_w, half_w, is_closed=False, return_strips=True, extend_ends_m=ext_m)
                for ribbon, a_side, b_side in raw_trips:
                    if not ribbon or len(ribbon) < 4:
                        continue
                    _emit_strip(ribbon, a_side, b_side)
    return out


def _pt_seg_dist2(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    if l2 < 1e-9:
        return (px - ax) ** 2 + (py - ay) ** 2
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
    qx, qy = ax + t * dx, ay + t * dy
    return (px - qx) ** 2 + (py - qy) ** 2


def _point_in_ring_2d(px, py, ring):
    inside = False
    n = len(ring)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / ((yj - yi) if abs(yj - yi) > 1e-12 else 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _trim_sidewalks_at_intersections(sw_segs, paved_segs):
    """Recorta CADA cordón (izquierdo y derecho por separado) evaluando su posición real desplazada contra todas las demás calles y rotondas."""
    if not sw_segs or not paved_segs:
        return sw_segs
    all_road_segs = []
    for r_idx, item in enumerate(paved_segs):
        coords = item[0]
        hw = float(item[1])
        for i in range(len(coords) - 1):
            ax, ay = coords[i]
            bx, by = coords[i + 1]
            r = hw + 0.35
            all_road_segs.append((r_idx, ax, ay, bx, by, r * r, min(ax, bx) - r, max(ax, bx) + r, min(ay, by) - r, max(ay, by) + r))

    out = []
    for item in sw_segs:
        coords, inner_hw, outer_hw = item[0], float(item[1]), float(item[2])
        is_closed = (len(coords) >= 4 and math.hypot(coords[0][0] - coords[-1][0], coords[0][1] - coords[-1][1]) < 1.5)
        dense = _simplify_and_subdivide_chain(coords, min_step=1.8, max_step=4.0)
        pts_c, norms_c = _compute_chain_normals(dense, is_closed=is_closed, max_miter=1.15)
        if len(pts_c) < 2:
            continue
        if is_closed:
            pts_c = list(pts_c) + [pts_c[0]]
            norms_c = list(norms_c) + [norms_c[0]]

        own_indices = set()
        if len(coords) >= 2:
            p0, p1 = coords[0], coords[-1]
            for r_idx, p_item in enumerate(paved_segs):
                pc = p_item[0]
                if len(pc) >= 2:
                    if (math.hypot(pc[0][0] - p0[0], pc[0][1] - p0[1]) < 0.25 and math.hypot(pc[-1][0] - p1[0], pc[-1][1] - p1[1]) < 0.25):
                        own_indices.add(r_idx)

        mid_hw = 0.5 * (inner_hw + outer_hw)
        for sign, d_in, d_out in ((1.0, inner_hw, outer_hw), (-1.0, -outer_hw, -inner_hw)):
            cur = []
            for k in range(len(pts_c)):
                cx, cy = pts_c[k]
                nx, ny = norms_c[k]
                # Evaluar la posición REAL del borde del cordón contra cualquier otra calzada
                qx = cx + nx * (sign * mid_hw)
                qy = cy + ny * (sign * mid_hw)
                in_cross = False
                for r_idx, ax, ay, bx, by, r2, x0, x1, y0, y1 in all_road_segs:
                    if r_idx in own_indices:
                        continue
                    if x0 <= qx <= x1 and y0 <= qy <= y1:
                        if _pt_seg_dist2(qx, qy, ax, ay, bx, by) < r2:
                            in_cross = True
                            break
                if in_cross:
                    if len(cur) >= 2:
                        out.append((cur, d_in, d_out, True))
                    cur = []
                else:
                    cur.append((cx, cy))
            if len(cur) >= 2:
                out.append((cur, d_in, d_out, True))
    return out


def _filter_clean_trees(raw_trees, paved_segs, dirt_segs, fp_segs, bridges, buildings, waters, min_tree_dist=4.5):
    """Filtra árboles para que NUNCA aparezcan sobre calles, veredas, camineros, puentes, edificios, agua ni encima de otros árboles."""
    road_ex = []
    for seg_list, extra in ((paved_segs, 2.2), (dirt_segs, 1.4), (fp_segs, 0.9)):
        for item in seg_list:
            coords = item[0]
            r = float(item[1]) + extra
            r2 = r * r
            for i in range(len(coords) - 1):
                ax, ay = coords[i]
                bx, by = coords[i + 1]
                road_ex.append((ax, ay, bx, by, r2, min(ax, bx) - r, max(ax, bx) + r, min(ay, by) - r, max(ay, by) + r))
    for br in (bridges or []):
        bpts = br.get('pts') or []
        r = float(br.get('width_m', 6.0)) * 0.5 + 2.0
        r2 = r * r
        for i in range(len(bpts) - 1):
            ax, ay = bpts[i][0], bpts[i][1]
            bx, by = bpts[i + 1][0], bpts[i + 1][1]
            road_ex.append((ax, ay, bx, by, r2, min(ax, bx) - r, max(ax, bx) + r, min(ay, by) - r, max(ay, by) + r))

    poly_ex = []
    for b in (buildings or []):
        ring = b.get('footprint') or []
        if len(ring) >= 3:
            xs = [p[0] for p in ring]
            ys = [p[1] for p in ring]
            poly_ex.append((min(xs) - 1.0, max(xs) + 1.0, min(ys) - 1.0, max(ys) + 1.0, ring))
    for w in (waters or []):
        if isinstance(w, dict) and w.get('kind') != 'stream':
            ring = w.get('pts') or []
            if len(ring) >= 3:
                xs = [p[0] for p in ring]
                ys = [p[1] for p in ring]
                poly_ex.append((min(xs), max(xs), min(ys), max(ys), ring))

    clean = []
    min_d2 = float(min_tree_dist) ** 2
    for tr in raw_trees:
        tx, ty = float(tr['x']), float(tr['y'])
        too_close = False
        for ct in clean:
            if (tx - ct['x']) ** 2 + (ty - ct['y']) ** 2 < min_d2:
                too_close = True
                break
        if too_close:
            continue
        on_road = False
        for ax, ay, bx, by, r2, x0, x1, y0, y1 in road_ex:
            if x0 <= tx <= x1 and y0 <= ty <= y1:
                if _pt_seg_dist2(tx, ty, ax, ay, bx, by) < r2:
                    on_road = True
                    break
        if on_road:
            continue
        in_poly = False
        for x0, x1, y0, y1, ring in poly_ex:
            if x0 <= tx <= x1 and y0 <= ty <= y1:
                if _point_in_ring_2d(tx, ty, ring):
                    in_poly = True
                    break
        if in_poly:
            continue
        clean.append(tr)
    return clean


def build_vectors_from_osm(osm_json, bb, terrain, cfg):
    elems = (osm_json or {}).get('elements') or []
    nodes = {}
    ways_by_id = {}
    for el in elems:
        t = el.get('type')
        if t == 'node':
            nodes[el['id']] = (float(el['lat']), float(el['lon']), el.get('tags') or {})
        elif t == 'way':
            ways_by_id[el['id']] = el.get('nodes') or []

    shape = str(cfg.get('shape', 'square'))
    rot_deg = float(cfg.get('rect_angle_deg', 0.0)) if shape == 'rectangle' else 0.0
    default_h = float(cfg.get('building_default_h', 6.0))
    add_sw = (cfg.get('layers') or {}).get('sidewalks', True)
    clip_poly = make_clip_boundary_ccw(bb, shape=shape, inset_m=0.6)

    buildings = []
    paved_segs = []
    dirt_segs = []
    sw_segs = []
    fp_segs = []
    bridges = []
    waters = []
    green_polys = []
    trees = []
    rng = random.Random(42)

    # 1. Árboles explícitos OSM estrictamente dentro del límite
    for nid, (lat, lng, tags) in nodes.items():
        if tags.get('natural') == 'tree':
            x, y = latlng_to_local(lat, lng, bb, rot_deg)
            if in_site_boundary(x, y, bb, shape, margin=-1.0):
                z = sample_terrain_z(terrain, x, y)
                trees.append({'x': x, 'y': y, 'z': z, 'h': rng.uniform(5.5, 9.5), 'species': 'broadleaf'})

    road_widths = {
        'motorway': 11.0, 'trunk': 10.0, 'primary': 8.5, 'secondary': 7.5,
        'tertiary': 6.5, 'residential': 5.8, 'unclassified': 5.2, 'service': 3.8,
        'footway': 2.0, 'path': 1.8, 'cycleway': 2.2, 'pedestrian': 3.5
    }

    # 2. Relaciones multipolígono de agua (ríos, embalses, lagos)
    for el in elems:
        if el.get('type') != 'relation':
            continue
        tags = el.get('tags') or {}
        if tags.get('natural') == 'water' or 'water' in tags or tags.get('waterway') == 'riverbank' or tags.get('landuse') == 'reservoir':
            rings = _assemble_relation_outer_rings(el, ways_by_id, nodes, bb, rot_deg, terrain=terrain)
            for ring in rings:
                # Simplificar anillos masivos de embalses/ríos antes de recortar
                simp_r = [ring[0]]
                for pt in ring[1:]:
                    if math.hypot(pt[0] - simp_r[-1][0], pt[1] - simp_r[-1][1]) >= 2.0:
                        simp_r.append(pt)
                if len(simp_r) < 3:
                    continue
                clipped = clip_polygon_to_convex(simp_r, clip_poly)
                if len(clipped) >= 3:
                    zs = sorted([sample_terrain_z(terrain, p[0], p[1]) for p in clipped])
                    z_med = zs[min(len(zs) - 1, int(len(zs) * 0.72))]
                    waters.append({'kind': 'polygon', 'pts': [[p[0], p[1]] for p in clipped], 'z': z_med})

    # 3. Ways (edificios, calles, puentes, agua, parques)
    for el in elems:
        if el.get('type') != 'way':
            continue
        tags = el.get('tags') or {}
        coords = []
        if isinstance(el.get('geometry'), list):
            for g in el['geometry']:
                if isinstance(g, dict) and 'lat' in g and 'lon' in g:
                    coords.append(latlng_to_local(float(g['lat']), float(g['lon']), bb, rot_deg))
        else:
            nds = el.get('nodes') or []
            for nid in nds:
                nd = nodes.get(nid)
                if nd is not None:
                    coords.append(latlng_to_local(nd[0], nd[1], bb, rot_deg))
        if len(coords) < 2:
            continue

        # Edificios (recortados al límite del sitio)
        if 'building' in tags and len(coords) >= 3:
            clipped = clip_polygon_to_convex(coords, clip_poly)
            if len(clipped) < 3:
                continue
            z_min = min(sample_terrain_z(terrain, p[0], p[1]) for p in clipped)
            h_m = default_h
            if 'height' in tags:
                try:
                    h_m = float(str(tags['height']).replace('m', '').strip())
                except Exception:
                    pass
            elif 'building:levels' in tags:
                try:
                    h_m = max(3.0, float(tags['building:levels']) * 3.1)
                except Exception:
                    pass
            buildings.append({
                'pts': [[p[0], p[1]] for p in clipped],
                'z_min': z_min,
                'height_m': h_m,
                'roof_shape': tags.get('roof:shape', ''),
                'roof_h': 0.0
            })
            continue

        # Calles y Puentes 3D
        if 'highway' in tags:
            hw = str(tags.get('highway', ''))
            w_m = road_widths.get(hw, 5.5)

            if tags.get('bridge') in ('yes', 'viaduct', '1'):
                is_foot = hw in ('footway', 'path', 'cycleway', 'pedestrian')
                road_z_off = 0.18 if is_foot else 0.28
                # Agrupar segmentos recortados en polilíneas continuas
                chains = []
                cur_chain = []
                for i in range(len(coords) - 1):
                    cseg = clip_segment_to_convex(coords[i], coords[i + 1], clip_poly)
                    if cseg is None:
                        if len(cur_chain) >= 2:
                            chains.append(cur_chain)
                        cur_chain = []
                        continue
                    (x0, y0), (x1, y1) = cseg
                    if not cur_chain:
                        cur_chain = [(x0, y0), (x1, y1)]
                    else:
                        if math.hypot(x0 - cur_chain[-1][0], y0 - cur_chain[-1][1]) < 0.25:
                            cur_chain.append((x1, y1))
                        else:
                            if len(cur_chain) >= 2:
                                chains.append(cur_chain)
                            cur_chain = [(x0, y0), (x1, y1)]
                if len(cur_chain) >= 2:
                    chains.append(cur_chain)

                for ch in chains:
                    # Extender 0.8 m en cada estribo para empalme limpio con la calzada
                    if len(ch) >= 2:
                        dx0, dy0 = ch[1][0] - ch[0][0], ch[1][1] - ch[0][1]
                        L0 = math.hypot(dx0, dy0)
                        if L0 > 0.5:
                            ex0 = (ch[0][0] - (dx0 / L0) * 0.8, ch[0][1] - (dy0 / L0) * 0.8)
                            if in_site_boundary(ex0[0], ex0[1], bb, shape, margin=-0.4):
                                ch[0] = ex0
                        dx1, dy1 = ch[-1][0] - ch[-2][0], ch[-1][1] - ch[-2][1]
                        L1 = math.hypot(dx1, dy1)
                        if L1 > 0.5:
                            ex1 = (ch[-1][0] + (dx1 / L1) * 0.8, ch[-1][1] + (dy1 / L1) * 0.8)
                            if in_site_boundary(ex1[0], ex1[1], bb, shape, margin=-0.4):
                                ch[-1] = ex1

                    # Subdividir tramos largos (> 12 m) para arco suave
                    dense = [ch[0]]
                    for k in range(len(ch) - 1):
                        ax, ay = ch[k]
                        bx, by = ch[k + 1]
                        seg_l = math.hypot(bx - ax, by - ay)
                        subs = max(1, int(math.ceil(seg_l / 12.0)))
                        for s_i in range(1, subs + 1):
                            f = float(s_i) / float(subs)
                            dense.append((ax + (bx - ax) * f, ay + (by - ay) * f))

                    # Longitud acumulada y elevaciones de estribos al ras de la calle
                    cum = [0.0]
                    for k in range(1, len(dense)):
                        cum.append(cum[-1] + math.hypot(dense[k][0] - dense[k - 1][0], dense[k][1] - dense[k - 1][1]))
                    total_l = max(cum[-1], 1.0)
                    z_start = sample_terrain_z(terrain, dense[0][0], dense[0][1]) + road_z_off
                    z_end = sample_terrain_z(terrain, dense[-1][0], dense[-1][1]) + road_z_off
                    max_arch = min(1.8, total_l * 0.025) if total_l > 12.0 else 0.0

                    br_pts = []
                    for k, (px, py) in enumerate(dense):
                        t = cum[k] / total_l
                        zg = sample_terrain_z(terrain, px, py)
                        # Interpolación lineal entre estribos + arco suave (0 en los extremos -> conexión perfecta)
                        z_linear = z_start + (z_end - z_start) * t
                        z_deck = max(z_linear + math.sin(math.pi * t) * max_arch, zg + road_z_off)
                        br_pts.append([px, py, z_deck, zg])
                    if len(br_pts) >= 2:
                        bridges.append({
                            'pts': br_pts,
                            'width_m': w_m,
                            'is_footway': is_foot
                        })
                continue

            if hw in ('footway', 'path', 'cycleway', 'pedestrian'):
                fp_segs.append((coords, w_m * 0.5))
            elif tags.get('surface') in ('dirt', 'unpaved', 'gravel', 'earth', 'sand'):
                dirt_segs.append((coords, w_m * 0.5))
            else:
                paved_segs.append((coords, w_m * 0.5))
                if add_sw and w_m >= 5.0:
                    sw_segs.append((coords, w_m * 0.5 + 0.05, w_m * 0.5 + 1.60))
            continue

        # Agua (polígonos y arroyos estrictamente recortados)
        if (tags.get('natural') == 'water' or 'water' in tags or tags.get('waterway') == 'riverbank' or tags.get('landuse') == 'reservoir') and len(coords) >= 3:
            clipped = clip_polygon_to_convex(coords, clip_poly)
            if len(clipped) >= 3:
                zs = sorted([sample_terrain_z(terrain, p[0], p[1]) for p in clipped])
                z_med = zs[min(len(zs) - 1, int(len(zs) * 0.72))]
                waters.append({'kind': 'polygon', 'pts': [[p[0], p[1]] for p in clipped], 'z': z_med})
            continue
        if 'waterway' in tags:
            w_m = 9.0 if tags.get('waterway') == 'river' else 3.5
            st_pts = []
            for i in range(len(coords) - 1):
                cseg = clip_segment_to_convex(coords[i], coords[i + 1], clip_poly)
                if cseg is not None:
                    (x0, y0), (x1, y1) = cseg
                    if not st_pts:
                        st_pts.append([x0, y0, sample_terrain_z(terrain, x0, y0)])
                    st_pts.append([x1, y1, sample_terrain_z(terrain, x1, y1)])
            if len(st_pts) >= 2:
                waters.append({'kind': 'stream', 'pts': st_pts, 'width_m': w_m})
            continue

        # Áreas verdes estrictamente recortadas al límite del sitio
        if (tags.get('leisure') in ('park', 'garden', 'pitch') or tags.get('landuse') in ('forest', 'grass', 'meadow', 'recreation_ground', 'village_green')) and len(coords) >= 3:
            clipped = clip_polygon_to_convex(coords, clip_poly)
            if len(clipped) < 3:
                continue
            z_avg = sum(sample_terrain_z(terrain, p[0], p[1]) for p in clipped) / float(len(clipped))
            green_polys.append({'pts': [[p[0], p[1]] for p in clipped], 'z': z_avg})

            xs = [p[0] for p in clipped]
            ys = [p[1] for p in clipped]
            n_trees = min(10, max(2, int(float(cfg.get('tree_density', 0.6)) * 8)))
            species_choices = ['broadleaf', 'jacaranda', 'pindo', 'pine']
            for _ in range(n_trees):
                tx = rng.uniform(min(xs), max(xs))
                ty = rng.uniform(min(ys), max(ys))
                if in_site_boundary(tx, ty, bb, shape, margin=-2.0) and _point_in_ring_2d(tx, ty, clipped):
                    trees.append({
                        'x': tx, 'y': ty, 'z': sample_terrain_z(terrain, tx, ty),
                        'h': rng.uniform(5.0, 10.5), 'species': rng.choice(species_choices)
                    })

    roads_polys = {
        'sidewalks': _road_segments_to_polys(_trim_sidewalks_at_intersections(sw_segs, paved_segs), clip_poly, terrain, 0.86, 0.65, is_footpath=False, curb_mode=True),
        'footpaths': _road_segments_to_polys(fp_segs, clip_poly, terrain, 0.22, 0.65, is_footpath=True, curb_mode=False),
        'dirt': _road_segments_to_polys(dirt_segs, clip_poly, terrain, 0.30, 0.70, is_footpath=False, curb_mode=False),
        'paved': _road_segments_to_polys(paved_segs, clip_poly, terrain, 0.36, 0.75, is_footpath=False, curb_mode=False)
    }

    clean_trees = _filter_clean_trees(trees, paved_segs, dirt_segs, fp_segs, bridges, buildings, waters, min_tree_dist=4.5)

    return {
        'buildings': buildings,
        'roads_polys': roads_polys,
        'bridges': bridges,
        'water': waters,
        'green_areas_polys': green_polys,
        'trees': clean_trees
    }


def run_full_gis_download(cfg, status_cb=None):
    def _log(msg):
        if status_cb is not None:
            try:
                status_cb(msg)
            except Exception:
                pass

    bb = compute_bbox(
        cfg.get('lat', -27.3306),
        cfg.get('lng', -55.8667),
        cfg.get('radius_m', 250),
        cfg.get('shape', 'square'),
        cfg.get('rect_ratio', 1.6)
    )
    layers = cfg.get('layers') or {}
    need_sat = bool(layers.get('terrain', True) and (layers.get('satellite', False) or cfg.get('terrain_coloring') == 'satellite'))

    _log(u'Descargando DEM, satélite y vectores OSM en paralelo...')
    box = {'terrain': None, 'sat': '', 'osm': {'elements': []}}

    def _job_dem():
        box['terrain'] = fetch_elevation_grid(
            bb,
            grid_res=cfg.get('grid_res', 36),
            z_exag=cfg.get('z_exaggeration', 1.0),
            smooth_passes=cfg.get('smooth_passes', 1)
        )

    def _job_sat():
        if need_sat:
            box['sat'] = fetch_satellite_base64(bb)

    def _job_osm():
        box['osm'] = fetch_overpass_osm(bb, layers)

    if HAS_DOTNET_NET:
        ts = []
        for fn in (_job_dem, _job_sat, _job_osm):
            t = Thread(ThreadStart(fn))
            t.IsBackground = True
            t.Start()
            ts.append(t)
        for t in ts:
            t.Join()
    else:
        _job_dem()
        _job_sat()
        _job_osm()

    if box['terrain'] is None:
        box['terrain'] = fetch_elevation_grid(bb, grid_res=cfg.get('grid_res', 36))

    _log(u'Recortando geometría al límite del sitio...')
    return build_payload_from_raw(cfg, bb, box['terrain'], box['sat'], box['osm'])


def build_payload_from_raw(cfg, bb, terrain, sat_b64, osm_json):
    vec = build_vectors_from_osm(osm_json, bb, terrain, cfg)
    step_m = float(cfg.get('contour_step_m', 1.0))
    shape = str(cfg.get('shape', 'square'))
    clip_poly = make_clip_boundary_ccw(bb, shape=shape, inset_m=0.6)
    contours = build_contours_ms(terrain, step_m, clip_poly=clip_poly)
    stepped = build_stepped_layers(terrain, step_m, shape) if str(cfg.get('terrain_mode')) == 'stepped' else []

    return {
        'config': cfg,
        'bb': bb,
        'terrain': terrain,
        'satellite_jpg': sat_b64,
        'contours': contours,
        'stepped_layers': stepped,
        'buildings': vec['buildings'],
        'roads_polys': vec['roads_polys'],
        'bridges': vec['bridges'],
        'water': vec['water'],
        'green_areas_polys': vec['green_areas_polys'],
        'trees': vec['trees'],
        'overture_count': 0,
        'canopy_source': 'OSM',
        '_raw_osm': osm_json,
        'osm_diag': str((osm_json or {}).get('_diag') or '')
    }
