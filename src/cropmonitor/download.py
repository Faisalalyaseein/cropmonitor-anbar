"""Download stage: fills the cache for the plan's missing block-windows, resumable.

Per block and window: search scenes, keep the `max_dates` clearest dates, read each scene (cut to the block) once and keep it in the
scene cache as int16 (index x 10000, nodata -32768), then build the window composite from the cached scenes.
Nothing is read twice: a scene already cached (by this or an earlier run, or by a neighbouring nahia sharing the block) is reused,
and a finished composite is never rebuilt. Files are written as .part and renamed, so a cut connection leaves no broken file.
Progress goes to a callback (dict events) and to <work_dir>/<run>/state.json.
"""
import json
import os
import threading
import time
import warnings
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, List, Optional

import numpy as np
import rasterio
from rasterio.transform import from_origin

from . import s2
from .cache import Manifest, _entry, SATISFIES
from .plan import Plan, main_window, make_plan, tc_path

warnings.filterwarnings("ignore", message="All-NaN slice")
warnings.filterwarnings("ignore", message="Mean of empty slice")
PX = 10.0
NODATA16 = -32768
PARAMS = {"max_dates": 8, "min_window_valid_pct": 20.0, "scl_masked": list(s2.SCL_MASKED), "baseline_offset": True,
          "source": "Sentinel-2 L2A, Microsoft Planetary Computer"}
COMP_NAMES = ["ndvi_max", "ndvi_med", "ndvi_min", "ndmi_med", "mndwi_med", "ndre_med", "bsi_med", "nobs", "savi_max"]   # bands 1 to 8 are what the analysis reads by number; savi_max was added as the 9th


def block_bounds(bid: str, block_m: int):
    e, n = bid[1:].split("N")
    x0, y0 = int(e) * 1000.0, int(n) * 1000.0
    return (x0, y0, x0 + block_m, y0 + block_m)


def _bbox4326(b, epsg):
    from pyproj import Transformer
    t = Transformer.from_crs(epsg, 4326, always_xy=True)
    xs, ys = zip(*[t.transform(x, y) for x in (b[0], b[2]) for y in (b[1], b[3])])
    return [min(xs), min(ys), max(xs), max(ys)]


def pick_dates(items, max_dates: int):
    """Group scenes by day, rank days by mean cloud cover, keep the clearest `max_dates`, return them in date order."""
    by = {}
    for it in items:
        by.setdefault(it.date, []).append(it)
    ranked = sorted(by.items(), key=lambda kv: np.mean([i.cloud for i in kv[1]]))
    return sorted(ranked[:max_dates], key=lambda kv: kv[0])


def _write_tif(path, arrays, bounds, dtype, nodata, names=None, epsg=32638):
    H, W = arrays[0].shape
    prof = dict(driver="GTiff", height=H, width=W, count=len(arrays), dtype=dtype, crs=f"EPSG:{epsg}", transform=from_origin(bounds[0], bounds[3], PX, PX),
                compress="deflate", nodata=nodata, tiled=True, blockxsize=256, blockysize=256)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".part"
    with rasterio.open(tmp, "w", **prof) as d:
        for i, a in enumerate(arrays, 1):
            d.write(a, i)
            if names:
                d.set_band_description(i, names[i - 1])
    os.replace(tmp, path)


def _to_int16(a):
    return np.where(np.isnan(a), NODATA16, np.round(a * 10000.0)).astype(np.int16)


def _from_int16(a):
    return np.where(a == NODATA16, np.nan, a.astype(np.float32) / 10000.0).astype(np.float32)


