"""Early emergence of winter crops: ground that turned green after November.

Made from two ordinary analyses of the same place, nothing new is downloaded:
  stage     an analysis of December, January, February or early March (its highest SAVI in the window)
  baseline  the analysis of the November before it (its highest SAVI)

A pixel counts when SAVI reached `savi_min` and rose by `rise_min` over November. Patches under `min_ha` are dropped
and open water is left out. It says that something came up, not which crop, and «nothing yet» does not say that a
contract was not sown. The thresholds were picked on one season in Al-Qaim against the April map, not against field
visits (docs/CropMonitor_EarlyDetection_ar_301226_v1.md).
"""
import os

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
import shapely
from rasterio import features
from rasterio.enums import Resampling
from rasterio.vrt import WarpedVRT
from rasterio.windows import Window, from_bounds, transform as window_transform
from scipy import ndimage

RULE = {"savi_min": 0.17, "rise_min": 0.05, "green_before_ndvi": 0.25, "min_ha": 1.0, "share_min": 0.10, "seen_min": 0.70}
STAGES = ("m12", "m01", "m02", "m03")
BASELINE = "m11"
WATER = (1, 2)                  # classes of water_wetland_20m.tif


def winter_of(run) -> int:
    """The year a winter season starts in: November 2026 to March 2027 is 2026."""
    return run["year"] if int(run["season"][1:]) >= 9 else run["year"] - 1


def pairs(runs, shapes):
    """(stage run, the November run that covers most of it) for every stage run that has one. Also the stage runs without."""
    found, lonely = [], []
    for r in runs:
        if r["season"] not in STAGES:
            continue
        area = shapes.get(r["run"])
        best, most = None, 0.0
        for b in runs:
            if b["season"] != BASELINE or winter_of(b) != winter_of(r):
                continue
            other = shapes.get(b["run"])
            over = 1.0 if area is None or other is None else shapely.intersection(area, other).area
            if over > most:
                best, most = b, over
        usable = best is not None and all(os.path.isfile(os.path.join(x["folder"], "savi_peak_10m.tif")) for x in (r, best))
        if usable:
            found.append((r, best))
        else:
            lonely.append(r)
    return found, lonely


def _onto(path, grid, window=None):
    """A picture read on the stage run's grid; NaN where it has no data."""
    if not os.path.isfile(path):
        return None
    with rasterio.open(path) as src:
        nodata = src.nodata
        with WarpedVRT(src, nodata=nodata, src_nodata=nodata, resampling=Resampling.nearest, **grid) as vrt:
            a = vrt.read(1, window=window).astype(np.float32)
    if nodata is not None:
        a[a == nodata] = np.nan
    return a


def layers(stage, base, rule):
    """The new green of a stage run: (flag, seen, green in November) on its grid, and the grid."""
    with rasterio.open(os.path.join(stage["folder"], "savi_peak_10m.tif")) as src:
        grid = dict(crs=src.crs, transform=src.transform, width=src.width, height=src.height)
        now = src.read(1).astype(np.float32)
        if src.nodata is not None:
            now[now == src.nodata] = np.nan
    before = _onto(os.path.join(base["folder"], "savi_peak_10m.tif"), grid)
    seen = np.isfinite(now) & np.isfinite(before)
    with np.errstate(invalid="ignore"):
        flag = seen & (now >= rule["savi_min"]) & (now - before >= rule["rise_min"])
        ndvi = _onto(os.path.join(base["folder"], "ndvi_peak_10m.tif"), grid)
        green = np.zeros_like(flag) if ndvi is None else ndvi >= rule["green_before_ndvi"]
    water = _onto(os.path.join(stage["folder"], "water_wetland_20m.tif"), grid)
    if water is not None:
        wet = np.isin(water, WATER)
        flag &= ~wet
        green &= ~wet
    pixel_m2 = abs(grid["transform"].a * grid["transform"].e)
    labels, n = ndimage.label(flag)                                     # edge neighbours, as the polygons are drawn
    if n:
        big = np.bincount(labels.ravel()) * pixel_m2 >= rule["min_ha"] * 10000
        big[0] = False
        flag = big[labels]
    return flag, seen, green, grid


def patches(flag, grid, crs):
    """The new green as polygons in the columns of the engine's crop layer, so it is cut at the contracts like one."""
    shapes = [shapely.geometry.shape(g) for g, v in features.shapes(flag.astype(np.uint8), mask=flag, transform=grid["transform"],
                                                                    connectivity=4)]
    n = len(shapes)
    return gpd.GeoDataFrame({"comp_id": np.arange(1, n + 1), "class_code": np.full(n, 3), "class": ["early"] * n,
                             "review_flag": np.zeros(n, "int64")}, geometry=shapes, crs=grid["crs"].to_wkt()).to_crs(crs)


def contract_state(run, contracts, aoi, flag, seen, green, grid, rule):
    """Per contract inside the run area: emerged, not_yet, green_before (green already in November) or outside_run (not seen)."""
    rows = []
    shapes = contracts.geometry if aoi is None else contracts.geometry.intersection(aoi)
    on_grid = shapes.to_crs(grid["crs"].to_wkt()).values
    for uid, g, area_m2 in zip(contracts.contract_uid, on_grid, shapes.area.values):
        if g is None or g.is_empty or area_m2 < 100:
            continue
        w = from_bounds(*g.bounds, transform=grid["transform"])
        r0, c0 = max(0, int(np.floor(w.row_off))), max(0, int(np.floor(w.col_off)))
        r1 = min(grid["height"], int(np.ceil(w.row_off + w.height)))
        c1 = min(grid["width"], int(np.ceil(w.col_off + w.width)))
        seen_share = new_share = old_share = 0.0
        if r1 > r0 and c1 > c0:
            win = Window(c0, r0, c1 - c0, r1 - r0)
            shape = (r1 - r0, c1 - c0)
            inside = features.geometry_mask([g], out_shape=shape, transform=window_transform(win, grid["transform"]), invert=True)
            if not inside.any():
                inside = features.geometry_mask([g], out_shape=shape, transform=window_transform(win, grid["transform"]), invert=True,
                                                all_touched=True)
            at = (slice(r0, r1), slice(c0, c1))
            total = inside.sum()
            if total:
                seen_share = (seen[at] & inside).sum() / total
                new_share = (flag[at] & inside).sum() / total
                old_share = (green[at] & inside).sum() / total
        status = ("outside_run" if seen_share < rule["seen_min"] else "emerged" if new_share >= rule["share_min"]
                  else "green_before" if old_share >= rule["share_min"] else "not_yet")
        rows.append((uid, run["area"], run["year"], run["season"], round(new_share * area_m2 / 10000.0, 2),
                     round(100.0 * new_share, 1), status, round(area_m2 / 10000.0, 2), round(100.0 * seen_share, 1)))
    cols = ["contract_uid", "run_area", "year", "season", "cultivated_ha", "cultivated_pct", "status", "area_in_run_ha", "seen_pct"]
    return pd.DataFrame(rows, columns=cols)
