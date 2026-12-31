"""Offline & live 10-map chokepoint benchmark for Zathras Chokepoint Algorithm v3.

Usage:
    python tools_for_ai_support/benchmark_chokepoints.py --proto
    python tools_for_ai_support/benchmark_chokepoints.py --live
    python tools_for_ai_support/benchmark_chokepoints.py --proto --verbose
"""

from __future__ import annotations

import argparse
import base64
import heapq
import json
import math
import sys
import time
from collections import deque
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from app import map_bench  # noqa: E402

DOMAINS = ("bot", "vehicle", "hover", "climber", "amphibious", "sea")
DOMAIN_ROW_KEY = {
    "bot": "bot_rows",
    "vehicle": "vehicle_rows",
    "hover": "hover_rows",
    "climber": "climber_rows",
    "amphibious": "amphibious_rows",
    "sea": "sea_shallow_rows",
}

TARGET_DIM = 160
DEAD_END_TAG_AREA_ELMOS2 = 1_800_000.0
MIN_DEPOSIT_POCKET_AREA_ELMOS2 = 60_000.0
SEA_MIN_OPEN_FRACTION = 0.06


def decode_heightmap(hm: dict[str, Any] | None) -> tuple[int, int, float, float, bytes]:
    if not hm or not hm.get("values_b64"):
        return 0, 0, 0.0, 0.0, b""
    return (
        int(hm["w"]),
        int(hm["h"]),
        float(hm["min_height"]),
        float(hm["max_height"]),
        base64.b64decode(hm["values_b64"]),
    )


def sample_elev(hm_tuple: tuple[int, int, float, float, bytes], wx: float, wz: float, mw: float, mh: float) -> float:
    hw, hh, min_h, max_h, raw = hm_tuple
    if hw <= 0 or hh <= 0 or not raw or mw <= 0 or mh <= 0:
        return 0.0
    gx = max(0, min(hw - 1, int((wx / mw) * hw)))
    gz = max(0, min(hh - 1, int((wz / mh) * hh)))
    return min_h + (raw[gz * hw + gx] / 255.0) * (max_h - min_h)


def bresenham_cells(x0: int, z0: int, x1: int, z1: int) -> list[tuple[int, int]]:
    cells: list[tuple[int, int]] = []
    dx, dz = abs(x1 - x0), abs(z1 - z0)
    sx, sz = (1 if x0 < x1 else -1), (1 if z0 < z1 else -1)
    err = dx - dz
    x, z = x0, z0
    while True:
        cells.append((x, z))
        if x == x1 and z == z1:
            break
        e2 = 2 * err
        if e2 > -dz:
            err -= dz
            x += sx
        if e2 < dx:
            err += dx
            z += sz
    return cells


def _line_clear(obs: list[list[bool]], p1: tuple[int, int], p2: tuple[int, int]) -> bool:
    for x, z in bresenham_cells(p1[0], p1[1], p2[0], p2[1]):
        if obs[z][x]:
            return False
    return True


