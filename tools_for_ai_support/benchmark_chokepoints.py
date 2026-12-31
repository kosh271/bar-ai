"""Offline & live 10-map chokepoint benchmark for Zathras Chokepoint Algorithm v4.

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
import struct
import sys
import time
from collections import deque
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from app import map_bench  # noqa: E402

ALGO_VERSION = "v17"
DOMAINS = ("bot", "vehicle", "hover", "climber", "amphibious", "sea")
DOMAIN_ROW_KEY = {
    "bot": "bot_rows",
    "vehicle": "vehicle_rows",
    "hover": "hover_rows",
    "climber": "climber_rows",
    "amphibious": "amphibious_rows",
    "sea": "sea_shallow_rows",
}

TARGET_DIM = 192
ZONE_OUTPUT_MAX_DIM = 160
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


def _segments_strictly_cross(
    a1: tuple[float, float],
    a2: tuple[float, float],
    b1: tuple[float, float],
    b2: tuple[float, float],
    eps: float = 0.08,
) -> bool:
    """Return True if segment a1-a2 and b1-b2 cross strictly in their interiors."""
    ax, az = a2[0] - a1[0], a2[1] - a1[1]
    bx, bz = b2[0] - b1[0], b2[1] - b1[1]
    denom = ax * bz - az * bx
    if abs(denom) < 1e-3:
        return False
    dx, dz = b1[0] - a1[0], b1[1] - a1[1]
    t = (dx * bz - dz * bx) / denom
    u = (dx * az - dz * ax) / denom
    both_in = eps < t < (1.0 - eps) and eps < u < (1.0 - eps)
    t_pierce = 0.04 < t < 0.96 and 0.20 < u < 0.80
    u_pierce = 0.04 < u < 0.96 and 0.20 < t < 0.80
    return both_in or t_pierce or u_pierce


def _segment_wall_cells(
    a1: tuple[float, float],
    a2: tuple[float, float],
    gw: int,
    gh: int,
    gcs: float,
    thickness: int = 1,
) -> set[tuple[int, int]]:
    ax_c = max(0, min(gw - 1, int(round(a1[0] / gcs))))
    az_c = max(0, min(gh - 1, int(round(a1[1] / gcs))))
    bx_c = max(0, min(gw - 1, int(round(a2[0] / gcs))))
    bz_c = max(0, min(gh - 1, int(round(a2[1] / gcs))))
    blocked: set[tuple[int, int]] = set()
    for bx, bz in bresenham_cells(ax_c, az_c, bx_c, bz_c):
        for dz in range(-thickness, thickness + 1):
            for dx in range(-thickness, thickness + 1):
                nx, nz = bx + dx, bz + dz
                if 0 <= nx < gw and 0 <= nz < gh:
                    blocked.add((nx, nz))
    return blocked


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
    mw, mh = w * cs, h * cs
    min_span = min(mw, mh)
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

    # Label 4-connected obstacle components and remove tiny specks / isolated hillocks.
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

    # Scale-aware speck pruning (keeps small-map floors intact).
    speck_diam = max(260.0, min(420.0, min_span * 0.032))
    speck_area = max(55_000.0, min(180_000.0, min_span * min_span * 0.0008))
    iso_diam = max(450.0, min(720.0, min_span * 0.055))
    iso_area = max(75_000.0, min(320_000.0, min_span * min_span * 0.0016))

    for oid, border, cells, minx, maxx, minz, maxz in oc_list:
        if border:
            continue
        diam_e = max(maxx - minx + 1, maxz - minz + 1) * gcs
        area_e2 = len(cells) * gcs * gcs
        if diam_e < speck_diam and area_e2 < speck_area:
            for cx, cz in cells:
                obs[cz][cx] = False
                oc[cz][cx] = -1
            continue
        if area_e2 < iso_area and diam_e < iso_diam:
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


def _is_boundary_obs_cell(obs: list[list[bool]], oc: list[list[int]], gw: int, gh: int, x: int, z: int, target_cid: int) -> bool:
    if not (0 <= x < gw and 0 <= z < gh) or not obs[z][x] or oc[z][x] != target_cid:
        return False
    for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        nx, nz = x + dx, z + dz
        if 0 <= nx < gw and 0 <= nz < gh and not obs[nz][nx]:
            return True
    return False


def _interior_line_clear(obs: list[list[bool]], p1: tuple[int, int], p2: tuple[int, int]) -> bool:
    cells = bresenham_cells(p1[0], p1[1], p2[0], p2[1])
    if len(cells) <= 2:
        return True
    for x, z in cells[1:-1]:
        if obs[z][x]:
            return False
    return True


def _point_to_segment_dist(px: float, pz: float, a1: tuple[float, float], a2: tuple[float, float]) -> float:
    dx, dz = a2[0] - a1[0], a2[1] - a1[1]
    l2 = dx * dx + dz * dz
    if l2 < 1e-6:
        return math.hypot(px - a1[0], pz - a1[1])
    t = max(0.0, min(1.0, ((px - a1[0]) * dx + (pz - a1[1]) * dz) / l2))
    return math.hypot(px - (a1[0] + t * dx), pz - (a1[1] + t * dz))


def _eco_clear_radius(min_span: float) -> float:
    return max(200.0, min(420.0, 150.0 + 0.018 * min_span))


def _eco_segment_penalty(
    a1: tuple[float, float],
    a2: tuple[float, float],
    eco_spots: list[tuple[float, float, float]],
    r_clear: float,
    pen_scale: float,
) -> float:
    if not eco_spots or r_clear <= 0.0 or pen_scale <= 0.0:
        return 0.0
    min_x, max_x = min(a1[0], a2[0]) - r_clear, max(a1[0], a2[0]) + r_clear
    min_z, max_z = min(a1[1], a2[1]) - r_clear, max(a1[1], a2[1]) + r_clear
    pen = 0.0
    for mx, mz, weight in eco_spots:
        if mx < min_x or mx > max_x or mz < min_z or mz > max_z:
            continue
        dm = _point_to_segment_dist(mx, mz, a1, a2)
        if dm < r_clear:
            c = 1.0 - dm / r_clear
            pen += weight * (0.35 + 0.65 * c) * c * pen_scale
    return pen


def _refine_throat_anchors(
    obs: list[list[bool]],
    oc: list[list[int]],
    gw: int,
    gh: int,
    gcs: float,
    w_e: float,
    a1: tuple[float, float],
    a2: tuple[float, float],
    c1: int,
    c2: int,
    min_w: float,
    max_w: float = 6000.0,
    deposits: list[tuple[float, float]] | None = None,
    geo_spots: list[tuple[float, float]] | None = None,
) -> tuple[float, tuple[float, float], tuple[float, float], int, int]:
    """Refine portal anchors to the true shortest unobstructed obstacle-to-obstacle
    or obstacle-nose-to-border throat within a bounded local window, then nudge
    gently off any metal extractor directly under the line when a clean nearby
    alternative exists."""
    mw, mh = (gw - 1) * gcs, (gh - 1) * gcs
    mx0, mz0 = (a1[0] + a2[0]) * 0.5, (a1[1] + a2[1]) * 0.5
    rad = max(4, min(14, int(math.ceil(0.40 * w_e / max(1.0, gcs)))))

    # Phase 1: geometric minimum-width refinement.
    bw, ba1, ba2, bc1, bc2 = w_e, a1, a2, c1, c2
    if c1 >= 0 and c2 >= 0 and c1 != c2:
        # Case A: Two distinct interior obstacles -> shortest unobstructed pair of boundary cells.
        ax = max(0, min(gw - 1, int(round(a1[0] / gcs))))
        az = max(0, min(gh - 1, int(round(a1[1] / gcs))))
        bx = max(0, min(gw - 1, int(round(a2[0] / gcs))))
        bz = max(0, min(gh - 1, int(round(a2[1] / gcs))))
        b1s = [
            (x, z)
            for z in range(max(0, az - rad), min(gh, az + rad + 1))
            for x in range(max(0, ax - rad), min(gw, ax + rad + 1))
            if _is_boundary_obs_cell(obs, oc, gw, gh, x, z, c1)
        ]
        b2s = [
            (x, z)
            for z in range(max(0, bz - rad), min(gh, bz + rad + 1))
            for x in range(max(0, bx - rad), min(gw, bx + rad + 1))
            if _is_boundary_obs_cell(obs, oc, gw, gh, x, z, c2)
        ]
        if b1s and b2s:
            max_drift = max(320.0, 0.45 * w_e)
            best_d = w_e * 1.02
            best_dm = float("inf")
            best_pair = None
            b1s.sort(key=lambda p: ((p[0] - ax) ** 2 + (p[1] - az) ** 2, p[1], p[0]))
            b2s.sort(key=lambda p: ((p[0] - bx) ** 2 + (p[1] - bz) ** 2, p[1], p[0]))
            b1s = b1s[:28]
            b2s = b2s[:28]
            for p1 in b1s:
                wx1, wz1 = p1[0] * gcs, p1[1] * gcs
                for p2 in b2s:
                    wx2, wz2 = p2[0] * gcs, p2[1] * gcs
                    d = math.hypot(wx2 - wx1, wz2 - wz1)
                    if d < min_w or d > best_d + 0.5:
                        continue
                    dm = math.hypot((wx1 + wx2) * 0.5 - mx0, (wz1 + wz2) * 0.5 - mz0)
                    if dm > max_drift:
                        continue
                    better = d < best_d - 0.5 or (abs(d - best_d) <= 0.5 and dm < best_dm - 1.0)
                    if better and _interior_line_clear(obs, p1, p2):
                        best_d = d
                        best_dm = dm
                        best_pair = ((wx1, wz1), (wx2, wz2))
            if best_pair is not None:
                bw, ba1, ba2, bc1, bc2 = best_d, best_pair[0], best_pair[1], c1, c2
    elif (c1 < 0) != (c2 < 0):
        # Case B: One interior obstacle and one map border -> shortest unobstructed perpendicular nose-to-border.
        if c1 >= 0 and c2 < 0:
            obs_pt, obs_cid, brd_cid, flip = a1, c1, c2, False
        else:
            obs_pt, obs_cid, brd_cid, flip = a2, c2, c1, True
        ox = max(0, min(gw - 1, int(round(obs_pt[0] / gcs))))
        oz = max(0, min(gh - 1, int(round(obs_pt[1] / gcs))))
        cands = [
            (x, z)
            for z in range(max(0, oz - rad), min(gh, oz + rad + 1))
            for x in range(max(0, ox - rad), min(gw, ox + rad + 1))
            if _is_boundary_obs_cell(obs, oc, gw, gh, x, z, obs_cid)
        ]
        if not cands:
            cands = [(ox, oz)]
        max_drift = max(360.0, 0.45 * w_e)
        best_w = w_e * 1.02
        best_dm = float("inf")
        best_res = None
        for cx, cz in cands:
            wx, wz = cx * gcs, cz * gcs
            if brd_cid == -1:
                snapped = (wx, 0.0)
                ex, ez = cx, 0
            elif brd_cid == -2:
                snapped = (wx, mh)
                ex, ez = cx, gh - 1
            elif brd_cid == -3:
                snapped = (0.0, wz)
                ex, ez = 0, cz
            elif brd_cid == -4:
                snapped = (mw, wz)
                ex, ez = gw - 1, cz
            else:
                continue
            new_w = math.hypot(wx - snapped[0], wz - snapped[1])
            if new_w < max(min_w, gcs * 2.0) or new_w > best_w + 0.5:
                continue
            dm = math.hypot((wx + snapped[0]) * 0.5 - mx0, (wz + snapped[1]) * 0.5 - mz0)
            allowed_drift = max(560.0, 0.65 * w_e) if new_w < w_e * 0.90 else max_drift
            if dm > allowed_drift:
                continue
            better = new_w < best_w - 0.5 or (abs(new_w - best_w) <= 0.5 and dm < best_dm - 1.0)
            if better and _interior_line_clear(obs, (cx, cz), (ex, ez)):
                best_w = new_w
                best_dm = dm
                best_res = (snapped, (wx, wz))
        if best_res is not None:
            snapped, opt = best_res
            if flip:
                bw, ba1, ba2, bc1, bc2 = best_w, snapped, opt, brd_cid, obs_cid
            else:
                bw, ba1, ba2, bc1, bc2 = best_w, opt, snapped, obs_cid, brd_cid

    # Phase 2: map-size-scaled eco-avoidance (fast path returns immediately if clear of all mex/geo spots).
    geos = geo_spots or []
    deps = deposits or []
    if not deps and not geos:
        return bw, ba1, ba2, bc1, bc2
    min_span = min(gw * gcs, gh * gcs)
    r_clear = _eco_clear_radius(min_span)
    pen_scale = max(180.0, min(520.0, 0.35 * bw + 0.35 * r_clear))
    mrad = max(6, min(22, int(math.ceil((0.45 * bw + r_clear) / max(1.0, gcs)))))
    pad = mrad * gcs + r_clear + 160.0
    dmin_x, dmax_x = min(ba1[0], ba2[0]) - pad, max(ba1[0], ba2[0]) + pad
    dmin_z, dmax_z = min(ba1[1], ba2[1]) - pad, max(ba1[1], ba2[1]) + pad
    leco = [(x, z, 1.0) for (x, z) in deps if dmin_x <= x <= dmax_x and dmin_z <= z <= dmax_z]
    leco.extend((x, z, 1.5) for (x, z) in geos if dmin_x <= x <= dmax_x and dmin_z <= z <= dmax_z)
    if not leco:
        return bw, ba1, ba2, bc1, bc2
    base_pen = _eco_segment_penalty(ba1, ba2, leco, r_clear, pen_scale)
    if base_pen <= 1e-3:
        return bw, ba1, ba2, bc1, bc2

    max_cand_w = min(max_w, bw * 1.32 + 140.0)
    max_drift = max(500.0, 0.60 * bw, r_clear * 1.65)
    bmx0, bmz0 = (ba1[0] + ba2[0]) * 0.5, (ba1[1] + ba2[1]) * 0.5
    best_score = bw + base_pen
    best_w = bw
    best_dm = 0.0
    best_res_pair = (ba1, ba2)

    if bc1 >= 0 and bc2 >= 0:
        ax = max(0, min(gw - 1, int(round(ba1[0] / gcs))))
        az = max(0, min(gh - 1, int(round(ba1[1] / gcs))))
        bx = max(0, min(gw - 1, int(round(ba2[0] / gcs))))
        bz = max(0, min(gh - 1, int(round(ba2[1] / gcs))))
        b1s = [
            (x, z)
            for z in range(max(0, az - mrad), min(gh, az + mrad + 1))
            for x in range(max(0, ax - mrad), min(gw, ax + mrad + 1))
            if _is_boundary_obs_cell(obs, oc, gw, gh, x, z, bc1)
        ]
        b2s = [
            (x, z)
            for z in range(max(0, bz - mrad), min(gh, bz + mrad + 1))
            for x in range(max(0, bx - mrad), min(gw, bx + mrad + 1))
            if _is_boundary_obs_cell(obs, oc, gw, gh, x, z, bc2)
        ]
        b1s.sort(key=lambda p: ((p[0] - ax) ** 2 + (p[1] - az) ** 2, p[1], p[0]))
        b2s.sort(key=lambda p: ((p[0] - bx) ** 2 + (p[1] - bz) ** 2, p[1], p[0]))
        b1s = b1s[:48]
        b2s = b2s[:48]
        baxis = _axis_of(ba1, ba2)
        for p1 in b1s:
            wx1, wz1 = p1[0] * gcs, p1[1] * gcs
            for p2 in b2s:
                wx2, wz2 = p2[0] * gcs, p2[1] * gcs
                d = math.hypot(wx2 - wx1, wz2 - wz1)
                if d < min_w or d > max_cand_w or d > best_score + 0.5:
                    continue
                dm = math.hypot((wx1 + wx2) * 0.5 - bmx0, (wz1 + wz2) * 0.5 - bmz0)
                if dm > max_drift:
                    continue
                if bc1 == bc2:
                    ax2 = _axis_of((wx1, wz1), (wx2, wz2))
                    if abs(ax2[0] * baxis[0] + ax2[1] * baxis[1]) < 0.72:
                        continue
                pen = _eco_segment_penalty((wx1, wz1), (wx2, wz2), leco, r_clear, pen_scale)
                sc = d + pen + 0.05 * dm
                better = sc < best_score - 0.5 or (
                    abs(sc - best_score) <= 0.5 and (d < best_w - 0.5 or (abs(d - best_w) <= 0.5 and dm < best_dm - 1.0))
                )
                if better and _interior_line_clear(obs, p1, p2):
                    best_score = sc
                    best_w = d
                    best_dm = dm
                    best_res_pair = ((wx1, wz1), (wx2, wz2))
        return best_w, best_res_pair[0], best_res_pair[1], bc1, bc2

    if (bc1 < 0) != (bc2 < 0):
        if bc1 >= 0 and bc2 < 0:
            obs_pt, obs_cid, brd_cid, flip = ba1, bc1, bc2, False
        else:
            obs_pt, obs_cid, brd_cid, flip = ba2, bc2, bc1, True
        ox = max(0, min(gw - 1, int(round(obs_pt[0] / gcs))))
        oz = max(0, min(gh - 1, int(round(obs_pt[1] / gcs))))
        for cz in range(max(0, oz - mrad), min(gh, oz + mrad + 1)):
            for cx in range(max(0, ox - mrad), min(gw, ox + mrad + 1)):
                if not _is_boundary_obs_cell(obs, oc, gw, gh, cx, cz, obs_cid):
                    continue
                wx, wz = cx * gcs, cz * gcs
                if brd_cid == -1:
                    snapped, ex, ez = (wx, 0.0), cx, 0
                elif brd_cid == -2:
                    snapped, ex, ez = (wx, mh), cx, gh - 1
                elif brd_cid == -3:
                    snapped, ex, ez = (0.0, wz), 0, cz
                elif brd_cid == -4:
                    snapped, ex, ez = (mw, wz), gw - 1, cz
                else:
                    continue
                new_w = math.hypot(wx - snapped[0], wz - snapped[1])
                if new_w < max(min_w, gcs * 2.0) or new_w > max_cand_w or new_w > best_score + 0.5:
                    continue
                dm = math.hypot((wx + snapped[0]) * 0.5 - bmx0, (wz + snapped[1]) * 0.5 - bmz0)
                if dm > max_drift:
                    continue
                p_a, p_b = (snapped, (wx, wz)) if flip else ((wx, wz), snapped)
                pen = _eco_segment_penalty(p_a, p_b, leco, r_clear, pen_scale)
                sc = new_w + pen + 0.05 * dm
                better = sc < best_score - 0.5 or (
                    abs(sc - best_score) <= 0.5 and (new_w < best_w - 0.5 or (abs(new_w - best_w) <= 0.5 and dm < best_dm - 1.0))
                )
                if better and _interior_line_clear(obs, (cx, cz), (ex, ez)):
                    best_score = sc
                    best_w = new_w
                    best_dm = dm
                    best_res_pair = (p_a, p_b)
        return best_w, best_res_pair[0], best_res_pair[1], bc1, bc2

    return bw, ba1, ba2, bc1, bc2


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
    max_steps: int = 240,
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
    geo_spots: list[tuple[float, float]] | None = None,
) -> tuple[bool, float, bool]:
    cell_area = max(1.0, gcs * gcs)
    max_cells = max(4, min(3500, int(math.ceil(max_area_elmos2 / cell_area))))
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
    for dx_w, dz_w in (*deposits, *(geo_spots or ())):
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


def _nearest_open(obs: list[list[bool]], gw: int, gh: int, cx: int, cz: int, blocked: set[tuple[int, int]], max_r: int = 8) -> tuple[int, int] | None:
    for r in range(0, max_r + 1):
        for dz in range(-r, r + 1):
            for dx in range(-r, r + 1):
                if r and abs(dx) != r and abs(dz) != r:
                    continue
                xx, zz = cx + dx, cz + dz
                if 0 <= xx < gw and 0 <= zz < gh and not obs[zz][xx] and (xx, zz) not in blocked:
                    return (xx, zz)
    return None


def _find_prominent_minima(
    path_pts: list[tuple[int, int]],
    srs_vals: list[float],
    gcs: float,
    is_loop: bool = False,
) -> list[int]:
    """Find prominent local clearance minima along an open edge or closed loop."""
    m = len(srs_vals)
    if m < 6:
        return []
    win = max(2, min(4, m // 6))
    cands: list[int] = []
    start_i = 0 if is_loop else win
    end_i = m if is_loop else m - win
    for i in range(start_i, end_i):
        val = srs_vals[i]
        ok = True
        for k in range(1, win + 1):
            pl = srs_vals[(i - k) % m] if is_loop else srs_vals[i - k]
            pr = srs_vals[(i + k) % m] if is_loop else srs_vals[i + k]
            if val > pl or val > pr:
                ok = False
                break
        if ok:
            cands.append(i)
    if not cands:
        return []

    min_prom_abs = max(110.0, gcs * 1.4) if is_loop else max(160.0, gcs * 2.0)
    prom_mult = 1.20 if is_loop else 1.38
    kept: list[int] = []
    for idx in cands:
        if not kept:
            kept.append(idx)
            continue
        prev = kept[-1]
        p0, p1 = path_pts[prev], path_pts[idx]
        dist_e = math.hypot(p0[0] - p1[0], p0[1] - p1[1]) * gcs
        # Peak between prev and idx
        seg = srs_vals[prev : idx + 1]
        peak = max(seg) if seg else max(srs_vals[prev], srs_vals[idx])
        hi_v = max(srs_vals[prev], srs_vals[idx])
        lo_v = min(srs_vals[prev], srs_vals[idx])
        has_bay = (peak >= hi_v * prom_mult) and ((peak - lo_v) >= min_prom_abs)
        min_sep = max(380.0, 0.70 * min(2.0 * srs_vals[prev], 2.0 * srs_vals[idx]))
        if dist_e < min_sep or not has_bay:
            if srs_vals[idx] < srs_vals[prev]:
                kept[-1] = idx
        else:
            kept.append(idx)

    if is_loop and len(kept) >= 2:
        first, last = kept[0], kept[-1]
        p0, p1 = path_pts[first], path_pts[last]
        dist_e = math.hypot(p0[0] - p1[0], p0[1] - p1[1]) * gcs
        wrap_seg = srs_vals[last:] + srs_vals[: first + 1]
        peak = max(wrap_seg) if wrap_seg else max(srs_vals[first], srs_vals[last])
        hi_v = max(srs_vals[first], srs_vals[last])
        lo_v = min(srs_vals[first], srs_vals[last])
        has_bay = (peak >= hi_v * 1.20) and ((peak - lo_v) >= min_prom_abs)
        min_sep = max(380.0, 0.70 * min(2.0 * srs_vals[first], 2.0 * srs_vals[last]))
        if dist_e < min_sep or not has_bay:
            if srs_vals[last] < srs_vals[first]:
                kept[0] = last
            kept.pop()
    return kept


def _partition_domain_zones(
    obs: list[list[bool]],
    gw: int,
    gh: int,
    gcs: float,
    portals: list[dict[str, Any]],
    dep_pts: list[tuple[float, float]],
    geo_pts: list[tuple[float, float]] | None = None,
) -> tuple[list[list[int]], list[dict[str, Any]], list[tuple[int | None, int | None]]]:
    """Rasterize portals onto domain obs grid, flood-fill zones, and map each portal to (za, zb)."""
    blocked: set[tuple[int, int]] = set()
    p_blocks: list[set[tuple[int, int]]] = []
    for pr in portals:
        a1, a2 = (pr["anchors"][0][0], pr["anchors"][0][1]), (pr["anchors"][1][0], pr["anchors"][1][1])
        pb = _segment_wall_cells(a1, a2, gw, gh, gcs, thickness=1)
        p_blocks.append(pb)
        blocked |= pb

    zgrid = [[-1] * gw for _ in range(gh)]
    zones: list[dict[str, Any]] = []
    cell_area = gcs * gcs
    for z in range(gh):
        for x in range(gw):
            if obs[z][x] or zgrid[z][x] != -1 or (x, z) in blocked:
                continue
            zid = len(zones)
            zgrid[z][x] = zid
            q = deque([(x, z)])
            cnt = 0
            while q:
                cx, cz = q.popleft()
                cnt += 1
                for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, nz = cx + dx, cz + dz
                    if 0 <= nx < gw and 0 <= nz < gh and not obs[nz][nx] and zgrid[nz][nx] == -1 and (nx, nz) not in blocked:
                        zgrid[nz][nx] = zid
                        q.append((nx, nz))
            zones.append({"id": zid, "cells": cnt, "area": cnt * cell_area, "mex": 0, "portals": []})

    for dx_w, dz_w in (*dep_pts, *(geo_pts or ())):
        gx = max(0, min(gw - 1, int(dx_w / gcs)))
        gz = max(0, min(gh - 1, int(dz_w / gcs)))
        zid = zgrid[gz][gx]
        if zid < 0 and (gx, gz) in blocked and not obs[gz][gx]:
            best_d2 = float("inf")
            best_z: int | None = None
            for r in (1, 2):
                for dz in range(-r, r + 1):
                    for dx in range(-r, r + 1):
                        if abs(dx) != r and abs(dz) != r:
                            continue
                        nx, nz = gx + dx, gz + dz
                        if 0 <= nx < gw and 0 <= nz < gh:
                            nzid = zgrid[nz][nx]
                            if nzid >= 0:
                                wx, wz = (nx + 0.5) * gcs, (nz + 0.5) * gcs
                                d2 = (wx - dx_w) ** 2 + (wz - dz_w) ** 2
                                better = d2 < best_d2 - 1e-3 or (
                                    abs(d2 - best_d2) <= 1e-3 and (best_z is None or nzid < best_z)
                                )
                                if better:
                                    best_d2 = d2
                                    best_z = nzid
                if best_z is not None:
                    break
            if best_z is not None:
                zid = best_z
        if zid >= 0:
            zones[zid]["mex"] += 1

    # Map each portal to (zone_a, zone_b)
    p_zones: list[tuple[int | None, int | None]] = []
    for pi, pr in enumerate(portals):
        a1, a2 = pr["anchors"][0], pr["anchors"][1]
        wx, wz = a2[0] - a1[0], a2[1] - a1[1]
        wl = max(1.0, math.hypot(wx, wz))
        nx_v, nz_v = -wz / wl, wx / wl
        mx, mz = pr["x"], pr["z"]
        po = max(gcs * 1.4, min(420.0, pr["width"] * 0.35))

        def probe_side(sign: float) -> int | None:
            sx = max(0, min(gw - 1, int((mx + sign * nx_v * po) / gcs)))
            sz = max(0, min(gh - 1, int((mz + sign * nz_v * po) / gcs)))
            p_open = _nearest_open(obs, gw, gh, sx, sz, blocked, max_r=6)
            if p_open is None:
                return None
            return zgrid[p_open[1]][p_open[0]]

        za = probe_side(1.0)
        zb = probe_side(-1.0)
        if za is None or zb is None or za == zb:
            # Also sample directly around the portal wall cells in case probe_off jumped past a narrow zone
            adj_z: dict[int, int] = {}
            for bx, bz in p_blocks[pi]:
                for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, nz = bx + dx, bz + dz
                    if 0 <= nx < gw and 0 <= nz < gh:
                        zid = zgrid[nz][nx]
                        if zid >= 0:
                            adj_z[zid] = adj_z.get(zid, 0) + 1
            if adj_z:
                top = sorted(adj_z.items(), key=lambda kv: -kv[1])
                if za is None:
                    za = top[0][0]
                if zb is None:
                    zb = top[1][0] if len(top) >= 2 else top[0][0]
                elif za == zb and len(top) >= 2:
                    zb = top[0][0] if top[0][0] != za else top[1][0]

        p_zones.append((za, zb))
        if za is not None and za >= 0:
            zones[za]["portals"].append(pi)
        if zb is not None and zb >= 0 and zb != za:
            zones[zb]["portals"].append(pi)

    return zgrid, zones, p_zones


def _prune_domain_portals_v4(
    domain: str,
    obs: list[list[bool]],
    gw: int,
    gh: int,
    gcs: float,
    total_open_area: float,
    portals: list[dict[str, Any]],
    dep_pts: list[tuple[float, float]],
    geo_pts: list[tuple[float, float]] | None = None,
) -> list[dict[str, Any]]:
    """Apply planar non-crossing + iterative territory-zone pruning on a domain's portals."""
    if not portals:
        return []

    # 1. Orientation-aware proximity dedup + planar non-crossing pruning (narrower/shorter wins!)
    portals_sorted = sorted(portals, key=lambda x: (x["width"], -x["solo_detour_ratio"]))
    kept: list[dict[str, Any]] = []
    for pr in portals_sorted:
        a1 = (pr["anchors"][0][0], pr["anchors"][0][1])
        a2 = (pr["anchors"][1][0], pr["anchors"][1][1])
        bad = False
        for k in kept:
            d = math.hypot(pr["x"] - k["x"], pr["z"] - k["z"])
            par = abs(pr["axis"][0] * k["axis"][0] + pr["axis"][1] * k["axis"][1])
            if d < 100.0 or (par >= 0.65 and d < max(200.0, 0.40 * min(pr["width"], k["width"]))):
                bad = True
                break
            b1 = (k["anchors"][0][0], k["anchors"][0][1])
            b2 = (k["anchors"][1][0], k["anchors"][1][1])
            # Border V-fan dedup: two portals hitting the same border edge from nearby obstacle noses
            # or fanning out from the same obstacle component to the same map border.
            pc = pr.get("cids") or (0, 0)
            kc = k.get("cids") or (0, 0)
            if (pc[0] < 0) != (pc[1] < 0) and (kc[0] < 0) != (kc[1] < 0):
                p_brd, p_obs_cid, p_obs = (pc[0], pc[1], a2) if pc[0] < 0 else (pc[1], pc[0], a1)
                k_brd, k_obs_cid, k_obs = (kc[0], kc[1], b2) if kc[0] < 0 else (kc[1], kc[0], b1)
                if p_brd == k_brd:
                    dist_obs = math.hypot(p_obs[0] - k_obs[0], p_obs[1] - k_obs[1])
                    if dist_obs <= max(220.0, 2.2 * gcs):
                        bad = True
                        break
                    if p_obs_cid >= 0 and p_obs_cid == k_obs_cid and dist_obs <= max(1000.0, 1.4 * min(pr["width"], k["width"])):
                        bad = True
                        break
            if _segments_strictly_cross(a1, a2, b1, b2, eps=0.07):
                bad = True
                break
        if not bad:
            kept.append(pr)

    # 2. Iterative Territory-Zone Pruning (Rules A, B, C)
    min_side_area = max(150_000.0, min(680_000.0, total_open_area * 0.008))
    sliver_max_area = max(120_000.0, min(420_000.0, total_open_area * 0.008))
    for _ in range(12):
        if not kept:
            break
        _, zones, p_zones = _partition_domain_zones(obs, gw, gh, gcs, kept, dep_pts, geo_pts)
        drop_idx: set[int] = set()

        # Rule A: Non-separating / dangling portal (does not split two distinct zones)
        for pi, (za, zb) in enumerate(p_zones):
            if za is None or zb is None or za == zb:
                drop_idx.add(pi)

        if not drop_idx:
            # Rule B: Degree-2 tiny empty zone (back-to-back corridor double-choke or fan triangle)
            for z in zones:
                if z["mex"] > 0 or len(z["portals"]) != 2:
                    continue
                if z["area"] >= sliver_max_area:
                    continue
                i0, i1 = z["portals"]
                p0, p1 = kept[i0], kept[i1]
                d_sep = math.hypot(p0["x"] - p1["x"], p0["z"] - p1["z"])
                par = abs(p0["axis"][0] * p1["axis"][0] + p0["axis"][1] * p1["axis"][1])
                avg_w = 0.5 * (p0["width"] + p1["width"])
                is_corridor_dup = (
                    par >= 0.72
                    and d_sep <= max(420.0, 0.90 * max(p0["width"], p1["width"]))
                    and z["area"] <= 1.5 * avg_w * max(d_sep, 120.0)
                )
                is_tiny_corner = z["area"] <= max(80_000.0, min(220_000.0, total_open_area * 0.0025))
                if is_corridor_dup or is_tiny_corner:
                    # Drop the wider / lower-detour portal
                    if (p0["width"], -p0["solo_detour_ratio"]) > (p1["width"], -p1["solo_detour_ratio"]):
                        drop_idx.add(i0)
                    else:
                        drop_idx.add(i1)

        if not drop_idx and domain == "sea":
            # Rule B2 (sea-only): collapse tiny empty degree-3+ coral-reef puddles by dropping widest portal.
            tiny_reef_area = max(80_000.0, min(220_000.0, total_open_area * 0.0025)) * 1.5
            for z in zones:
                if (
                    z["mex"] > 0
                    or len(z["portals"]) < 3
                    or z["area"] > tiny_reef_area
                    or not all(kept[pi]["width"] <= 420.0 for pi in z["portals"])
                ):
                    continue
                worst_i = max(
                    z["portals"],
                    key=lambda pi: (kept[pi]["width"], -kept[pi]["solo_detour_ratio"]),
                )
                drop_idx.add(worst_i)

        if not drop_idx:
            # Rule C: Degree-1 tiny empty pocket
            for z in zones:
                if z["mex"] > 0 or len(z["portals"]) != 1:
                    continue
                if z["area"] < min_side_area:
                    drop_idx.add(z["portals"][0])

        if not drop_idx:
            break
        kept = [p for i, p in enumerate(kept) if i not in drop_idx]

    # Store per-domain enclosed zone minimum area fraction for multi-domain value filtering
    if kept:
        _, zones, p_zones = _partition_domain_zones(obs, gw, gh, gcs, kept, dep_pts, geo_pts)
        for pi, pr in enumerate(kept):
            za, zb = p_zones[pi]
            if za is not None and zb is not None and za >= 0 and zb >= 0:
                pr["min_zone_frac"] = round(min(zones[za]["area"], zones[zb]["area"]) / max(1.0, total_open_area), 5)
            else:
                pr["min_zone_frac"] = 0.0

    return kept


