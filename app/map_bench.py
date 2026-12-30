"""Interactive T=0:00 Map Bench: minimap/heightmap extraction, T=0 surveys, and chokepoint annotations."""

from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import discovery, headless, installation, native_runtime, projects, studio_matches
from .telemetry_traces import normalize_ai_slug, parse_ndjson_lines

MAX_ANNOTATIONS_BYTES = 1024 * 1024
MAX_HEIGHT_DIM = 256
MAX_MANUAL_CHOKEPOINTS = 256
MAX_ZATHRAS_REVIEWS = 512
PREVIEW_TIMEOUT_SECONDS = 90
SURVEY_TIMEOUT_SECONDS = 90
DOMAIN_ORDER = ("bot", "vehicle", "hover", "climber", "amphibious", "sea")
VALID_DOMAINS = set(DOMAIN_ORDER)
VALID_STATUSES = {"ok", "bad"}
_T0_START_OPTIONS = {
    "starting_metal": 1000,
    "starting_energy": 1000,
    "starter_base": False,
    "build_turret": False,
    "start_box": "east_west",
    "game_start_delay": 0,
}

_BENCH_LOCK = threading.Lock()
_MAP_LOCKS: dict[str, threading.Lock] = {}


class MapBenchError(Exception):
    """Raised when a map preview, T=0 survey, or annotation operation fails."""


def _map_lock(slug: str) -> threading.Lock:
    with _BENCH_LOCK:
        lock = _MAP_LOCKS.get(slug)
        if lock is None:
            lock = threading.Lock()
            _MAP_LOCKS[slug] = lock
        return lock


def map_slug(map_name: str) -> str:
    """Convert any BAR map name into a collision-resistant, Windows-safe filename slug."""
    if not isinstance(map_name, str) or not map_name.strip() or "\x00" in map_name:
        raise MapBenchError("Map name must be a non-empty string.")
    cleaned = map_name.strip()
    digest = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:8]
    stem = re.sub(r"[^a-z0-9]+", "-", cleaned.casefold()).strip("-")
    if not stem:
        stem = "map"
    stem = stem[:48].rstrip("-")
    return f"{stem}-{digest}"


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    if projects._is_link(path):
        raise MapBenchError(f"Refusing to write through link: {path.name}")
    path.parent.mkdir(parents=True, exist_ok=True)
    if projects._is_link(path.parent):
        raise MapBenchError(f"Refusing to write inside link directory: {path.parent}")
    with tempfile.TemporaryDirectory(prefix=".staging-", dir=path.parent) as tmp_dir:
        staged = Path(tmp_dir) / path.name
        staged.write_bytes(data)
        staged.replace(path)


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    text = json.dumps(payload, indent=2) + "\n"
    _atomic_write_bytes(path, text.encode("utf-8"))


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def encode_rgb_png(width: int, height: int, rgb_bytes: bytes | bytearray) -> bytes:
    """Encode packed 8-bit RGB bytes as a valid PNG image using only the standard library."""
    if width <= 0 or height <= 0:
        raise ValueError("Image dimensions must be positive.")
    stride = width * 3
    if len(rgb_bytes) != stride * height:
        raise ValueError(f"Expected {stride * height} RGB bytes, got {len(rgb_bytes)}.")
    raw = bytearray((stride + 1) * height)
    for row in range(height):
        src_start = row * stride
        dst_start = row * (stride + 1)
        raw[dst_start] = 0  # filter type None
        raw[dst_start + 1 : dst_start + 1 + stride] = rgb_bytes[src_start : src_start + stride]
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    compressed = zlib.compress(bytes(raw), level=6)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", compressed)
        + _png_chunk(b"IEND", b"")
    )


def _rgb565_to_rgb888(raw_565: bytes) -> bytes:
    count = len(raw_565) // 2
    values = struct.unpack(f"<{count}H", raw_565[: count * 2])
    out = bytearray(count * 3)
    for idx, px in enumerate(values):
        r = (px >> 11) & 0x1F
        g = (px >> 5) & 0x3F
        b = px & 0x1F
        pos = idx * 3
        out[pos] = (r << 3) | (r >> 2)
        out[pos + 1] = (g << 2) | (g >> 4)
        out[pos + 2] = (b << 3) | (b >> 2)
    return bytes(out)


def _lerp_color(c0: tuple[int, int, int], c1: tuple[int, int, int], t: float) -> tuple[float, float, float]:
    tt = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
    return (
        c0[0] + (c1[0] - c0[0]) * tt,
        c0[1] + (c1[1] - c0[1]) * tt,
        c0[2] + (c1[2] - c0[2]) * tt,
    )