def _load_clean_domain_grid(
    domain: str,
    rows: list[str],
    w: int,
    h: int,
    cs: float,
    target_dim: int = TARGET_DIM,
) -> tuple[int, int, float, list[list[bool]], list[list[int]], float]:
    if not rows or w <= 0 or h <= 0:
        return 0, 0, cs, [], [], 0.0
    step = max(1, (max(w, h) + target_dim - 1) // target_dim)
    gw = (w + step - 1) // step
    gh = (h + step - 1) // step
    gcs = cs * step
    obs = [[False] * gw for _ in range(gh)]
    open_cnt = 0
    for gz in range(gh):
        z0 = gz * step
        z1 = min(h, z0 + step)
        for gx in range(gw):
            x0 = gx * step
            x1 = min(w, x0 + step)
            c1 = sum(1 for sz in range(z0, z1) for sx in range(x0, x1) if rows[sz][sx] == "1")
            tot = (z1 - z0) * (x1 - x0)
            is_obs = c1 < tot
            obs[gz][gx] = is_obs
            if not is_obs:
                open_cnt += 1
    if domain == "sea" and open_cnt < SEA_MIN_OPEN_FRACTION * gw * gh:
        return 0, 0, gcs, [], [], 0.0

    # Keep significant open connected components (>= max(20, 1% of total open cells)).
    comp = [[-1] * gw for _ in range(gh)]
    comps: list[list[tuple[int, int]]] = []
    tot_open = 0
    for z in range(gh):
        for x in range(gw):
            if obs[z][x] or comp[z][x] != -1:
                continue
            cid = len(comps)
            comp[z][x] = cid
            q = deque([(x, z)])
            cells = [(x, z)]
            while q:
                cx, cz = q.popleft()
                for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, nz = cx + dx, cz + dz
                    if 0 <= nx < gw and 0 <= nz < gh and not obs[nz][nx] and comp[nz][nx] == -1:
                        comp[nz][nx] = cid
                        q.append((nx, nz))
                        cells.append((nx, nz))
            tot_open += len(cells)
            comps.append(cells)
    if tot_open == 0:
        return 0, 0, gcs, [], [], 0.0
    min_open_comp = max(20, tot_open // 100)
    for cells in comps:
        if len(cells) < min_open_comp:
            for cx, cz in cells:
                obs[cz][cx] = True

    # Label 4-connected obstacle components and remove tiny decorative specks / isolated hillocks.
    oc = [[-1] * gw for _ in range(gh)]
    oc_list = []
    for z in range(gh):
        for x in range(gw):
            if not obs[z][x] or oc[z][x] != -1:
                continue
            oid = len(oc_list)
            oc[z][x] = oid
            q = deque([(x, z)])
            cells = [(x, z)]
            border = False
            minx = maxx = x
            minz = maxz = z
            while q:
                cx, cz = q.popleft()
                if cx == 0 or cz == 0 or cx == gw - 1 or cz == gh - 1:
                    border = True
                if cx < minx:
                    minx = cx
                if cx > maxx:
                    maxx = cx
                if cz < minz:
                    minz = cz
                if cz > maxz:
                    maxz = cz
                for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, nz = cx + dx, cz + dz
                    if 0 <= nx < gw and 0 <= nz < gh and obs[nz][nx] and oc[nz][nx] == -1:
                        oc[nz][nx] = oid
                        q.append((nx, nz))
                        cells.append((nx, nz))
            oc_list.append((oid, border, cells, minx, maxx, minz, maxz))

    for oid, border, cells, minx, maxx, minz, maxz in oc_list:
        if border:
            continue
        diam_e = max(maxx - minx + 1, maxz - minz + 1) * gcs
        area_e2 = len(cells) * gcs * gcs
        if diam_e < 260.0 and area_e2 < 55_000.0:
            for cx, cz in cells:
                obs[cz][cx] = False
                oc[cz][cx] = -1
            continue
        if area_e2 < 75_000.0 and diam_e < 450.0:
            max_steps = int(math.ceil(1.65 * diam_e / gcs))
            vis = set(cells)
            q = deque((cx, cz, 0) for cx, cz in cells)
            hit_other = False
            while q:
                cx, cz, d = q.popleft()
                if d >= max_steps:
                    continue
                for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, nz = cx + dx, cz + dz
                    if not (0 <= nx < gw and 0 <= nz < gh) or (nx, nz) in vis:
                        continue
                    if obs[nz][nx] and oc[nz][nx] != oid:
                        hit_other = True
                        break
                    vis.add((nx, nz))
                    q.append((nx, nz, d + 1))
                if hit_other:
                    break
            if not hit_other:
                for cx, cz in cells:
                    obs[cz][cx] = False
                    oc[cz][cx] = -1

    return gw, gh, gcs, obs, oc, tot_open * gcs * gcs


def _compute_edt(obs: list[list[bool]], gw: int, gh: int) -> list[list[float]]:
    dist = [[1e9] * gw for _ in range(gh)]
    hq: list[tuple[float, int, int, int, int]] = []
    for z in range(gh):
        for x in range(gw):
            if obs[z][x]:
                if any(
                    0 <= x + dx < gw and 0 <= z + dz < gh and not obs[z + dz][x + dx]
                    for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1))
                ):
                    dist[z][x] = 0.0
                    hq.append((0.0, x, z, x, z))
            else:
                if x == 0:
                    dist[z][x] = 1.0
                    hq.append((1.0, x, z, -1, z))
                elif x == gw - 1:
                    dist[z][x] = 1.0
                    hq.append((1.0, x, z, gw, z))
                elif z == 0:
                    dist[z][x] = 1.0
                    hq.append((1.0, x, z, x, -1))
                elif z == gh - 1:
                    dist[z][x] = 1.0
                    hq.append((1.0, x, z, x, gh))
    heapq.heapify(hq)
    while hq:
        d, x, z, sx, sz = heapq.heappop(hq)
        if d > dist[z][x] + 1e-5:
            continue
        for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
            nx, nz = x + dx, z + dz
            if 0 <= nx < gw and 0 <= nz < gh and not obs[nz][nx]:
                nd = math.hypot(nx - sx, nz - sz)
                if nd + 1e-5 < dist[nz][nx]:
                    dist[nz][nx] = nd
                    heapq.heappush(hq, (nd, nx, nz, sx, sz))
    return dist


def _zhang_suen_thin_clean(obs: list[list[bool]], gw: int, gh: int) -> list[list[int]]:
    img = [[0 if obs[z][x] else 1 for x in range(gw)] for z in range(gh)]
    for x in range(gw):
        img[0][x] = img[gh - 1][x] = 0
    for z in range(gh):
        img[z][0] = img[z][gw - 1] = 0
    changed = True
    while changed:
        changed = False
        for step in (0, 1):
            to_del = []
            for z in range(1, gh - 1):
                for x in range(1, gw - 1):
                    if img[z][x] == 0:
                        continue
                    p2, p3, p4, p5 = img[z - 1][x], img[z - 1][x + 1], img[z][x + 1], img[z + 1][x + 1]
                    p6, p7, p8, p9 = img[z + 1][x], img[z + 1][x - 1], img[z][x - 1], img[z - 1][x - 1]
                    b = p2 + p3 + p4 + p5 + p6 + p7 + p8 + p9
                    if b < 2 or b > 6:
                        continue
                    seq = (p2, p3, p4, p5, p6, p7, p8, p9, p2)
                    if sum(1 for i in range(8) if seq[i] == 0 and seq[i + 1] == 1) != 1:
                        continue
                    if step == 0:
                        if p2 * p4 * p6 != 0 or p4 * p6 * p8 != 0:
                            continue
                    else:
                        if p2 * p4 * p8 != 0 or p2 * p6 * p8 != 0:
                            continue
                    to_del.append((x, z))
            if to_del:
                changed = True
                for x, z in to_del:
                    img[z][x] = 0
    for z in range(1, gh - 1):
        for x in range(1, gw - 1):
            if img[z][x] == 0:
                continue
            p2, p3, p4, p5 = img[z - 1][x], img[z - 1][x + 1], img[z][x + 1], img[z + 1][x + 1]
            p6, p7, p8, p9 = img[z + 1][x], img[z + 1][x - 1], img[z][x - 1], img[z - 1][x - 1]
            b = p2 + p3 + p4 + p5 + p6 + p7 + p8 + p9
            if b == 2 and ((p2 and p4) or (p4 and p6) or (p6 and p8) or (p8 and p2)):
                img[z][x] = 0
            elif b == 3:
                seq = (p2, p3, p4, p5, p6, p7, p8, p9, p2)
                if sum(1 for i in range(8) if seq[i] == 0 and seq[i + 1] == 1) == 1:
                    if (
                        (p2 and p4 and not p7)
                        or (p4 and p6 and not p9)
                        or (p6 and p8 and not p3)
                        or (p8 and p2 and not p5)
                    ):
                        img[z][x] = 0
    return img