def extract_domain_chokes(
    domain: str,
    rows: list[str],
    w: int,
    h: int,
    cs: float,
    hm_tuple: tuple[int, int, float, float, bytes],
    deposits: list[tuple[float, float]] | None = None,
    geo_spots: list[tuple[float, float]] | None = None,
) -> list[dict[str, Any]]:
    gw, gh, gcs, obs, oc, total_open_area = _load_clean_domain_grid(domain, rows, w, h, cs, TARGET_DIM)
    if gw == 0 or total_open_area <= 0:
        return []
    # Compute bounding-box diagonal (elmos) per obstacle component for pillar-scale ratio filtering.
    comp_bbox: dict[int, list[int]] = {}
    for _z in range(gh):
        for _x in range(gw):
            _cid = oc[_z][_x]
            if _cid >= 0:
                bb = comp_bbox.get(_cid)
                if bb is None:
                    comp_bbox[_cid] = [_x, _x, _z, _z]
                else:
                    if _x < bb[0]:
                        bb[0] = _x
                    if _x > bb[1]:
                        bb[1] = _x
                    if _z < bb[2]:
                        bb[2] = _z
                    if _z > bb[3]:
                        bb[3] = _z
    comp_diag = {
        cid: math.hypot((bb[1] - bb[0] + 1) * gcs, (bb[3] - bb[2] + 1) * gcs)
        for cid, bb in comp_bbox.items()
    }
    def _pillar_diag(cid: int) -> float:
        return float("inf") if cid < 0 else comp_diag.get(cid, 0.0)
    mw, mh = w * cs, h * cs
    min_span = min(mw, mh)
    dist = _compute_edt(obs, gw, gh)
    skel = _zhang_suen_thin_clean(obs, gw, gh)
    spix = {(x, z) for z in range(gh) for x in range(gw) if skel[z][x] == 1}

    def nbrs(p: tuple[int, int]) -> list[tuple[int, int]]:
        x, z = p
        return [(x + dx, z + dz) for dx in (-1, 0, 1) for dz in (-1, 0, 1) if (dx or dz) and (x + dx, z + dz) in spix]

    # Scale-axis hair pruning using true 8-ring crossing number with visited-set loop guard.
    hair_min_e = max(340.0, min(520.0, min_span * 0.04))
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
            if (euclid + leaf_r < root_r * 1.80) or (euclid * gcs < hair_min_e):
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

    min_w = max(200.0, gcs * 2.0) if domain == "sea" else max(160.0, gcs * 2.0)
    # Wide zone-enclosing boundaries supported up to min(6000e, 45% of map span).
    max_w = min(6000.0, min_span * 0.45)
    cast_steps = int(math.ceil(max_w / max(1.0, gcs * 0.5))) + 16
    min_side_area = max(140_000.0, min(800_000.0, total_open_area * 0.008))
    dep_pts = deposits or []
    detour_max_exp = max(1200, min(2400, (gw * gh) // 10))
    min_ext_same = max(450.0, min(900.0, min_span * 0.055))
    min_ext_dist = max(220.0, min(460.0, min_span * 0.025))
    portals: list[dict[str, Any]] = []

    for u, v, path in edges:
        uc, ur, uk, _ = merged_nodes[u]
        vc, vr, vk, _ = merged_nodes[v]
        rs = [dist[p[1]][p[0]] * gcs for p in path]
        srs = [sum(rs[max(0, i - 1) : min(len(rs), i + 2)]) / (min(len(rs), i + 2) - max(0, i - 1)) for i in range(len(rs))]
        ur_e, vr_e = ur * gcs, vr * gcs
        imin_edge = min(range(len(srs)), key=lambda i: srs[i])
        r_min_edge = srs[imin_edge]

        if uk == "ring":
            mins = _find_prominent_minima(path, srs, gcs, is_loop=True)
            if len(mins) >= 2:
                cand_indices = mins
            else:
                step_n = max(6, int(round(1200.0 / gcs)))
                cand_indices = list(range(0, len(path), step_n))
        elif u == v:
            path_len_e = len(path) * gcs
            if path_len_e < 1200.0:
                continue
            mins = _find_prominent_minima(path, srs, gcs, is_loop=True)
            if len(mins) >= 2:
                cand_indices = mins
            elif path_len_e >= 4000.0:
                # Uniform closed loop broken by a single junction (e.g. Project SD-129 climber ring).
                step_n = max(6, int(round(1200.0 / gcs)))
                cand_indices = list(range(0, len(path), step_n))
            else:
                cand_indices = mins if mins else [imin_edge]
        else:
            imin = imin_edge
            r_min = r_min_edge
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

            # Long edges (e.g. coastlines, chained straits): add prominent intermediate minima!
            if len(path) * gcs >= max(1400.0, 2.8 * r_min):
                for mi in _find_prominent_minima(path, srs, gcs, is_loop=False):
                    if all(math.hypot(path[mi][0] - path[ci][0], path[mi][1] - path[ci][1]) * gcs >= max(420.0, 1.2 * srs[mi]) for ci in cand_indices):
                        cand_indices.append(mi)

        for idx in cand_indices:
            p = path[idx]
            i0 = (idx - 3) % len(path) if uk == "ring" else max(0, idx - 3)
            i1 = (idx + 3) % len(path) if uk == "ring" else min(len(path) - 1, idx + 3)
            tx, tz = path[i1][0] - path[i0][0], path[i1][1] - path[i0][1]
            tl = max(1e-5, math.hypot(tx, tz))
            cast = _cast_portal_anchors(obs, oc, gw, gh, gcs, p[0], p[1], tx / tl, tz / tl, max_steps=cast_steps)
            if (cast is None or cast[0] > max(max_w, 2.8 * srs[idx])) and uk != "ring":
                p = path[imin_edge]
                j0, j1 = max(0, imin_edge - 3), min(len(path) - 1, imin_edge + 3)
                jtx, jtz = path[j1][0] - path[j0][0], path[j1][1] - path[j0][1]
                jtl = max(1e-5, math.hypot(jtx, jtz))
                cast = _cast_portal_anchors(obs, oc, gw, gh, gcs, p[0], p[1], jtx / jtl, jtz / jtl, max_steps=cast_steps)
            if cast is None:
                continue
            w_e, a1, a2, c1, c2 = _refine_throat_anchors(obs, oc, gw, gh, gcs, *cast, min_w, max_w, dep_pts, geo_spots)
            if w_e < min_w or w_e > max_w:
                continue
            # Obstacle pillar-scale / span-to-pillar ratio guard (prevents wide rays off tiny humps/speckles).
            min_pillar = min(_pillar_diag(c1), _pillar_diag(c2))
            if math.isfinite(min_pillar):
                if domain in ("bot", "sea", "climber"):
                    if w_e > max(750.0, 2.8 * min_pillar):
                        continue
                else:
                    if w_e > max(480.0, 1.65 * min_pillar) or (w_e > 420.0 and min_pillar < 280.0):
                        continue
            # Pinch / flare ratio guard for uniform wall-to-border and same-obstacle lanes.
            if not (c1 >= 0 and c2 >= 0 and c1 != c2) and uk != "ring":
                near_j_u = uk == "junction" and math.hypot(p[0] - uc[0], p[1] - uc[1]) * gcs <= max(220.0, ur_e * 1.25)
                near_j_v = vk == "junction" and math.hypot(p[0] - vc[0], p[1] - vc[1]) * gcs <= max(220.0, vr_e * 1.25)
                if not (near_j_u or near_j_v):
                    w_arc = max(4, int(math.ceil(max(600.0, 1.5 * w_e) / max(1.0, gcs))))
                    lo_a = max(0, idx - w_arc)
                    hi_b = min(len(srs), idx + w_arc + 1)
                    r_max_a = max(srs[lo_a : idx + 1])
                    if lo_a == 0 and uk == "junction":
                        r_max_a = max(r_max_a, ur_e)
                    r_max_b = max(srs[idx:hi_b])
                    if hi_b == len(srs) and vk == "junction":
                        r_max_b = max(r_max_b, vr_e)
                    r_portal = w_e * 0.5
                    r_hi = max(r_max_a, r_max_b)
                    r_lo = min(r_max_a, r_max_b)
                    ok_one = r_hi >= r_portal * 1.35 and (r_hi - r_portal) >= max(120.0, gcs * 1.6)
                    ok_both = r_lo >= r_portal * 1.20 and (r_lo - r_portal) >= max(90.0, gcs * 1.2)
                    if not (ok_one or ok_both):
                        continue
            mx, mz = (a1[0] + a2[0]) * 0.5, (a1[1] + a2[1]) * 0.5
            blocked = _segment_wall_cells(a1, a2, gw, gh, gcs, thickness=1)
            wx, wz = a2[0] - a1[0], a2[1] - a1[1]
            wl = max(1.0, math.hypot(wx, wz))
            nx_v, nz_v = -wz / wl, wx / wl
            po = max(160.0, min(650.0, w_e * 0.35))

            pa = _nearest_open(obs, gw, gh, int((mx + nx_v * po) / gcs), int((mz + nz_v * po) / gcs), blocked, max_r=7)
            pb = _nearest_open(obs, gw, gh, int((mx - nx_v * po) / gcs), int((mz - nz_v * po) / gcs), blocked, max_r=7)
            if pa is None or pb is None:
                continue
            bounded_a, area_a, dep_a = _pocket_area_status(obs, gw, gh, gcs, pa, blocked, dep_pts, DEAD_END_TAG_AREA_ELMOS2, geo_spots)
            bounded_b, area_b, dep_b = _pocket_area_status(obs, gw, gh, gcs, pb, blocked, dep_pts, DEAD_END_TAG_AREA_ELMOS2, geo_spots)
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
                if exp >= detour_max_exp:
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
                if same_obs:
                    min_det, min_ext = 1.65, min_ext_same
                else:
                    min_det, min_ext = 1.25, min_ext_dist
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
                "same_obs": same_obs,
                "cids": (c1, c2),
            })

    return _prune_domain_portals_v4(domain, obs, gw, gh, gcs, total_open_area, portals, dep_pts, geo_spots)


