"""Cache index (manifest.json): which composites exist on this computer, for which block and window.

The cache is a folder chosen once by the user. The manifest lists products; files can live anywhere (existing results are indexed in place,
nothing is copied). Products:
  idx8        8-band composite (ndvi_max, ndvi_med, ndvi_min, ndmi_med, mndwi_med, ndre_med, bsi_med, nobs)   satisfies indices 'full' and 'basic'
  ndvi_peak   one band, peak NDVI                                                                            satisfies 'basic'
A window is (start, end). A cached item is reused only when its window and the compositing parameters match.
"""
import datetime as dt
import glob
import json
import os
import re
from typing import Dict, List, Optional

import rasterio

SATISFIES = {"basic": ("idx8", "ndvi_peak"), "full": ("idx8",)}
SIZE_REFERENCE = {"basic": ("ndvi_peak", "idx8"), "full": ("idx8",)}     # which product to measure when estimating a download of this level
LEGACY_PARAMS = {"max_dates": 8, "min_window_valid_pct": 20.0, "scl_masked": [0, 1, 3, 8, 9, 10, 11], "baseline_offset": True, "source": "legacy engine/multiband"}


class Manifest:
    def __init__(self, cache_dir: str):
        self.dir = cache_dir
        self.path = os.path.join(cache_dir, "manifest.json")
        self.items: List[dict] = []
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as f:
                self.items = json.load(f)["items"]

    def save(self):
        os.makedirs(self.dir, exist_ok=True)
        tmp = self.path + ".part"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "items": self.items}, f, indent=1)
        os.replace(tmp, self.path)

    @staticmethod
    def _key(i: dict):
        return (i["block"], i["start"], i["end"], i["product"], i.get("item"))

    def add(self, item: dict, replace=True):
        if replace:
            k = self._key(item)
            self.items = [i for i in self.items if self._key(i) != k]
        self.items.append(item)

    def find_scene(self, block: str, item_id: str, level: str) -> Optional[dict]:
        """A cached scene (one Sentinel-2 acquisition cut to this block). A full scene also satisfies a basic request."""
        want = ("scene_basic", "scene_full") if level == "basic" else ("scene_full",)
        for i in self.items:
            if i["block"] == block and i.get("item") == item_id and i["product"] in want and os.path.exists(i["path"]):
                return i
        return None

    def find(self, block: str, start: str, end: str, indices: str) -> Optional[dict]:
        """A cached item for this block and window that satisfies the requested indices level, and whose file still exists."""
        for i in self.items:
            if i["block"] == block and i["start"] == start and i["end"] == end and i["product"] in SATISFIES[indices] and os.path.exists(i["path"]):
                return i
        return None

    def stats(self, product: str) -> Dict[str, float]:
        """Mean size on disk of one block of this product. Blocks made by this package count scenes too (disk_bytes) and are preferred;
        files indexed from the earlier scripts only know the composite, which understates the cost of a new block."""
        its = [i for i in self.items if i["product"] == product and os.path.exists(i["path"])]
        own = [i["disk_bytes"] for i in its if "disk_bytes" in i]
        sizes = own or [i["bytes"] for i in its]
        return {"n": len(sizes), "mean_bytes": (sum(sizes) / len(sizes)) if sizes else 0.0, "measured_with_scenes": bool(own)}


def _entry(path, block, start, end, product, params, item=None):
    return {"block": block, "start": start, "end": end, "product": product, "path": os.path.abspath(path), "bytes": os.path.getsize(path),
            "params": params, "item": item, "indexed_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}


def index_legacy_run(manifest: Manifest, run_dir: str, block_m: int = 20000) -> int:
    """Register the composites made by the earlier scripts (engine.py ndvi_peak tiles; multiband.py idx tiles) without copying them."""
    from .grid import block_id
    n = 0
    meta = os.path.join(run_dir, "run.json")
    start = end = None
    if os.path.exists(meta):
        with open(meta, encoding="utf-8") as f:
            m = json.load(f)
        start, end = m["start"], m["end"]
    for p in sorted(glob.glob(os.path.join(run_dir, "ndvi_peak_b*.tif"))):
        with rasterio.open(p) as s:
            b = tuple(s.bounds)
        if start:
            manifest.add(_entry(p, block_id(b, block_m), start, end, "ndvi_peak", dict(LEGACY_PARAMS, band="ndvi_max")))
            n += 1
    for sub in sorted(d for d in glob.glob(os.path.join(run_dir, "*")) if os.path.isdir(d)):
        sm = os.path.join(sub, "run.json")
        tiles = sorted(glob.glob(os.path.join(sub, "idx_b*.tif")))
        if not (os.path.exists(sm) and tiles):
            continue
        with open(sm, encoding="utf-8") as f:
            w = json.load(f)
        for p in tiles:
            with rasterio.open(p) as s:
                b = tuple(s.bounds)
            manifest.add(_entry(p, block_id(b, block_m), w["start"], w["end"], "idx8", dict(LEGACY_PARAMS, max_dates=w.get("max_dates", 8))))
            n += 1
    return n
