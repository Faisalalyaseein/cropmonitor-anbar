import numpy as np
import rasterio
import pytest

from cropmonitor import s2
from cropmonitor.cache import Manifest
from cropmonitor.download import Downloader
from cropmonitor.plan import make_plan
from test_slice2 import SC, cfg_for, raw_for, world, Fake as BaseFake      # noqa: F401  (world is a fixture)


class FakeX(BaseFake):
    """Also serves the named bands of the extra indices (every band: a green field, NIR strong, SWIR weak)."""
    def read_named(self, info, bounds, shape, names):
        if info.id in self.fail:
            raise IOError("connection lost")
        self.reads.append(("x", info.id, tuple(names)))
        base = raw_for(info.raw[0], info.raw[1], shape, "full")
        return {k: base[k] for k in names}


def cfg_x(tmp, b, names):
    cfg = cfg_for(tmp, b)
    cfg.data["extra_indices"] = list(names)
    return cfg


def test_formulas_and_bands():
    raw = {"B02": np.full((2, 2), 1500, np.uint16), "B03": np.full((2, 2), 2000, np.uint16), "B04": np.full((2, 2), 1600, np.uint16), "B05": np.full((2, 2), 3000, np.uint16),
           "B08": np.full((2, 2), 4000, np.uint16), "B11": np.full((2, 2), 3000, np.uint16), "SCL": np.full((2, 2), 4, np.uint8)}
    out = s2.compute_extra(raw, 5.0, list(s2.INDEX_BANDS))
    r = lambda dn: (dn - 1000) / 10000.0
    assert np.allclose(out["ndwi"], (r(2000) - r(4000)) / (r(2000) + r(4000)))
    assert np.allclose(out["ndmi"], (r(4000) - r(3000)) / (r(4000) + r(3000)))
    assert np.allclose(out["evi"], 2.5 * (r(4000) - r(1600)) / (r(4000) + 6 * r(1600) - 7.5 * r(1500) + 1))
    raw["SCL"][0, 0] = 9                                           # cloud: every index is NaN there
    assert all(np.isnan(v[0, 0]) and not np.isnan(v[1, 1]) for v in s2.compute_extra(raw, 5.0, ["ndwi", "bsi"]).values())
    assert set(s2.bands_for(["ndwi"])) == {"B03", "B08", "SCL"}
    assert {n for g in s2.EXTRA_GROUPS.values() for n in g} == set(s2.INDEX_BANDS)


def test_unknown_index_is_refused(world):
    tmp, b = world
    from cropmonitor import config
    with pytest.raises(ValueError):
        config.load(None, {"extra_indices": ["nonsense"], "aoi": {"bbox": [0, 0, 1, 1]}, "windows": [{"id": "x", "start": "2000-01-01", "end": "2000-01-02"}]})


def test_extras_are_built_reused_and_extended(world):
    tmp, b = world
    cfg = cfg_x(tmp, b, ["ndwi", "evi"])
    fake = FakeX(SC)
    Downloader(cfg, fake).run()                                    # the normal download first
    pl = make_plan(cfg)
    assert pl.n_missing == 0 and pl.n_extra_missing == 1 and pl.extra_names == ["evi", "ndwi"]
    n_before = len(fake.reads)
    st = Downloader(cfg, fake).extras_pass(pl)
    assert st == {"built": 1, "failed": 0}
    assert len([r for r in fake.reads[n_before:] if r[0] == "x"]) == 3        # the three dates of the main composite, once each
    m = Manifest(cfg.path("cache_dir"))
    it = m.find_extra(pl.blocks[0], "2026-04-01", "2026-04-30", ["ndwi", "evi"])
    with rasterio.open(it["path"]) as s:
        assert [s.descriptions[i] for i in range(s.count)] == ["evi", "ndwi"]
        assert np.isfinite(s.read(1)).all() and (s.read(1) > -5).all()
    assert make_plan(cfg).n_extra_missing == 0
    n2 = len(fake.reads)
    assert Downloader(cfg, fake).extras_pass(make_plan(cfg)) == {"built": 0, "failed": 0}      # nothing left: nothing read
    assert len(fake.reads) == n2
    cfg2 = cfg_x(tmp, b, ["ndwi", "bsi"])                                                      # add an index later: the block is rebuilt with all three
    pl2 = make_plan(cfg2)
    assert pl2.n_extra_missing == 1
    Downloader(cfg2, fake).extras_pass(pl2)
    it2 = Manifest(cfg2.path("cache_dir")).find_extra(pl2.blocks[0], "2026-04-01", "2026-04-30", ["bsi", "evi", "ndwi"])
    assert it2 is not None


