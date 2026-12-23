"""Optional last step: one row per farm (contract plot). Runs every time (it is cheap) after the stages, only when the config has a `farms` layer.

For every farm that touches the area:
  planted             1 when the cultivated land (pivots AND ordinary fields, classes 1 to 3) is at least `contract_partial_min_pct` of the farm (default 10%), else 0
  status              planted (>= contract_planted_min_pct, default 50%) | partial | not_planted | outside_run (no pixel of the farm lies in the run area)
  cultivated_ha / _dunum / _pct   cultivated area, and its share of the farm area that lies inside the run area (1 ha = 4 dunum)
  ndvi_mean_cultivated / ndvi_mean_farm   mean peak NDVI of the cultivated pixels / of all observed pixels of the farm
  image_dates / n_images   dates of the Sentinel-2 images the composites of the farm's blocks were built from (parsed from the scene names; empty if the cache does not list them)
  pivots_inside / pivots_partial          planted pivots with at least 95% of their circle in the farm / with 5% to 95% in it
  pivots_confirmed / pivots_probable / pivot_ha / idle_circles   as before (pivot assigned to the farm that holds its centre)
Writes: column `farm` on layer `pivots`, layer `farms` (polygons with all columns), pivots_per_farm.csv (same name as before, more columns), pivot_list.csv.
Pivots outside every farm keep `farm` empty and are counted apart. Farms with the same name get " (2)", " (3)" so that no two rows share a name.
"""
import os
import re

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

INSIDE_MIN = 0.95          # a pivot counts as fully inside a farm when this share of its circle is in it
PARTIAL_MIN = 0.05         # below this share it is only a sliver: not counted for that farm
SCENE_DATE = re.compile(r"_(\d{4})(\d{2})(\d{2})T\d{6}_")


def _labels(col) -> list:
    """Text of the name field: whole numbers without '.0' (a plot number stored as a decimal), empty values get farm_<row>."""
    out = []
    for i, v in enumerate(col.tolist()):
        if v is None or (isinstance(v, float) and v != v) or str(v).strip() in ("", "nan", "None"):
            out.append(f"farm_{i + 1}")
        elif isinstance(v, float) and v == int(v):
            out.append(str(int(v)))
        else:
            out.append(str(v).strip())
    return out


def _unique(names):
    seen, out = {}, []
    for n in names:
        seen[n] = seen.get(n, 0) + 1
        out.append(n if seen[n] == 1 else f"{n} ({seen[n]})")
    return out


def _dates_by_block(ctx) -> dict:
    """{block: sorted ISO dates} of the images behind the main-window composite of each block. A block whose composite does not list its scenes is left out."""
    from ..cache import Manifest
    out = {}
    try:
        man = Manifest(ctx.cfg.path(ctx.cfg["cache_dir"]))
        lvl = ctx.cfg.level(ctx.main_window)
        for bid in ctx.plan.blocks:
            it = man.find(bid, ctx.main_window["start"], ctx.main_window["end"], lvl)
            ds = set()
            for sid in ((it or {}).get("params") or {}).get("scenes") or []:
                m = SCENE_DATE.search(sid)
                if m:
                    ds.add("-".join(m.groups()))
            if ds:
                out[bid] = sorted(ds)
    except Exception:
        pass
    return out


def image_dates(ctx, F) -> tuple:
    """(list of 'date, date' strings, list of counts) per farm: the dates of every block the farm touches, all together."""
    from shapely.geometry import box
    from ..download import block_bounds
    byb = _dates_by_block(ctx)
    boxes = {b: box(*block_bounds(b, ctx.block_m)) for b in byb}
    txt, cnt = [], []
    for g in F.geometry.values:
        ds = sorted({d for b, bx in boxes.items() if bx.intersects(g) for d in byb[b]})
        txt.append(", ".join(ds)); cnt.append(len(ds))
    return txt, cnt, len(byb), len(ctx.plan.blocks)


