import json
import os

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import box

from cropmonitor import config
from cropmonitor.analysis import run_analysis
from cropmonitor.cache import Manifest, _entry

BM = 6000           # one 6 km block: 600 x 600 px at 10 m, 300 x 300 at 20 m
X0, Y0 = 240000, 3660000


class FakeAnc:
    """Land-cover layers: a lake in the south-east corner (water in every source); a flat plane with a small slope for the DEM."""
    def __init__(self):
        self.calls = 0

    def fetch_wet(self, b, shape):
        self.calls += 1
        h, w = shape
        a = np.zeros((11, h, w), np.uint8)
        yy, xx = np.mgrid[0:h, 0:w]
        x = b[0] + (xx + 0.5) * 20; y = b[3] - (yy + 0.5) * 20
        lake = (x - X0 >= 3200) & (y - Y0 <= 2800)
        a[0][lake] = 100; a[2][lake] = 80
        for k in range(3, 11):
            a[k][lake] = 1
        return a

    def fetch_dem(self, b, shape):
        h, w = shape
        xx = np.tile(np.arange(w, dtype=np.float32), (h, 1))
        return 300 + 0.5 * xx + 0.01 * np.arange(h, dtype=np.float32)[:, None]


def make_world(tmp):
    n = int(BM / 10)
    yy, xx = np.mgrid[0:n, 0:n]
    x = (xx + 0.5) * 10; y = (n - yy - 0.5) * 10          # metres from the block's lower-left corner
    nd = np.full((n, n), 0.10, np.float32)
    nd[(x - 1500) ** 2 + (y - 4200) ** 2 <= 400 ** 2] = 0.65                 # pivot, radius 400 m, about 50 ha
    nd[(x >= 800) & (x < 1600) & (y >= 800) & (y < 1400)] = 0.55           # rectangular field, 48 ha
    nd[(x >= 4200) & (x < 4800) & (y >= 1000) & (y < 1600)] = 0.50         # smooth green patch on the lake: algae, must be excluded
    cdir = tmp / "cache" / "composites" / "2026-04-01_2026-04-30"; cdir.mkdir(parents=True)
    path = cdir / "E240N3660_ndvi_peak.tif"
    with rasterio.open(path, "w", driver="GTiff", height=n, width=n, count=1, dtype="float32", crs="EPSG:32638", transform=from_origin(X0, Y0 + BM, 10, 10), nodata=-9999) as d:
        d.write(nd, 1)
    m = Manifest(str(tmp / "cache"))
    m.add(_entry(str(path), "E240N3660", "2026-04-01", "2026-04-30", "ndvi_peak", {}))
    m.save()
    units = gpd.GeoDataFrame({"nm": ["A"]}, geometry=[box(X0 + 100, Y0 + 100, X0 + BM - 100, Y0 + BM - 100)], crs=32638)
    b = tmp / "b.gpkg"; units.to_file(b, layer="u", driver="GPKG")
    return b


def cfg_for(tmp, b, **extra):
    d = {"cache_dir": str(tmp / "cache"), "work_dir": str(tmp / "work"), "name": "t", "block_m": BM, "indices": "basic",
         "boundary": {"path": str(b), "layer": "u", "name_field": "nm", "filter": {}}, "aoi": {"unit": "A"},
         "windows": [{"id": "apr", "start": "2026-04-01", "end": "2026-04-30"}]}
    d.update(extra)
    return config.load(None, d)


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("w")
    b = make_world(tmp)
    cfg = cfg_for(tmp, b)
    src = FakeAnc()
    sm = run_analysis(cfg, ancillary_source=src)
    return tmp, b, cfg, sm, src


def test_all_stages_run_and_areas_are_sensible(world):
    tmp, b, cfg, sm, src = world
    assert sm["stages_run"] == ["mosaic", "ancillary", "water", "patches", "pivots", "algae", "wetfeat", "classes_pre", "wadi", "classes"]
    T = pd.read_csv(tmp / "work" / "t" / "areas.csv").set_index("class")
    assert abs(T.loc["pivot", "area_ha"] - 50.3) < 6           # one disk of radius 400 m
    assert abs(T.loc["field_other", "area_ha"] - 48.0) < 6    # the rectangle
    cult = T.loc["CULTIVATED TOTAL (1 to 3)", "area_ha"]
    assert 85 < cult < 110                                      # the green patch on the lake is not counted
    assert T.loc["algae_on_water", "area_ha"] > 25               # it is excluded as algae on water
    P = pd.read_csv(tmp / "work" / "t" / "pivots.csv")
    assert int(P.pivots.sum()) == 1


def test_outputs_exist_and_layers_have_the_right_classes(world):
    tmp, *_ = world
    d = tmp / "work" / "t"
    for f in ("winter_classes.tif", "areas.csv", "pivots.csv", "analysis.gpkg", "run_summary.json", "ndvi_peak_10m.tif"):
        assert (d / f).exists(), f
    G = gpd.read_file(d / "analysis.gpkg", layer="winter_crops")
    assert set(G["class"]) >= {"pivot", "field_other", "algae_on_water"}
    s = json.load(open(d / "run_summary.json"))
    assert "not validated" in s["caveat"] and any("Sentinel-2" in x for x in s["sources"])