def test_a_failed_extras_block_is_reported_not_fatal(world):
    tmp, b = world
    cfg = cfg_x(tmp, b, ["ndwi"])
    Downloader(cfg, FakeX(SC)).run()
    pl = make_plan(cfg)
    st = Downloader(cfg, FakeX(SC, fail=["s1", "s2", "s3"])).extras_pass(pl)
    assert st["failed"] == 1 and make_plan(cfg).n_extra_missing == 1          # still to do, will be retried next run


def test_a_run_without_extras_is_unchanged(world):
    tmp, b = world
    cfg = cfg_for(tmp, b)
    pl = make_plan(cfg)
    assert pl.n_extra_missing == 0 and pl.extra_names == []
    from cropmonitor.analysis import runner
    assert "extras" not in runner.active(cfg) and "extras" in runner.active(cfg_x(tmp, b, ["ndwi"]))


def test_plugin_groups_match_engine():
    """The plugin keeps its own copy of the index groups and colour ramps (it cannot import the engine): they must agree."""
    import ast, os, re
    d = os.path.join(os.path.dirname(__file__), "..", "qgis_plugin", "cropmonitor_qgis")
    src = open(os.path.join(d, "runner.py"), encoding="utf-8").read()
    groups = ast.literal_eval(re.search(r"^EXTRA_GROUPS = (\{.*\})$", src, re.M).group(1))
    assert groups == {k: tuple(v) for k, v in s2.EXTRA_GROUPS.items()}
    res = open(os.path.join(d, "results.py"), encoding="utf-8").read()
    assert set(re.findall(r'^    "(\w+)": \[\(', res[res.index("XRAMPS = {"):], re.M)) == set(s2.INDEX_BANDS)
    i18n = open(os.path.join(d, "i18n.py"), encoding="utf-8").read()
    for n in s2.INDEX_BANDS:
        assert f'"lyr_{n}"' in i18n, n
    for g in s2.EXTRA_GROUPS:
        assert f'"x_{g}"' in i18n and f'"tipx_{g}"' in i18n


def test_gndvi_is_gone_and_refused():
    assert "gndvi" not in s2.INDEX_BANDS and all("gndvi" not in g for g in s2.EXTRA_GROUPS.values())
    with pytest.raises(Exception):
        s2.bands_for(["gndvi"])


def test_report_section_for_extra_indices(monkeypatch):
    """The HTML section names what each index is for, flags the pairs that repeat each other, and is empty for a run without extras."""
    from cropmonitor.report import page
    sm = {"names": ["ndvi", "ndwi", "ndmi"], "n": 5000,
          "stats": {k: {"mean": 0.5, "p10": 0.2, "p90": 0.8} for k in ("ndvi", "ndwi", "ndmi")},
          "corr": [[1.0, -0.99, 0.6], [-0.99, 1.0, -0.5], [0.6, -0.5, 1.0]]}
    monkeypatch.setattr(page.extras_mod, "summary", lambda ctx: sm)
    h = page._extras_html(None)
    assert "NDWI" in h and "NDMI" in h and "5,000" in h
    h = h.replace("\u2066", "").replace("\u2069", "")                          # the invisible isolates that keep names and signs in one piece
    assert "repeat each other; keep one" in h and "NDVI and NDWI: r = -0.99" in h     # r = -0.99 is flagged ...
    assert "NDVI and NDMI" not in h                                           # ... r = 0.6 is not
    assert "مؤشرات" in h                                                       # both languages are in the page
    monkeypatch.setattr(page.extras_mod, "summary", lambda ctx: {})
    assert page._extras_html(None) == ""
    monkeypatch.setattr(page.extras_mod, "summary", lambda ctx: (_ for _ in ()).throw(RuntimeError("x")))
    assert page._extras_html(None) == ""                                      # a failure here never breaks the report