def _crossing_number(p: tuple[int, int], spix: set[tuple[int, int]]) -> int:
    x, z = p
    ring = (
        1 if (x, z - 1) in spix else 0,
        1 if (x + 1, z - 1) in spix else 0,
        1 if (x + 1, z) in spix else 0,
        1 if (x + 1, z + 1) in spix else 0,
        1 if (x, z + 1) in spix else 0,
        1 if (x - 1, z + 1) in spix else 0,
        1 if (x - 1, z) in spix else 0,
        1 if (x - 1, z - 1) in spix else 0,
    )
    return sum(1 for i in range(8) if ring[i] == 0 and ring[(i + 1) & 7] == 1)


def _cast_portal_anchors(
    obs: list[list[bool]],
    oc: list[list[int]],
    gw: int,
    gh: int,
    gcs: float,
    px: float,
    pz: float,
    tx: float,
    tz: float,
    max_steps: int = 180,
) -> tuple[float, tuple[float, float], tuple[float, float], int, int] | None:
    best = None
    base_ang = math.atan2(tx, -tz)
    for deg in (-24, -16, -8, 0, 8, 16, 24):
        ang = base_ang + math.radians(deg)
        nx, nz = math.cos(ang), math.sin(ang)
        pts = []
        cids = []
        for sign in (1.0, -1.0):
            ax, az = px, pz
            cid = -99
            for s in range(1, max_steps + 1):
                fx = px + sign * nx * s * 0.5
                fz = pz + sign * nz * s * 0.5
                ix, iz = int(round(fx)), int(round(fz))
                if ix < 0 or ix >= gw or iz < 0 or iz >= gh:
                    ax = max(0.0, min(gw - 1.0, fx))
                    az = max(0.0, min(gh - 1.0, fz))
                    cid = -1 if iz < 0 else (-2 if iz >= gh else (-3 if ix < 0 else -4))
                    break
                if obs[iz][ix]:
                    ax, az = fx, fz
                    cid = oc[iz][ix]
                    break
            else:
                pts = []
                break
            pts.append((ax, az))
            cids.append(cid)
        if len(pts) == 2:
            w_e = math.hypot(pts[0][0] - pts[1][0], pts[0][1] - pts[1][1]) * gcs
            if best is None or w_e < best[0]:
                best = (w_e, (pts[0][0] * gcs, pts[0][1] * gcs), (pts[1][0] * gcs, pts[1][1] * gcs), cids[0], cids[1])
    return best


def _pocket_area_status(
    obs: list[list[bool]],
    gw: int,
    gh: int,
    gcs: float,
    start: tuple[int, int],
    blocked: set[tuple[int, int]],
    deposits: list[tuple[float, float]],
    max_area_elmos2: float,
) -> tuple[bool, float, bool]:
    cell_area = max(1.0, gcs * gcs)
    max_cells = max(4, min(2500, int(math.ceil(max_area_elmos2 / cell_area))))
    vis = {start}
    q = deque([start])
    min_x = start[0] * gcs
    max_x = min_x + gcs
    min_z = start[1] * gcs
    max_z = min_z + gcs
    while q:
        if len(vis) > max_cells:
            return False, len(vis) * cell_area, False
        cx, cz = q.popleft()
        wx, wz = cx * gcs, cz * gcs
        if wx < min_x:
            min_x = wx
        if wx + gcs > max_x:
            max_x = wx + gcs
        if wz < min_z:
            min_z = wz
        if wz + gcs > max_z:
            max_z = wz + gcs
        for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, nz = cx + dx, cz + dz
            if 0 <= nx < gw and 0 <= nz < gh and not obs[nz][nx] and (nx, nz) not in blocked and (nx, nz) not in vis:
                vis.add((nx, nz))
                q.append((nx, nz))
    has_deposit = False
    for dx_w, dz_w in deposits:
        if dx_w < min_x or dx_w > max_x or dz_w < min_z or dz_w > max_z:
            continue
        gx = max(0, min(gw - 1, int(dx_w / gcs)))
        gz = max(0, min(gh - 1, int(dz_w / gcs)))
        if (gx, gz) in vis:
            has_deposit = True
            break
    return True, len(vis) * cell_area, has_deposit


def _axis_of(a1: tuple[float, float], a2: tuple[float, float]) -> tuple[float, float]:
    dx, dz = a2[0] - a1[0], a2[1] - a1[1]
    l = max(1e-5, math.hypot(dx, dz))
    return (dx / l, dz / l)


