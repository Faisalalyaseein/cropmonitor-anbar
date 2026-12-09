"""Stage `wetfeat`: reed / wetland / near-water / built-up features for every planted patch and pivot segment, from the cached land-cover layers.

For a polygon layer it adds: wet_lc_pct (share in land-cover wetland), near_water_pct (share within near_m of water), water_now_pct (share that is water
in io-lulc 2022 to 2024), water_dist_m, solidity, built_pct (share built-up: WorldCover 50 or io-lulc 7). `wet_class` is a review class:
  algae_on_water        water_now_pct >= water_now_pct
  reed_wetland_small    wet_lc_pct >= wet_pct_flag and area < reed_max_ha
  wet_mixed_check       wet_lc_pct >= wet_pct_flag, bigger patch (review only: a big irrigated farm block must not be called reeds)
  near_water_irregular  near_water_pct >= near_pct_flag and a ragged shape
Nothing is deleted: these are marks for review. Layers `patches_wet` and `pivot_segments_wet`.
"""
import geopandas as gpd
import numpy as np
import rasterio
import shapely
from rasterio import features
from scipy import ndimage as ndi

from .ctx import ANC, Ctx


def masks(a, p):
    jrc, wc20, wc21 = a[0], a[1], a[2]
    lc = a[3:11]
    wet_lc = ((lc == 4).sum(axis=0) >= 1) | (wc20 == 90) | (wc21 == 90)
    water = (jrc >= p["jrc_min"]) | ((lc == 1).sum(axis=0) >= p["water_years_min"]) | (wc20 == 80) | (wc21 == 80)
    d = ndi.distance_transform_edt(~water) * ANC if water.any() else np.full(water.shape, 1e9)
    water_now = (lc[5] == 1) | (lc[6] == 1) | (lc[7] == 1)
    built = (wc21 == 50) | (lc[7] == 7)
    return wet_lc, water, d, water_now, built


def classify(G, p):
    area = G.geometry.area / 1e4
    wet = G.wet_lc_pct >= p["wet_pct_flag"]
    G["wet_class"] = np.where(G.water_now_pct >= p["water_now_pct"], "algae_on_water",
                      np.where(wet & (area < p["reed_max_ha"]), "reed_wetland_small",
                      np.where(wet, "wet_mixed_check",
                      np.where((G.near_water_pct >= p["near_pct_flag"]) & (G.solidity <= p["solidity_max"]), "near_water_irregular", ""))))
    return G


def add_features(G, idcol, a, tf, p):
    cols = ["wet_lc_pct", "near_water_pct", "water_now_pct", "water_dist_m", "solidity", "built_pct", "wet_class"]
    if not len(G):
        for c in cols:
            G[c] = []
        return G
    wet_lc, water, d, water_now, built = masks(a, p)
    H, W = wet_lc.shape
    ids = features.rasterize([(g, int(i)) for g, i in zip(G.geometry, G[idcol])], out_shape=(H, W), transform=tf, fill=0, dtype="int32")
    sel = ids > 0
    i = ids[sel]
    n = int(G[idcol].max()) + 1
    tot = np.maximum(np.bincount(i, minlength=n), 1)
    share = lambda m: 100 * (np.bincount(i, weights=m[sel].astype(float), minlength=n) / tot)[G[idcol].values]
    G["wet_lc_pct"] = share(wet_lc)
    G["near_water_pct"] = share(d <= p["near_m"])
    G["water_now_pct"] = share(water_now)
    G["built_pct"] = share(built)
    cx = G.geometry.centroid
    r = np.clip(((tf.f - cx.y.values) / ANC).astype(int), 0, H - 1); c = np.clip(((cx.x.values - tf.c) / ANC).astype(int), 0, W - 1)
    G["water_dist_m"] = d[r, c]
    hull = shapely.area(shapely.convex_hull(G.geometry.values))
    G["solidity"] = G.geometry.area / np.where(hull > 0, hull, 1)
    return classify(G, p)


def run(ctx: Ctx):
    p = ctx.params["wet"]
    with rasterio.open(ctx.path("wet_sources_20m.tif")) as s:
        a = s.read()
    P = add_features(gpd.read_file(ctx.gpkg, layer="planted_patches"), "patch_id", a, ctx.tf_a, p)
    S = add_features(gpd.read_file(ctx.gpkg, layer="pivot_segments"), "seg_id", a, ctx.tf_a, p)
    P.to_file(ctx.gpkg, layer="patches_wet", driver="GPKG")
    S.to_file(ctx.gpkg, layer="pivot_segments_wet", driver="GPKG")
    msg = P.assign(wet_class=P.wet_class.replace("", "none")).groupby("wet_class").area_ha.agg(["count", "sum"]).round(0) if len(P) else None
    ctx.say("wetfeat", "patches by class: " + (", ".join(f"{k} {int(r['count'])} ({int(r['sum'])} ha)" for k, r in msg.iterrows()) if msg is not None else "none"))
