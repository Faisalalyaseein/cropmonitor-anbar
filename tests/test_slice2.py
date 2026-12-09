import json
import os

import geopandas as gpd
import numpy as np
import rasterio
import pytest
from shapely.geometry import box

from cropmonitor import config, s2
from cropmonitor.cache import Manifest
from cropmonitor.download import Downloader, pick_dates
from cropmonitor.plan import make_plan

BM = 2000       # small blocks so the arrays are 200 x 200


def raw_for(ndvi, scl_bad_frac=0.0, shape=(200, 200), level="basic"):
    r4 = 0.1
    r8 = r4 * (1 + ndvi) / (1 - ndvi)
    b04 = np.full(shape, 1000 + r4 * 10000, np.uint16)
    b08 = np.full(shape, 1000 + r8 * 10000, np.uint16)
    scl = np.full(shape, 4, np.uint8)
    if scl_bad_frac:
        scl[: int(shape[0] * scl_bad_frac)] = 9
    d = {"B04": b04, "B08": b08, "SCL": scl}
    if level == "full":
        d.update(B02=b04, B03=b04, B05=b08, B11=b04)
    return d


class Fake:
    """Replaces Planetary Computer. scenes: list of (id, date, cloud, ndvi, bad_frac)."""
    def __init__(self, scenes, fail=()):
        self.scenes, self.fail, self.reads = scenes, set(fail), []

    def search(self, bbox, start, end, max_cloud=80.0):
        return [s2.ItemInfo(i, d, c, 5.0, (n, b)) for i, d, c, n, b in self.scenes if start <= d <= end]

    def read_bands(self, info, bounds, shape, level):
        if info.id in self.fail:
            raise IOError("connection lost")
        self.reads.append(info.id)
        return raw_for(info.raw[0], info.raw[1], shape, level)


@pytest.fixture()
def world(tmp_path):
    units = gpd.GeoDataFrame({"nm": ["A", "B"]}, geometry=[box(240500, 3660500, 241500, 3661500), box(240800, 3660700, 241800, 3661700)], crs=32638)
    b = tmp_path / "b.gpkg"; units.to_file(b, layer="u", driver="GPKG")
    return tmp_path, b


def cfg_for(tmp, b, unit="A", indices="basic"):
    return config.load(None, {"cache_dir": str(tmp / "cache"), "work_dir": str(tmp / "work"), "name": "t", "block_m": BM, "indices": indices,
                              "boundary": {"path": str(b), "layer": "u", "name_field": "nm", "filter": {}}, "aoi": {"unit": unit},
                              "windows": [{"id": "apr", "start": "2026-04-01", "end": "2026-04-30"}]})


SC = [("s1", "2026-04-03", 5, 0.30, 0), ("s2", "2026-04-08", 10, 0.55, 0), ("s3", "2026-04-13", 2, 0.80, 0.0)]


def test_composite_is_peak_ndvi_and_plan_is_then_empty(world):
    tmp, b = world
    cfg = cfg_for(tmp, b)
    st = Downloader(cfg, Fake(SC)).run(state_path=str(tmp / "state.json"))
    assert st["status"] == "complete" and st["total"] == 1
    m = Manifest(cfg.path("cache_dir"))
    it = [i for i in m.items if i["product"] == "ndvi_peak"][0]
    with rasterio.open(it["path"]) as s:
        a = s.read(1)
    assert np.allclose(a, 0.80, atol=2e-4)
    assert make_plan(cfg).n_missing == 0
    assert json.load(open(tmp / "state.json"))["status"] == "complete"


def test_one_failed_scene_does_not_stop_the_block_and_is_reported(world):
    tmp, b = world
    cfg = cfg_for(tmp, b)
    f1 = Fake(SC, fail=["s2"])
    dl = Downloader(cfg, f1)
    st = dl.run()
    assert len(f1.reads) == 2 and [x["item"] for x in dl.failed] == ["s2"]      # composite built from the two readable dates
    assert st["status"] == "complete"
    f2 = Fake(SC)
    Downloader(cfg, f2).run(make_plan(cfg))
    assert f2.reads == []                                                          # nothing missing now, nothing read