def extract_domain_chokes(
    domain: str,
    rows: list[str],
    w: int,
    h: int,
    cs: float,
    hm_tuple: tuple[int, int, float, float, bytes],
    deposits: list[tuple[float, float]] | None = None,
) -> list[dict[str, Any]]:
    gw, gh, gcs, obs, oc, total_open_area = _load_clean_domain_grid(domain, rows, w, h, cs, TARGET_DIM)
    if gw == 0 or total_open_area <= 0:
        return []
    mw, mh = w * cs, h * cs
    dist = _compute_edt(obs, gw, gh)
    skel = _zhang_suen_thin_clean(obs, gw, gh)
    spix = {(x, z) for z in range(gh) for x in range(gw) if skel[z][x] == 1}

    def nbrs(p: tuple[int, int]) -> list[tuple[int, int]]:
        x, z = p
        return [(x + dx, z + dz) for dx in (-1, 0, 1) for dz in (-1, 0, 1) if (dx or dz) and (x + dx, z + dz) in spix]

    # Crossing-number scale-axis hair pruning with visited-set loop guard.
    for _ in range(16):
        leaves = [p for p in spix if _crossing_number(p, spix) == 1]
        removed = False
        for leaf in leaves:
            if leaf not in spix:
                continue
            path = [leaf]
            seen = {leaf}
            cur = leaf
            while True:
                ns = [n for n in nbrs(cur) if n not in seen]
                if not ns or len(ns) > 1:
                    break
                nxt = ns[0]
                seen.add(nxt)
                path.append(nxt)
                if _crossing_number(nxt, spix) >= 3:
                    break
                cur = nxt
            root = path[-1]
            root_r = dist[root[1]][root[0]]
            leaf_r = dist[leaf[1]][leaf[0]]
            euclid = math.hypot(leaf[0] - root[0], leaf[1] - root[1])
            if (euclid + leaf_r < root_r * 1.80) or (euclid * gcs < 340.0):
                for p in path[:-1]:
                    spix.discard(p)
                removed = True
        if not removed:
            break

    # Obstacle-free-disk junction clustering.
    j_pix = [p for p in spix if _crossing_number(p, spix) >= 3]
    j_pix.sort(key=lambda p: dist[p[1]][p[0]], reverse=True)
    merged_nodes: list[list[Any]] = []
    for p in j_pix:
        rp = dist[p[1]][p[0]]
        hit = None
        for mn in merged_nodes:
            d = math.hypot(p[0] - mn[0][0], p[1] - mn[0][1])
            if d <= max(2.2, 0.50 * max(rp, mn[1])) and _line_clear(obs, p, mn[0]):
                hit = mn
                break
        if hit is not None:
            hit[3].add(p)
            if rp > hit[1]:
                hit[0] = p
                hit[1] = rp
        else:
            merged_nodes.append([p, rp, "junction", {p}])

    for mn in merged_nodes:
        c, r = mn[0], mn[1]
        core = max(1.8, min(4.5, 0.28 * r))
        for s in spix:
            if math.hypot(s[0] - c[0], s[1] - c[1]) <= core and _line_clear(obs, s, c):
                mn[3].add(s)

    final_nodes: list[list[Any]] = []
    for nc in merged_nodes:
        hit = next((fn for fn in final_nodes if nc[3] & fn[3]), None)
        if hit is not None:
            hit[3] |= nc[3]
            best = max(hit[3], key=lambda q: dist[q[1]][q[0]])
            hit[0] = best
            hit[1] = dist[best[1]][best[0]]
        else:
            final_nodes.append(nc)
    merged_nodes = final_nodes

    pix_to_node: dict[tuple[int, int], int] = {}
    for nid, nc in enumerate(merged_nodes):
        for p in nc[3]:
            pix_to_node[p] = nid
    for p in list(spix):
        if p not in pix_to_node and _crossing_number(p, spix) == 1:
            nid = len(merged_nodes)
            merged_nodes.append([p, dist[p[1]][p[0]], "leaf", {p}])
            pix_to_node[p] = nid

    edges: list[list[Any]] = []
    visited_edge_pix: set[tuple[int, int]] = set()
    for nid, nc in enumerate(merged_nodes):
        for p in nc[3]:
            for nb in nbrs(p):
                if nb in pix_to_node or nb in visited_edge_pix:
                    continue
                path = [p, nb]
                visited_edge_pix.add(nb)
                cur, prev = nb, p
                end_nid = None
                while True:
                    ns = [n for n in nbrs(cur) if n != prev]
                    node_hits = [n for n in ns if n in pix_to_node and pix_to_node[n] != nid]
                    if node_hits:
                        path.append(node_hits[0])
                        end_nid = pix_to_node[node_hits[0]]
                        break
                    nxt_cands = [n for n in ns if n not in pix_to_node and n not in visited_edge_pix]
                    if not nxt_cands:
                        same_hits = [n for n in ns if n in pix_to_node]
                        if same_hits:
                            path.append(same_hits[0])
                            end_nid = pix_to_node[same_hits[0]]
                        break
                    nxt = nxt_cands[0]
                    visited_edge_pix.add(nxt)
                    path.append(nxt)
                    prev, cur = cur, nxt
                if end_nid is not None and len(path) >= 3:
                    edges.append([nid, end_nid, path])

    # Contract degree-2 corridor kinks and degree-1 fake junctions.
    while True:
        inc: list[list[int]] = [[] for _ in range(len(merged_nodes))]
        for ei, (u, v, _) in enumerate(edges):
            if u < 0:
                continue
            inc[u].append(ei)
            if v != u:
                inc[v].append(ei)
        contracted = False
        for nid in range(len(merged_nodes)):
            if merged_nodes[nid][2] != "junction":
                continue
            d = len(inc[nid])
            if d == 0:
                merged_nodes[nid][2] = "dead"
            elif d == 1:
                merged_nodes[nid][2] = "leaf"
            elif d == 2:
                e1, e2 = inc[nid]
                u1, v1, p1 = edges[e1]
                u2, v2, p2 = edges[e2]
                if u1 == v1 or u2 == v2:
                    continue
                a = u1 if v1 == nid else v1
                b = v2 if u2 == nid else u2
                path1 = p1 if v1 == nid else list(reversed(p1))
                path2 = p2 if u2 == nid else list(reversed(p2))
                edges[e1] = [a, b, path1 + [merged_nodes[nid][0]] + path2]
                edges[e2] = [-1, -1, []]
                merged_nodes[nid][2] = "dead"
                contracted = True
                break
        if not contracted:
            break
    edges = [e for e in edges if e[0] >= 0]

    # Uncovered pure 2-leaf chains and closed rings.
    rem = spix - (set(pix_to_node.keys()) | visited_edge_pix)
    while rem:
        seed = next(iter(rem))
        q = deque([seed])
        comp_p = {seed}
        rem.discard(seed)
        while q:
            c = q.popleft()
            for n in nbrs(c):
                if n in rem:
                    rem.discard(n)
                    comp_p.add(n)
                    q.append(n)
        if len(comp_p) < 10:
            continue
        comp_leaves = [p for p in comp_p if sum(1 for n in nbrs(p) if n in comp_p) == 1]
        start = comp_leaves[0] if comp_leaves else seed
        path = [start]
        seen = {start}
        cur = start
        while True:
            ns = [n for n in nbrs(cur) if n in comp_p and n not in seen]
            if not ns:
                break
            nxt = ns[0]
            seen.add(nxt)
            path.append(nxt)
            cur = nxt
        if len(path) < 8:
            continue
        if comp_leaves:
            n3 = max(1, len(path) // 3)
            p_a = max(path[:n3], key=lambda q: dist[q[1]][q[0]])
            p_b = max(path[-n3:], key=lambda q: dist[q[1]][q[0]])
            u = len(merged_nodes)
            merged_nodes.append([p_a, dist[p_a[1]][p_a[0]], "junction", {p_a}])
            v = len(merged_nodes)
            merged_nodes.append([p_b, dist[p_b[1]][p_b[0]], "junction", {p_b}])
            edges.append([u, v, path])
        else:
            u = len(merged_nodes)
            merged_nodes.append([path[0], dist[path[0][1]][path[0][0]], "ring", {path[0]}])
            edges.append([u, u, path])

    min_w = max(160.0, gcs * 2.0)
    max_w = min(4000.0, min(mw, mh) * 0.45)
    min_side_area = min(340_000.0, max(160_000.0, total_open_area * 0.03))
    dep_pts = deposits or []
    portals: list[dict[str, Any]] = []

    def _find_loop_minima(path_pts: list[tuple[int, int]], srs_vals: list[float]) -> list[int]:
        m = len(srs_vals)
        if m < 6:
            return []
        max_r = max(srs_vals)
        mins: list[int] = []
        win = min(3, m // 3)
        for i in range(m):
            val = srs_vals[i]
            if val > max_r * 0.78:
                continue
            if all(val <= srs_vals[(i - k) % m] and val <= srs_vals[(i + k) % m] for k in range(1, win + 1)):
                if mins:
                    p0, p1 = path_pts[mins[-1]], path_pts[i]
                    if math.hypot(p0[0] - p1[0], p0[1] - p1[1]) * gcs < 450.0:
                        if val < srs_vals[mins[-1]]:
                            mins[-1] = i
                        continue
                mins.append(i)
        if len(mins) >= 2:
            p0, p1 = path_pts[mins[0]], path_pts[mins[-1]]
            if math.hypot(p0[0] - p1[0], p0[1] - p1[1]) * gcs < 450.0:
                if srs_vals[mins[-1]] < srs_vals[mins[0]]:
                    mins[0] = mins[-1]
                mins.pop()
        return mins

    for u, v, path in edges:
        uc, ur, uk, _ = merged_nodes[u]
        vc, vr, vk, _ = merged_nodes[v]
        rs = [dist[p[1]][p[0]] * gcs for p in path]
        srs = [sum(rs[max(0, i - 1) : min(len(rs), i + 2)]) / (min(len(rs), i + 2) - max(0, i - 1)) for i in range(len(rs))]
        ur_e, vr_e = ur * gcs, vr * gcs
        if uk == "ring":
            mins = _find_loop_minima(path, srs)
            if len(mins) >= 2:
                cand_indices = mins
            else:
                step_n = max(6, int(round(1100.0 / gcs)))
                cand_indices = list(range(0, len(path), step_n))
        elif u == v:
            if len(path) * gcs < 1200.0:
                continue
            mins = _find_loop_minima(path, srs)
            cand_indices = mins if mins else [min(range(len(srs)), key=lambda i: srs[i])]
        else:
            if u == v and len(path) * gcs < 1200.0:
                continue
            imin = min(range(len(srs)), key=lambda i: srs[i])
            r_min = srs[imin]
            lo_t = imin
            while lo_t > 0 and srs[lo_t] <= r_min * 1.28:
                lo_t -= 1
            hi_t = imin
            while hi_t < len(srs) - 1 and srs[hi_t] <= r_min * 1.28:
                hi_t += 1
            throat_len_e = math.hypot(path[hi_t][0] - path[lo_t][0], path[hi_t][1] - path[lo_t][1]) * gcs

            def find_end_idx(from_start: bool) -> int | None:
                pts = path if from_start else list(reversed(path))
                vals = srs if from_start else list(reversed(srs))
                center, r_end, kind = (uc, ur_e, uk) if from_start else (vc, vr_e, vk)
                if kind == "leaf":
                    if len(pts) < 14:
                        return None
                    span = max(5, int(len(pts) * 0.45))
                    pk = max(range(0, span), key=lambda i: vals[i])
                    pk_r = vals[pk]
                    app_start = min(len(pts) - 1, max(pk + 4, int(len(pts) * 0.40)))
                    if app_start >= len(pts) - 1:
                        return None
                    app_min_i = min(range(app_start, len(pts)), key=lambda i: vals[i])
                    app_min = vals[app_min_i]
                    if pk_r >= max(195.0, app_min * 1.40):
                        thresh = app_min + 0.68 * (pk_r - app_min)
                        for i in range(app_min_i, pk - 1, -1):
                            if vals[i] >= thresh:
                                return i if from_start else (len(path) - 1 - i)
                    return None
                is_big_room = r_end >= 340.0 and r_end > r_min * 1.45
                if not is_big_room:
                    idx = 0
                    for i, p in enumerate(pts):
                        if math.hypot(p[0] - center[0], p[1] - center[1]) * gcs >= r_end * 0.92:
                            idx = i
                            break
                    return idx if from_start else (len(path) - 1 - idx)
                thresh = min(r_end * 0.62, max(r_min * 1.32, r_min + 0.16 * (r_end - r_min)))
                i_disk = 0
                for i, p in enumerate(pts):
                    if math.hypot(p[0] - center[0], p[1] - center[1]) * gcs >= r_end * 0.80:
                        i_disk = i
                        break
                idx = imin if from_start else (len(path) - 1 - imin)
                for i in range(i_disk, len(pts)):
                    if vals[i] <= thresh:
                        idx = i
                        break
                return idx if from_start else (len(path) - 1 - idx)

            idx_u = find_end_idx(True)
            idx_v = find_end_idx(False)
            cand_indices = []
            if idx_u is not None and idx_v is not None:
                sep_e = math.hypot(path[idx_u][0] - path[idx_v][0], path[idx_u][1] - path[idx_v][1]) * gcs
                u_is_tight = uk == "junction" and ur_e <= 280.0
                v_is_tight = vk == "junction" and vr_e <= 280.0
                keep_both = idx_u < idx_v and (
                    (sep_e >= 360.0 and throat_len_e >= 240.0)
                    or (sep_e >= 440.0 and (u_is_tight or v_is_tight))
                )
                if keep_both:
                    cand_indices = [idx_u, idx_v]
                else:
                    lo, hi = min(idx_u, idx_v), max(idx_u, idx_v)
                    cand_indices = [min(range(lo, hi + 1), key=lambda i: srs[i])]
            elif idx_u is not None:
                cand_indices = [idx_u]
            elif idx_v is not None:
                cand_indices = [idx_v]
            elif r_min < 0.88 * min(ur_e, vr_e):
                cand_indices = [imin]

        for idx in cand_indices:
            p = path[idx]
            i0 = (idx - 3) % len(path) if uk == "ring" else max(0, idx - 3)
            i1 = (idx + 3) % len(path) if uk == "ring" else min(len(path) - 1, idx + 3)
            tx, tz = path[i1][0] - path[i0][0], path[i1][1] - path[i0][1]
            tl = max(1e-5, math.hypot(tx, tz))
            cast = _cast_portal_anchors(obs, oc, gw, gh, gcs, p[0], p[1], tx / tl, tz / tl)
            # If the ray grazed past an obstacle corner into open space (width >> 2*R), snap to throat imin!
            if (cast is None or cast[0] > max(max_w, 2.8 * srs[idx])) and uk != "ring":
                p = path[imin]
                j0, j1 = max(0, imin - 3), min(len(path) - 1, imin + 3)
                jtx, jtz = path[j1][0] - path[j0][0], path[j1][1] - path[j0][1]
                jtl = max(1e-5, math.hypot(jtx, jtz))
                cast = _cast_portal_anchors(obs, oc, gw, gh, gcs, p[0], p[1], jtx / jtl, jtz / jtl)
            if cast is None:
                continue
            w_e, a1, a2, c1, c2 = cast
            if w_e < min_w or w_e > max_w:
                continue
            mx, mz = (a1[0] + a2[0]) * 0.5, (a1[1] + a2[1]) * 0.5
            ax_c = max(0, min(gw - 1, int(round(a1[0] / gcs))))
            az_c = max(0, min(gh - 1, int(round(a1[1] / gcs))))
            bx_c = max(0, min(gw - 1, int(round(a2[0] / gcs))))
            bz_c = max(0, min(gh - 1, int(round(a2[1] / gcs))))
            blocked: set[tuple[int, int]] = set()
            for bx, bz in bresenham_cells(ax_c, az_c, bx_c, bz_c):
                for dz in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        nx, nz = bx + dx, bz + dz
                        if 0 <= nx < gw and 0 <= nz < gh:
                            blocked.add((nx, nz))
            wx, wz = a2[0] - a1[0], a2[1] - a1[1]
            wl = max(1.0, math.hypot(wx, wz))
            nx_v, nz_v = -wz / wl, wx / wl
            po = max(160.0, min(420.0, w_e * 0.45))

            def nearest_open(cx: int, cz: int) -> tuple[int, int] | None:
                for r in range(0, 7):
                    for dz in range(-r, r + 1):
                        for dx in range(-r, r + 1):
                            if r and abs(dx) != r and abs(dz) != r:
                                continue
                            xx, zz = cx + dx, cz + dz
                            if 0 <= xx < gw and 0 <= zz < gh and not obs[zz][xx] and (xx, zz) not in blocked:
                                return (xx, zz)
                return None

            pa = nearest_open(int((mx + nx_v * po) / gcs), int((mz + nz_v * po) / gcs))
            pb = nearest_open(int((mx - nx_v * po) / gcs), int((mz - nz_v * po) / gcs))
            if pa is None or pb is None:
                continue
            bounded_a, area_a, dep_a = _pocket_area_status(obs, gw, gh, gcs, pa, blocked, dep_pts, DEAD_END_TAG_AREA_ELMOS2)
            bounded_b, area_b, dep_b = _pocket_area_status(obs, gw, gh, gcs, pb, blocked, dep_pts, DEAD_END_TAG_AREA_ELMOS2)
            if (bounded_a and area_a < MIN_DEPOSIT_POCKET_AREA_ELMOS2) or (bounded_b and area_b < MIN_DEPOSIT_POCKET_AREA_ELMOS2):
                continue
            if (bounded_a and area_a < min_side_area and not dep_a) or (bounded_b and area_b < min_side_area and not dep_b):
                continue

            direct = max(2.0, math.hypot(pa[0] - pb[0], pa[1] - pb[1]))
            def heur(x: int, z: int) -> float:
                dx, dz = abs(x - pb[0]), abs(z - pb[1])
                return max(dx, dz) + 0.41421356 * min(dx, dz)

            g_score = {pa: 0.0}
            pq = [(heur(*pa), 0.0, pa[0], pa[1])]
            exp = 0
            reached = False
            detour_dist = float("inf")
            while pq:
                _, g, x, z = heapq.heappop(pq)
                if g > g_score.get((x, z), 1e18) + 1e-4:
                    continue
                if (x, z) == pb:
                    reached = True
                    detour_dist = g
                    break
                exp += 1
                if exp >= 900:
                    break
                for dx, dz, c_step in (
                    (1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
                    (1, 1, 1.41421356), (-1, 1, 1.41421356), (1, -1, 1.41421356), (-1, -1, 1.41421356),
                ):
                    xx, zz = x + dx, z + dz
                    if 0 <= xx < gw and 0 <= zz < gh and not obs[zz][xx] and (xx, zz) not in blocked:
                        ng = g + c_step
                        if ng + 1e-4 < g_score.get((xx, zz), 1e18):
                            g_score[(xx, zz)] = ng
                            heapq.heappush(pq, (ng + heur(xx, zz), ng, xx, zz))
            same_obs = c1 >= 0 and c1 == c2
            if reached:
                solo_ratio = min(9.9, detour_dist / direct)
                extra_e = (detour_dist - direct) * gcs
                min_det, min_ext = (1.55, 450.0) if same_obs else (1.22, 220.0)
                if solo_ratio < min_det or extra_e < min_ext:
                    continue
            else:
                solo_ratio = 9.9
            leads_nowhere = (
                (not reached)
                and domain != "sea"
                and ((bounded_a and area_a <= DEAD_END_TAG_AREA_ELMOS2 and not dep_a)
                     or (bounded_b and area_b <= DEAD_END_TAG_AREA_ELMOS2 and not dep_b))
            )
            elev_a = sample_elev(hm_tuple, mx + nx_v * po, mz + nz_v * po, mw, mh)
            elev_b = sample_elev(hm_tuple, mx - nx_v * po, mz - nz_v * po, mw, mh)
            tier = "tight" if w_e <= 500.0 else ("medium" if w_e <= 1050.0 else "corridor")
            portals.append({
                "x": round(mx, 1),
                "z": round(mz, 1),
                "width": round(w_e, 1),
                "domain": domain,
                "domains": [domain],
                "anchors": [[round(a1[0], 1), round(a1[1], 1)], [round(a2[0], 1), round(a2[1], 1)]],
                "axis": _axis_of(a1, a2),
                "solo_detour_ratio": round(solo_ratio, 2),
                "group_detour_ratio": round(solo_ratio, 2),
                "tier": tier,
                "one_way_advantage": round(elev_a - elev_b, 1),
                "leads_nowhere": leads_nowhere,
            })

    dedup: list[dict[str, Any]] = []
    for pr in sorted(portals, key=lambda x: x["width"]):
        too_close = False
        for k in dedup:
            d = math.hypot(pr["x"] - k["x"], pr["z"] - k["z"])
            par = abs(pr["axis"][0] * k["axis"][0] + pr["axis"][1] * k["axis"][1])
            if d < 100.0 or (par >= 0.65 and d < max(200.0, 0.40 * min(pr["width"], k["width"]))):
                too_close = True
                break
        if not too_close:
            dedup.append(pr)
    return dedup


def merge_multi_domain_chokes(per_domain: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    for dom in DOMAINS:
        for ch in per_domain.get(dom, []):
            is_sea = dom == "sea"
            hit = None
            best_d = 1e18
            for m in merged:
                if is_sea != (m["domain"] == "sea"):
                    continue
                w_lo = min(ch["width"], m["width"])
                w_hi = max(ch["width"], m["width"])
                if w_hi > w_lo * 2.2:
                    continue
                par = abs(ch["axis"][0] * m["axis"][0] + ch["axis"][1] * m["axis"][1])
                tol = max(250.0, 0.45 * w_lo) if par >= 0.60 else 110.0
                d = math.hypot(m["x"] - ch["x"], m["z"] - ch["z"])
                if d <= tol and d < best_d:
                    best_d = d
                    hit = m
            if hit is not None:
                if dom not in hit["domains"]:
                    hit["domains"].append(dom)
                if ch["width"] < hit["width"]:
                    hit["x"] = ch["x"]
                    hit["z"] = ch["z"]
                    hit["width"] = ch["width"]
                    hit["anchors"] = ch["anchors"]
                    hit["axis"] = ch["axis"]
                    hit["tier"] = ch["tier"]
                hit["solo_detour_ratio"] = max(hit["solo_detour_ratio"], ch["solo_detour_ratio"])
                hit["group_detour_ratio"] = hit["solo_detour_ratio"]
                hit["leads_nowhere"] = bool(hit.get("leads_nowhere")) and bool(ch.get("leads_nowhere"))
            else:
                merged.append(dict(ch, domains=list(ch["domains"])))
    return merged


def evaluate_predictions(
    map_name: str,
    preds: list[dict[str, Any]],
    ann: dict[str, Any],
    *,
    verbose: bool = False,
) -> dict[str, Any]:
    manuals = ann.get("manual_chokepoints", [])
    bads = [r for r in ann.get("zathras_reviews", []) if r.get("status") == "bad"]
    bad_hits = []
    for b in bads:
        b_dom = str(b.get("domain") or "bot").lower()
        hit = next(
            (p for p in preds if math.hypot(p["x"] - b["x"], p["z"] - b["z"]) <= 220.0
             and b_dom in (p.get("domains") or [p.get("domain", "bot")])),
            None,
        )
        if hit is not None:
            bad_hits.append((b, hit))
    matched = 0
    for m in manuals:
        m_doms = set(m.get("domains") or [m.get("domain", "bot")])
        tol = max(280.0, 0.45 * float(m.get("width") or 0.0))
        if any(
            math.hypot(p["x"] - m["x"], p["z"] - m["z"]) <= tol
            and (not p.get("domains") or bool(m_doms & set(p["domains"])))
            for p in preds
        ):
            matched += 1
    prec_hits = sum(
        1
        for p in preds
        if any(
            math.hypot(p["x"] - m["x"], p["z"] - m["z"]) <= max(280.0, 0.45 * float(m.get("width") or 0.0))
            for m in manuals
        )
    )
    if verbose and bad_hits:
        for b, hit in bad_hits:
            det = hit.get("solo_detour_ratio", hit.get("detour_ratio"))
            print(f"    BAD HIT on {map_name}: bad=({b['x']:.0f},{b['z']:.0f}) vs pred=({hit['x']:.0f},{hit['z']:.0f}) w={hit['width']:.0f} dom={hit['domains']} detour={det}")
    return {
        "map_name": map_name,
        "preds": len(preds),
        "manual": len(manuals),
        "matched": matched,
        "prec_hits": prec_hits,
        "bad_total": len(bads),
        "bad_hits": len(bad_hits),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark Zathras chokepoint detection across annotated maps.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--proto", action="store_true", help="Run Python v3 skeleton prototype on cached terrain grids.")
    group.add_argument("--live", action="store_true", help="Evaluate actual passages in cached survey.json.")
    parser.add_argument("--maps", nargs="*", help="Optional map name substrings to filter.")
    parser.add_argument("--verbose", action="store_true", help="Print per-bad-hit details.")
    args = parser.parse_args()

    ann_dir = REPO_ROOT / "projects" / "Zathras" / "map-annotations"
    files = sorted(ann_dir.glob("*.json"))
    if args.maps:
        needles = [s.lower() for s in args.maps]
        files = [f for f in files if any(n in json.loads(f.read_text(encoding="utf-8")).get("map_name", "").lower() for n in needles)]

    t_all = time.perf_counter()
    totals = {"preds": 0, "manual": 0, "matched": 0, "prec_hits": 0, "bad_total": 0, "bad_hits": 0}
    print(f"{'Map':24s} | {'Pred':>4s} | {'Recall':>14s} | {'Prec':>13s} | {'BadHits':>7s} | {'Algo':>9s} | {'ms':>5s}")
    print("-" * 96)
    for p in files:
        ann = json.loads(p.read_text(encoding="utf-8"))
        mn = ann["map_name"]
        cd = map_bench.map_cache_dir(REPO_ROOT / "data", mn)
        sv = json.loads((cd / "survey.json").read_text(encoding="utf-8"))
        t0 = time.perf_counter()
        if args.proto:
            tg = sv["map_survey"]["terrain_grid"]
            raw_deps = sv["map_survey"].get("metal_spots") or []
            dep_pts = [
                (float(d["x"]), float(d["z"]))
                for d in raw_deps
                if isinstance(d, dict) and "x" in d and "z" in d
            ]
            hm = json.loads((cd / "heightmap.json").read_text(encoding="utf-8")) if (cd / "heightmap.json").is_file() else None
            hm_tuple = decode_heightmap(hm)
            per_dom: dict[str, list[dict[str, Any]]] = {}
            for dom in DOMAINS:
                rows = tg.get(DOMAIN_ROW_KEY[dom]) or []
                if rows:
                    per_dom[dom] = extract_domain_chokes(dom, rows, tg["w"], tg["h"], tg["cell_size"], hm_tuple, deposits=dep_pts)
            preds = merge_multi_domain_chokes(per_dom)
            algo = "proto-v3"
        else:
            preds = []
            for ps in sv["map_survey"].get("passages", []):
                row = dict(ps)
                if "domains" not in row:
                    row["domains"] = [row.get("domain", "bot")]
                preds.append(row)
            algo = str(sv.get("algo_version") or "legacy-v1")
        ms = (time.perf_counter() - t0) * 1000.0
        res = evaluate_predictions(mn, preds, ann, verbose=args.verbose)
        r_pct = (100.0 * res["matched"] / res["manual"]) if res["manual"] else 100.0
        p_pct = (100.0 * res["prec_hits"] / res["preds"]) if res["preds"] else 0.0
        print(f"{mn:24s} | {res['preds']:4d} | {res['matched']:3d}/{res['manual']:3d} ({r_pct:4.0f}%) | {res['prec_hits']:3d}/{res['preds']:3d} ({p_pct:3.0f}%) | {res['bad_hits']:3d}/{res['bad_total']:3d} | {algo:>9s} | {ms:5.0f}")
        for k in totals:
            totals[k] += res[k]

    r_all = (100.0 * totals["matched"] / totals["manual"]) if totals["manual"] else 100.0
    p_all = (100.0 * totals["prec_hits"] / totals["preds"]) if totals["preds"] else 0.0
    print("-" * 96)
    print(f"{'TOTAL':24s} | {totals['preds']:4d} | {totals['matched']:3d}/{totals['manual']:3d} ({r_all:4.0f}%) | {totals['prec_hits']:3d}/{totals['preds']:3d} ({p_all:3.0f}%) | {totals['bad_hits']:3d}/{totals['bad_total']:3d} | {'':>9s} | {(time.perf_counter()-t_all)*1000.0:5.0f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