def merge_multi_domain_chokes(
    per_domain: dict[str, list[dict[str, Any]]],
    dep_xy: list[tuple[float, float]] | None = None,
    geo_xy: list[tuple[float, float]] | None = None,
    min_span: float = 8192.0,
) -> list[dict[str, Any]]:
    eco_spots = [(x, z, 1.0) for x, z in (dep_xy or ())]
    eco_spots.extend((x, z, 1.5) for x, z in (geo_xy or ()))
    merge_r_clear = _eco_clear_radius(min_span)
    merged: list[dict[str, Any]] = []
    for dom in DOMAINS:
        for ch in per_domain.get(dom, []):
            is_sea = dom == "sea"
            hit = None
            best_d = 1e18
            for m in merged:
                m_doms = set(m["domains"])
                # Allow sea chokes to absorb co-located hover/amphibious straits (matches manual annotations),
                # while keeping bot/vehicle/climber separate from pure sea straits.
                if is_sea and not (m_doms <= {"hover", "amphibious", "sea"}):
                    continue
                if (not is_sea) and (dom not in ("hover", "amphibious")) and (m_doms == {"sea"}):
                    continue
                w_lo = min(ch["width"], m["width"])
                w_hi = max(ch["width"], m["width"])
                if w_hi > w_lo * 2.4:
                    continue
                par = abs(ch["axis"][0] * m["axis"][0] + ch["axis"][1] * m["axis"][1])
                tol = max(280.0, 0.50 * w_lo) if par >= 0.58 else 120.0
                d = math.hypot(m["x"] - ch["x"], m["z"] - ch["z"])
                if d <= tol and d < best_d:
                    best_d = d
                    hit = m
            if hit is not None:
                if dom not in hit["domains"]:
                    hit["domains"].append(dom)
                # Preserve bot's wall-to-wall anchors when merging narrower vehicle/hover/climber/amphib chokes.
                hit_has_bot = "bot" in hit["domains"] and dom != "bot"
                if is_sea and hit["width"] < 200.0:
                    allow_replace = True
                elif not hit_has_bot:
                    ch_a1 = (float(ch["anchors"][0][0]), float(ch["anchors"][0][1]))
                    ch_a2 = (float(ch["anchors"][1][0]), float(ch["anchors"][1][1]))
                    ht_a1 = (float(hit["anchors"][0][0]), float(hit["anchors"][0][1]))
                    ht_a2 = (float(hit["anchors"][1][0]), float(hit["anchors"][1][1]))
                    ch_pen = _eco_segment_penalty(ch_a1, ch_a2, eco_spots, merge_r_clear, max(180.0, min(520.0, 0.35 * ch["width"] + 0.35 * merge_r_clear)))
                    ht_pen = _eco_segment_penalty(ht_a1, ht_a2, eco_spots, merge_r_clear, max(180.0, min(520.0, 0.35 * hit["width"] + 0.35 * merge_r_clear)))
                    ch_eff = ch["width"] + ch_pen
                    ht_eff = hit["width"] + ht_pen
                    allow_replace = ch_eff < ht_eff - 1.0 or (abs(ch_eff - ht_eff) <= 1.0 and ch["width"] < hit["width"])
                else:
                    allow_replace = False
                if allow_replace:
                    hit["x"] = ch["x"]
                    hit["z"] = ch["z"]
                    hit["width"] = ch["width"]
                    hit["anchors"] = ch["anchors"]
                    hit["axis"] = ch["axis"]
                    hit["tier"] = ch["tier"]
                    if is_sea:
                        hit["domain"] = "sea"
                elif is_sea and set(hit["domains"]) <= {"hover", "amphibious", "sea"}:
                    hit["domain"] = "sea"
                hit["solo_detour_ratio"] = max(hit["solo_detour_ratio"], ch["solo_detour_ratio"])
                hit["group_detour_ratio"] = hit["solo_detour_ratio"]
                hit["min_zone_frac"] = max(hit.get("min_zone_frac", 0.0), ch.get("min_zone_frac", 0.0))
                hit["leads_nowhere"] = bool(hit.get("leads_nowhere")) and bool(ch.get("leads_nowhere"))
            else:
                merged.append(dict(ch, domains=list(ch["domains"])))
    return merged


