"""Stage `ancillary`: water and land-cover layers and the DEM, per 20 km block at 20 m, cached once and shared by every run (like the images).

wet20 (11 bands, uint8): 1 jrc_occurrence (0 to 100)  2 worldcover_2020  3 worldcover_2021 (80 water, 90 herbaceous wetland, 50 built)
  4 to 11 io-lulc-annual-v02 for 2017 to 2024 (1 water, 4 flooded vegetation, 7 built)
dem20 (float32): Copernicus DEM GLO-30 resampled to 20 m (bilinear), -9999 where missing.
These come from public datasets (JRC Global Surface Water, ESA WorldCover, Impact Observatory / Esri io-lulc, Copernicus DEM GLO-30 through Microsoft
Planetary Computer). The block files are tiny (a few MB); only analysis results ever go to the server.
"""
import json
import os
import time

import numpy as np
import rasterio

from ..download import _bbox4326, block_bounds
from .ctx import ANC, Ctx, write_raster

YEARS = list(range(2017, 2025))
WET_NAMES = ["jrc_occurrence", "worldcover_2020", "worldcover_2021"] + [f"iolulc_{y}" for y in YEARS]
SOURCES = {"jrc": "JRC Global Surface Water (jrc-gsw), occurrence", "worldcover": "ESA WorldCover 2020, 2021 (esa-worldcover)",
           "iolulc": "Impact Observatory / Esri 10 m land cover (io-lulc-annual-v02) 2017-2024", "dem": "Copernicus DEM GLO-30 (cop-dem-glo-30)",
           "via": "Microsoft Planetary Computer"}


class PlanetaryAncillary:
    """The real source (needs internet). Reads a block window of each dataset straight onto the block's 20 m grid."""

    def __init__(self, epsg=32638):
        self.epsg = epsg
        self._cat = None

    def _catalog(self):
        if self._cat is None:
            import planetary_computer as pc
            import pystac_client
            self._cat = pystac_client.Client.open("https://planetarycomputer.microsoft.com/api/stac/v1", modifier=pc.sign_inplace)
        return self._cat

    def _mosaic(self, collection, asset, bounds, shape, dtype, resampling, nodata, datetime=None):
        import planetary_computer as pc
        from rasterio.transform import from_origin
        from rasterio.vrt import WarpedVRT
        bbox = _bbox4326(bounds, self.epsg)
        pad = 0.02
        items = list(self._catalog().search(collections=[collection], bbox=[bbox[0] - pad, bbox[1] - pad, bbox[2] + pad, bbox[3] + pad], datetime=datetime).items())
        tf = from_origin(bounds[0], bounds[3], ANC, ANC)
        out = np.full(shape, nodata, dtype)
        for it in items:
            try:
                with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif,.tiff", GDAL_HTTP_MAX_RETRY="4", GDAL_HTTP_RETRY_DELAY="2"):
                    with rasterio.open(pc.sign(it).assets[asset].href) as src:
                        with WarpedVRT(src, crs=f"EPSG:{self.epsg}", transform=tf, width=shape[1], height=shape[0], resampling=resampling, src_nodata=None, nodata=nodata) as v:
                            a = v.read(1, out_shape=shape)
            except Exception as e:                     # one tile failing must not hide the others; a block with no tile at all stays empty and is reported
                print("  read failed", it.id, str(e)[:80], flush=True)
                continue
            m = (out == nodata) & (a != nodata)
            out[m] = a[m]
        return out

    def fetch_wet(self, bounds, shape):
        from rasterio.enums import Resampling
        n = Resampling.nearest
        bands = [self._mosaic("jrc-gsw", "occurrence", bounds, shape, np.uint8, n, 0),
                 self._mosaic("esa-worldcover", "map", bounds, shape, np.uint8, n, 0, "2020-01-01/2020-12-31"),
                 self._mosaic("esa-worldcover", "map", bounds, shape, np.uint8, n, 0, "2021-01-01/2021-12-31")]
        for y in YEARS:
            bands.append(self._mosaic("io-lulc-annual-v02", "data", bounds, shape, np.uint8, n, 0, f"{y}-01-01/{y}-12-31"))
        return np.stack(bands)

    def fetch_dem(self, bounds, shape):
        from rasterio.enums import Resampling
        return self._mosaic("cop-dem-glo-30", "data", bounds, shape, np.float32, Resampling.bilinear, -9999.0)