def pivot_counts(P, F) -> pd.DataFrame:
    """Per farm (row position in F): planted pivots fully inside and partly inside. A pivot is counted for every farm that holds at least 5% of its circle."""
    cols = ["pivots_inside", "pivots_partial"]
    zero = pd.DataFrame(0, index=range(len(F)), columns=cols)
    Pp = P[(P.planted == 1) & P.geometry.notna() & ~P.geometry.is_empty][["pivot_id", "geometry"]].reset_index(drop=True)
    if not len(Pp) or not len(F):
        return zero
    Fi = gpd.GeoDataFrame({"fi": np.arange(len(F))}, geometry=F.geometry.values, crs=F.crs)
    J = gpd.sjoin(Pp, Fi, how="inner", predicate="intersects")
    if not len(J):
        return zero
    area_p = shapely.area(J.geometry.values)
    inter = shapely.area(shapely.intersection(J.geometry.values, F.geometry.values[J.fi.values]))
    frac = np.where(area_p > 0, inter / np.maximum(area_p, 1e-9), 0.0)
    J = J.assign(frac=frac)
    ins = J[J.frac >= INSIDE_MIN].groupby("fi").size()
    par = J[(J.frac >= PARTIAL_MIN) & (J.frac < INSIDE_MIN)].groupby("fi").size()
    out = zero.copy()
    out.loc[ins.index, "pivots_inside"] = ins.values
    out.loc[par.index, "pivots_partial"] = par.values
    return out