def _grid_cell_passable(rows: list[str], w: int, h: int, cs: float, wx: float, wz: float) -> bool:
    if not rows or w <= 0 or h <= 0 or cs <= 0.0:
        return False
    gx = max(0, min(w - 1, int(wx / cs)))
    gz = max(0, min(h - 1, int(wz / cs)))
    if gz >= len(rows) or gx >= len(rows[gz]):
        return False
    return rows[gz][gx] == "1"


def _endpoint_anchored(
    rows: list[str],
    w: int,
    h: int,
    cs: float,
    ex: float,
    ez: float,
    out_dx: float,
    out_dz: float,
) -> bool:
    mw, mh = w * cs, h * cs
    margin = max(160.0, 2.0 * cs)
    if ex <= margin or ex >= mw - margin or ez <= margin or ez >= mh - margin:
        return True
    gx = max(0, min(w - 1, int(ex / cs)))
    gz = max(0, min(h - 1, int(ez / cs)))
    for dz in range(-1, 2):
        for dx in range(-1, 2):
            nx, nz = gx + dx, gz + dz
            if 0 <= nx < w and 0 <= nz < h and rows[nz][nx] != "1":
                return True
    ox, oz = ex + out_dx * cs, ez + out_dz * cs
    ogx = max(0, min(w - 1, int(ox / cs)))
    ogz = max(0, min(h - 1, int(oz / cs)))
    return rows[ogz][ogx] != "1"