def test_scene_cache_survives_a_lost_composite(world):
    tmp, b = world
    cfg = cfg_for(tmp, b)
    Downloader(cfg, Fake(SC)).run()
    m = Manifest(cfg.path("cache_dir"))
    comp = [i for i in m.items if i["product"] == "ndvi_peak"][0]
    os.remove(comp["path"])                      # composite gone, scenes still there
    f = Fake(SC)
    Downloader(cfg, f).run()
    assert f.reads == []                         # rebuilt from cached scenes, no new reading
    assert os.path.exists(comp["path"])


def test_neighbour_unit_reuses_shared_block(world):
    tmp, b = world
    Downloader(cfg_for(tmp, b, "A"), Fake(SC)).run()
    assert make_plan(cfg_for(tmp, b, "B")).n_missing == 0


def test_clearest_dates_kept_and_cloudy_date_skipped(world):
    items = [s2.ItemInfo(f"i{k}", f"2026-04-{k + 1:02d}", 70 - k * 5, 5.0) for k in range(10)]
    kept = [d for d, _ in pick_dates(items, 8)]
    assert len(kept) == 8 and kept == sorted(kept) and "2026-04-01" not in kept     # the two cloudiest are dropped
    tmp, b = world
    sc = [("a", "2026-04-03", 5, 0.30, 0), ("b", "2026-04-08", 5, 0.90, 0.9)]           # 90 % of b is cloud: under 20 % valid
    cfg = cfg_for(tmp, b)
    Downloader(cfg, Fake(sc)).run()
    it = [i for i in Manifest(cfg.path("cache_dir")).items if i["product"] == "ndvi_peak"][0]
    assert it["params"]["n_dates"] == 1
    with rasterio.open(it["path"]) as s:
        assert np.allclose(s.read(1), 0.30, atol=2e-4)


def test_full_level_has_eight_bands_and_satisfies_basic(world):
    tmp, b = world
    cfg = cfg_for(tmp, b, indices="full")
    Downloader(cfg, Fake(SC)).run()
    m = Manifest(cfg.path("cache_dir"))
    it = [i for i in m.items if i["product"] == "idx8"][0]
    with rasterio.open(it["path"]) as s:
        assert s.count == 9 and s.descriptions[7] == "nobs" and float(s.read(8).max()) == 3.0 and s.descriptions[8] == "savi_max"      # bands 1 to 8 as before, savi_max added as the 9th
    assert make_plan(cfg_for(tmp, b, indices="basic")).n_missing == 0
    assert m.find_scene(it["block"], "s1", "basic") is not None                       # a full scene serves a basic request


def test_failed_block_is_reported_not_fatal(world):
    tmp, b = world
    cfg = cfg_for(tmp, b)
    st = Downloader(cfg, Fake(SC, fail=["s1", "s2", "s3"])).run()
    assert st["status"] == "incomplete" and st["not_done"]
    assert make_plan(cfg).n_missing > 0          # still missing, so a rerun will try again


def test_size_estimate_comes_from_measured_blocks(world):
    tmp, b = world
    cfg = cfg_for(tmp, b)
    assert make_plan(cfg).est_missing_mb is None
    Downloader(cfg, Fake(SC)).run()
    it = [i for i in Manifest(cfg.path("cache_dir")).items if i["product"] == "ndvi_peak"][0]
    assert it["disk_bytes"] > it["bytes"]
    other = config.load(None, dict(cfg.data, windows=[{"id": "may", "start": "2026-05-01", "end": "2026-05-31"}]))
    est = make_plan(other).est_missing_mb
    assert est and abs(est - it["disk_bytes"] / 1e6) < 1e-6
