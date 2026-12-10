"""Stage `extras`: the extra indices the user chose (config `extra_indices`) as one raster, and their means per farm.

Reads the extra-index composites in the cache (built by Downloader.extras_pass; nothing is downloaded here). A block that has none stays no-data there.
`extras_10m.tif` has one band per index, named (ndwi, mndwi, ndmi, ndre, bsi, evi): the median over the dates the main window used.
"""
import os

import numpy as np
import rasterio
from rasterio import features
from rasterio.windows import Window

from ..cache import Manifest
from .ctx import Ctx, write_raster
from .mosaic import NODATA, _fill_named

OUT = "extras_10m.tif"
STRIP = 2000


def wanted(ctx: Ctx) -> list:
    return sorted(ctx.cfg["extra_indices"])


def files(ctx: Ctx) -> dict:
    man = Manifest(ctx.cfg.path(ctx.cfg["cache_dir"]))
    w = ctx.main_window
    out = {}
    for bid in ctx.plan.blocks:
        it = man.find_extra(bid, w["start"], w["end"])
        if it:
            out[bid] = it
    return out


def signature(ctx: Ctx) -> list:
    return [[bid, it["path"], os.stat(it["path"]).st_size, int(os.stat(it["path"]).st_mtime)] for bid, it in sorted(files(ctx).items())]


def present(path: str) -> list:
    """Index names (band names) of an extras raster; [] when it does not exist."""
    if not os.path.exists(path):
        return []
    with rasterio.open(path) as s:
        return [s.descriptions[i] for i in range(s.count)]


def run(ctx: Ctx):
    names = wanted(ctx)
    fs = files(ctx)
    if not fs:
        ctx.say("extras", "no extra-index images for this area and these dates in the cache (they are downloaded on the next normal run); the indices are skipped")
        return
    arrays, n_full = _fill_named(ctx, fs, tuple(names))
    keep = [(n, a) for n, a in zip(names, arrays) if (a > -5).any()]
    if not keep:
        ctx.say("extras", "the cached extra-index images do not hold the chosen indices; they are skipped")
        return
    write_raster(ctx.path(OUT), [a for _, a in keep], ctx.tf, ctx.crs, "float32", NODATA, [n for n, _ in keep])
    ctx.say("extras", f"extra indices written: {', '.join(n for n, _ in keep)} ({n_full} of {len(ctx.plan.blocks)} blocks have all of them)")


def farm_means(ctx: Ctx, zones) -> dict:
    """{index: (mean over the cultivated pixels, mean over all observed pixels)} per zone, as two arrays each (NaN where there is nothing). Counted inside the area of interest."""
    p = ctx.path(OUT)
    names = present(p)
    if not names:
        return {}
    zones = zones.reset_index(drop=True)
    n = len(zones)
    sidx = zones.sindex
    acc = {k: {"sum_c": np.zeros(n + 1), "n_c": np.zeros(n + 1), "sum_a": np.zeros(n + 1), "n_a": np.zeros(n + 1)} for k in names}
    from ..report.zonal import shapely_box
    with rasterio.open(ctx.path("winter_classes.tif")) as rc, rasterio.open(p) as rx:
        H, W = rc.height, rc.width
        for r0 in range(0, H, STRIP):
            h = min(STRIP, H - r0)
            win = Window(0, r0, W, h)
            wtf = ctx.tf * rasterio.Affine.translation(0, r0)
            x0, y1 = wtf.c, wtf.f
            hit = sidx.query(shapely_box(x0, y1 - h * 10.0, x0 + W * 10.0, y1))
            if not len(hit):
                continue
            ids = features.rasterize([(zones.geometry.iloc[i], int(i) + 1) for i in hit if zones.geometry.iloc[i] is not None and not zones.geometry.iloc[i].is_empty],
                                     out_shape=(h, W), transform=wtf, fill=0, dtype="int32")
            sel = (ids > 0) & ctx.aoi_mask((h, W), wtf)
            if not sel.any():
                continue
            i = ids[sel]
            cult = np.isin(rc.read(1, window=win)[sel], (1, 2, 3))
            for b, k in enumerate(names, 1):
                v = rx.read(b, window=win)[sel]
                ok = v > -5
                a = acc[k]
                a["sum_a"] += np.bincount(i, weights=np.where(ok, v, 0.0).astype(float), minlength=n + 1)
                a["n_a"] += np.bincount(i, weights=ok.astype(float), minlength=n + 1)
                a["sum_c"] += np.bincount(i, weights=np.where(ok & cult, v, 0.0).astype(float), minlength=n + 1)
                a["n_c"] += np.bincount(i, weights=(ok & cult).astype(float), minlength=n + 1)
    out = {}
    for k, a in acc.items():
        out[k] = (np.where(a["n_c"][1:] > 0, a["sum_c"][1:] / np.maximum(a["n_c"][1:], 1), np.nan),
                  np.where(a["n_a"][1:] > 0, a["sum_a"][1:] / np.maximum(a["n_a"][1:], 1), np.nan))
    return out


def summary(ctx: Ctx, max_pixels: int = 400000, step: int = 7) -> dict:
    """How the chosen indices look on the cultivated land and how much they repeat each other (for the report).

    Reads every `step`-th row and column of the extras raster inside the area of interest, keeps the pixels that are cultivated (classes 1 to 3) and valid in all bands,
    and returns {"names" (NDVI first), "n", "stats": {index: {mean, p10, p90}}, "corr": [[...]]} (Pearson correlation of the pixel values). {} when there are fewer than 200 such pixels.
    """
    p = ctx.path(OUT)
    names = present(p)
    if not names:
        return {}
    rows = []
    nd = ctx.path("ndvi_peak_10m.tif")
    with rasterio.open(ctx.path("winter_classes.tif")) as rc, rasterio.open(p) as rx, rasterio.open(nd) as rn:
        H, W = rc.height, rc.width
        for r0 in range(0, H, STRIP):
            h = min(STRIP, H - r0)
            win = Window(0, r0, W, h)
            wtf = ctx.tf * rasterio.Affine.translation(0, r0)
            sel = ctx.aoi_mask((h, W), wtf)
            sel[:, :] &= np.isin(rc.read(1, window=win), (1, 2, 3))
            mask = np.zeros_like(sel)
            mask[::step, ::step] = True
            sel &= mask
            if not sel.any():
                continue
            X = np.vstack([rn.read(1, window=win)[sel][None, :], rx.read(window=win)[:, sel]]).T       # first column: NDVI of the main image (highest of the dates)
            rows.append(X[(X > -5).all(axis=1)])
    if not rows:
        return {}
    X = np.vstack(rows)
    if len(X) < 200:
        return {}
    if len(X) > max_pixels:
        X = X[np.random.default_rng(0).choice(len(X), max_pixels, replace=False)]
    names = ["ndvi"] + names
    stats = {k: {"mean": float(X[:, i].mean()), "p10": float(np.percentile(X[:, i], 10)), "p90": float(np.percentile(X[:, i], 90))} for i, k in enumerate(names)}
    with np.errstate(invalid="ignore", divide="ignore"):
        C = np.corrcoef(X, rowvar=False) if len(names) > 1 else np.ones((1, 1))
    return {"names": names, "n": int(len(X)), "stats": stats, "corr": [[None if c != c else float(c) for c in r] for r in C]}