def _backtag_choke_domains(merged: list[dict[str, Any]], tg: dict[str, Any] | None) -> None:
    if not tg:
        return
    w = int(tg.get("w") or 0)
    h = int(tg.get("h") or 0)
    cs = float(tg.get("cell_size") or 0.0)
    if w <= 0 or h <= 0 or cs <= 0.0:
        return
    cand_doms = ("bot", "vehicle", "hover", "amphibious", "sea")
    grids = {d: (tg.get(DOMAIN_ROW_KEY[d]) or []) for d in cand_doms}
    sea_rows = grids["sea"]
    sea_open_frac = 0.0
    if sea_rows:
        tot = w * h
        oc = sum(r.count("1") for r in sea_rows)
        sea_open_frac = oc / max(1, tot)

    for m in merged:
        anchors = m.get("anchors") or []
        if len(anchors) != 2:
            continue
        a1, a2 = anchors[0], anchors[1]
        dx, dz = float(a2[0]) - float(a1[0]), float(a2[1]) - float(a1[1])
        wl = math.hypot(dx, dz)
        if wl < 1.0:
            continue
        ux, uz = dx / wl, dz / wl
        doms = list(m.get("domains") or [])
        dset = set(doms)
        for dom in cand_doms:
            if dom in dset:
                continue
            rows = grids.get(dom) or []
            if not rows:
                continue
            if dom == "sea" and (wl < 200.0 or sea_open_frac < SEA_MIN_OPEN_FRACTION or "bot" in dset or "vehicle" in dset or "climber" in dset):
                continue
            if dom in ("bot", "vehicle", "climber") and "sea" in dset:
                continue
            if not (
                _endpoint_anchored(rows, w, h, cs, float(a1[0]), float(a1[1]), -ux, -uz)
                and _endpoint_anchored(rows, w, h, cs, float(a2[0]), float(a2[1]), ux, uz)
            ):
                continue
            pass_cnt = 0
            run = 0
            max_run = 0
            mid_blk_run = 0
            max_mid_blk_run = 0
            for i in range(15):
                t = 0.15 + 0.05 * i
                wx = float(a1[0]) + dx * t
                wz = float(a1[1]) + dz * t
                if _grid_cell_passable(rows, w, h, cs, wx, wz):
                    pass_cnt += 1
                    run += 1
                    if run > max_run:
                        max_run = run
                    if 2 <= i <= 12:
                        mid_blk_run = 0
                else:
                    run = 0
                    if 2 <= i <= 12:
                        mid_blk_run += 1
                        if mid_blk_run > max_mid_blk_run:
                            max_mid_blk_run = mid_blk_run
            pass_frac = pass_cnt / 15.0
            if dom == "vehicle":
                ok = pass_frac >= 0.68 and max_run >= 6 and max_mid_blk_run < 2
            elif dom in ("bot", "sea"):
                ok = pass_frac >= 0.68 and max_run >= 6 and max_mid_blk_run < 3
            else:
                ok = pass_frac >= 0.60 and max_run >= 5
            if ok:
                doms.append(dom)
                dset.add(dom)
        m["domains"] = doms
        if "sea" in dset and dset <= {"hover", "amphibious", "sea"}:
            m["domain"] = "sea"


