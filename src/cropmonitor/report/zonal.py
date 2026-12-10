"""Statistics of the finished winter-crop map for any set of polygons (reporting units, contracts), counted only inside the area of interest."""
import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio import features
from rasterio.windows import Window

from ..analysis.classes import FLAGS, NAMES

PX_HA = 0.01
STRIP = 2000


def zonal(ctx, zones: gpd.GeoDataFrame) -> pd.DataFrame:
    """One row per zone (same order as `zones`): pixels counted in hectares.
    area_in_run_ha     zone area that lies inside the area of interest
    observed_pct       share of that area with a valid April observation (the rest was cloud or no data)
    ndvi_mean_farm / ndvi_mean_cultivated   mean peak NDVI of the observed pixels of the zone / of its cultivated pixels (NaN when there are none)
    ha_<class>         area of each class; cultivated_ha = classes 1 to 3
    flag_<name>_ha     cultivated area carrying each review flag; flag_any_ha any flag
    """
    zones = zones.reset_index(drop=True)
    n = len(zones)
    acc = {k: np.zeros(n + 1) for k in ["px", "obs", "ndall", "ndcult", "ncult"] + [f"c{c}" for c in NAMES] + [f"f{b}" for b in FLAGS] + ["fany"]}
    sidx = zones.sindex
    with rasterio.open(ctx.path("winter_classes.tif")) as rc, rasterio.open(ctx.path("winter_flags.tif")) as rf, rasterio.open(ctx.path("ndvi_peak_10m.tif")) as rn:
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
            cls = rc.read(1, window=win)[sel]; fl = rf.read(1, window=win)[sel]; nd = rn.read(1, window=win)[sel]
            bc = lambda m: np.bincount(i, weights=m.astype(float), minlength=n + 1)
            acc["px"] += bc(np.ones(len(i), bool)); acc["obs"] += bc(nd > -5)
            for c in NAMES:
                acc[f"c{c}"] += bc(cls == c)
            cult = np.isin(cls, (1, 2, 3))
            ok = nd > -5
            acc["ndall"] += np.bincount(i, weights=np.where(ok, nd, 0.0).astype(float), minlength=n + 1)
            acc["ndcult"] += np.bincount(i, weights=np.where(ok & cult, nd, 0.0).astype(float), minlength=n + 1)
            acc["ncult"] += bc(ok & cult)
            for b in FLAGS:
                acc[f"f{b}"] += bc(cult & ((fl & b) > 0))
            acc["fany"] += bc(cult & (fl > 0))
    out = pd.DataFrame(index=range(n))
    out["area_in_run_ha"] = acc["px"][1:] * PX_HA
    out["observed_pct"] = np.where(acc["px"][1:] > 0, 100 * acc["obs"][1:] / np.maximum(acc["px"][1:], 1), np.nan)
    out["ndvi_mean_farm"] = np.where(acc["obs"][1:] > 0, acc["ndall"][1:] / np.maximum(acc["obs"][1:], 1), np.nan)
    out["ndvi_mean_cultivated"] = np.where(acc["ncult"][1:] > 0, acc["ndcult"][1:] / np.maximum(acc["ncult"][1:], 1), np.nan)
    for c, name in NAMES.items():
        out[f"ha_{name}"] = acc[f"c{c}"][1:] * PX_HA
    out["cultivated_ha"] = out.ha_pivot + out.ha_pivot_probable + out.ha_field_other
    out["cultivated_dunum"] = out.cultivated_ha * 4
    out["cultivated_pct"] = np.where(out.area_in_run_ha > 0, 100 * out.cultivated_ha / out.area_in_run_ha.where(out.area_in_run_ha > 0, 1), np.nan)
    for b, name in FLAGS.items():
        out[f"flag_{name}_ha"] = acc[f"f{b}"][1:] * PX_HA
    out["flag_any_ha"] = acc["fany"][1:] * PX_HA
    return out


def shapely_box(a, b, c, d):
    from shapely.geometry import box
    return box(a, b, c, d)


def overlap_warning(zones: gpd.GeoDataFrame):
    """Zones that overlap are painted last-wins, so shared pixels count for one zone only. Returns a warning text or None."""
    if len(zones) < 2:
        return None
    u = zones.geometry.union_all().area
    s = zones.geometry.area.sum()
    return None if s <= u * 1.01 else f"the reporting polygons overlap ({100 * (s - u) / u:.1f}% of their area counted twice): shared pixels are counted for one polygon only"