def _relief_color(elev: float, min_h: float, max_h: float) -> tuple[float, float, float]:
    """Map terrain height in elmos to a readable relief color (sea level at 0e)."""
    if elev < 0.0:
        depth_span = max(abs(min_h), 1.0)
        t = min(1.0, abs(elev) / depth_span)
        # Shallow turquoise-blue near shoreline -> deep navy
        return _lerp_color((38, 128, 168), (10, 28, 62), t)
    land_span = max(max_h, 1.0)
    t = min(1.0, elev / land_span)
    stops: list[tuple[float, tuple[int, int, int]]] = [
        (0.00, (66, 138, 92)),
        (0.22, (108, 152, 86)),
        (0.45, (166, 156, 102)),
        (0.70, (148, 108, 76)),
        (0.88, (168, 158, 150)),
        (1.00, (226, 228, 232)),
    ]
    for i in range(len(stops) - 1):
        t0, c0 = stops[i]
        t1, c1 = stops[i + 1]
        if t <= t1:
            local = (t - t0) / max(t1 - t0, 1e-6)
            return _lerp_color(c0, c1, local)
    return stops[-1][1]


def render_heightmap_png(width: int, height: int, values_u8: bytes, min_h: float, max_h: float) -> bytes:
    """Render a color-relief + subtle hillshade PNG from quantized uint8 height values."""
    if len(values_u8) != width * height or width <= 0 or height <= 0:
        raise ValueError("Invalid heightmap buffer dimensions.")
    span = max(max_h - min_h, 1.0)
    rgb = bytearray(width * height * 3)
    inv_255 = 1.0 / 255.0
    for y in range(height):
        row = y * width
        ym = max(0, y - 1) * width
        yp = min(height - 1, y + 1) * width
        for x in range(width):
            xm = max(0, x - 1)
            xp = min(width - 1, x + 1)
            v = values_u8[row + x]
            elev = min_h + v * inv_255 * span
            r, g, b = _relief_color(elev, min_h, max_h)
            dx = (values_u8[row + xp] - values_u8[row + xm]) * inv_255
            dy = (values_u8[yp + x] - values_u8[ym + x]) * inv_255
            # Gentle NW directional lighting so cliffs and ramps stand out cleanly.
            shade = 1.0 + max(-0.32, min(0.32, (-dx - dy) * 2.2))
            pos = (row + x) * 3
            rgb[pos] = max(0, min(255, int(round(r * shade))))
            rgb[pos + 1] = max(0, min(255, int(round(g * shade))))
            rgb[pos + 2] = max(0, min(255, int(round(b * shade))))
    return encode_rgb_png(width, height, rgb)


