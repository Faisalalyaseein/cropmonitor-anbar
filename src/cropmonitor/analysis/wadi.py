"""Stage `wadi`: green strips that follow a dry stream bed are not fields. DEM-based review mark (nothing is removed).

The DEM is filled, water is routed (D8) and accumulated; channels draining at least min_area_km2 get a corridor of corridor_m. Big permanent rivers and lakes
are taken out of the corridor (distance to water >= river_clear_m) because farms along the Euphrates are real fields.
A cultivated polygon is a wadi candidate when (a) at least corridor_pct % of its pixels lie in the corridor, or (b) its shape is a thin strip
(length/width >= elong_min, mean width <= width_max_m, fills under rect_fill_max of its rectangle). Layer `wadi_candidates`, raster wadi_corridor_20m.tif.
Input: layer `winter_crops_pre` (cultivated polygons of the class stage without the wadi mark).
"""
import geopandas as gpd
import numpy as np
import rasterio
import shapely
from rasterio import features
from scipy import ndimage as ndi

from .ancillary import cells
from .ctx import ANC, Ctx, write_raster


def flow(path):
    if not hasattr(np, "in1d"):
        np.in1d = np.isin      # pysheds 0.5 still calls np.in1d, removed in numpy 2
    from pysheds.grid import Grid
    g = Grid.from_raster(path, data_name="dem"); dem = g.read_raster(path)
    inf = g.resolve_flats(g.fill_depressions(g.fill_pits(dem)))
    return np.asarray(g.accumulation(g.flowdir(inf)), dtype=np.float32)


def run(ctx: Ctx):
    p = ctx.params["wadi"]
    h, w = ctx.h_a, ctx.w_a
    with rasterio.open(ctx.path("dem_20m.tif")) as s:
        valid = s.read(1) > -9000
    dem_ok = float(np.mean([valid[cells(ctx, b)].mean() for b in ctx.plan.blocks]))     # over the analysed blocks, not the whole rectangle
    if dem_ok < 0.5:
        raise ValueError(f"the DEM covers only {100 * dem_ok:.0f}% of the area, too little for the wadi test")
    acc = flow(ctx.path("dem_20m.tif"))
    cell_km2 = ANC * ANC / 1e6
    chan = acc * cell_km2 >= p["min_area_km2"]
    dist = ndi.distance_transform_edt(~chan) * ANC if chan.any() else np.full((h, w), 1e9)
    with rasterio.open(ctx.path("wet_sources_20m.tif")) as s:
        jrc = s.read(1)
    water = jrc >= p["jrc_water_min"]
    wdist = ndi.distance_transform_edt(~water) * ANC if water.any() else np.full((h, w), 1e9)
    corridor = (dist <= p["corridor_m"]) & (wdist >= p["river_clear_m"])
    write_raster(ctx.path("wadi_corridor_20m.tif"), corridor.astype(np.uint8), ctx.tf_a, ctx.crs, "uint8", 255)
    ctx.say("wadi", f"channel cells {int(chan.sum())}, corridor {corridor.sum() * cell_km2:.0f} km2")
    G = gpd.read_file(ctx.gpkg, layer="winter_crops_pre")
    F = G[(G["class"] == "field_other") & (G.area_ha >= p["min_ha"])].copy().reset_index(drop=True)
    if not len(F):
        F["wadi_candidate"] = []
        F.to_file(ctx.gpkg, layer="wadi_candidates", driver="GPKG")
        return
    ids = features.rasterize([(g_, i + 1) for i, g_ in enumerate(F.geometry)], out_shape=(h, w), transform=ctx.tf_a, fill=0, dtype="int32")
    sel = ids > 0; i = ids[sel]; n = len(F) + 1
    tot = np.maximum(np.bincount(i, minlength=n), 1)
    F["corridor_pct"] = (100 * np.bincount(i, weights=corridor[sel].astype(float), minlength=n) / tot)[1:]
    mrr = shapely.minimum_rotated_rectangle(F.geometry.values)

    def sides(poly):
        c = list(poly.exterior.coords)[:4]
        a = np.hypot(c[1][0] - c[0][0], c[1][1] - c[0][1]); b = np.hypot(c[2][0] - c[1][0], c[2][1] - c[1][1])
        return max(a, b), max(min(a, b), 1.0)
    S = np.array([sides(q) if q.geom_type == "Polygon" else (1.0, 1.0) for q in mrr])
    F["elong"] = S[:, 0] / S[:, 1]
    F["rect_fill"] = F.geometry.area / shapely.area(mrr)
    F["mean_w_m"] = 2 * F.geometry.area / np.maximum(F.geometry.length, 1)
    F["by_corridor"] = F.corridor_pct >= p["corridor_pct"]
    F["by_shape"] = (F.elong >= p["elong_min"]) & (F.mean_w_m <= p["width_max_m"]) & (F.rect_fill < p["rect_fill_max"])
    F["wadi_candidate"] = (F.by_corridor | F.by_shape).astype(int)
    F.to_file(ctx.gpkg, layer="wadi_candidates", driver="GPKG")
    W_ = F[F.wadi_candidate == 1]
    ctx.say("wadi", f"{len(W_)} wadi candidates, {W_.area_ha.sum():.0f} ha of {F.area_ha.sum():.0f} ha field_other")
