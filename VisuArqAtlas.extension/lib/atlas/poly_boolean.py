# -*- coding: utf-8 -*-
"""Motor booleano 2D en Python puro (compatible con IronPython 2.7) para unión y diferencia exacta de polígonos urbanos."""
from __future__ import division

import math


def _signed_area(ring):
    n = len(ring)
    if n < 3:
        return 0.0
    a = 0.0
    for i in range(n):
        x0, y0 = ring[i]
        x1, y1 = ring[(i + 1) % n]
        a += x0 * y1 - x1 * y0
    return 0.5 * a


def _clean_input_ring(ring, min_dist=0.05):
    if not ring or len(ring) < 3:
        return []
    out = []
    md2 = min_dist * min_dist
    for p in ring:
        px, py = float(p[0]), float(p[1])
        if not out:
            out.append((px, py))
        else:
            dx = px - out[-1][0]
            dy = py - out[-1][1]
            if dx * dx + dy * dy >= md2:
                out.append((px, py))
    while len(out) > 2:
        dx = out[0][0] - out[-1][0]
        dy = out[0][1] - out[-1][1]
        if dx * dx + dy * dy < md2:
            out.pop()
        else:
            break
    if len(out) < 3:
        return []
    area = _signed_area(out)
    if abs(area) < 0.05:
        return []
    if area < 0.0:
        out.reverse()
    return out


def _bbox(ring):
    xs = [p[0] for p in ring]
    ys = [p[1] for p in ring]
    return (min(xs), min(ys), max(xs), max(ys))


def _bbox_overlap(b1, b2, pad=0.05):
    return not (b1[2] + pad < b2[0] or b2[2] + pad < b1[0] or b1[3] + pad < b2[1] or b2[3] + pad < b1[1])


def _point_in_ring(px, py, ring):
    inside = False
    n = len(ring)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > py) != (yj > py):
            denom = yj - yi
            if abs(denom) > 1e-12:
                if px < (xj - xi) * (py - yi) / denom + xi:
                    inside = not inside
        j = i
    return inside


def _point_in_any(px, py, polys_with_bb):
    for ring, bb in polys_with_bb:
        if px < bb[0] or px > bb[2] or py < bb[1] or py > bb[3]:
            continue
        if _point_in_ring(px, py, ring):
            return True
    return False


def _seg_intersections(ax, ay, bx, by, cx, cy, dx, dy, eps=1e-7):
    """Retorna (ts_on_ab, us_on_cd) para cruce propio, toque de extremo o solapamiento colineal."""
    rx, ry = bx - ax, by - ay
    sx, sy = dx - cx, dy - cy
    r_len2 = rx * rx + ry * ry
    s_len2 = sx * sx + sy * sy
    if r_len2 < 1e-12 or s_len2 < 1e-12:
        return (), ()
    rxs = rx * sy - ry * sx
    qpx, qpy = cx - ax, cy - ay
    qpxr = qpx * ry - qpy * rx

    # Colineales o casi paralelos
    if abs(rxs) < 1e-9 * math.sqrt(r_len2 * s_len2):
        if abs(qpxr) > 1e-4 * math.sqrt(r_len2):
            return (), ()
        # Proyectar C y D sobre AB, y A y B sobre CD
        inv_r2 = 1.0 / r_len2
        t_c = ((cx - ax) * rx + (cy - ay) * ry) * inv_r2
        t_d = ((dx - ax) * rx + (dy - ay) * ry) * inv_r2
        ts = []
        if eps < t_c < 1.0 - eps:
            ts.append(t_c)
        if eps < t_d < 1.0 - eps:
            ts.append(t_d)
        inv_s2 = 1.0 / s_len2
        u_a = ((ax - cx) * sx + (ay - cy) * sy) * inv_s2
        u_b = ((bx - cx) * sx + (by - cy) * sy) * inv_s2
        us = []
        if eps < u_a < 1.0 - eps:
            us.append(u_a)
        if eps < u_b < 1.0 - eps:
            us.append(u_b)
        return ts, us

    t = (qpx * sy - qpy * sx) / rxs
    u = qpxr / rxs
    if -eps <= t <= 1.0 + eps and -eps <= u <= 1.0 + eps:
        ts = [t] if (eps < t < 1.0 - eps) else []
        us = [u] if (eps < u < 1.0 - eps) else []
        return ts, us
    return (), ()


