"""Stage `water`: water bodies, wetland and lakes from the cached land-cover layers (no download).

Water = at least `min_votes` of 3 agree: JRC occurrence >= jrc_min, WorldCover 2021 = 80, io-lulc 2024 = 1.
Lake = broad water only: an opening removes rivers and canals narrower than 2 x open_m, then the shoreline is regrown by regrow_m inside the water.
Lakes under lake_min_km2 are dropped. Writes layers `lakes` and `lake_margin` and the raster water_wetland_20m.tif (1 water, 2 lake, 3 wetland, 4 lake margin).
"""
import geopandas as gpd
import numpy as np
import rasterio
import shapely
from rasterio import features
from scipy import ndimage as ndi

from .ctx import ANC, Ctx, write_raster


def disk(r):
    yy, xx = np.ogrid[-r:r + 1, -r:r + 1]
    return (xx * xx + yy * yy) <= r * r


def load_wet(ctx: Ctx):
    with rasterio.open(ctx.path("wet_sources_20m.tif")) as s:
        return s.read()


def masks(a, p):
    jrc, wc21, il24 = a[0], a[2], a[10]
    votes = (jrc >= p["jrc_min"]).astype(int) + (wc21 == 80).astype(int) + (il24 == 1).astype(int)
    water = ndi.binary_closing(votes >= p["min_votes"], structure=np.ones((3, 3)))
    wet = ((il24 == 4) | (wc21 == 90)) & ~water
    return water, wet


def run(ctx: Ctx):
    p = ctx.params["water"]
    a = load_wet(ctx)
    water, wet = masks(a, p)
    core = ndi.binary_opening(water, structure=disk(int(round(p["open_m"] / ANC))))
    lake = ndi.binary_dilation(core, structure=disk(int(round(p["regrow_m"] / ANC)))) & water
    lab, n = ndi.label(lake)
    area_km2 = np.bincount(lab.ravel(), minlength=n + 1) * ANC * ANC / 1e6
    keep = area_km2 >= p["lake_min_km2"]; keep[0] = False
    lake = keep[lab]
    d_lake = ndi.distance_transform_edt(~lake) * ANC if lake.any() else np.full(lake.shape, 1e9)
    margin = (d_lake <= p["margin_m"]) & ~lake
    cls = np.zeros(water.shape, np.uint8)
    cls[wet] = 3; cls[water] = 1; cls[margin] = 4; cls[lake] = 2
    write_raster(ctx.path("water_wetland_20m.tif"), cls, ctx.tf_a, ctx.crs, "uint8", 255)
    polys = [shapely.geometry.shape(g) for g, v in features.shapes(lake.astype(np.uint8), mask=lake, transform=ctx.tf_a)]
    lakes = gpd.GeoDataFrame({"geometry": polys}, crs=ctx.crs)
    lakes["area_km2"] = lakes.geometry.area / 1e6 if len(lakes) else []
    lakes = lakes[lakes.area_km2 >= p["min_lake_polygon_km2"]].reset_index(drop=True)
    lakes.to_file(ctx.gpkg, layer="lakes", driver="GPKG")
    if len(lakes):
        u = shapely.union_all(list(lakes.geometry.values))
        lm = u.buffer(p["margin_m"]).difference(u)
    else:
        lm = shapely.geometry.Polygon()
    gpd.GeoDataFrame({"geometry": [lm]}, crs=ctx.crs).to_file(ctx.gpkg, layer="lake_margin", driver="GPKG")
    ctx.say("water", f"water {water.sum() * ANC * ANC / 1e6:.0f} km2, lakes {len(lakes)} ({lake.sum() * ANC * ANC / 1e6:.0f} km2), wetland {wet.sum() * ANC * ANC / 1e6:.0f} km2")