def merge_multi_domain_chokes_v4(
    per_domain: dict[str, list[dict[str, Any]]],
    tg: dict[str, Any] | None = None,
    hm_tuple: tuple[int, int, float, float, bytes] | None = None,
    dep_pts: list[tuple[float, float, float]] | None = None,
    geo_xy: list[tuple[float, float]] | None = None,
) -> list[dict[str, Any]]:
    dep_xy = [(d[0], d[1]) for d in (dep_pts or [])]
    min_span = min(tg["w"] * tg["cell_size"], tg["h"] * tg["cell_size"]) if tg else 8192.0
    merged = merge_multi_domain_chokes(per_domain, dep_xy, geo_xy, min_span)

    # Stage A: Pre-backtag filtering on raw merged domains so back-tagging never rescues clutter.
    sea_refs = [m for m in merged if "sea" in m["domains"]]
    filtered: list[dict[str, Any]] = []
    for m in merged:
        dset = set(m["domains"])
        min_zf = float(m.get("min_zone_frac", 0.0))
        det = float(m.get("solo_detour_ratio", 1.0))
        if dset <= {"hover", "amphibious"}:
            if min_zf < 0.010:
                continue
            near_sea = any(
                abs(m["axis"][0] * s["axis"][0] + m["axis"][1] * s["axis"][1]) >= 0.55
                and math.hypot(m["x"] - s["x"], m["z"] - s["z"]) <= max(550.0, 0.75 * min(m["width"], s["width"]))
                for s in sea_refs
            )
            if near_sea:
                continue
        elif dset == {"vehicle"} and min_zf < 0.008:
            continue
        elif dset <= {"vehicle", "hover", "amphibious"} and (
            m["width"] > 2000.0
            or (m["width"] > 1450.0 and det < 4.0)
            or (m["width"] > 1100.0 and min_zf < 0.030 and det < 4.0)
        ):
            continue
        elif dset == {"climber"}:
            if m["width"] < 280.0 or m["width"] > min(1200.0, 0.14 * min_span) or min_zf < 0.015 or det < 4.0:
                continue
        filtered.append(m)

    # Stage B: Planar non-crossing on land AND on sea (narrower / multi-domain wins).
    land = sorted([m for m in filtered if "sea" not in m["domains"]], key=lambda x: (x["width"], -len(x["domains"]), -x["solo_detour_ratio"]))
    sea = sorted([m for m in filtered if "sea" in m["domains"]], key=lambda x: (x["width"], -len(x["domains"]), -x["solo_detour_ratio"]))
    final_sea: list[dict[str, Any]] = []
    for s in sea:
        sa1, sa2 = (s["anchors"][0][0], s["anchors"][0][1]), (s["anchors"][1][0], s["anchors"][1][1])
        if any(
            _segments_strictly_cross(sa1, sa2, (k["anchors"][0][0], k["anchors"][0][1]), (k["anchors"][1][0], k["anchors"][1][1]), eps=0.08)
            for k in final_sea
        ):
            continue
        final_sea.append(s)

    final_land: list[dict[str, Any]] = []
    for p in land:
        a1 = (p["anchors"][0][0], p["anchors"][0][1])
        a2 = (p["anchors"][1][0], p["anchors"][1][1])
        if any(
            _segments_strictly_cross(a1, a2, (k["anchors"][0][0], k["anchors"][0][1]), (k["anchors"][1][0], k["anchors"][1][1]), eps=0.08)
            for k in final_land
        ):
            continue
        if set(p["domains"]) <= {"hover", "amphibious"} and any(
            _segments_strictly_cross(a1, a2, (s["anchors"][0][0], s["anchors"][0][1]), (s["anchors"][1][0], s["anchors"][1][1]), eps=0.08)
            for s in final_sea
        ):
            continue
        final_land.append(p)

    # Stage C: Physical domain back-tagging on the clean surviving planar chokes.
    out = final_land + final_sea
    _backtag_choke_domains(out, tg)

    # Stage D: Post-backtag hover/amph-only cleanup + naval strait non-crossing dedup.
    sea_kept: list[dict[str, Any]] = []
    for s in sorted(
        [m for m in out if "sea" in m["domains"]],
        key=lambda x: (x["width"], -len(x["domains"]), -x["solo_detour_ratio"]),
    ):
        sa1, sa2 = (s["anchors"][0][0], s["anchors"][0][1]), (s["anchors"][1][0], s["anchors"][1][1])
        if any(
            _segments_strictly_cross(sa1, sa2, (k["anchors"][0][0], k["anchors"][0][1]), (k["anchors"][1][0], k["anchors"][1][1]), eps=0.08)
            for k in sea_kept
        ):
            continue
        sea_kept.append(s)
    sea_kept_ids = {id(s) for s in sea_kept}

    cleaned: list[dict[str, Any]] = []
    for m in out:
        dset = set(m["domains"])
        if "sea" in dset:
            if id(m) in sea_kept_ids:
                cleaned.append(m)
            continue
        if dset <= {"hover", "amphibious"}:
            if dset == {"hover"} and m["width"] < 300.0:
                continue
            if dset == {"amphibious"} and m["width"] < 260.0:
                continue
            min_zf = float(m.get("min_zone_frac", 0.0))
            det = float(m.get("solo_detour_ratio", 1.0))
            if m["width"] > 1150.0 and not (min_zf >= 0.045 and det >= 5.0):
                continue
            a1, a2 = (m["anchors"][0][0], m["anchors"][0][1]), (m["anchors"][1][0], m["anchors"][1][1])
            near_sea = any(
                abs(m["axis"][0] * s["axis"][0] + m["axis"][1] * s["axis"][1]) >= 0.55
                and math.hypot(m["x"] - s["x"], m["z"] - s["z"]) <= max(550.0, 0.75 * min(m["width"], s["width"]))
                for s in sea_kept
            )
            if near_sea:
                continue
            if any(
                _segments_strictly_cross(a1, a2, (s["anchors"][0][0], s["anchors"][0][1]), (s["anchors"][1][0], s["anchors"][1][1]), eps=0.08)
                for s in sea_kept
            ):
                continue
        cleaned.append(m)

    # Post-backtag non-bot parallel proximity dedup so back-tagged bot chokes are protected.
    final_sea_out = [m for m in cleaned if "sea" in m["domains"]]
    land_sorted = sorted(
        [m for m in cleaned if "sea" not in m["domains"]],
        key=lambda x: (x["width"], -len(x["domains"]), -x["solo_detour_ratio"]),
    )
    final_land_out: list[dict[str, Any]] = []
    for m in land_sorted:
        if "bot" not in m["domains"] and any(
            "bot" not in k["domains"]
            and abs(m["axis"][0] * k["axis"][0] + m["axis"][1] * k["axis"][1]) >= 0.88
            and math.hypot(m["x"] - k["x"], m["z"] - k["z"]) < max(220.0, 0.45 * min(m["width"], k["width"]))
            for k in final_land_out
        ):
            continue
        final_land_out.append(m)
    return final_land_out + final_sea_out