def downsample_height_u16(
    src_w: int, src_h: int, values_u16: list[int] | Any, max_dim: int = MAX_HEIGHT_DIM,
) -> tuple[int, int, bytes]:
    """Nearest-box average uint16 heightmap down to <= max_dim on the longest axis."""
    if src_w <= 0 or src_h <= 0:
        raise ValueError("Source heightmap dimensions must be positive.")
    step = max(1, (max(src_w, src_h) + max_dim - 1) // max_dim)
    out_w = (src_w + step - 1) // step
    out_h = (src_h + step - 1) // step
    out = bytearray(out_w * out_h)
    for oy in range(out_h):
        y0 = oy * step
        y1 = min(src_h, y0 + step)
        for ox in range(out_w):
            x0 = ox * step
            x1 = min(src_w, x0 + step)
            total = 0
            count = 0
            for sy in range(y0, y1):
                base = sy * src_w
                for sx in range(x0, x1):
                    total += int(values_u16[base + sx])
                    count += 1
            avg16 = total / max(count, 1)
            out[oy * out_w + ox] = max(0, min(255, int(round(avg16 / 257.0))))
    return out_w, out_h, bytes(out)


def cache_dir(data_root: Path) -> Path:
    return data_root / "map-bench-cache"


def map_cache_dir(data_root: Path, map_name: str) -> Path:
    return cache_dir(data_root) / map_slug(map_name)


def annotations_path(project_dir: Path, map_name: str) -> Path:
    return project_dir / "map-annotations" / f"{map_slug(map_name)}.json"


def _annotations_relpath(project_dir: Path, map_name: str) -> str:
    return f"projects/{project_dir.name}/map-annotations/{map_slug(map_name)}.json"


def _finite_float(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MapBenchError(f"{label} must be a number.")
    num = float(value)
    if not math.isfinite(num):
        raise MapBenchError(f"{label} must be finite.")
    return round(num, 2)


def _pair(value: Any, label: str) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise MapBenchError(f"{label} must be a [x, z] pair.")
    return [_finite_float(value[0], f"{label}[0]"), _finite_float(value[1], f"{label}[1]")]


def _empty_annotations(map_name: str) -> dict[str, Any]:
    return {
        "v": 1,
        "map_name": map_name,
        "updated_at": "",
        "last_survey_algo_version": "",
        "last_survey_dll_sha256": "",
        "zathras_reviews": [],
        "manual_chokepoints": [],
    }


def _normalize_domains(raw_domains: Any, fallback_domain: Any = "bot") -> list[str]:
    """Normalize single or multi-domain choke labels into canonical DOMAIN_ORDER."""
    if raw_domains is not None:
        if not isinstance(raw_domains, list):
            raise MapBenchError("domains must be a list of domain names.")
        if not raw_domains:
            raise MapBenchError("Select at least one domain.")
        chosen: set[str] = set()
        for entry in raw_domains:
            if not isinstance(entry, str):
                raise MapBenchError("Each domain must be a string.")
            name = entry.strip().lower()
            if name not in VALID_DOMAINS:
                raise MapBenchError(f"Unsupported domain: {name}")
            chosen.add(name)
        return [d for d in DOMAIN_ORDER if d in chosen]
    single = str(fallback_domain or "bot").strip().lower()
    if single not in VALID_DOMAINS:
        raise MapBenchError(f"Unsupported domain: {single}")
    return [single]


def _validate_annotations(map_name: str, payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise MapBenchError("Annotations must be a JSON object.")
    reviews_in = payload.get("zathras_reviews", [])
    manuals_in = payload.get("manual_chokepoints", [])
    if not isinstance(reviews_in, list) or len(reviews_in) > MAX_ZATHRAS_REVIEWS:
        raise MapBenchError("zathras_reviews must be a list of at most 512 entries.")
    if not isinstance(manuals_in, list) or len(manuals_in) > MAX_MANUAL_CHOKEPOINTS:
        raise MapBenchError("manual_chokepoints must be a list of at most 256 entries.")

    reviews: list[dict[str, Any]] = []
    for item in reviews_in:
        if not isinstance(item, dict):
            raise MapBenchError("Each zathras_reviews entry must be an object.")
        key = str(item.get("key") or "").strip()
        if not key or len(key) > 128:
            raise MapBenchError("Each zathras_reviews entry requires a valid key.")
        status = str(item.get("status") or "ok").strip().lower()
        if status not in VALID_STATUSES:
            raise MapBenchError("Review status must be 'ok' or 'bad'.")
        raw_single = str(item.get("domain") or "bot").strip().lower()
        if raw_single not in VALID_DOMAINS:
            raw_single = "bot"
        domains = _normalize_domains(item.get("domains"), raw_single)
        anchors_raw = item.get("anchors")
        anchors: list[list[float]] = []
        if isinstance(anchors_raw, list) and len(anchors_raw) == 2:
            anchors = [_pair(anchors_raw[0], "anchor0"), _pair(anchors_raw[1], "anchor1")]
        reviews.append({
            "key": key,
            "x": _finite_float(item.get("x", 0.0), "x"),
            "z": _finite_float(item.get("z", 0.0), "z"),
            "width": max(0.0, _finite_float(item.get("width", 0.0), "width")),
            "domain": domains[0],
            "domains": domains,
            "anchors": anchors,
            "status": status,
            "notes": str(item.get("notes") or "")[:2000],
            "algo_version": str(item.get("algo_version") or "")[:64],
            "dll_sha256": str(item.get("dll_sha256") or "")[:64],
        })

    manuals: list[dict[str, Any]] = []
    for idx, item in enumerate(manuals_in):
        if not isinstance(item, dict):
            raise MapBenchError("Each manual_chokepoints entry must be an object.")
        cid = str(item.get("id") or f"m-{idx + 1}").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", cid):
            raise MapBenchError("Invalid manual chokepoint id.")
        anchors_raw = item.get("anchors")
        if not isinstance(anchors_raw, list) or len(anchors_raw) != 2:
            raise MapBenchError("Manual chokepoint requires two anchor points [[x1,z1],[x2,z2]].")
        a0 = _pair(anchors_raw[0], "anchors[0]")
        a1 = _pair(anchors_raw[1], "anchors[1]")
        cx = round((a0[0] + a1[0]) * 0.5, 2)
        cz = round((a0[1] + a1[1]) * 0.5, 2)
        width = round(math.hypot(a1[0] - a0[0], a1[1] - a0[1]), 2)
        domains = _normalize_domains(item.get("domains"), item.get("domain", "bot"))
        manuals.append({
            "id": cid,
            "anchors": [a0, a1],
            "x": cx,
            "z": cz,
            "width": width,
            "domain": domains[0],
            "domains": domains,
            "notes": str(item.get("notes") or "")[:2000],
        })

    return {
        "v": 1,
        "map_name": map_name,
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "last_survey_algo_version": str(payload.get("last_survey_algo_version") or "")[:64],
        "last_survey_dll_sha256": str(payload.get("last_survey_dll_sha256") or "")[:64],
        "zathras_reviews": reviews,
        "manual_chokepoints": manuals,
    }


def load_annotations(project_dir: Path, map_name: str) -> dict[str, Any]:
    path = annotations_path(project_dir, map_name)
    if projects._is_link(path.parent) or projects._is_link(path):
        raise MapBenchError("Annotations path cannot be a link.")
    if not path.is_file():
        return {"annotations": _empty_annotations(map_name), "relpath": _annotations_relpath(project_dir, map_name)}
    try:
        raw = path.read_bytes()
        if len(raw) > MAX_ANNOTATIONS_BYTES:
            raise MapBenchError("Annotations file exceeds size limit.")
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise MapBenchError("Annotations file must contain a JSON object.")
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise MapBenchError(f"Cannot read map annotations: {error}") from error
    return {"annotations": data, "relpath": _annotations_relpath(project_dir, map_name)}


def save_annotations(project_dir: Path, map_name: str, payload: dict[str, Any]) -> dict[str, Any]:
    encoded_check = json.dumps(payload).encode("utf-8")
    if len(encoded_check) > MAX_ANNOTATIONS_BYTES:
        raise MapBenchError("Annotations payload exceeds 1 MiB limit.")
    normalized = _validate_annotations(map_name, payload)
    path = annotations_path(project_dir, map_name)
    _atomic_write_json(path, normalized)
    return {"annotations": normalized, "relpath": _annotations_relpath(project_dir, map_name)}


def list_annotated_maps(project_dir: Path) -> dict[str, dict[str, Any]]:
    folder = project_dir / "map-annotations"
    result: dict[str, dict[str, Any]] = {}
    if not folder.is_dir() or projects._is_link(folder):
        return result
    for path in folder.glob("*.json"):
        if projects._is_link(path) or not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            name = str(data.get("map_name") or "").strip()
            if not name:
                continue
            reviews = data.get("zathras_reviews") if isinstance(data.get("zathras_reviews"), list) else []
            manuals = data.get("manual_chokepoints") if isinstance(data.get("manual_chokepoints"), list) else []
            result[name] = {
                "manual_count": len(manuals),
                "bad_count": sum(1 for r in reviews if isinstance(r, dict) and r.get("status") == "bad"),
                "updated_at": str(data.get("updated_at") or ""),
            }
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
    return result


def current_project_dll_sha256(project_dir: Path) -> str:
    try:
        attached = native_runtime.attached(project_dir)
    except (projects.ProjectError, OSError):
        return ""
    return attached.dll_sha256 if attached and attached.dll_sha256 else ""


def load_cached_survey(data_root: Path, map_name: str, current_dll_sha256: str = "") -> dict[str, Any]:
    path = map_cache_dir(data_root, map_name) / "survey.json"
    if not path.is_file() or projects._is_link(path):
        return {"survey": None, "stale": False, "current_dll_sha256": current_dll_sha256}
    try:
        survey = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {"survey": None, "stale": False, "current_dll_sha256": current_dll_sha256}
    stale = bool(current_dll_sha256 and survey.get("dll_sha256") != current_dll_sha256)
    return {"survey": survey, "stale": stale, "current_dll_sha256": current_dll_sha256}


def list_cached_surveys(data_root: Path, current_dll_sha256: str = "") -> dict[str, dict[str, Any]]:
    root = cache_dir(data_root)
    result: dict[str, dict[str, Any]] = {}
    if not root.is_dir() or projects._is_link(root):
        return result
    for child in root.iterdir():
        if child.name.startswith("_") or child.name.startswith(".") or not child.is_dir():
            continue
        survey_path = child / "survey.json"
        if not survey_path.is_file() or projects._is_link(survey_path):
            continue
        try:
            survey = json.loads(survey_path.read_text(encoding="utf-8"))
            name = str(survey.get("map_name") or "").strip()
            if not name:
                continue
            result[name] = {
                "has_preview": (child / "minimap.png").is_file() and (child / "heightmap.png").is_file(),
                "has_survey": True,
                "survey_stale": bool(current_dll_sha256 and survey.get("dll_sha256") != current_dll_sha256),
                "algo_version": str(survey.get("algo_version") or "legacy-v1"),
                "dll_sha256": str(survey.get("dll_sha256") or ""),
            }
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
    return result


def list_maps(
    data_root: Path,
    project_dir: Path,
    cached_content: dict[str, Any] | None,
    *,
    bar_configured: bool,
    installed_ready: bool,
) -> dict[str, Any]:
    dll_sha = current_project_dll_sha256(project_dir)
    surveys = list_cached_surveys(data_root, dll_sha)
    annots = list_annotated_maps(project_dir)
    by_name: dict[str, dict[str, Any]] = {}

    raw_maps = (cached_content or {}).get("maps") or []
    for item in raw_maps:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        slug = map_slug(name)
        folder = cache_dir(data_root) / slug
        by_name[name] = {
            "name": name,
            "width": int(item.get("width") or 0),
            "height": int(item.get("height") or 0),
            "has_preview": (folder / "minimap.png").is_file() and (folder / "heightmap.png").is_file(),
            "has_survey": False,
            "survey_stale": False,
            "algo_version": "",
            "has_annotations": False,
            "manual_count": 0,
            "bad_count": 0,
        }

    for name, info in surveys.items():
        entry = by_name.setdefault(name, {
            "name": name, "width": 0, "height": 0,
            "has_preview": False, "has_survey": False, "survey_stale": False, "algo_version": "",
            "has_annotations": False, "manual_count": 0, "bad_count": 0,
        })
        entry.update(info)

    for name, info in annots.items():
        entry = by_name.setdefault(name, {
            "name": name, "width": 0, "height": 0,
            "has_preview": False, "has_survey": False, "survey_stale": False, "algo_version": "",
            "has_annotations": False, "manual_count": 0, "bad_count": 0,
        })
        entry["has_annotations"] = info["manual_count"] > 0 or info["bad_count"] > 0
        entry["manual_count"] = info["manual_count"]
        entry["bad_count"] = info["bad_count"]

    ordered = sorted(
        by_name.values(),
        key=lambda m: (
            0 if (m["has_survey"] or m["has_annotations"]) else 1,
            m["name"].casefold(),
        ),
    )
    return {
        "maps": ordered,
        "current_dll_sha256": dll_sha,
        "installed_ready": installed_ready,
        "bar_configured": bar_configured,
    }


def _seed_unitsync_writedir(writedir: Path, local_data: Path, engine_dir: Path, data_dir: Path) -> None:
    writedir.mkdir(parents=True, exist_ok=True)
    cfg = writedir / "springsettings.cfg"
    if not cfg.is_file():
        cfg.write_text("", encoding="utf-8")
    cache_target = writedir / "cache"
    if cache_target.is_dir() and any(cache_target.glob("ArchiveCache*.lua")):
        return
    cache_src = headless.archive_cache_path(local_data, engine_dir, data_dir)
    if cache_src.is_dir() and any(cache_src.glob("ArchiveCache*.lua")):
        headless._copy_archive_cache(cache_src, cache_target)
        return
    bar_cache = data_dir / "cache"
    if bar_cache.is_dir():
        cache_target.mkdir(parents=True, exist_ok=True)
        for item in bar_cache.glob("ArchiveCache*.lua"):
            if item.is_file() and not projects._is_link(item):
                shutil.copy2(item, cache_target / item.name)


def _extract_preview_worker(engine_dir: Path, data_dir: Path, writedir: Path, out_dir: Path, map_name: str) -> dict[str, Any]:
    """Subprocess entrypoint that loads unitsync.dll and emits minimap + heightmap artifacts."""
    os.environ["SPRING_DATADIR"] = f"{writedir};{data_dir}"
    os.environ["SPRING_WRITEDIR"] = str(writedir)
    dll_dir = os.add_dll_directory(str(engine_dir))
    lib = ctypes.CDLL(str(engine_dir / "unitsync.dll"))
    char = ctypes.c_char_p
    integer = ctypes.c_int
    lib.Init.argtypes, lib.Init.restype = [ctypes.c_bool, integer], integer
    lib.UnInit.argtypes, lib.UnInit.restype = [], None
    lib.GetNextError.argtypes, lib.GetNextError.restype = [], char
    lib.GetMapCount.argtypes, lib.GetMapCount.restype = [], integer
    lib.GetMapName.argtypes, lib.GetMapName.restype = [integer], char
    lib.GetMinimap.argtypes, lib.GetMinimap.restype = [char, integer], ctypes.c_void_p
    lib.GetInfoMapSize.argtypes, lib.GetInfoMapSize.restype = (
        [char, char, ctypes.POINTER(integer), ctypes.POINTER(integer)],
        integer,
    )
    lib.GetInfoMap.argtypes, lib.GetInfoMap.restype = [char, char, ctypes.c_void_p, integer], integer
    lib.GetMapMinHeight.argtypes, lib.GetMapMinHeight.restype = [char], ctypes.c_float
    lib.GetMapMaxHeight.argtypes, lib.GetMapMaxHeight.restype = [char], ctypes.c_float

    if not lib.Init(False, 0):
        err = (lib.GetNextError() or b"").decode("utf-8", "replace")
        raise MapBenchError(f"Cannot initialize unitsync: {err}")
    try:
        count = lib.GetMapCount()
        if count < 0:
            err = (lib.GetNextError() or b"").decode("utf-8", "replace")
            raise MapBenchError(f"Cannot list installed maps: {err}")
        encoded = map_name.encode("utf-8")
        # mipLevel=1 -> 512x512 RGB565 minimap
        ptr = lib.GetMinimap(encoded, 1)
        if not ptr:
            err = (lib.GetNextError() or b"").decode("utf-8", "replace")
            raise MapBenchError(f"Cannot read minimap for {map_name!r}: {err}")
        minimap_rgb = _rgb565_to_rgb888(ctypes.string_at(ptr, 512 * 512 * 2))
        minimap_png = encode_rgb_png(512, 512, minimap_rgb)

        w = integer(0)
        h = integer(0)
        ok_size = lib.GetInfoMapSize(encoded, b"height", ctypes.byref(w), ctypes.byref(h))
        if not ok_size or w.value <= 0 or h.value <= 0:
            err = (lib.GetNextError() or b"").decode("utf-8", "replace")
            raise MapBenchError(f"Cannot read heightmap size for {map_name!r}: {err}")
        buf = (ctypes.c_uint16 * (w.value * h.value))()
        ok_map = lib.GetInfoMap(encoded, b"height", buf, 2)
        if not ok_map:
            err = (lib.GetNextError() or b"").decode("utf-8", "replace")
            raise MapBenchError(f"Cannot read heightmap for {map_name!r}: {err}")
        min_h = float(lib.GetMapMinHeight(encoded))
        max_h = float(lib.GetMapMaxHeight(encoded))
        out_w, out_h, values_u8 = downsample_height_u16(w.value, h.value, buf, MAX_HEIGHT_DIM)
        height_png = render_heightmap_png(out_w, out_h, values_u8, min_h, max_h)
        height_meta = {
            "map_name": map_name,
            "w": out_w,
            "h": out_h,
            "src_w": int(w.value),
            "src_h": int(h.value),
            "min_height": round(min_h, 2),
            "max_height": round(max_h, 2),
            "values_b64": base64.b64encode(values_u8).decode("ascii"),
        }
        out_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write_bytes(out_dir / "minimap.png", minimap_png)
        _atomic_write_bytes(out_dir / "heightmap.png", height_png)
        _atomic_write_json(out_dir / "heightmap.json", height_meta)
        return height_meta
    finally:
        lib.UnInit()
        dll_dir.close()


def ensure_map_assets(
    data_root: Path,
    local_data: Path,
    bar_root: str | Path,
    engine: str,
    map_name: str,
    *,
    force: bool = False,
) -> dict[str, Any]:
    """Return cached minimap/heightmap metadata, generating via unitsync subprocess when missing."""
    slug = map_slug(map_name)
    out_dir = cache_dir(data_root) / slug
    minimap_path = out_dir / "minimap.png"
    height_png_path = out_dir / "heightmap.png"
    height_json_path = out_dir / "heightmap.json"
    with _map_lock(slug):
        if not force and minimap_path.is_file() and height_png_path.is_file() and height_json_path.is_file():
            meta = json.loads(height_json_path.read_text(encoding="utf-8"))
            return {"map_name": map_name, "slug": slug, "heightmap": meta}
        try:
            found = discovery.discover(Path(bar_root).expanduser())
        except discovery.DiscoveryError as error:
            raise MapBenchError(str(error)) from error
        if engine not in found.engines:
            raise MapBenchError(f"Configured engine {engine!r} is not installed.")
        engine_dir = found.data / "engine" / engine
        writedir = (cache_dir(data_root) / "_unitsync_writedir").resolve()
        out_dir = out_dir.resolve()
        _seed_unitsync_writedir(writedir, local_data, engine_dir, found.data)
        cmd = [
            sys.executable, "-m", "app.map_bench", "preview",
            str(engine_dir), str(found.data), str(writedir), str(out_dir), map_name,
        ]
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(Path(__file__).resolve().parent.parent),
                capture_output=True,
                text=True,
                timeout=PREVIEW_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired as error:
            raise MapBenchError(f"Map preview extraction timed out after {PREVIEW_TIMEOUT_SECONDS}s.") from error
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip().splitlines()
            msg = detail[-1] if detail else f"exit {proc.returncode}"
            raise MapBenchError(f"Map preview failed: {msg}")
        meta = json.loads(height_json_path.read_text(encoding="utf-8"))
        return {"map_name": map_name, "slug": slug, "heightmap": meta}


def read_map_image(data_root: Path, map_name: str, kind: str) -> bytes:
    if kind not in {"minimap", "heightmap"}:
        raise MapBenchError("Image kind must be 'minimap' or 'heightmap'.")
    path = map_cache_dir(data_root, map_name) / f"{kind}.png"
    if projects._is_link(path) or not path.is_file():
        raise FileNotFoundError(f"Cached {kind} not found for {map_name!r}.")
    return path.read_bytes()


def _resolve_bench_players(
    project_dir: Path,
    profile_key: str,
    data_dir: Path,
    engine: str,
    cached_content: dict[str, Any] | None,
) -> tuple[headless.Player, headless.Player]:
    status = installation.inspect_status(project_dir, data_dir, engine)
    deployments = status.get("deployments") or []
    version = ""
    short_name = project_dir.name
    selected_profile = profile_key or projects.project_metadata(project_dir)["default_profile"]
    for dep in deployments:
        if not isinstance(dep, dict):
            continue
        dep_profiles = [p.get("key") if isinstance(p, dict) else p for p in (dep.get("profiles") or [])]
        if selected_profile in dep_profiles or not version:
            version = str(dep.get("version") or "")
            short_name = str(dep.get("short_name") or short_name)
    if not version:
        raise MapBenchError(f"{project_dir.name} is not installed for {engine}. Click Save & install first.")
    p0 = headless.Player(short_name=short_name, version=version, profile=selected_profile, faction="Armada", ally=0, name="BenchAI0")
    ais = (cached_content or {}).get("ais") or []
    null_ai = next((a for a in ais if isinstance(a, dict) and str(a.get("short_name", "")).casefold() == "nullai"), None)
    if null_ai:
        p1 = headless.Player(
            short_name=str(null_ai["short_name"]),
            version=str(null_ai.get("version") or "0.1"),
            profile="",
            faction="Cortex",
            ally=1,
            name="BenchNull",
        )
    else:
        p1 = headless.Player(short_name=short_name, version=version, profile=selected_profile, faction="Cortex", ally=1, name="BenchAI1")
    return p0, p1


def _poll_trace_for_survey(run_dir: Path, slug_prefix: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    candidates = sorted(run_dir.glob("*.jsonl"))
    preferred = [p for p in candidates if slug_prefix in p.name.casefold()]
    for path in [*preferred, *(p for p in candidates if p not in preferred)]:
        try:
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                parsed = parse_ndjson_lines(handle)
        except OSError:
            continue
        init = parsed.get("init")
        survey = parsed.get("map_survey")
        if init and survey:
            return init, survey
    return None, None


def generate_t0_survey(
    data_root: Path,
    local_data: Path,
    project_dir: Path,
    profile_key: str,
    bar_root: str | Path,
    engine: str,
    map_name: str,
    cached_content: dict[str, Any] | None,
) -> dict[str, Any]:
    """Run a fast headless T=0:00 probe until init + map_survey are emitted, then cache them."""
    if not map_name or not isinstance(map_name, str):
        raise MapBenchError("Select a map first.")
    games = [str(g) for g in ((cached_content or {}).get("games") or []) if g]
    if not games:
        raise MapBenchError("Scan installed BAR content in Test match first so a game archive is available.")
    real_games = [g for g in games if "$VERSION" not in g]
    game = real_games[-1] if real_games else games[-1]
    try:
        found = discovery.discover(Path(bar_root).expanduser())
    except discovery.DiscoveryError as error:
        raise MapBenchError(str(error)) from error
    if engine not in found.engines:
        raise MapBenchError(f"Configured engine {engine!r} is not installed.")
    engine_dir = found.data / "engine" / engine
    if not (engine_dir / "spring-headless.exe").is_file():
        raise MapBenchError(f"Headless engine not found: {engine_dir}")

    p0, p1 = _resolve_bench_players(project_dir, profile_key, found.data, engine, cached_content)
    dll_sha = current_project_dll_sha256(project_dir)

    acquired = studio_matches._operation_lock.acquire(blocking=False)
    if not acquired:
        raise MapBenchError("Another engine operation is running; wait for it to finish.")
    stop = headless.ProcessStop()
    run_dir: Path | None = None
    process: subprocess.Popen | None = None
    try:
        runs = local_data / "matches"
        runs.mkdir(parents=True, exist_ok=True)
        run_dir = Path(tempfile.mkdtemp(prefix="bench-", dir=runs)).resolve()
        # Explicit startboxes per repository invariant (Rule 8).
        script = headless.build_script(
            map_name, game, [p0, p1], minutes=1, record_demo=False,
            start_options=_T0_START_OPTIONS,
        )
        (run_dir / "script.txt").write_text(script, encoding="utf-8")
        archive_cache = headless.archive_cache_path(local_data, engine_dir, found.data)
        headless._copy_archive_cache(archive_cache, run_dir / "cache")
        config = run_dir / "headless.cfg"
        shutil.copy2(Path(headless.__file__).with_name("headless.cfg"), config)
        env = headless._match_environment(found.data, run_dir, local_data, record_telemetry=True)
        env["TELEMETRY_TRACE_LIVE"] = "off"
        command = [
            str(engine_dir / "spring-headless.exe"),
            "--write-dir", str(run_dir),
            "--config", str(config),
            str(run_dir / "script.txt"),
        ]
        slug_prefix = normalize_ai_slug(project_dir.name)
        with (run_dir / "stdout.txt").open("w", encoding="utf-8") as output:
            process = headless._launch_child(stop, command, cwd=engine_dir, env=env, stdout=output, stderr=subprocess.STDOUT)
            deadline = time.monotonic() + SURVEY_TIMEOUT_SECONDS
            init_ev: dict[str, Any] | None = None
            survey_ev: dict[str, Any] | None = None
            while time.monotonic() < deadline:
                init_ev, survey_ev = _poll_trace_for_survey(run_dir, slug_prefix)
                if init_ev and survey_ev:
                    break
                if process.poll() is not None:
                    # One final read after exit.
                    init_ev, survey_ev = _poll_trace_for_survey(run_dir, slug_prefix)
                    break
                time.sleep(0.25)
            headless._stop_child(process)
            if not (init_ev and survey_ev):
                raise MapBenchError(
                    f"T=0:00 survey did not emit map_survey for {map_name!r} within {SURVEY_TIMEOUT_SECONDS}s."
                )
        algo_version = str(survey_ev.get("choke_algo_version") or "legacy-v1")
        survey_doc = {
            "v": 1,
            "map_name": map_name,
            "project": project_dir.name,
            "profile": p0.profile,
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "dll_sha256": dll_sha,
            "algo_version": algo_version,
            "init": init_ev,
            "map_survey": survey_ev,
        }
        out_path = map_cache_dir(data_root, map_name) / "survey.json"
        _atomic_write_json(out_path, survey_doc)
        return {"survey": survey_doc, "stale": False, "current_dll_sha256": dll_sha}
    finally:
        try:
            headless._stop_child(process)
        finally:
            if run_dir is not None:
                shutil.rmtree(run_dir, ignore_errors=True)
            studio_matches._operation_lock.release()


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) == 6 and args[0] == "preview":
        _, engine_dir, data_dir, writedir, out_dir, map_name = args
        _extract_preview_worker(Path(engine_dir), Path(data_dir), Path(writedir), Path(out_dir), map_name)
        return 0
    sys.stderr.write("Usage: python -m app.map_bench preview <engine_dir> <data_dir> <writedir> <out_dir> <map_name>\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