def _dir(ctx):
    return os.path.join(ctx.cfg.path(ctx.cfg["cache_dir"]), "ancillary")


def tile_path(ctx, kind, bid):
    return os.path.join(_dir(ctx), kind, f"{bid}.tif")


def missing(ctx: Ctx):
    return [(k, b) for b in ctx.plan.blocks for k in ("wet20", "dem20") if not os.path.exists(tile_path(ctx, k, b))]


def download(ctx: Ctx, source=None):
    todo = missing(ctx)
    if not todo:
        return 0
    source = source or PlanetaryAncillary(ctx.crs)
    n = int(round(ctx.block_m / ANC))
    for i, (kind, bid) in enumerate(todo, 1):
        b = block_bounds(bid, ctx.block_m)
        ctx.say("ancillary", f"[{i}/{len(todo)}] {kind} {bid}")
        t = time.time()
        if kind == "wet20":
            a = source.fetch_wet(b, (n, n))
            from rasterio.transform import from_origin
            write_raster(tile_path(ctx, kind, bid), [x for x in a], from_origin(b[0], b[3], ANC, ANC), ctx.crs, "uint8", 255, WET_NAMES)
        else:
            a = source.fetch_dem(b, (n, n))
            from rasterio.transform import from_origin
            write_raster(tile_path(ctx, kind, bid), a, from_origin(b[0], b[3], ANC, ANC), ctx.crs, "float32", -9999.0)
        ctx.say("ancillary", f"    done in {time.time() - t:.0f} s")
    with open(os.path.join(_dir(ctx), "SOURCES.json"), "w", encoding="utf-8") as f:
        json.dump(dict(SOURCES, written=time.strftime("%Y-%m-%d")), f, indent=1)
    return len(todo)


def cells(ctx: Ctx, bid):
    """Row and column slices of one block in the run rasters, or None when the block lies outside them."""
    n = int(round(ctx.block_m / ANC))
    b = block_bounds(bid, ctx.block_m)
    c0 = int(round((b[0] - ctx.bounds[0]) / ANC)); r0 = int(round((ctx.bounds[3] - b[3]) / ANC))
    if r0 < 0 or c0 < 0 or r0 + n > ctx.h_a or c0 + n > ctx.w_a:
        return None
    return slice(r0, r0 + n), slice(c0, c0 + n)


def left_out(plan):
    """Blocks of the area that this run does not analyse (skipped as empty or without farms, or not on this computer)."""
    sm = getattr(plan, "smart", None) or {}
    out = list(getattr(plan, "skipped", None) or [])
    if sm.get("mode") == "on":
        out += [b for b, d in sm["decisions"].items() if d["action"] == "skip"]
    return out


def run(ctx: Ctx, source=None):
    """Download what is missing, then lay the block tiles into one raster each over the run area."""
    download(ctx, source)
    wet = np.zeros((len(WET_NAMES), ctx.h_a, ctx.w_a), np.uint8)
    dem = np.full((ctx.h_a, ctx.w_a), -9999.0, np.float32)
    for bid in ctx.plan.blocks:
        rows, cols = cells(ctx, bid)
        with rasterio.open(tile_path(ctx, "wet20", bid)) as s:
            wet[:, rows, cols] = s.read()
        with rasterio.open(tile_path(ctx, "dem20", bid)) as s:
            dem[rows, cols] = s.read(1)
    for bid in left_out(ctx.plan):       # elevation of left-out blocks keeps stream beds continuous; only if already on this computer, never downloaded for it
        at = cells(ctx, bid)
        if at and os.path.exists(tile_path(ctx, "dem20", bid)):
            with rasterio.open(tile_path(ctx, "dem20", bid)) as s:
                dem[at] = s.read(1)
    write_raster(ctx.path("wet_sources_20m.tif"), [x for x in wet], ctx.tf_a, ctx.crs, "uint8", 255, WET_NAMES)
    write_raster(ctx.path("dem_20m.tif"), dem, ctx.tf_a, ctx.crs, "float32", -9999.0)
    ctx.say("ancillary", f"water / land cover and DEM laid over {len(ctx.plan.blocks)} blocks (DEM valid {100 * float((dem > -9000).mean()):.0f}%)")
