"""Stage `algae`: algae / reed / marsh candidates around lakes, from the April NDVI itself.

The lake mask comes from water history, so it also covers farmland that is dry now. This works on pixels: inside the lake zone (lakes + margin),
a green pixel is a candidate when the NDVI around it has no field structure (low local texture over tex_win pixels), because fields have edges and ditches,
algae and reeds are smooth. Layer `algae_reed_candidates`. Thresholds are assumptions: look at the result on imagery.
"""
import geopandas as gpd
import numpy as np
import rasterio
import shapely
from rasterio import features
from rasterio.windows import Window
from scipy import ndimage as ndi
from skimage.morphology import remove_small_objects

from .ctx import Ctx

STRIP, HALO = 1500, 40


def run(ctx: Ctx):
    p = ctx.params["algae"]; gm = ctx.params["green_min"]
    lk = gpd.read_file(ctx.gpkg, layer="lakes")
    with rasterio.open(ctx.path("ndvi_peak_10m.tif")) as v:
        H, W = v.height, v.width
        out = np.zeros((H, W), np.uint8)
        if len(lk):
            zone_geom = shapely.union_all(list(lk.geometry.values)).buffer(p["zone_margin_m"])
            for r0 in range(0, H, STRIP):
                r1 = min(r0 + STRIP, H)
                a0, a1 = max(r0 - HALO, 0), min(r1 + HALO, H)
                wtf = ctx.tf * rasterio.Affine.translation(0, a0)
                zone = features.rasterize([(zone_geom, 1)], out_shape=(a1 - a0, W), transform=wtf, fill=0, dtype="uint8").astype(bool)
                if not zone[r0 - a0:r1 - a0].any():
                    continue
                a = v.read(1, window=Window(0, a0, W, a1 - a0)).astype(np.float32)
                a[a < -5] = np.nan
                f = np.nan_to_num(a, nan=0)
                m = ndi.uniform_filter(f, 5)
                s = np.sqrt(np.maximum(ndi.uniform_filter(f * f, 5) - m * m, 0))
                tex = ndi.uniform_filter(s, p["tex_win"])
                cand = zone & (np.nan_to_num(a, nan=-1) >= gm) & (tex < p["tex_max"])
                out[r0:r1] = cand[r0 - a0:r1 - a0]
    out = remove_small_objects(out.astype(bool), int(p["min_ha"] * 100)).astype(np.uint8)
    polys = [shapely.geometry.shape(g) for g, val in features.shapes(out, mask=out > 0, transform=ctx.tf, connectivity=8)]
    G = gpd.GeoDataFrame({"geometry": polys}, geometry="geometry", crs=ctx.crs)
    if len(G):
        G["geometry"] = G.geometry.simplify(5.0)
    G["area_ha"] = G.geometry.area / 1e4 if len(G) else []
    G.to_file(ctx.gpkg, layer="algae_reed_candidates", driver="GPKG")
    ctx.say("algae", f"{len(G)} candidate polygons, {G.area_ha.sum() if len(G) else 0:.0f} ha")