def _simplify_traced_loop(pts, min_seg=0.16, collin_sin=0.008):
    """Elimina vértices colineales y micro-segmentos preservando la geometría limpia."""
    if not pts or len(pts) < 3:
        return []
    work = list(pts)
    # 1. Eliminar vértices casi colineales
    for _pass in range(2):
        n = len(work)
        if n < 4:
            break
        nxt = []
        for i in range(n):
            a = work[i - 1]
            b = work[i]
            c = work[(i + 1) % n]
            abx, aby = b[0] - a[0], b[1] - a[1]
            bcx, bcy = c[0] - b[0], c[1] - b[1]
            La = math.hypot(abx, aby)
            Lb = math.hypot(bcx, bcy)
            if La < 1e-6 or Lb < 1e-6:
                continue
            cross = abs(abx * bcy - aby * bcx)
            dot = abx * bcx + aby * bcy
            if dot > 0.0 and (cross / (La * Lb)) < collin_sin:
                continue
            nxt.append(b)
        work = nxt
    # 2. Colapsar micro-aristas menores a min_seg
    md2 = min_seg * min_seg
    cleaned = []
    for p in work:
        if not cleaned:
            cleaned.append(p)
        else:
            dx = p[0] - cleaned[-1][0]
            dy = p[1] - cleaned[-1][1]
            if dx * dx + dy * dy >= md2:
                cleaned.append(p)
    while len(cleaned) > 2:
        dx = cleaned[0][0] - cleaned[-1][0]
        dy = cleaned[0][1] - cleaned[-1][1]
        if dx * dx + dy * dy < md2:
            cleaned.pop()
        else:
            break
    return cleaned if len(cleaned) >= 3 else []