def run(ctx) -> dict:
    from ..report.zonal import zonal
    spec = ctx.cfg["farms"]
    try:
        P = gpd.read_file(ctx.gpkg, layer="pivots")
    except Exception:
        P = None
    if P is not None:
        P = P.drop(columns=[c for c in ("farm",) if c in P.columns])
    if not spec:
        if P is not None:
            P.to_file(ctx.gpkg, layer="pivots", driver="GPKG")
        return {}
    path = spec["path"] if os.path.isabs(spec["path"]) else os.path.join(ctx.cfg.base_dir, spec["path"])
    F = gpd.read_file(path, layer=spec.get("layer") or None).to_crs(ctx.crs)
    F = F[F.geometry.notna() & ~F.geometry.is_empty].reset_index(drop=True)
    F = F[shapely.intersects(F.geometry.values, ctx.aoi.geometry)].reset_index(drop=True)
    nf = spec.get("name_field")
    named = bool(nf and nf in F.columns)
    F["farm"] = pd.Series(_unique(_labels(F[nf])) if named else ["farm_" + str(i + 1) for i in range(len(F))], index=F.index, dtype=object)   # text even when no farm is inside the area
    F = F[["farm", "geometry"]]
    if nf and not named:
        ctx.say("farms", f"WARNING: the name field '{nf}' is not a column of the farms layer: farms are named farm_1, farm_2, ... Choose a real field (for example the plot number).")

    # pivots: the farm that holds the centre (as before)
    if P is not None and len(P):
        pts = gpd.GeoDataFrame({"pivot_id": P.pivot_id.values}, geometry=gpd.points_from_xy(P.center_x, P.center_y), crs=ctx.crs)
        J = gpd.sjoin(pts, F, how="left", predicate="within").drop_duplicates("pivot_id")
        P["farm"] = P.pivot_id.map(J.set_index("pivot_id")["farm"]).fillna("")
        P.to_file(ctx.gpkg, layer="pivots", driver="GPKG")
        P.drop(columns="geometry").to_csv(ctx.path("pivot_list.csv"), index=False, encoding="utf-8-sig")
        inside = P[P.farm != ""]
        pc = pivot_counts(P, F)
    else:
        P = gpd.GeoDataFrame({"pivot_id": [], "planted": [], "farm": []}, geometry=[], crs=ctx.crs)
        inside = P
        pc = pd.DataFrame(0, index=range(len(F)), columns=["pivots_inside", "pivots_partial"])

    Z = zonal(ctx, F)
    rep = ctx.params["report"]
    planted_min, partial_min = float(rep["contract_planted_min_pct"]), float(rep["contract_partial_min_pct"])
    pct = Z.cultivated_pct.values
    status = np.select([np.isnan(pct), pct >= planted_min, pct >= partial_min], ["outside_run", "planted", "partial"], "not_planted")
    dates, ndates, with_dates, n_blocks = image_dates(ctx, F)
    T = pd.DataFrame({
        "farm": F.farm.values,
        "planted": (np.nan_to_num(pct, nan=0.0) >= partial_min).astype(int),
        "status": status,
        "cultivated_ha": Z.cultivated_ha.round(2).values,
        "cultivated_dunum": Z.cultivated_dunum.round(1).values,
        "cultivated_pct": np.round(pct, 1),
        "ndvi_mean_cultivated": Z.ndvi_mean_cultivated.round(3).values,
        "ndvi_mean_farm": Z.ndvi_mean_farm.round(3).values,
        "image_dates": dates,
        "n_images": ndates,
        "observed_pct": Z.observed_pct.round(0).values,
        "farm_area_ha": (shapely.area(F.geometry.values) / 1e4).round(2),
        "area_in_run_ha": Z.area_in_run_ha.round(2).values,
        "other_field_ha": Z.ha_field_other.round(2).values,
    })
    from . import extras
    try:
        XM = extras.farm_means(ctx, F)
    except Exception as e:           # the extra columns are a bonus: a problem with them never costs the farms table
        XM = {}
        ctx.say("farms", "extra-index means not written: " + str(e)[:150])
    for k, (mc, ma) in XM.items():
        T[f"{k}_mean_cultivated"] = np.round(mc, 3)
        T[f"{k}_mean_farm"] = np.round(ma, 3)
    rows = []
    for name, g in inside.groupby("farm"):
        pl = g[g.planted == 1]
        rows.append({"farm": name, "pivots_confirmed": int((pl.confidence == "confirmed").sum()), "pivots_probable": int((pl.confidence == "probable").sum()),
                     "pivot_ha": round(float(pl.area_ha.sum()), 1), "idle_circles": int((g.planted == 0).sum())})
    PV = pd.DataFrame(rows, columns=["farm", "pivots_confirmed", "pivots_probable", "pivot_ha", "idle_circles"])
    T = T.merge(PV, on="farm", how="left")
    for c in ("pivots_confirmed", "pivots_probable", "idle_circles"):
        T[c] = T[c].fillna(0).astype(int)
    T["pivot_ha"] = T["pivot_ha"].fillna(0.0)
    T["pivots_inside"] = pc.pivots_inside.values
    T["pivots_partial"] = pc.pivots_partial.values
    T = T.sort_values(["cultivated_ha", "pivots_confirmed"], ascending=False).reset_index(drop=True)
    T.to_csv(ctx.path("pivots_per_farm.csv"), index=False, encoding="utf-8-sig")
    F.merge(T, on="farm").to_file(ctx.gpkg, layer="farms", driver="GPKG")

    out = P[P.farm == ""] if len(P) else P
    info = {"n_farms": int(len(F)), "farms_planted": int(T.planted.sum()), "farms_with_pivots": int((T.pivots_confirmed + T.pivots_probable > 0).sum()),
            "pivots_outside_farms": int(((out.planted == 1)).sum()) if len(out) else 0, "pivots_in_farms": int(((inside.planted == 1)).sum()) if len(inside) else 0,
            "farms_with_dates": int((T.n_images > 0).sum())}
    ctx.say("farms", f"{info['n_farms']} farms touch the area: {info['farms_planted']} planted (1), {info['n_farms'] - info['farms_planted']} not (0); {info['farms_with_pivots']} have pivots; "
                     f"{info['pivots_outside_farms']} planted pivots are outside every farm")
    if with_dates < n_blocks:
        ctx.say("farms", f"image dates: {with_dates} of {n_blocks} blocks list their images in the cache; farms in the others show no dates")
    low = int((T.observed_pct < float(rep["min_observed_pct"])).sum())
    if low:
        ctx.say("farms", f"{low} farms have less than {rep['min_observed_pct']:.0f}% of their area observed (cloud or no data): their 0 may mean 'not seen'")
    return info
