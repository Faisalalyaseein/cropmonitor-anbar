"""Stage `pivots`: pivot test on the April NDVI mosaic, no deep learning.

1. green mask = NDVI >= ndvi_min (lower than the planted threshold, so pale pivots are caught too);
2. every connected component is cut into disk-like segments (distance transform + watershed, so touching pivots separate);
3. each segment is tested for a circular outline: fill = area / area of its minimum bounding circle (1.0 = disk, square = 0.64);
   ring_share = share of the free boundary pixels within +-ring_tol of the equivalent radius from the centre;
4. kind = pivot (strict) / pivot_probable (relaxed) / not_round. Each segment also gets ndvi_mean and green_pct.
Layer `pivot_segments`. Only components touching the area of interest are analysed. Thresholds are assumptions: judge them on imagery.
"""
import geopandas as gpd
import numpy as np
import rasterio
import shapely
from rasterio import features
from rasterio.windows import Window
from scipy import ndimage as ndi
from skimage.morphology import h_maxima, remove_small_objects
from skimage.segmentation import watershed

from .ctx import RES, Ctx


def classify(S, p):
    lo, hi = p["pivot_ha"]
    sz = S.area_ha.between(lo, hi)
    strict = sz & (S.fill >= p["fill_min"]) & (S.ring_share >= p["ring_min"])
    prob = sz & (S.fill >= p["fill_prob"]) & (S.ring_share >= p["ring_prob"])
    S["kind"] = np.where(strict, "pivot", np.where(prob, "pivot_probable", "not_round"))
    return S


def analyse_component(M, N, tf, comp_id, p, green_min):
    D = ndi.distance_transform_edt(M)
    Ds = ndi.gaussian_filter(D, p["smooth_px"])
    rmin = p["min_radius_m"] / RES
    pk = h_maxima(Ds, p["h_px"]) & (Ds >= rmin * 0.9)
    mk, n = ndi.label(pk)
    if n == 0:
        return []
    seg = watershed(-Ds, mk, mask=M)
    out = ndi.binary_dilation(~M)
    bnd = M & ~ndi.binary_erosion(M)
    rows = []
    for k in range(1, n + 1):
        S = seg == k
        a_px = int(S.sum())
        a_ha = a_px * RES * RES / 1e4
        if a_ha < p["pivot_ha"][0]:
            continue
        ys, xs = np.nonzero(S)
        cy, cx = ys.mean(), xs.mean()
        req = np.sqrt(a_px / np.pi)
        edge = S & ~ndi.binary_erosion(S)
        free = edge & (bnd | out)
        fy, fx = np.nonzero(free)
        if len(fy) < 12:
            continue
        d = np.hypot(fy - cy, fx - cx)
        ring = float(np.mean(np.abs(d - req) <= p["ring_tol"] * req))
        poly = [shapely.geometry.shape(g) for g, v in features.shapes(S.astype(np.uint8), mask=S, transform=tf, connectivity=4)]
        g = shapely.union_all(poly).simplify(3.0, preserve_topology=True)
        r_mbc = float(shapely.minimum_bounding_radius(g))
        fill = float(g.area / (np.pi * r_mbc ** 2)) if r_mbc > 0 else 0.0
        v = N[S]; v = v[v > -32000]
        rows.append({"comp_id": int(comp_id), "area_ha": a_ha, "req_m": req * RES, "fill": fill, "ring_share": ring,
                     "free_edge_pct": 100.0 * len(fy) / max(int(edge.sum()), 1),
                     "ndvi_mean": float(v.mean() / 1000.0) if len(v) else np.nan,
                     "green_pct": float(100.0 * (v >= green_min * 1000).mean()) if len(v) else np.nan, "geometry": g})
    return rows


def run(ctx: Ctx):
    p = ctx.params["pivots"]; gm = ctx.params["green_min"]
    with rasterio.open(ctx.path("ndvi_peak_10m.tif")) as v:
        H, W = v.height, v.width
        N = np.full((H, W), -32768, np.int16)
        for r0 in range(0, H, 1000):
            h = min(1000, H - r0)
            a = v.read(1, window=Window(0, r0, W, h))
            N[r0:r0 + h] = np.where(a > -5, np.round(np.clip(a, -1, 1.2) * 1000), -32768).astype(np.int16)
    M = remove_small_objects(N >= int(p["ndvi_min"] * 1000), p["min_component_px"])
    lab, n = ndi.label(M)
    del M
    aoi = ctx.aoi_mask((H, W), ctx.tf)
    touch = np.zeros(n + 1, bool); touch[np.unique(lab[aoi])] = True; touch[0] = False
    ctx.say("pivots", f"{int(touch.sum())} green components touch the area (of {n})")
    rows = []
    for i, sl in enumerate(ndi.find_objects(lab), 1):
        if sl is None or not touch[i]:
            continue
        r0, r1, c0, c1 = max(sl[0].start - 2, 0), min(sl[0].stop + 2, H), max(sl[1].start - 2, 0), min(sl[1].stop + 2, W)
        Mi = lab[r0:r1, c0:c1] == i
        tf = ctx.tf * rasterio.Affine.translation(c0, r0)
        rows += analyse_component(Mi, N[r0:r1, c0:c1], tf, i, p, gm)
    if rows:
        S = classify(gpd.GeoDataFrame(rows, crs=ctx.crs), p)
    else:
        S = gpd.GeoDataFrame({c: [] for c in ["comp_id", "area_ha", "req_m", "fill", "ring_share", "free_edge_pct", "ndvi_mean", "green_pct", "kind"]}, geometry=[], crs=ctx.crs)
    S.insert(0, "seg_id", np.arange(1, len(S) + 1))
    S.to_file(ctx.gpkg, layer="pivot_segments", driver="GPKG")
    ctx.say("pivots", "segments: " + (", ".join(f"{k} {v}" for k, v in S.kind.value_counts().items()) or "none"))
