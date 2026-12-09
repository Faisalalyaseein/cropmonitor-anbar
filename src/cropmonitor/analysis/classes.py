"""Stages `classes_pre` and `classes`: the combined winter-crop map, one class per 10 m pixel, plus review flags.

Classes (a higher number wins where they overlap; algae last):
  1 pivot   2 pivot_probable   3 field_other (cultivated, not a pivot)   10 algae_on_water (excluded)   11 urban_green (excluded)
Cultivated = classes 1 to 3. A pivot only counts as planted when at least pivot_green_min % of its pixels are green.
Review flags on cultivated land (marks, NOT exclusions), kept in `review_flag`:
  near_water_check, reed_marsh_candidate, small_wetland (from the land-cover layers and the texture test), evergreen_candidate (green in January and April:
  perennial crop, orchard, reed, alfalfa), wadi_candidate (DEM test).
January (only when a January window is configured): green pixels that are water in January become algae_on_water.
`classes_pre` makes the polygons the wadi test needs (layer winter_crops_pre); `classes` is the final map and adds the wadi mark.
Outputs: winter_classes.tif, layer `winter_crops`, areas.csv (inside the area of interest), pivots.csv. clip_to_boundary cuts the raster and polygons to the area.
All thresholds are assumptions, not validated.
"""
import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
import shapely
from rasterio import features
from rasterio.windows import Window
from scipy import ndimage as ndi
from skimage.morphology import remove_small_objects

from .ctx import Ctx, write_raster

NAMES = {1: "pivot", 2: "pivot_probable", 3: "field_other", 10: "algae_on_water", 11: "urban_green"}
CULT = (1, 2, 3)
FLAGS = {1: "near_water_check", 2: "reed_marsh_candidate", 4: "small_wetland", 8: "evergreen_candidate", 16: "wadi_candidate"}


def _paint(arr, geoms, value, tf):
    geoms = [g for g in geoms if g is not None and not g.is_empty]
    if geoms:
        arr[features.rasterize([(g, 1) for g in geoms], out_shape=arr.shape, transform=tf, fill=0, dtype="uint8").astype(bool)] = value


def build(ctx: Ctx, final: bool):
    p = ctx.params["classes"]
    P = gpd.read_file(ctx.gpkg, layer="patches_wet")
    S = gpd.read_file(ctx.gpkg, layer="pivot_segments_wet")
    R = gpd.read_file(ctx.gpkg, layer="algae_reed_candidates")
    with rasterio.open(ctx.path("ndvi_peak_10m.tif")) as v:
        H, W = v.height, v.width
    cls = np.zeros((H, W), np.uint8)
    chk = P.wet_class.isin(["wet_mixed_check", "near_water_irregular"]) if len(P) else []
    if len(P):
        _paint(cls, P.geometry, 3, ctx.tf)
    planted = S.green_pct >= p["pivot_green_min"] if len(S) else []
    if len(S):
        _paint(cls, S[(S.kind == "pivot_probable") & planted].geometry, 2, ctx.tf)
        _paint(cls, S[(S.kind == "pivot") & planted].geometry, 1, ctx.tf)
    if len(P):
        _paint(cls, P[P.built_pct >= p["built_pct_urban"]].geometry, 11, ctx.tf)
        _paint(cls, P[P.wet_class == "algae_on_water"].geometry, 10, ctx.tf)
    flag = np.zeros((H, W), np.uint8)
    srcs = [(P[chk].geometry if len(P) else [], 1), (R.geometry, 2), (P[P.wet_class == "reed_wetland_small"].geometry if len(P) else [], 4)]
    for geoms, bit in srcs:
        geoms = [g for g in geoms if g is not None and not g.is_empty]
        if geoms:
            flag[features.rasterize([(g, 1) for g in geoms], out_shape=(H, W), transform=ctx.tf, fill=0, dtype="uint8").astype(bool)] |= bit
    cult = np.isin(cls, CULT)
    flag[~cult] = 0
    note = "January not used (no jan_window): evergreen flag and January water are missing"
    if ctx.jan_window:
        wj = np.zeros((H, W), bool); ev = np.zeros((H, W), bool)
        with rasterio.open(ctx.path("jan_10m.tif")) as vj, rasterio.open(ctx.path("ndvi_peak_10m.tif")) as va:
            for r0 in range(0, H, 2000):
                win = Window(0, r0, W, min(2000, H - r0))
                nj = vj.read(1, window=win); mw = vj.read(2, window=win); na = va.read(1, window=win)
                wj[r0:r0 + win.height] = (mw > p["jan_mndwi_water"]) & (mw > -5)
                ev[r0:r0 + win.height] = (nj >= p["jan_ndvi_evergreen"]) & (na >= p["apr_ndvi_evergreen"]) & (nj > -5)
        wj = remove_small_objects(wj, p["min_blob_px"]); ev = remove_small_objects(ev, p["min_blob_px"])
        cls[wj & cult] = 10
        flag[ev & np.isin(cls, CULT)] |= 8
        note = "January used"
    if final:
        try:
            Wd = gpd.read_file(ctx.gpkg, layer="wadi_candidates")
            wg = [g for g in Wd[Wd.wadi_candidate == 1].geometry if g is not None and not g.is_empty]
        except Exception:
            wg = []
        if wg:
            wm = features.rasterize([(g, 1) for g in wg], out_shape=(H, W), transform=ctx.tf, fill=0, dtype="uint8").astype(bool)
            flag[wm & (cls == 3)] |= 16
    flag[~np.isin(cls, CULT)] = 0
    in_aoi = ctx.aoi_mask((H, W), ctx.tf)
    if (not final) or ctx.cfg["clip_to_boundary"]:
        cls[~in_aoi] = 0
        flag[~in_aoi] = 0
    return cls, flag, in_aoi, S, planted, note


