"""Smart block skipping (optional): leave out the 20 km blocks that have no farming at all, so less is downloaded and analysed.

How a block is judged, in this order:
  1. PROTECTED (always kept, never scanned): near the river (smart_skip.river, river_km), touching the farms or contracts layer, touching smart_skip.keep_polygon,
     or already in the cache for this window.
  2. SKIP AREA: at least 90% inside smart_skip.skip_polygon (and not protected): skipped without a scan.
  3. Everything else gets a PRE-SCAN: two clear days of the run's own window are read at 160 m (only the image overviews are fetched), NDVI is made and
     the compact green cells are counted: cells whose 2 x 2 neighbourhood is all at or above smart_skip.ndvi (a field or pivot looks like a blob, a wadi like a thin line).
     The result is kept in the cache (cache/prescan/<window>.json) and never asked again.
  4. A block is skipped only when the scan worked (enough clear pixels) and found fewer than smart_skip.min_compact_cells compact cells.
     A cloudy scan, a failed scan or no images keeps the block. Nothing is ever dropped without a reason that is shown to the user.

Modes: off (nothing changes), preview (scan and list what would be skipped; the plan keeps every block), on (skipped blocks leave the plan).
Not able to see: farms smaller than about 100 ha in a whole block, or a crop that is not green in the run's window. The protected rules exist for that.
"""
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Optional

import numpy as np

from . import s2
from .download import _bbox4326, block_bounds, pick_dates

ALGO = 1
LOW_RES = 160.0
THRESHOLDS = (0.25, 0.3, 0.35)
SKIP_AREA_SHARE = 0.9
MIN_PER_BLOCK = 0.25          # minutes one scan takes (measured about 12 s per block with 3 blocks at a time)


def compact_cells(ndvi: np.ndarray, thr: float) -> int:
    """Number of cells whose 2 x 2 neighbourhood is all at or above thr (NaN counts as below)."""
    g = np.nan_to_num(ndvi, nan=-1.0) >= thr
    return int((g[:-1, :-1] & g[1:, :-1] & g[:-1, 1:] & g[1:, 1:]).sum())


def scan_stats(best: np.ndarray) -> dict:
    v = ~np.isnan(best)
    return {"status": "ok", "valid_pct": round(100.0 * float(v.mean()), 1), "max_ndvi": round(float(np.nanmax(best)), 2) if v.any() else None,
            "c22": {str(t): compact_cells(best, t) for t in THRESHOLDS}, "algo": ALGO}


