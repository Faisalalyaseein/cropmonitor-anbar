import json
import os

import geopandas as gpd
import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import box

from cropmonitor import aoi, config, grid
from cropmonitor.cache import Manifest, index_legacy_run
from cropmonitor.plan import make_plan


@pytest.fixture()
def world(tmp_path):
    """Two neighbouring units A and B that share the block E260N3660; a cache with one cached April tile."""
    units = gpd.GeoDataFrame({"nm": ["A", "B"], "gov": ["X", "X"]}, geometry=[box(245000, 3665000, 265000, 3675000), box(255000, 3665000, 285000, 3675000)], crs=32638)
    bpath = tmp_path / "b.gpkg"; units.to_file(bpath, layer="units", driver="GPKG")
    run = tmp_path / "legacy"; run.mkdir()
    json.dump({"start": "2026-04-01", "end": "2026-04-30"}, open(run / "run.json", "w"))
    for x in (240000, 260000):
        with rasterio.open(run / f"ndvi_peak_b{x // 20000}.tif", "w", driver="GTiff", height=10, width=10, count=1, dtype="float32", crs="EPSG:32638", transform=from_origin(x, 3680000, 2000, 2000)) as d:
            d.write(np.ones((10, 10), "float32"), 1)
    return tmp_path, bpath, run


def cfg_for(tmp, bpath, unit, **kw):
    d = {"cache_dir": str(tmp / "cache"), "boundary": {"path": str(bpath), "layer": "units", "name_field": "nm", "filter": {}}, "aoi": {"unit": unit},
         "windows": [{"id": "apr", "start": "2026-04-01", "end": "2026-04-30"}]}
    d.update(kw)
    return config.load(None, d)


def test_blocks_are_aligned_and_ids_stable():
    g = box(245000, 3665000, 265000, 3675000)
    bl = grid.blocks_for(g)
    assert bl == [(240000.0, 3660000.0, 260000.0, 3680000.0), (260000.0, 3660000.0, 280000.0, 3680000.0)]
    assert grid.block_id(bl[0]) == "E240N3660"
    assert grid.blocks_for(box(240000, 3660000, 260000, 3680000)) == [bl[0]]      # touching edges only: not extra blocks


def test_config_rejects_bad_input():
    with pytest.raises(ValueError, match="aoi"):
        config.load(None, {"windows": [{"id": "w", "start": "2026-01-01", "end": "2026-01-02"}]})
    with pytest.raises(ValueError, match="start <= end"):
        config.load(None, {"aoi": {"unit": "A"}, "windows": [{"id": "w", "start": "2026-02-01", "end": "2026-01-02"}]})
    with pytest.raises(ValueError, match="indices"):
        config.load(None, {"aoi": {"unit": "A"}, "indices": "x", "windows": [{"id": "w", "start": "2026-01-01", "end": "2026-01-02"}]})


def test_aoi_unit_units_bbox_and_typo_hint(world):
    tmp, bpath, _ = world
    assert aoi.load_aoi(cfg_for(tmp, bpath, "A")).area_ha == pytest.approx(20000 * 10000 / 1e4)
    both = aoi.load_aoi(config.load(None, {**cfg_for(tmp, bpath, "A").data, "aoi": {"units": ["A", "B"]}}))
    assert both.units == ["A", "B"] and both.area_ha > 20000
    assert aoi.load_aoi(config.load(None, {**cfg_for(tmp, bpath, "A").data, "aoi": {"bbox": [0, 0, 1000, 1000]}})).area_ha == pytest.approx(100)
    with pytest.raises(ValueError, match="'A'"):
        aoi.load_aoi(cfg_for(tmp, bpath, "a"))


def test_plan_before_and_after_indexing_and_neighbour_reuse(world):
    tmp, bpath, run = world
    pl = make_plan(cfg_for(tmp, bpath, "A"))
    assert pl.n_missing == 2 and pl.est_missing_mb is None            # unknown size is reported as unknown, not guessed
    m = Manifest(str(tmp / "cache")); assert index_legacy_run(m, str(run)) == 2; m.save()
    assert make_plan(cfg_for(tmp, bpath, "A")).n_missing == 0
    # neighbour B shares block E260N3660 and needs E280N3660: only that one is missing
    pb = make_plan(cfg_for(tmp, bpath, "B"))
    assert "E260N3660" in pb.windows[0].cached and pb.windows[0].missing == ["E280N3660"]
    assert pb.est_missing_mb and pb.est_missing_mb > 0


def test_full_indices_not_satisfied_by_ndvi_peak_and_other_window_not_reused(world):
    tmp, bpath, run = world
    m = Manifest(str(tmp / "cache")); index_legacy_run(m, str(run)); m.save()
    assert make_plan(cfg_for(tmp, bpath, "A", indices="full")).n_missing == 2
    other = cfg_for(tmp, bpath, "A", windows=[{"id": "may", "start": "2026-05-01", "end": "2026-05-31"}])
    assert make_plan(other).n_missing == 2


def test_deleted_file_counts_as_missing(world):
    tmp, bpath, run = world
    m = Manifest(str(tmp / "cache")); index_legacy_run(m, str(run)); m.save()
    os.remove(run / "ndvi_peak_b12.tif")
    assert make_plan(cfg_for(tmp, bpath, "A")).n_missing == 1