def _arrange_and_extract(subj_rings, clip_rings, mode='union', min_outer_area=0.25, min_hole_area=0.35):
    """Arreglo planar 2D exacto para unión (mode='union') o diferencia (mode='diff')."""
    subj_bb = [(r, _bbox(r)) for r in subj_rings if len(r) >= 3]
    if not subj_bb:
        return []
    clip_bb = [(r, _bbox(r)) for r in (clip_rings or []) if len(r) >= 3]

    # Recolectar todas las aristas con su AABB
    edges = []  # (ax, ay, bx, by, x0, y0, x1, y1)
    for r, _ in subj_bb:
        n = len(r)
        for i in range(n):
            a = r[i]
            b = r[(i + 1) % n]
            if (b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2 > 1e-6:
                edges.append((a[0], a[1], b[0], b[1], min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])))
    for r, _ in clip_bb:
        n = len(r)
        for i in range(n):
            a = r[i]
            b = r[(i + 1) % n]
            if (b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2 > 1e-6:
                edges.append((a[0], a[1], b[0], b[1], min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])))

    ne = len(edges)
    if ne < 3:
        return []

    # Grilla espacial para encontrar pares de aristas que se cruzan en O(N)
    cell = 10.0
    inv_c = 1.0 / cell
    grid = {}
    for idx, e in enumerate(edges):
        cx0 = int(math.floor((e[4] - 0.05) * inv_c))
        cx1 = int(math.floor((e[6] + 0.05) * inv_c))
        cy0 = int(math.floor((e[5] - 0.05) * inv_c))
        cy1 = int(math.floor((e[7] + 0.05) * inv_c))
        for cx in range(cx0, cx1 + 1):
            for cy in range(cy0, cy1 + 1):
                grid.setdefault((cx, cy), []).append(idx)

    splits = [[] for _ in range(ne)]
    tested = set()
    for bucket in grid.values():
        nb = len(bucket)
        if nb < 2:
            continue
        for bi in range(nb):
            i = bucket[bi]
            ei = edges[i]
            for bj in range(bi + 1, nb):
                j = bucket[bj]
                pair = (i, j) if i < j else (j, i)
                if pair in tested:
                    continue
                tested.add(pair)
                ej = edges[j]
                if ei[6] + 0.02 < ej[4] or ej[6] + 0.02 < ei[4] or ei[7] + 0.02 < ej[5] or ej[7] + 0.02 < ei[5]:
                    continue
                ts, us = _seg_intersections(ei[0], ei[1], ei[2], ei[3], ej[0], ej[1], ej[2], ej[3])
                if ts:
                    splits[i].extend(ts)
                if us:
                    splits[j].extend(us)

    # Dividir cada arista y cuantizar vértices a 2 mm
    scale = 500.0  # 1 / 0.002 m
    inv_scale = 0.002

    def _qpt(x, y):
        return (int(round(x * scale)), int(round(y * scale)))

    unique_segs = {}  # (ka, kb) ordenado -> True
    for idx, e in enumerate(edges):
        ax, ay, bx, by = e[0], e[1], e[2], e[3]
        ts = splits[idx]
        if not ts:
            ka = _qpt(ax, ay)
            kb = _qpt(bx, by)
            if ka != kb:
                key = (ka, kb) if ka < kb else (kb, ka)
                unique_segs[key] = True
        else:
            ts_sorted = [0.0] + sorted(ts) + [1.0]
            prev_t = 0.0
            prev_k = _qpt(ax, ay)
            dx, dy = bx - ax, by - ay
            for t in ts_sorted[1:]:
                if t - prev_t < 1e-6:
                    continue
                cur_k = _qpt(ax + dx * t, ay + dy * t)
                if cur_k != prev_k:
                    key = (prev_k, cur_k) if prev_k < cur_k else (cur_k, prev_k)
                    unique_segs[key] = True
                    prev_k = cur_k
                prev_t = t

    def _is_inside(px, py):
        if mode == 'diff':
            if not _point_in_any(px, py, subj_bb):
                return False
            return not _point_in_any(px, py, clip_bb)
        return _point_in_any(px, py, subj_bb)

    # Filtrar solo aristas de frontera (interior a la izquierda, exterior a la derecha)
    outgoing = {}  # ku -> list of (kv, angle_uv)
    for ka, kb in unique_segs.keys():
        ax, ay = ka[0] * inv_scale, ka[1] * inv_scale
        bx, by = kb[0] * inv_scale, kb[1] * inv_scale
        dx, dy = bx - ax, by - ay
        L = math.hypot(dx, dy)
        if L < 0.004:
            continue
        mx, my = 0.5 * (ax + bx), 0.5 * (ay + by)
        nx, ny = -dy / L, dx / L
        eps = min(0.010, L * 0.25)
        in_l = _is_inside(mx + nx * eps, my + ny * eps)
        in_r = _is_inside(mx - nx * eps, my - ny * eps)
        if in_l and not in_r:
            ang = math.atan2(dy, dx)
            outgoing.setdefault(ka, []).append((kb, ang))
        elif in_r and not in_l:
            ang = math.atan2(-dy, -dx)
            outgoing.setdefault(kb, []).append((ka, ang))

    if not outgoing:
        return []

    # Trazar ciclos cerrados abrazando el interior a la izquierda (giro mínimo CCW desde arista entrante)
    used_edges = set()
    raw_loops = []
    two_pi = 2.0 * math.pi

    for start_u, outs in outgoing.items():
        for next_v, _ in outs:
            if (start_u, next_v) in used_edges:
                continue
            loop_keys = [start_u]
            prev_u = start_u
            curr_v = next_v
            used_edges.add((prev_u, curr_v))
            guard = 20000
            closed = False
            while guard > 0:
                guard -= 1
                if curr_v == start_u:
                    closed = True
                    break
                loop_keys.append(curr_v)
                cand = outgoing.get(curr_v)
                if not cand:
                    break
                # Ángulo de regreso (curr_v -> prev_u)
                ang_back = math.atan2(prev_u[1] - curr_v[1], prev_u[0] - curr_v[0])
                best_w = None
                best_turn = 1e9
                for w, ang_out in cand:
                    if (curr_v, w) in used_edges:
                        continue
                    # Giro CCW desde ang_back -> el más pequeño mantiene el interior a la izquierda sin auto-cruzar
                    turn = (ang_out - ang_back) % two_pi
                    if turn < 1e-9:
                        turn = two_pi
                    if turn < best_turn:
                        best_turn = turn
                        best_w = w
                if best_w is None:
                    break
                used_edges.add((curr_v, best_w))
                prev_u = curr_v
                curr_v = best_w

            if closed and len(loop_keys) >= 3:
                pts = [(k[0] * inv_scale, k[1] * inv_scale) for k in loop_keys]
                simp = _simplify_traced_loop(pts, min_seg=0.16, collin_sin=0.008)
                if len(simp) >= 3:
                    raw_loops.append(simp)

    if not raw_loops:
        return []

    # Clasificar en exteriores (CCW, área > 0) y huecos (CW, área < 0)
    outers = []
    holes = []
    for lp in raw_loops:
        area = _signed_area(lp)
        if area >= min_outer_area:
            outers.append({'outer': lp, 'holes': [], '_area': area, '_bb': _bbox(lp)})
        elif area <= -min_hole_area:
            holes.append((lp, abs(area), _bbox(lp)))

    if not outers:
        return []

    # Asignar cada hueco al exterior más pequeño que lo contiene
    outers.sort(key=lambda d: d['_area'])
    for h_ring, _, h_bb in holes:
        hx, hy = h_ring[0]
        for o in outers:
            obb = o['_bb']
            if h_bb[0] < obb[0] - 0.05 or h_bb[2] > obb[2] + 0.05 or h_bb[1] < obb[1] - 0.05 or h_bb[3] > obb[3] + 0.05:
                continue
            if _point_in_ring(hx, hy, o['outer']):
                o['holes'].append(h_ring)
                break

    return [{'outer': o['outer'], 'holes': o['holes']} for o in outers]