def test_rerun_changes_nothing_and_downloads_nothing(world):
    tmp, b, cfg, sm, src = world
    calls = src.calls
    sm2 = run_analysis(cfg, ancillary_source=src)
    assert sm2["stages_run"] == [] and src.calls == calls


def test_changed_threshold_repeats_only_what_depends_on_it(world):
    tmp, b, cfg, sm, src = world
    cfg2 = cfg_for(tmp, b, analysis={"params": {"classes": {"pivot_green_min": 60.0}}})
    s = run_analysis(cfg2, ancillary_source=src)
    assert s["stages_run"] == ["classes_pre", "wadi", "classes"]
    cfg3 = cfg_for(tmp, b, analysis={"params": {"classes": {"pivot_green_min": 60.0}, "pivots": {"fill_min": 0.85}}})
    s = run_analysis(cfg3, ancillary_source=src)
    assert s["stages_run"] == ["pivots", "wetfeat", "classes_pre", "wadi", "classes"]


def test_unknown_parameter_is_refused(world):
    tmp, b, cfg, *_ = world
    with pytest.raises(KeyError):
        run_analysis(cfg_for(tmp, b, analysis={"params": {"pivots": {"nope": 1}}}))


def test_missing_download_is_reported(tmp_path):
    b = make_world(tmp_path)
    cfg = cfg_for(tmp_path, b, windows=[{"id": "apr", "start": "2026-04-01", "end": "2026-04-30"}, {"id": "may", "start": "2026-05-01", "end": "2026-05-31"}],
                  analysis={"main_window": "may"})
    with pytest.raises(ValueError, match="not downloaded yet"):
        run_analysis(cfg, ancillary_source=FakeAnc())


def test_january_window_marks_evergreen_and_january_water(tmp_path):
    b = make_world(tmp_path)
    n = int(BM / 10)
    yy, xx = np.mgrid[0:n, 0:n]
    x = (xx + 0.5) * 10; y = (n - yy - 0.5) * 10
    med = np.full((n, n), 0.1, np.float32); mndwi = np.full((n, n), -0.5, np.float32)
    med[(x >= 800) & (x < 1600) & (y >= 800) & (y < 1400)] = 0.6               # the rectangle is green in January too: evergreen candidate
    mndwi[(x - 1500) ** 2 + (y - 4200) ** 2 <= 400 ** 2] = 0.3                  # the pivot disk is water in January: algae on water
    cdir = tmp_path / "cache" / "composites" / "2026-01-01_2026-01-31"; cdir.mkdir(parents=True)
    path = cdir / "E240N3660_idx8.tif"
    z = np.zeros((n, n), np.float32)
    with rasterio.open(path, "w", driver="GTiff", height=n, width=n, count=8, dtype="float32", crs="EPSG:32638", transform=from_origin(X0, Y0 + BM, 10, 10), nodata=-9999) as d:
        for i, a in enumerate([med, med, med, z, mndwi, z, z, z], 1):
            d.write(a, i)
    m = Manifest(str(tmp_path / "cache")); m.add(_entry(str(path), "E240N3660", "2026-01-01", "2026-01-31", "idx8", {})); m.save()
    cfg = cfg_for(tmp_path, b, windows=[{"id": "apr", "start": "2026-04-01", "end": "2026-04-30"},
                                         {"id": "jan", "start": "2026-01-01", "end": "2026-01-31", "indices": "full"}],
                  analysis={"jan_window": "jan", "params": {"classes": {"apr_ndvi_evergreen": 0.5}}})
    run_analysis(cfg, ancillary_source=FakeAnc())
    T = pd.read_csv(tmp_path / "work" / "t" / "areas.csv").set_index("class")
    assert abs(T.loc["of which flagged: evergreen_candidate", "area_ha"] - 48) < 6
    assert T.loc["pivot", "area_ha"] < 5 and T.loc["algae_on_water", "area_ha"] > 80      # the pivot became algae_on_water (January water)


def test_january_window_must_be_full(tmp_path):
    b = make_world(tmp_path)
    cfg = cfg_for(tmp_path, b, windows=[{"id": "apr", "start": "2026-04-01", "end": "2026-04-30"}, {"id": "jan", "start": "2026-01-01", "end": "2026-01-31"}],
                  analysis={"jan_window": "jan"})
    with pytest.raises(ValueError, match="full"):
        run_analysis(cfg, ancillary_source=FakeAnc())


def test_html_report_matches_areas_csv_and_never_states_an_accuracy_number(world):
    from cropmonitor.analysis.ctx import Ctx
    from cropmonitor.plan import make_plan
    from cropmonitor.report import page
    tmp, b, cfg, sm, src = world
    ctx = Ctx.make(cfg, make_plan(cfg))
    f = page.write(ctx, "en")
    h = open(f, encoding="utf-8").read()
    T = pd.read_csv(tmp / "work" / "t" / "areas.csv").set_index("class")
    cult = T.loc["CULTIVATED TOTAL (1 to 3)", "area_ha"]
    assert f"{cult:,.0f}" in h                                              # the headline figure is the one in areas.csv
    assert "No accuracy figure exists yet" in h and "Points to label" in h        # the plan is shown, not a result
    assert "الدقة" in h and 'lang="en"' in h                                 # both languages, English first when asked
    h2 = open(page.write(ctx, "ar"), encoding="utf-8").read()
    assert 'lang="ar"' in h2 and 'dir="rtl"' in h2
