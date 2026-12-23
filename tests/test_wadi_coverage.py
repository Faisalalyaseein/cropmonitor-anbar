"""A run that analyses only a few blocks of a wide area (farm blocks only, or empty blocks skipped) must not fail the DEM coverage check."""
from types import SimpleNamespace

import geopandas as gpd
import numpy as np
import rasterio
from shapely.geometry import box

from cropmonitor.analysis import ancillary, wadi
from cropmonitor.analysis.ctx import Ctx, write_raster
from cropmonitor.analysis.params import merged
from cropmonitor.download import block_bounds
from rasterio.transform import from_origin

BM = 2000


def bid(i, j):
    return f"E{240 + 2 * i}N{3660 + 2 * j}"


def test_dem_coverage_is_measured_over_the_analysed_blocks(tmp_path):
    kept = [bid(0, 0), bid(3, 3)]                      # two corners of 4 x 4 blocks: 1/8 of the rectangle
    skipped = [bid(1, 1), bid(2, 2)]
    plan = SimpleNamespace(blocks=kept, skipped=[], smart={"mode": "on", "decisions": {b: {"action": "skip"} for b in skipped}})

    class Cfg(SimpleNamespace):
        def __getitem__(self, k):
            return self._d[k]

    run_dir = tmp_path / "run"; run_dir.mkdir()
    ctx = Ctx(Cfg(path=lambda p: p, _d={"cache_dir": str(tmp_path / "cache")}), plan, str(run_dir), merged(None))
    ctx.block_m = BM
    bb = [block_bounds(b, BM) for b in kept]
    ctx.bounds = (min(b[0] for b in bb), min(b[1] for b in bb), max(b[2] for b in bb), max(b[3] for b in bb))
    ctx.w_a = int(round((ctx.bounds[2] - ctx.bounds[0]) / 20)); ctx.h_a = int(round((ctx.bounds[3] - ctx.bounds[1]) / 20))
    ctx.tf_a = from_origin(ctx.bounds[0], ctx.bounds[3], 20, 20)
    n = BM // 20
    for b in kept + [skipped[0]]:                      # the second skipped block has no DEM on this computer
        x0, _, _, y1 = block_bounds(b, BM)
        tf = from_origin(x0, y1, 20, 20)
        dem = np.tile(np.linspace(100, 60, n, dtype=np.float32), (n, 1))
        write_raster(ancillary.tile_path(ctx, "dem20", b), dem, tf, 32638, "float32", -9999.0)
        write_raster(ancillary.tile_path(ctx, "wet20", b), [np.zeros((n, n), np.uint8)] * len(ancillary.WET_NAMES), tf, 32638, "uint8", 255)
    ancillary.run(ctx, source=None)
    with rasterio.open(ctx.path("dem_20m.tif")) as s:
        valid = s.read(1) > -9000
    assert valid.mean() < 0.5
    assert valid[ancillary.cells(ctx, skipped[0])].all()          # already on this computer: used
    assert not valid[ancillary.cells(ctx, skipped[1])].any()      # not there: not downloaded for it
    G = gpd.GeoDataFrame({"class": ["other"], "area_ha": [1.0]}, geometry=[box(240100, 3660100, 240200, 3660200)], crs=32638)
    G.to_file(ctx.gpkg, layer="winter_crops_pre", driver="GPKG")
    wadi.run(ctx)                                                 # raised "the DEM covers only 13% of the area" before