def union_polygons(rings, min_outer_area=0.25, min_hole_area=0.35):
    """Une todos los polígonos 2D que se solapan o tocan en componentes conexas sin costuras interiores."""
    cleaned = []
    for r in (rings or []):
        cr = _clean_input_ring(r, min_dist=0.05)
        if cr:
            cleaned.append(cr)
    n = len(cleaned)
    if n == 0:
        return []
    if n == 1:
        return [{'outer': cleaned[0], 'holes': []}]

    bbs = [_bbox(r) for r in cleaned]
    parent = list(range(n))

    def _find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _unite(a, b):
        ra, rb = _find(a), _find(b)
        if ra != rb:
            parent[ra] = rb

    # Agrupar por AABB usando grilla espacial
    cell = 20.0
    inv_c = 1.0 / cell
    grid = {}
    for i, bb in enumerate(bbs):
        x0 = int(math.floor((bb[0] - 0.1) * inv_c))
        x1 = int(math.floor((bb[2] + 0.1) * inv_c))
        y0 = int(math.floor((bb[1] - 0.1) * inv_c))
        y1 = int(math.floor((bb[3] + 0.1) * inv_c))
        for cx in range(x0, x1 + 1):
            for cy in range(y0, y1 + 1):
                grid.setdefault((cx, cy), []).append(i)

    for bucket in grid.values():
        nb = len(bucket)
        if nb < 2:
            continue
        for bi in range(nb):
            i = bucket[bi]
            for bj in range(bi + 1, nb):
                j = bucket[bj]
                if _bbox_overlap(bbs[i], bbs[j], pad=0.05):
                    _unite(i, j)

    comps = {}
    for i in range(n):
        comps.setdefault(_find(i), []).append(cleaned[i])

    result = []
    for comp_rings in comps.values():
        if len(comp_rings) == 1:
            result.append({'outer': comp_rings[0], 'holes': []})
        else:
            merged = _arrange_and_extract(
                comp_rings, None, mode='union',
                min_outer_area=min_outer_area, min_hole_area=min_hole_area
            )
            if merged:
                result.extend(merged)
            else:
                for r in comp_rings:
                    result.append({'outer': r, 'holes': []})
    return result


def subtract_polygons(subject_rings, clip_rings, min_outer_area=1.2, min_hole_area=0.35):
    """Resta clip_rings de subject_rings (ej. recorta veredas contra calles unidas para eliminar fragmentos en cruces)."""
    subjs = [_clean_input_ring(r, min_dist=0.05) for r in (subject_rings or [])]
    subjs = [r for r in subjs if r]
    if not subjs:
        return []
    clips = [_clean_input_ring(r, min_dist=0.05) for r in (clip_rings or [])]
    clips = [r for r in clips if r]
    if not clips:
        return union_polygons(subjs, min_outer_area=min_outer_area, min_hole_area=min_hole_area)

    clip_bbs = [_bbox(r) for r in clips]

    # Agrupar subject_rings por componentes conexas y solo recortar contra los clips que solapan su AABB
    u_subjs = union_polygons(subjs, min_outer_area=0.20, min_hole_area=min_hole_area)
    result = []
    for item in u_subjs:
        outer = item['outer']
        sbb = _bbox(outer)
        near_clips = [clips[i] for i, cbb in enumerate(clip_bbs) if _bbox_overlap(sbb, cbb, pad=0.05)]
        if not near_clips:
            if abs(_signed_area(outer)) >= min_outer_area:
                result.append(item)
            continue
        # Incluir huecos originales como clips adicionales para preservarlos
        all_clips = list(near_clips)
        for h in item.get('holes') or []:
            h_ccw = list(reversed(h)) if _signed_area(h) < 0.0 else h
            all_clips.append(h_ccw)
        diffed = _arrange_and_extract(
            [outer], all_clips, mode='diff',
            min_outer_area=min_outer_area, min_hole_area=min_hole_area
        )
        if diffed:
            result.extend(diffed)
    return result
