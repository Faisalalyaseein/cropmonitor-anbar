"""Plugin-era additions: download options (quick mode), season setting, farm counts, pivot layer fields."""
import numpy as np
import pytest

from cropmonitor import config as config_mod
from cropmonitor.download import pick_dates
from cropmonitor.s2 import ItemInfo


def _cfg(**over):
    d = {"aoi": {"unit": "x"}, "windows": [{"id": "a", "start": "2026-04-01", "end": "2026-04-30"}]}
    d.update(over)
    return d


def test_download_defaults_and_validation():
    data = config_mod.json.loads(config_mod.json.dumps(config_mod.DEFAULTS))
    config_mod._merge(data, _cfg())
    assert data["download"] == {"max_dates": 8, "truecolor": False, "offline": False}
    assert config_mod.validate(data) == []
    for bad in ({"download": {"max_dates": 0}}, {"download": {"max_dates": "3"}}, {"season": "autumn"}):
        d = config_mod.json.loads(config_mod.json.dumps(config_mod.DEFAULTS)); config_mod._merge(d, _cfg(**bad))
        assert config_mod.validate(d), bad


def test_quick_mode_keeps_the_clearest_days():
    items = [ItemInfo(f"i{k}", f"2026-04-{k:02d}", c, 5.0) for k, c in zip(range(1, 9), [50, 5, 30, 1, 70, 20, 2, 60])]
    kept = [d for d, _ in pick_dates(items, 3)]
    assert kept == ["2026-04-02", "2026-04-04", "2026-04-07"]          # the three clearest, in date order
    assert len(pick_dates(items, 8)) == 8


# ---- SAVI, extra indices, use-only-what-is-cached -------------------------------------------------
import os

import rasterio

from cropmonitor import s2
from cropmonitor.cache import Manifest
from cropmonitor.download import Downloader
from cropmonitor.plan import make_plan
from test_slice2 import SC, BM, Fake, cfg_for, raw_for, world      # noqa: F401  (world is a fixture)


def test_savi_formula_and_nan_where_masked():
    raw = raw_for(0.5)
    raw["SCL"][:10] = 9
    out = s2.compute_indices(raw, 5.0, "basic")
    nir, red = 0.1 * 1.5 / 0.5, 0.1
    want = 1.5 * (nir - red) / (nir + red + 0.5)
    assert abs(float(out["savi"][100, 100]) - want) < 2e-3
    assert np.isnan(out["savi"][0, 0])


def test_basic_composite_carries_savi_as_second_band(world):
    tmp, b = world
    cfg = cfg_for(tmp, b)
    Downloader(cfg, Fake(SC)).run()
    it = [i for i in Manifest(cfg.path("cache_dir")).items if i["product"] == "ndvi_peak"][0]
    with rasterio.open(it["path"]) as s:
        assert [s.descriptions[0], s.descriptions[1]] == ["ndvi_max", "savi_max"]
        assert 0.3 < float(s.read(2).max()) < 1.0


def test_old_scene_without_savi_is_read_again_not_crashing(world):
    tmp, b = world
    cfg = cfg_for(tmp, b)
    Downloader(cfg, Fake(SC)).run()
    m = Manifest(cfg.path("cache_dir"))
    sc = [i for i in m.items if i["product"] == "scene_basic"][0]
    with rasterio.open(sc["path"]) as s:                 # rewrite it the old way: NDVI only
        prof, a = s.profile, s.read(1)
    prof.update(count=1)
    with rasterio.open(sc["path"], "w", **prof) as d:
        d.write(a, 1); d.set_band_description(1, "ndvi")
    fk = Fake(SC)
    for i in m.items:
        if i["product"] == "ndvi_peak":
            os.remove(i["path"])                         # force the composite to be rebuilt from scenes
    Downloader(cfg, fk).run()
    assert fk.reads, "the scene lacking SAVI had to be read once more"
    with rasterio.open([i for i in Manifest(cfg.path("cache_dir")).items if i["product"] == "ndvi_peak"][0]["path"]) as s:
        assert s.count == 2


def _put_ancillary(cfg, plan):
    for bid in plan.blocks:
        for k in ("wet20", "dem20"):
            p = os.path.join(cfg.path("cache_dir"), "ancillary", k, f"{bid}.tif")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, "wb").write(b"x")


def test_offline_keeps_only_blocks_that_are_here(world):
    tmp, b = world
    cfg = cfg_for(tmp, b)
    Downloader(cfg, Fake(SC)).run()
    cfg_b = cfg_for(tmp, b, unit="B")                    # a neighbouring unit: needs other blocks too
    cfg_b.data["download"]["offline"] = True
    full = make_plan(cfg_for(tmp, b, unit="B"))
    with pytest.raises(ValueError):                      # nothing is complete: water and DEM tiles are missing
        make_plan(cfg_b)
    _put_ancillary(cfg_b, make_plan(cfg))                # only the blocks of unit A get their tiles
    p = make_plan(cfg_b)
    assert p.offline and p.n_missing == 0
    assert set(p.blocks) <= set(make_plan(cfg).blocks)
    assert len(p.blocks) + len(p.skipped) == len(full.blocks)
    assert set(p.skipped) == set(full.blocks) - set(p.blocks)


def test_offline_with_empty_cache_says_so_in_words(world):
    tmp, b = world
    cfg = cfg_for(tmp, b)
    cfg.data["download"]["offline"] = True
    with pytest.raises(ValueError, match="Nothing for this area"):
        make_plan(cfg)


def test_availability_asks_catalogue_only_and_never_looks_past_today(world):
    import datetime as dt
    from cropmonitor.plan import availability
    from cropmonitor.s2 import ItemInfo
    tmp, b = world
    cfg = cfg_for(tmp, b)
    today = dt.date.today()
    cfg.windows[0]["start"], cfg.windows[0]["end"] = (today - dt.timedelta(days=20)).isoformat(), (today + dt.timedelta(days=40)).isoformat()
    seen = []

    class Cat:
        def search(self, bbox, start, end, max_cloud=80.0):
            seen.append((bbox, start, end))
            d = lambda n: (today - dt.timedelta(days=n)).isoformat()
            return [ItemInfo("a", d(10), 5.0, 5.0), ItemInfo("b", d(10), 15.0, 5.0), ItemInfo("c", d(5), 60.0, 5.0)]

    r = availability(cfg, Cat())
    w = r["windows"][0]
    assert seen[0][2] == today.isoformat() and w["end"] == today.isoformat() and w["requested_end"] > w["end"]       # never asks for the future
    assert w["n_images"] == 3 and w["n_days"] == 2 and w["n_clear_days"] == 1 and w["min_cloud"] == 10.0
    assert w["last"] == (today - dt.timedelta(days=5)).isoformat()
    assert -180 < seen[0][0][0] < 180 and 20 < seen[0][0][1] < 45                     # a lon/lat box
    cfg.windows[0]["start"] = (today + dt.timedelta(days=3)).isoformat()                # a window fully in the future: nothing is asked
    assert availability(cfg, Cat())["windows"][0]["n_images"] == 0