class Downloader:
    def __init__(self, cfg, source=None, progress: Optional[Callable[[dict], None]] = None, workers: int = 2):
        self.cfg = cfg
        self.src = source if source is not None else s2.PlanetaryComputer(cfg["crs"])
        self.progress = progress or (lambda e: None)
        self.workers = workers
        self.cache = cfg.path(cfg["cache_dir"])
        self.man = Manifest(self.cache)
        self.level = cfg["indices"]          # set per window in run()
        self.block_m = cfg["block_m"]
        self.epsg = cfg["crs"]
        self.failed: List[dict] = []
        self._lock = threading.Lock()

    # ----------------------------------------------------------------- scene
    def scene(self, bid, info, bounds, shape):
        """Index arrays (float32, NaN masked) of one scene cut to the block: from the cache if there, else read once and cached."""
        hit = self.man.find_scene(bid, info.id, self.level)
        if hit:
            with rasterio.open(hit["path"]) as s:
                names = [s.descriptions[i] for i in range(s.count)]
                want = s2.LEVEL_INDICES[self.level]
                if all(n in names for n in want):          # scenes cached before SAVI existed lack it: they are read once more below
                    return {n: _from_int16(s.read(names.index(n) + 1)) for n in want}, True
        raw = self.src.read_bands(info, bounds, shape, self.level)
        idx = s2.compute_indices(raw, info.baseline, self.level)
        names = list(s2.LEVEL_INDICES[self.level])
        path = os.path.join(self.cache, "scenes", bid, f"{info.id}_{self.level}.tif")
        _write_tif(path, [_to_int16(idx[n]) for n in names], bounds, "int16", NODATA16, names, self.epsg)
        with self._lock:
            self.man.add(_entry(path, bid, info.date, info.date, "scene_" + self.level, dict(PARAMS, baseline=info.baseline, cloud=info.cloud), item=info.id))
            self.man.save()          # saved per scene, so an interrupted run keeps every scene it already read
        return idx, False

    # ------------------------------------------------------------- composite
    def composite(self, bid, w, items) -> Optional[dict]:
        bounds = block_bounds(bid, self.block_m)
        H = W = int(round(self.block_m / PX))
        dates = pick_dates(items, int(self.cfg["download"]["max_dates"]))
        self.progress({"event": "block_dates", "block": bid, "window": w["id"], "n_items": len(items), "n_dates": len(dates)})
        keys = s2.LEVEL_INDICES[self.level]

        def one_date(arg):
            d, its = arg
            day = {k: np.full((H, W), np.nan, np.float32) for k in keys}
            used, reused = [], 0
            for it in its:
                try:
                    r, was_cached = self.scene(bid, it, bounds, (H, W))
                except Exception as e:
                    self.failed.append({"block": bid, "item": it.id, "error": str(e)[:200]})
                    self.progress({"event": "scene_failed", "block": bid, "item": it.id, "error": str(e)[:200]})
                    continue
                reused += was_cached
                m = np.isnan(day["ndvi"]) & ~np.isnan(r["ndvi"])
                for k in keys:
                    day[k][m] = r[k][m]
                used.append(it.id)
            return d, day, used, reused

        with ThreadPoolExecutor(self.workers) as ex:
            res = list(ex.map(one_date, dates))
        stacks = {k: [] for k in keys}
        used_all, n_reused, n_dates = [], 0, 0
        for d, day, used, reused in res:
            v = ~np.isnan(day["ndvi"])
            pct = 100.0 * v.mean()
            n_reused += reused
            if not used or pct < PARAMS["min_window_valid_pct"]:
                self.progress({"event": "date_skipped", "block": bid, "date": d, "valid_pct": round(pct, 1)})
                continue
            used_all.extend(used)
            n_dates += 1
            for k in keys:
                stacks[k].append(day[k])
        if not n_dates:
            return None
        S = {k: np.stack(v) for k, v in stacks.items()}
        nd = np.nanmax(S["ndvi"], 0)
        win = f"{w['start']}_{w['end']}"
        if self.level == "basic":
            sv = np.nanmax(S["savi"], 0)
            product, names = "ndvi_peak", ["ndvi_max", "savi_max"]
            arrays = [np.where(np.isnan(b), -9999, b).astype(np.float32) for b in (nd, sv)]
        else:
            nob = (~np.isnan(S["ndvi"])).sum(0).astype(np.float32)
            bands = [nd, np.nanmedian(S["ndvi"], 0), np.nanmin(S["ndvi"], 0), np.nanmedian(S["ndmi"], 0), np.nanmedian(S["mndwi"], 0),
                     np.nanmedian(S["ndre"], 0), np.nanmedian(S["bsi"], 0), nob, np.nanmax(S["savi"], 0)]
            product, names = "idx8", COMP_NAMES
            arrays = [np.where(np.isnan(b), -9999, b).astype(np.float32) for b in bands]
        path = os.path.join(self.cache, "composites", win, f"{bid}_{product}.tif")
        _write_tif(path, arrays, bounds, "float32", -9999, names, self.epsg)
        e = _entry(path, bid, w["start"], w["end"], product, dict(PARAMS, scenes=used_all, n_dates=n_dates, level=self.level))
        scene_bytes = sum(os.path.getsize(h["path"]) for h in (self.man.find_scene(bid, i, self.level) for i in used_all) if h)
        e["disk_bytes"] = e["bytes"] + scene_bytes          # composite plus the scenes it was built from: what one more block costs on disk
        self.man.add(e)
        self.man.save()
        return {"path": path, "n_dates": n_dates, "n_scenes": len(used_all), "n_scenes_reused": n_reused, "bytes": e["bytes"]}

    # ------------------------------------------------------- extra indices
    def _xscene(self, bid, info, bounds, shape, names):
        """Extra-index arrays of one scene (float32, NaN masked): from the cache if it holds every wanted index, else the bands are read once and the file is
        rewritten with the old and the new indices together."""
        hit = self.man.find_xscene(bid, info.id)
        have = []
        if hit:
            with rasterio.open(hit["path"]) as s:
                have = [s.descriptions[i] for i in range(s.count)]
                if all(n in have for n in names):
                    return {n: _from_int16(s.read(have.index(n) + 1)) for n in names}, True
        allnames = sorted(set(names) | set(have))
        raw = self.src.read_named(info, bounds, shape, s2.bands_for(allnames))
        idx = s2.compute_extra(raw, info.baseline, allnames)
        path = os.path.join(self.cache, "scenes", bid, f"{info.id}_xtra.tif")
        _write_tif(path, [_to_int16(idx[n]) for n in allnames], bounds, "int16", NODATA16, allnames, self.epsg)
        with self._lock:
            self.man.add(_entry(path, bid, info.date, info.date, "scene_xtra", dict(PARAMS, baseline=info.baseline, cloud=info.cloud, names=allnames), item=info.id))
            self.man.save()
        return {n: idx[n] for n in names}, False

    def extras_block(self, bid, w, items, names) -> Optional[dict]:
        """The extra-indices composite of one block: median over the same dates the main composite used (its scene list), or the clearest days when that is unknown."""
        bounds = block_bounds(bid, self.block_m)
        H = W = int(round(self.block_m / PX))
        main = self.man.find(bid, w["start"], w["end"], self.cfg.level(w))
        ids = set((main or {}).get("params", {}).get("scenes") or [])
        use = [i for i in items if i.id in ids] if ids else items
        dates = pick_dates(use, int(self.cfg["download"]["max_dates"]) if not ids else 99)
        old = self.man.find_extra(bid, w["start"], w["end"])
        allnames = sorted(set(names) | set(((old or {}).get("params") or {}).get("names", [])))
        ref = allnames[0]

        def one_date(arg):
            d, its = arg
            day = {k: np.full((H, W), np.nan, np.float32) for k in allnames}
            used = []
            for it in its:
                try:
                    r, _ = self._xscene(bid, it, bounds, (H, W), allnames)
                except Exception as e:
                    self.failed.append({"block": bid, "item": it.id, "error": str(e)[:200]})
                    self.progress({"event": "scene_failed", "block": bid, "item": it.id, "error": str(e)[:200]})
                    continue
                m = np.isnan(day[ref]) & ~np.isnan(r[ref])
                for k in allnames:
                    day[k][m] = r[k][m]
                used.append(it.id)
            return d, day, used

        with ThreadPoolExecutor(self.workers) as ex:
            res = list(ex.map(one_date, dates))
        stacks = {k: [] for k in allnames}
        used_all, n_dates = [], 0
        for d, day, used in res:
            if not used or 100.0 * (~np.isnan(day[ref])).mean() < PARAMS["min_window_valid_pct"]:
                self.progress({"event": "date_skipped", "block": bid, "date": d, "valid_pct": round(100.0 * (~np.isnan(day[ref])).mean(), 1)})
                continue
            used_all.extend(used); n_dates += 1
            for k in allnames:
                stacks[k].append(day[k])
        if not n_dates:
            return None
        arrays = [np.where(np.isnan(b), -9999, b).astype(np.float32) for b in (np.nanmedian(np.stack(stacks[k]), 0) for k in allnames)]
        path = os.path.join(self.cache, "composites", f"{w['start']}_{w['end']}", f"{bid}_xtra.tif")
        _write_tif(path, arrays, bounds, "float32", -9999, allnames, self.epsg)
        e = _entry(path, bid, w["start"], w["end"], "xtra", dict(PARAMS, scenes=used_all, n_dates=n_dates, names=allnames))
        self.man.add(e); self.man.save()
        return {"path": path, "n_dates": n_dates, "bytes": e["bytes"], "names": allnames}

    def extras_pass(self, plan: Plan) -> dict:
        """Builds the extra-index composites the config asks for (download.extra_indices) for the blocks of the main window that lack them. Resumable: a block that
        has every wanted index is never rebuilt, and the single-image files are reused. A failure here never stops the analysis."""
        names = sorted(self.cfg["extra_indices"])
        if not names:
            return {"built": 0, "failed": 0}
        w = main_window(self.cfg)
        todo = [b for b in plan.blocks if not self.man.find_extra(b, w["start"], w["end"], names)]
        done = failed = 0
        for n, bid in enumerate(todo, 1):
            self.progress({"event": "extras_start", "n": n, "of": len(todo), "block": bid})
            try:
                items = self.src.search(_bbox4326(block_bounds(bid, self.block_m), self.epsg), w["start"], w["end"])
                r = self.extras_block(bid, w, items, names) if items else None
            except Exception as e:
                r = None
                self.progress({"event": "block_failed", "block": bid, "error": str(e)[:200]})
            done += bool(r); failed += not r
            self.progress({"event": "extras_done", "n": n, "of": len(todo), "block": bid, "ok": bool(r)})
        return {"built": done, "failed": failed}

    # ------------------------------------------------------------ true colour
    def truecolor_block(self, bid, w, items) -> Optional[str]:
        """One true-colour image of the block: the clearest day first, gaps (cloud, shadow, tile edges) filled from the next clearest days, at most 3 days."""
        bounds = block_bounds(bid, self.block_m)
        H = W = int(round(self.block_m / PX))
        by = {}
        for it in items:
            by.setdefault(it.date, []).append(it)
        days = sorted(by, key=lambda d: np.mean([i.cloud for i in by[d]]))[:3]
        rgb = np.zeros((3, H, W), np.uint8)
        filled = np.zeros((H, W), bool)
        for d in days:
            for it in by[d]:
                try:
                    tci, scl = self.src.read_visual(it, bounds, (H, W))
                except Exception as e:
                    self.progress({"event": "scene_failed", "block": bid, "item": it.id, "error": str(e)[:200]})
                    continue
                ok = (tci.sum(axis=0) > 0) & ~np.isin(scl, s2.SCL_MASKED) & ~filled
                rgb[:, ok] = tci[:, ok]
                filled |= ok
            if filled.mean() > 0.98:
                break
        if filled.mean() < 0.05:
            return None
        path = tc_path(self.cache, w, bid)
        _write_tif(path, [rgb[0], rgb[1], rgb[2]], bounds, "uint8", 0, ["red", "green", "blue"], self.epsg)
        return path

    def truecolor_pass(self, plan: Plan) -> dict:
        """Builds the missing true-colour images for the main window. Resumable like the rest: an image that exists is never rebuilt."""
        w = main_window(self.cfg)
        todo = [b for b in plan.blocks if not os.path.exists(tc_path(self.cache, w, b))]
        done = failed = 0
        for n, bid in enumerate(todo, 1):
            self.progress({"event": "truecolor_start", "n": n, "of": len(todo), "block": bid})
            try:
                items = self.src.search(_bbox4326(block_bounds(bid, self.block_m), self.epsg), w["start"], w["end"])
                p = self.truecolor_block(bid, w, items) if items else None
            except Exception as e:
                p = None
                self.progress({"event": "block_failed", "block": bid, "error": str(e)[:200]})
            done += bool(p); failed += not p
            self.progress({"event": "truecolor_done", "n": n, "of": len(todo), "block": bid, "ok": bool(p)})
        return {"built": done, "failed": failed}

    # ------------------------------------------------------------------- run
    def run(self, plan: Optional[Plan] = None, state_path: Optional[str] = None) -> dict:
        plan = plan or make_plan(self.cfg)
        todo = [(w, bid) for w in plan.windows for bid in w.missing]
        state = {"run": plan.name, "level": self.level, "started": time.strftime("%Y-%m-%dT%H:%M:%S"), "total": len(todo), "done": 0,
                 "blocks": {}, "status": "running"}

        def save():
            state["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            if state_path:
                os.makedirs(os.path.dirname(os.path.abspath(state_path)), exist_ok=True)
                tmp = state_path + ".part"
                json.dump(state, open(tmp, "w", encoding="utf-8"), indent=1)
                os.replace(tmp, state_path)
        save()
        wins = {w.id: {"id": w.id, "start": w.start, "end": w.end} for w in plan.windows}
        total_bytes = 0
        for n, (wp, bid) in enumerate(todo, 1):
            w = wins[wp.id]
            self.level = wp.level
            key = f"{wp.id}/{bid}"
            self.progress({"event": "block_start", "n": n, "of": len(todo), "block": bid, "window": wp.id})
            try:
                items = self.src.search(_bbox4326(block_bounds(bid, self.block_m), self.epsg), w["start"], w["end"])
                r = self.composite(bid, w, items) if items else None
            except Exception as e:           # a network failure on one block must not stop the others; the next run retries it
                r = None
                self.failed.append({"block": bid, "error": str(e)[:200]})
                state["blocks"][key] = {"status": "failed", "error": str(e)[:200]}
                self.progress({"event": "block_failed", "block": bid, "error": str(e)[:200]})
            else:
                if r:
                    total_bytes += r["bytes"]
                    state["blocks"][key] = dict(status="done", **{k: r[k] for k in ("n_dates", "n_scenes", "n_scenes_reused", "bytes")})
                else:
                    state["blocks"][key] = {"status": "no_data"}
                self.progress({"event": "block_done", "n": n, "of": len(todo), "block": bid, "window": wp.id, "result": r})
            state["done"] = n
            save()
        self.man.save()
        left = [k for k, v in state["blocks"].items() if v["status"] != "done"]
        state["status"] = "complete" if not left else "incomplete"
        state["not_done"] = left
        state["bytes_written"] = total_bytes
        save()
        return state