def _build_single_domain_zone_layer(
    domain_label: str,
    grid_rows: list[str],
    w: int,
    h: int,
    cs: float,
    chokes: list[tuple[int, dict[str, Any]]],
    hm_tuple: tuple[int, int, float, float, bytes],
    dep_pts: list[tuple[float, float, float]],
    id_offset: int,
    geo_xy: list[tuple[float, float]] | None = None,
) -> tuple[int, int, float, list[int], list[dict[str, Any]], dict[int, tuple[int | None, int | None]]]:
    gw, gh, gcs, obs, _, _ = _load_clean_domain_grid(
        "sea" if domain_label == "sea" else "bot",
        grid_rows, w, h, cs, ZONE_OUTPUT_MAX_DIM,
    )
    if gw == 0:
        return 0, 0, cs, [], [], {}
    mw, mh = w * cs, h * cs
    cut_cells: set[tuple[int, int]] = set()
    c_blocks: dict[int, set[tuple[int, int]]] = {}
    for cid, ch in chokes:
        a1, a2 = ch.get("anchors") or []
        if len(a1) != 2 or len(a2) != 2:
            continue
        pb = _segment_wall_cells((float(a1[0]), float(a1[1])), (float(a2[0]), float(a2[1])), gw, gh, gcs, thickness=1)
        c_blocks[cid] = pb
        cut_cells |= pb

    raw_grid = [0] * (gw * gh)  # 0=obs, 0xFFFF=choke cut, >0=temp zone id
    raw_comps: dict[int, list[tuple[int, int]]] = {}
    next_tid = 1
    for z in range(gh):
        for x in range(gw):
            idx = z * gw + x
            if obs[z][x]:
                continue
            if (x, z) in cut_cells:
                raw_grid[idx] = 0xFFFF
                continue
            if raw_grid[idx] != 0:
                continue
            tid = next_tid
            next_tid += 1
            raw_grid[idx] = tid
            q = deque([(x, z)])
            cells = [(x, z)]
            while q:
                cx, cz = q.popleft()
                for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, nz = cx + dx, cz + dz
                    if 0 <= nx < gw and 0 <= nz < gh:
                        ni = nz * gw + nx
                        if not obs[nz][nx] and (nx, nz) not in cut_cells and raw_grid[ni] == 0:
                            raw_grid[ni] = tid
                            q.append((nx, nz))
                            cells.append((nx, nz))
            raw_comps[tid] = cells

    # Absorb tiny boundary artifacts (< 4 cells) into largest neighbor zone; drop isolated empty specks.
    dep_cell_set = {
        (max(0, min(gw - 1, int(dx_w / gcs))), max(0, min(gh - 1, int(dz_w / gcs))))
        for dx_w, dz_w, _ in dep_pts
    } | {
        (max(0, min(gw - 1, int(gx_w / gcs))), max(0, min(gh - 1, int(gz_w / gcs))))
        for gx_w, gz_w in (geo_xy or ())
    }
    tiny = [tid for tid, cells in raw_comps.items() if len(cells) < 4]
    for tid in tiny:
        cells = raw_comps[tid]
        nbr_counts: dict[int, int] = {}
        for cx, cz in cells:
            for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1), (2, 0), (-2, 0), (0, 2), (0, -2)):
                nx, nz = cx + dx, cz + dz
                if 0 <= nx < gw and 0 <= nz < gh:
                    nv = raw_grid[nz * gw + nx]
                    if nv > 0 and nv != 0xFFFF and nv != tid and nv not in tiny:
                        nbr_counts[nv] = nbr_counts.get(nv, 0) + 1
        if nbr_counts:
            target = max(nbr_counts.items(), key=lambda kv: kv[1])[0]
            for cx, cz in cells:
                raw_grid[cz * gw + cx] = target
            raw_comps[target].extend(cells)
            del raw_comps[tid]
        elif not any(c in dep_cell_set for c in cells):
            for cx, cz in cells:
                raw_grid[cz * gw + cx] = 0
            del raw_comps[tid]

    # Assign contiguous global IDs
    tid_to_zid: dict[int, int] = {}
    zones: list[dict[str, Any]] = []
    # Compute EDT over obs + cut_cells for interior label centers
    wall_obs = [[obs[z][x] or ((x, z) in cut_cells) for x in range(gw)] for z in range(gh)]
    edt = _compute_edt(wall_obs, gw, gh)

    cell_area = gcs * gcs
    for tid in sorted(raw_comps.keys(), key=lambda k: -len(raw_comps[k])):
        zid = id_offset + len(zones)
        tid_to_zid[tid] = zid
        cells = raw_comps[tid]
        best_c = max(cells, key=lambda c: edt[c[1]][c[0]])
        elev_sum = sum(sample_elev(hm_tuple, (c[0] + 0.5) * gcs, (c[1] + 0.5) * gcs, mw, mh) for c in cells[:: max(1, len(cells) // 64)])
        n_samp = len(cells[:: max(1, len(cells) // 64)])
        zones.append({
            "id": zid,
            "domain": domain_label,
            "x": round((best_c[0] + 0.5) * gcs, 1),
            "z": round((best_c[1] + 0.5) * gcs, 1),
            "area": round(len(cells) * cell_area, 0),
            "mex_count": 0,
            "mex_income": 0.0,
            "geo_count": 0,
            "elev": round(elev_sum / max(1, n_samp), 1),
            "chokes": [],
            "neighbors": [],
        })

    out_cells = [0] * (gw * gh)
    for i, val in enumerate(raw_grid):
        if val == 0xFFFF:
            out_cells[i] = 0xFFFF
        elif val > 0 and val in tid_to_zid:
            out_cells[i] = tid_to_zid[val] + 1

    # Assign metal spots
    z_by_id = {z["id"]: z for z in zones}
    for dx_w, dz_w, inc in dep_pts:
        gx = max(0, min(gw - 1, int(dx_w / gcs)))
        gz = max(0, min(gh - 1, int(dz_w / gcs)))
        val = out_cells[gz * gw + gx]
        if val == 0xFFFF:
            best_d2 = float("inf")
            best_v: int | None = None
            for r in (1, 2):
                for dz in range(-r, r + 1):
                    for dx in range(-r, r + 1):
                        if abs(dx) != r and abs(dz) != r:
                            continue
                        nx, nz = gx + dx, gz + dz
                        if 0 <= nx < gw and 0 <= nz < gh:
                            nv = out_cells[nz * gw + nx]
                            if nv > 0 and nv != 0xFFFF:
                                wx, wz = (nx + 0.5) * gcs, (nz + 0.5) * gcs
                                d2 = (wx - dx_w) ** 2 + (wz - dz_w) ** 2
                                better = d2 < best_d2 - 1e-3 or (
                                    abs(d2 - best_d2) <= 1e-3 and (best_v is None or nv < best_v)
                                )
                                if better:
                                    best_d2 = d2
                                    best_v = nv
                if best_v is not None:
                    break
            if best_v is not None:
                val = best_v
        if val > 0 and val != 0xFFFF:
            zobj = z_by_id[val - 1]
            zobj["mex_count"] += 1
            zobj["mex_income"] = round(zobj["mex_income"] + inc, 2)

    for gx_w, gz_w in (geo_xy or ()):
        gx = max(0, min(gw - 1, int(gx_w / gcs)))
        gz = max(0, min(gh - 1, int(gz_w / gcs)))
        val = out_cells[gz * gw + gx]
        if val == 0xFFFF:
            best_d2 = float("inf")
            best_v = None
            for r in (1, 2):
                for dz in range(-r, r + 1):
                    for dx in range(-r, r + 1):
                        if abs(dx) != r and abs(dz) != r:
                            continue
                        nx, nz = gx + dx, gz + dz
                        if 0 <= nx < gw and 0 <= nz < gh:
                            nv = out_cells[nz * gw + nx]
                            if nv > 0 and nv != 0xFFFF:
                                wx, wz = (nx + 0.5) * gcs, (nz + 0.5) * gcs
                                d2 = (wx - gx_w) ** 2 + (wz - gz_w) ** 2
                                better = d2 < best_d2 - 1e-3 or (
                                    abs(d2 - best_d2) <= 1e-3 and (best_v is None or nv < best_v)
                                )
                                if better:
                                    best_d2 = d2
                                    best_v = nv
                if best_v is not None:
                    break
            if best_v is not None:
                val = best_v
        if val > 0 and val != 0xFFFF:
            z_by_id[val - 1]["geo_count"] += 1

    # Link chokes <-> zones
    choke_pairs: dict[int, tuple[int | None, int | None]] = {}
    for cid, ch in chokes:
        pb = c_blocks.get(cid)
        if not pb:
            continue
        adj_cnt: dict[int, int] = {}
        for bx, bz in pb:
            for dx, dz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx, nz = bx + dx, bz + dz
                if 0 <= nx < gw and 0 <= nz < gh:
                    nv = out_cells[nz * gw + nx]
                    if nv > 0 and nv != 0xFFFF:
                        adj_cnt[nv - 1] = adj_cnt.get(nv - 1, 0) + 1
        top = sorted(adj_cnt.items(), key=lambda kv: -kv[1])
        za = top[0][0] if top else None
        zb = top[1][0] if len(top) >= 2 else None
        choke_pairs[cid] = (za, zb)
        if za is not None and cid not in z_by_id[za]["chokes"]:
            z_by_id[za]["chokes"].append(cid)
        if zb is not None and cid not in z_by_id[zb]["chokes"]:
            z_by_id[zb]["chokes"].append(cid)
        if za is not None and zb is not None and za != zb:
            if zb not in z_by_id[za]["neighbors"]:
                z_by_id[za]["neighbors"].append(zb)
            if za not in z_by_id[zb]["neighbors"]:
                z_by_id[zb]["neighbors"].append(za)

    return gw, gh, gcs, out_cells, zones, choke_pairs


def build_territory_zones(
    chokes: list[dict[str, Any]],
    tg: dict[str, Any],
    hm_tuple: tuple[int, int, float, float, bytes],
    dep_pts: list[tuple[float, float, float]],
    geo_xy: list[tuple[float, float]] | None = None,
) -> dict[str, Any]:
    w, h, cs = int(tg["w"]), int(tg["h"]), float(tg["cell_size"])
    all_zones: list[dict[str, Any]] = []
    lw = lh = 0
    lcs = cs
    land_b64 = ""
    sea_b64 = ""

    # Land sealing fixed-point verification: strip "bot" from any non-sealing choke.
    bot_rows = tg.get("bot_rows") or []
    if bot_rows:
        for _ in range(3):
            land_chokes = [(i, c) for i, c in enumerate(chokes) if "bot" in (c.get("domains") or [])]
            lw, lh, lcs, lcells, lzones, lpairs = _build_single_domain_zone_layer(
                "land", bot_rows, w, h, cs, land_chokes, hm_tuple, dep_pts, 0, geo_xy,
            )
            bad_ids = [
                cid for cid, (za, zb) in lpairs.items()
                if za is None or zb is None or za == zb
            ]
            if not bad_ids:
                all_zones.extend(lzones)
                for cid, (za, zb) in lpairs.items():
                    chokes[cid]["zone_a"] = za
                    chokes[cid]["zone_b"] = zb
                if lcells:
                    land_b64 = base64.b64encode(struct.pack(f"<{len(lcells)}H", *lcells)).decode("ascii")
                break
            for cid in bad_ids:
                chokes[cid]["domains"] = [d for d in (chokes[cid].get("domains") or []) if d != "bot"]
        else:
            all_zones.extend(lzones)
            for cid, (za, zb) in lpairs.items():
                chokes[cid]["zone_a"] = za
                chokes[cid]["zone_b"] = zb
            if lcells:
                land_b64 = base64.b64encode(struct.pack(f"<{len(lcells)}H", *lcells)).decode("ascii")

    # Sea sealing fixed-point verification: strip "sea" from any non-sealing choke.
    sea_rows = tg.get("sea_shallow_rows") or []
    if sea_rows:
        for _ in range(3):
            sea_chokes = [(i, c) for i, c in enumerate(chokes) if "sea" in (c.get("domains") or [])]
            if not sea_chokes:
                break
            sw, sh, scs, scells, szones, spairs = _build_single_domain_zone_layer(
                "sea", sea_rows, w, h, cs, sea_chokes, hm_tuple, dep_pts, len(all_zones), geo_xy,
            )
            bad_ids = [
                cid for cid, (za, zb) in spairs.items()
                if za is None or zb is None or za == zb
            ]
            if not bad_ids:
                if sw == lw and sh == lh and scells:
                    all_zones.extend(szones)
                    for cid, (za, zb) in spairs.items():
                        dset = set(chokes[cid].get("domains") or [])
                        if "sea" in dset and dset <= {"hover", "amphibious", "sea"}:
                            chokes[cid]["zone_a"] = za
                            chokes[cid]["zone_b"] = zb
                    sea_b64 = base64.b64encode(struct.pack(f"<{len(scells)}H", *scells)).decode("ascii")
                break
            for cid in bad_ids:
                chokes[cid]["domains"] = [d for d in (chokes[cid].get("domains") or []) if d != "sea"]

    # Remove any choke left with empty domains after sealing verification.
    chokes[:] = [c for c in chokes if c.get("domains")]

    return {
        "w": lw,
        "h": lh,
        "cell_size": round(lcs, 2),
        "zones": all_zones,
        "land_cells_b64": land_b64,
        "sea_cells_b64": sea_b64,
    }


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
    group.add_argument("--proto", action="store_true", help="Run Python v4 skeleton+zone prototype on cached terrain grids.")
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
    print(f"{'Map':24s} | {'Pred':>4s} | {'Recall':>14s} | {'Prec':>13s} | {'Bad':>5s} | {'Zones':>7s} | {'Algo':>8s} | {'ms':>5s}")
    print("-" * 102)
    for p in files:
        ann = json.loads(p.read_text(encoding="utf-8"))
        mn = ann["map_name"]
        cd = map_bench.map_cache_dir(REPO_ROOT / "data", mn)
        sv = json.loads((cd / "survey.json").read_text(encoding="utf-8"))
        t0 = time.perf_counter()
        if args.proto:
            tg = sv["map_survey"]["terrain_grid"]
            raw_deps = sv["map_survey"].get("metal_spots") or sv["map_survey"].get("deposits") or []
            dep_pts = [
                (float(d["x"]), float(d["z"]), float(d.get("income", 2.0)))
                for d in raw_deps
                if isinstance(d, dict) and "x" in d and "z" in d
            ]
            dep_xy = [(d[0], d[1]) for d in dep_pts]
            raw_geos = sv["map_survey"].get("geo_spots") or []
            geo_xy = [
                (float(g["x"]), float(g["z"]))
                for g in raw_geos
                if isinstance(g, dict) and "x" in g and "z" in g
            ]
            hm = json.loads((cd / "heightmap.json").read_text(encoding="utf-8")) if (cd / "heightmap.json").is_file() else None
            hm_tuple = decode_heightmap(hm)
            per_dom: dict[str, list[dict[str, Any]]] = {}
            for dom in DOMAINS:
                rows = tg.get(DOMAIN_ROW_KEY[dom]) or []
                if rows:
                    per_dom[dom] = extract_domain_chokes(dom, rows, tg["w"], tg["h"], tg["cell_size"], hm_tuple, deposits=dep_xy, geo_spots=geo_xy)
            preds = merge_multi_domain_chokes_v4(per_dom, tg, hm_tuple, dep_pts, geo_xy)
            tz = build_territory_zones(preds, tg, hm_tuple, dep_pts, geo_xy)
            algo = f"proto-{ALGO_VERSION}"
        else:
            preds = []
            for ps in sv["map_survey"].get("passages", []):
                row = dict(ps)
                if "domains" not in row:
                    row["domains"] = [row.get("domain", "bot")]
                preds.append(row)
            tz = sv["map_survey"].get("territory_zones")
            algo = str(sv.get("algo_version") or "legacy-v1")
        ms = (time.perf_counter() - t0) * 1000.0
        res = evaluate_predictions(mn, preds, ann, verbose=args.verbose)
        r_pct = (100.0 * res["matched"] / res["manual"]) if res["manual"] else 100.0
        p_pct = (100.0 * res["prec_hits"] / res["preds"]) if res["preds"] else 0.0
        z_str = "-"
        if tz and tz.get("zones"):
            nl = sum(1 for z in tz["zones"] if z.get("domain") == "land")
            ns = sum(1 for z in tz["zones"] if z.get("domain") == "sea")
            z_str = f"{nl}L/{ns}S"
        print(f"{mn:24s} | {res['preds']:4d} | {res['matched']:3d}/{res['manual']:3d} ({r_pct:4.0f}%) | {res['prec_hits']:3d}/{res['preds']:3d} ({p_pct:3.0f}%) | {res['bad_hits']:2d}/{res['bad_total']:<2d} | {z_str:>7s} | {algo:>8s} | {ms:5.0f}")
        for k in totals:
            totals[k] += res[k]

    r_all = (100.0 * totals["matched"] / totals["manual"]) if totals["manual"] else 100.0
    p_all = (100.0 * totals["prec_hits"] / totals["preds"]) if totals["preds"] else 0.0
    print("-" * 102)
    print(f"{'TOTAL':24s} | {totals['preds']:4d} | {totals['matched']:3d}/{totals['manual']:3d} ({r_all:4.0f}%) | {totals['prec_hits']:3d}/{totals['preds']:3d} ({p_all:3.0f}%) | {totals['bad_hits']:2d}/{totals['bad_total']:<2d} | {'':>7s} | {'':>8s} | {(time.perf_counter()-t_all)*1000.0:5.0f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
