"""Stage `patches`: planted patches = connected green areas of the April peak NDVI, as polygons.

Green = NDVI >= green_min. The mask is closed and opened with a 3x3 window, holes up to hole_px are filled, objects under min_patch_px are dropped.
Only patches that touch the area of interest are kept (a patch crossing the boundary is kept whole). Layer `planted_patches`:
patch_id, area_ha, ndvi_mean, rect_fill (area / area of its minimum rotated rectangle).
"""
import geopandas as gpd
import numpy as np
import rasterio
import shapely
from rasterio import features
from scipy import ndimage as ndi
from skimage.morphology import remove_small_holes, remove_small_objects

from .ctx import Ctx


def run(ctx: Ctx):
    p = ctx.params["patches"]; T = ctx.params["green_min"]
    with rasterio.open(ctx.path("ndvi_peak_10m.tif")) as s:
        a = s.read(1)
    ok = a > -5
    mask = ok & (a >= T)
    mask = ndi.binary_closing(mask, structure=np.ones((3, 3)))
    mask = ndi.binary_opening(mask, structure=np.ones((3, 3)))
    mask = remove_small_holes(mask, p["hole_px"])
    mask = remove_small_objects(mask, p["min_patch_px"])
    lab, n = ndi.label(mask)
    del mask
    aoi = ctx.aoi_mask(a.shape, ctx.tf)
    keep = np.zeros(n + 1, bool)
    keep[np.unique(lab[aoi])] = True; keep[0] = False
    cnt = np.bincount(lab.ravel(), minlength=n + 1)
    sm = np.bincount(lab.ravel(), weights=np.where(ok, a, 0).ravel(), minlength=n + 1)
    lab = np.where(keep[lab], lab, 0).astype(np.int32)
    rows = []
    for geom, val in features.shapes(lab, mask=lab > 0, transform=ctx.tf, connectivity=4):
        k = int(val)
        rows.append({"geometry": shapely.geometry.shape(geom), "n_px": int(cnt[k]), "s": float(sm[k])})
    P = gpd.GeoDataFrame(rows, geometry="geometry", crs=ctx.crs) if rows else gpd.GeoDataFrame({"n_px": [], "s": []}, geometry=[], crs=ctx.crs)
    if len(P):
        P["geometry"] = P.geometry.simplify(p["simplify_m"], preserve_topology=True)
    P.insert(0, "patch_id", np.arange(1, len(P) + 1))
    P["area_ha"] = P.geometry.area / 1e4
    P["ndvi_mean"] = P.s / P.n_px.clip(lower=1)
    P = P.drop(columns=["s", "n_px"])
    if len(P):
        P["rect_fill"] = P.geometry.area / shapely.area(shapely.minimum_rotated_rectangle(P.geometry.values))
    else:
        P["rect_fill"] = []
    P.to_file(ctx.gpkg, layer="planted_patches", driver="GPKG")
    ctx.say("patches", f"{len(P)} patches, {P.area_ha.sum():.0f} ha (NDVI >= {T})")