def polygons(ctx: Ctx, cls, flag, in_aoi):
    H, W = cls.shape
    codes = cls.astype(np.uint16) * 32 + flag
    uniq = [int(c) for c in np.unique(codes[codes > 0]) if int(c) // 32 in NAMES]
    lab = np.zeros((H, W), np.int32); off = 0; comp_class, comp_flag = {}, {}
    for code in uniq:
        l, n = ndi.label(codes == code)
        m = l > 0
        lab[m] = l[m] + off
        for k in range(1, n + 1):
            comp_class[off + k] = code // 32; comp_flag[off + k] = code % 32
        off += n
    px_ha = 0.01
    tot = np.bincount(lab[lab > 0], minlength=off + 1) * px_ha
    ins = np.bincount(lab[in_aoi & (lab > 0)], minlength=off + 1) * px_ha
    polys, ids = [], []
    for g, val in features.shapes(lab, mask=lab > 0, transform=ctx.tf, connectivity=4):
        polys.append(shapely.geometry.shape(g)); ids.append(int(val))
    G = gpd.GeoDataFrame({"comp_id": ids, "geometry": polys}, geometry="geometry", crs=ctx.crs)
    if len(G):
        G["geometry"] = G.geometry.simplify(ctx.params["classes"]["simplify_m"], preserve_topology=True)
    G["class_code"] = G.comp_id.map(comp_class)
    G["class"] = G.class_code.map(NAMES)
    G["review_flag"] = G.comp_id.map(comp_flag).map(lambda v: ",".join(n for b, n in FLAGS.items() if int(v) & b))
    G["area_ha"] = tot[G.comp_id.values] if len(G) else []
    G["area_in_aoi_ha"] = ins[G.comp_id.values] if len(G) else []
    return G


def tables(ctx: Ctx, cls, flag, in_aoi, S, planted):
    px_ha = 0.01
    rows = []
    for code, name in NAMES.items():
        a = ((cls == code) & in_aoi).sum() * px_ha
        rows.append({"class_code": code, "class": name, "area_ha": a, "area_dunum": a * 4})
    T = pd.DataFrame(rows)
    c = T[T.class_code.isin(CULT)][["area_ha", "area_dunum"]].sum()
    T = pd.concat([T, pd.DataFrame([{"class_code": 0, "class": "CULTIVATED TOTAL (1 to 3)", **c.to_dict()}])], ignore_index=True)
    fr = [{"class_code": 100 + b, "class": "of which flagged: " + n, "area_ha": (((flag & b) > 0) & in_aoi).sum() * px_ha, "area_dunum": (((flag & b) > 0) & in_aoi).sum() * px_ha * 4} for b, n in FLAGS.items()]
    T = pd.concat([T, pd.DataFrame(fr)], ignore_index=True).round(1)
    if len(S):
        pv = S[S.kind.isin(["pivot", "pivot_probable"]) & planted]
        pv = pv[shapely.contains_xy(ctx.aoi.geometry, pv.geometry.centroid.x.values, pv.geometry.centroid.y.values)]
        PT = pv.groupby("kind").agg(pivots=("seg_id", "count"), area_ha=("area_ha", "sum")).round(1).reset_index()
    else:
        PT = pd.DataFrame({"kind": [], "pivots": [], "area_ha": []})
    return T, PT


PIVOT_COLS = ["pivot_id", "confidence", "planted", "area_ha", "diameter_m", "center_x", "center_y", "lon", "lat", "fill", "ring_share", "ndvi_mean", "green_pct",
              "wet_class", "near_water_pct"]


def pivot_layer(ctx: Ctx, S, planted):
    """One row per detected circle (kind pivot or pivot_probable) whose centre is inside the area: layer `pivots` and pivot_list.csv.
    confidence: confirmed (strict circle test) or probable (relaxed). planted = 1 when enough of the circle is green (these are the ones counted)."""
    if not len(S):
        return 0
    pv = S[S.kind.isin(["pivot", "pivot_probable"])].copy()
    pv["planted"] = (pv.green_pct >= ctx.params["classes"]["pivot_green_min"]).astype(int)
    c = pv.geometry.centroid
    pv = pv[shapely.contains_xy(ctx.aoi.geometry, c.x.values, c.y.values)].copy()
    if not len(pv):
        return 0
    pv["confidence"] = np.where(pv.kind == "pivot", "confirmed", "probable")
    pv = pv.sort_values(["confidence", "area_ha"], ascending=[True, False]).reset_index(drop=True)
    pv.insert(0, "pivot_id", np.arange(1, len(pv) + 1))
    c = pv.geometry.centroid
    pv["center_x"] = c.x.round(1); pv["center_y"] = c.y.round(1)
    ll = c.to_crs(4326)
    pv["lon"] = ll.x.round(6); pv["lat"] = ll.y.round(6)
    pv["diameter_m"] = (pv.req_m * 2).round(0)
    for k in ("area_ha", "fill", "ring_share", "ndvi_mean", "green_pct", "near_water_pct"):
        pv[k] = pv[k].round(2)
    pv = pv[PIVOT_COLS + ["geometry"]]
    pv.to_file(ctx.gpkg, layer="pivots", driver="GPKG")
    pv.drop(columns="geometry").to_csv(ctx.path("pivot_list.csv"), index=False, encoding="utf-8-sig")
    return len(pv)


def run_pre(ctx: Ctx):
    cls, flag, in_aoi, S, planted, note = build(ctx, final=False)
    G = polygons(ctx, cls, flag, in_aoi)
    G.to_file(ctx.gpkg, layer="winter_crops_pre", driver="GPKG")
    ctx.say("classes_pre", f"{len(G)} polygons for the wadi test ({note})")


def run(ctx: Ctx):
    cls, flag, in_aoi, S, planted, note = build(ctx, final=True)
    write_raster(ctx.path("winter_classes.tif"), cls, ctx.tf, ctx.crs, "uint8", 255)
    write_raster(ctx.path("winter_flags.tif"), flag, ctx.tf, ctx.crs, "uint8", 255)
    G = polygons(ctx, cls, flag, in_aoi)
    G.to_file(ctx.gpkg, layer="winter_crops", driver="GPKG")
    T, PT = tables(ctx, cls, flag, in_aoi, S, planted)
    T.to_csv(ctx.path("areas.csv"), index=False, encoding="utf-8-sig")
    PT.to_csv(ctx.path("pivots.csv"), index=False, encoding="utf-8-sig")
    n_piv = pivot_layer(ctx, S, planted)
    cult = T[T.class_code == 0].iloc[0]
    ctx.say("classes", f"cultivated {cult.area_ha:,.0f} ha ({cult.area_dunum:,.0f} dunum); pivots counted: {int(PT.pivots.sum()) if len(PT) else 0}; {note}")