def scan_block(src, bid: str, w: dict, block_m: int, epsg: int, n_dates: int = 2) -> dict:
    """Pre-scan of one block for one window. Returns the stats; status 'no_images' when the catalogue has nothing."""
    b = block_bounds(bid, block_m)
    n = max(8, int(round(block_m / LOW_RES)))
    items = src.search(_bbox4326(b, epsg), w["start"], w["end"], 40.0)
    if not items:
        return {"status": "no_images", "algo": ALGO}
    best = np.full((n, n), np.nan, np.float32)
    dates = 0
    for _d, its in pick_dates(items, n_dates):
        day = np.full((n, n), np.nan, np.float32)
        for it in its:
            idx = s2.compute_indices(src.read_lowres(it, b, n), it.baseline, "basic")["ndvi"]
            m = np.isnan(day) & ~np.isnan(idx)
            day[m] = idx[m]
        if not np.isnan(day).all():
            dates += 1
            best = np.fmax(best, day)
    r = scan_stats(best)
    r["dates"] = dates
    r["scanned"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    return r


# --------------------------------------------------------------------------- cache
def cache_path(cfg, w: dict) -> str:
    return os.path.join(cfg.path(cfg["cache_dir"]), "prescan", f"{w['start']}_{w['end']}.json")


def load_cache(cfg, w: dict) -> dict:
    p = cache_path(cfg, w)
    if os.path.exists(p):
        try:
            d = json.load(open(p, encoding="utf-8"))
            if d.get("algo") == ALGO:
                return d
        except (OSError, ValueError):
            pass
    return {"algo": ALGO, "blocks": {}}


def save_cache(cfg, w: dict, d: dict):
    p = cache_path(cfg, w)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".part"
    json.dump(d, open(tmp, "w", encoding="utf-8"), indent=1)
    os.replace(tmp, p)


# --------------------------------------------------------------------------- rules
def _read_polys(cfg, spec, crs):
    """spec: a path, or {"path", "layer"}. Returns a GeoDataFrame in the run CRS."""
    import geopandas as gpd
    path, layer = (spec, None) if isinstance(spec, str) else (spec["path"], spec.get("layer"))
    path = cfg.path(path)
    if not os.path.exists(path):
        raise FileNotFoundError(f"smart_skip: file not found: {path}")
    return gpd.read_file(path, layer=layer).to_crs(crs)


def protected(cfg, ids: List[str], w: dict, man) -> Dict[str, str]:
    """block -> reason, for the blocks that are always kept."""
    from shapely.geometry import box
    from shapely.strtree import STRtree
    ss, crs, bm = cfg["smart_skip"], cfg["crs"], cfg["block_m"]
    out: Dict[str, str] = {}
    boxes = {b: box(*block_bounds(b, bm)) for b in ids}
    level = cfg.level(w)
    only_farms = ss.get("farms_only")             # nothing but the farm blocks (and your keep area): no river, no earlier downloads
    for b in ids:
        if not only_farms and man.find(b, w["start"], w["end"], level):
            out[b] = "cached"

    def touch(gdf, reason, buf=0.0):
        geoms = [g.buffer(buf) if buf else g for g in gdf.geometry.values if g is not None and not g.is_empty]
        if not geoms:
            return
        tree = STRtree(geoms)
        for b, bx in boxes.items():
            if b not in out and len(tree.query(bx, predicate="intersects")):
                out[b] = reason
    if not only_farms and ss.get("river") and ss["river_km"] > 0:
        touch(_read_polys(cfg, ss["river"], crs), "river", ss["river_km"] * 1000.0)
    for key, reason in (("farms", "farms"), ("contracts", "contracts")):
        if cfg[key]:
            touch(_read_polys(cfg, cfg[key], crs), reason)
    if ss.get("keep_polygon"):
        touch(_read_polys(cfg, ss["keep_polygon"], crs), "keep_area")
    return out


def skip_area_blocks(cfg, ids: List[str]) -> set:
    ss = cfg["smart_skip"]
    if not ss.get("skip_polygon"):
        return set()
    import shapely
    from shapely.geometry import box
    g = shapely.union_all(list(_read_polys(cfg, ss["skip_polygon"], cfg["crs"]).geometry.values))
    out = set()
    for b in ids:
        bx = box(*block_bounds(b, cfg["block_m"]))
        if bx.intersection(g).area >= SKIP_AREA_SHARE * bx.area:
            out.add(b)
    return out


def judge(r: dict, ss: dict) -> dict:
    """Decision for one scanned block."""
    if r.get("status") != "ok":
        return {"action": "keep", "reason": "scan_unclear", "scan": r}
    if r["valid_pct"] < ss["min_valid_pct"]:
        return {"action": "keep", "reason": "scan_cloudy", "scan": r}
    c = r["c22"][str(ss["ndvi"])]
    if c >= ss["min_compact_cells"]:
        return {"action": "keep", "reason": "scan_green", "scan": r}
    return {"action": "skip", "reason": "scan_empty", "scan": r}


def classify(cfg, ids: List[str], w: dict, man) -> Dict[str, dict]:
    """block -> {"action": keep | skip | scan, "reason": ..., "scan": stats or None}. Uses only files on this computer."""
    ss = cfg["smart_skip"]
    prot = protected(cfg, ids, w, man)
    area = skip_area_blocks(cfg, [b for b in ids if b not in prot])
    cache = load_cache(cfg, w)["blocks"]
    out = {}
    for b in ids:
        if b in prot:
            out[b] = {"action": "keep", "reason": prot[b], "scan": cache.get(b)}
        elif b in area:
            out[b] = {"action": "skip", "reason": "skip_area", "scan": None}
        elif ss.get("farms_only"):
            out[b] = {"action": "skip", "reason": "no_farms", "scan": None}       # not scanned and not downloaded
        elif b in cache:
            out[b] = judge(cache[b], ss)
        else:
            out[b] = {"action": "scan", "reason": "unscanned", "scan": None}
    return out


# --------------------------------------------------------------------------- scanning
def ensure(cfg, ids: List[str], w: dict, man, source=None, progress=None, workers: int = 3) -> int:
    """Scan every block that still needs it and keep the results. Resumable: each result is saved as soon as it is known. Returns the number scanned."""
    progress = progress or (lambda e: None)
    todo = [b for b, v in classify(cfg, ids, w, man).items() if v["action"] == "scan"]
    if not todo:
        return 0
    if source is None:
        source = s2.PlanetaryComputer(cfg["crs"])
    ss = cfg["smart_skip"]
    cache = load_cache(cfg, w)
    lock = threading.Lock()
    progress({"event": "prescan_start", "n": len(todo), "minutes": max(1, round(len(todo) * MIN_PER_BLOCK))})

    def one(b):
        try:
            return b, scan_block(source, b, w, cfg["block_m"], cfg["crs"], ss["scan_dates"]), None
        except Exception as e:              # a network failure on one block keeps the block (it is not saved, so the next run tries again)
            return b, None, str(e)[:200]
    done = 0
    with ThreadPoolExecutor(workers) as ex:
        for f in as_completed([ex.submit(one, b) for b in todo]):
            b, r, err = f.result()
            done += 1
            with lock:
                if r is not None and r["status"] == "ok":
                    cache["blocks"][b] = r
                    save_cache(cfg, w, cache)
            progress({"event": "prescan_block", "n": done, "of": len(todo), "block": b, "status": (r or {}).get("status", "error"), "error": err,
                      "c22": ((r or {}).get("c22") or {}).get(str(ss["ndvi"]))})
    return len(todo)


# --------------------------------------------------------------------------- the plan side
def summary(dec: Dict[str, dict], mode: str) -> dict:
    keep = [b for b, v in dec.items() if v["action"] == "keep"]
    skip = {b: v for b, v in dec.items() if v["action"] == "skip"}
    prot = [b for b in keep if not dec[b]["reason"].startswith("scan_")]
    return {"mode": mode, "n_blocks": len(dec), "n_protected": len(prot), "n_scan_kept": len(keep) - len(prot),
            "n_to_scan": sum(1 for v in dec.values() if v["action"] == "scan"), "n_skipped": len(skip),
            "skipped": [{"block": b, "reason": v["reason"], "c22": (v.get("scan") or {}).get("c22"), "valid_pct": (v.get("scan") or {}).get("valid_pct")} for b, v in sorted(skip.items())],
            "kept": {b: v["reason"] for b, v in dec.items() if v["action"] == "keep"}}


def frozen_path(cfg) -> str:
    return os.path.join(cfg.path(cfg["work_dir"]), cfg["name"], "smart_skip.json")


def save_frozen(cfg, w: dict, dec: Dict[str, dict]):
    """Written when a run starts, so the analysis, report and update of that run use the same blocks later even if the cache changes."""
    p = frozen_path(cfg)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump({"window": [w["start"], w["end"]], "mode": cfg["smart_skip"]["mode"], "saved": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "skipped": {b: v["reason"] for b, v in dec.items() if v["action"] == "skip"},
               "scans": {b: {"c22": v["scan"].get("c22"), "valid_pct": v["scan"].get("valid_pct")} for b, v in dec.items() if v.get("scan") and v["scan"].get("status") == "ok"}, "kept": {b: v["reason"] for b, v in dec.items() if v["action"] != "skip"}},
              open(p, "w", encoding="utf-8"), indent=1)


def load_frozen(cfg, w: dict) -> Optional[dict]:
    p = frozen_path(cfg)
    if os.path.exists(p):
        try:
            d = json.load(open(p, encoding="utf-8"))
            if d.get("window") == [w["start"], w["end"]]:
                return d
        except (OSError, ValueError):
            pass
    return None


def write_layer(cfg, dec: Dict[str, dict], path: str):
    """block_decisions.gpkg: every block of the area with what happens to it and why (for the map)."""
    import geopandas as gpd
    from shapely.geometry import box
    mode = cfg["smart_skip"]["mode"]
    rows = []
    for b, v in sorted(dec.items()):
        act = {"keep": "kept", "skip": "skipped" if mode == "on" else "would_skip", "scan": "not_scanned"}[v["action"]]
        sc = v.get("scan") or {}
        rows.append({"block": b, "action": act, "reason": v["reason"], "compact_cells": (sc.get("c22") or {}).get(str(cfg["smart_skip"]["ndvi"])), "valid_pct": sc.get("valid_pct"),
                     "geometry": box(*block_bounds(b, cfg["block_m"]))})
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    gpd.GeoDataFrame(rows, geometry="geometry", crs=cfg["crs"]).to_file(path, layer="blocks", driver="GPKG")


def prepare(cfg, source=None, progress=None) -> Optional[dict]:
    """Scan what needs scanning for this run (no download of full images). Returns the decisions, or None when the option is off or the run is offline."""
    if cfg["smart_skip"]["mode"] == "off" or cfg["download"].get("offline"):
        return None
    from . import aoi as aoi_mod
    from .cache import Manifest
    from .grid import block_id, blocks_for
    from .plan import main_window
    ids = [block_id(b, cfg["block_m"]) for b in blocks_for(aoi_mod.load_aoi(cfg).geometry, cfg["block_m"])]
    man = Manifest(cfg.path(cfg["cache_dir"]))
    w = main_window(cfg)
    ensure(cfg, ids, w, man, source, progress)
    return classify(cfg, ids, w, man)
