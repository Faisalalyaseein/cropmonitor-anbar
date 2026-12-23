"""Smart block skipping (config smart_skip): protected blocks, the 160 m pre-scan, the plan, the frozen decision of a run."""
import json
import os

import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import LineString, box

from cropmonitor import config, prescan, s2
from cropmonitor.cache import Manifest
from cropmonitor.plan import format_plan, make_plan, plan_dict

BM = 2000                      # small blocks: the scan grid is 12 x 12 cells
X0, Y0 = 240000, 3660000
IDS = ["E240N3660", "E242N3660", "E244N3660", "E246N3660"]


def ndvi_pattern(kind, n=12):
    a = np.full((n, n), 0.08, np.float32)
    if kind == "farm":
        a[3:7, 4:8] = 0.75             # a blob of 4 x 4 cells
    elif kind == "wadi":
        a[:, 5] = 0.6                  # a thin line, one cell wide
    return a


def raw_from_ndvi(nd, cloudy=False):
    r4 = 0.1
    r8 = r4 * (1 + nd) / (1 - nd)
    scl = np.full(nd.shape, 4, np.uint8)
    if cloudy:
        scl[:] = 9
    return {"B04": (1000 + r4 * 10000 * np.ones_like(nd)).astype(np.uint16), "B08": (1000 + r8 * 10000).astype(np.uint16), "SCL": scl}


class Fake:
    """kinds: block id -> farm | wadi | empty | cloudy | fail."""
    def __init__(self, kinds):
        self.kinds, self.reads = kinds, []

    def search(self, bbox, start, end, max_cloud=80.0):
        return [s2.ItemInfo(f"s{i}", d, 5.0, 5.0, None) for i, d in enumerate(("2026-04-03", "2026-04-08", "2026-04-13"))]

    def read_lowres(self, info, bounds, n):
        bid = f"E{int(bounds[0] / 1000)}N{int(bounds[1] / 1000)}"
        self.reads.append(bid)
        k = self.kinds[bid]
        if k == "fail":
            raise IOError("connection lost")
        return raw_from_ndvi(ndvi_pattern("empty" if k == "cloudy" else k, n), cloudy=(k == "cloudy"))


@pytest.fixture()
def world(tmp_path):
    units = gpd.GeoDataFrame({"nm": ["A"]}, geometry=[box(X0 + 100, Y0 + 100, X0 + 4 * BM - 100, Y0 + BM - 100)], crs=32638)
    b = tmp_path / "b.gpkg"; units.to_file(b, layer="u", driver="GPKG")
    return tmp_path, b


def cfg_for(tmp, b, mode="on", **ss):
    d = {"cache_dir": str(tmp / "cache"), "work_dir": str(tmp / "work"), "name": "t", "block_m": BM, "boundary": {"path": str(b), "layer": "u", "name_field": "nm", "filter": {}},
         "aoi": {"unit": "A"}, "windows": [{"id": "apr", "start": "2026-04-01", "end": "2026-04-30"}], "smart_skip": dict(mode=mode, **ss)}
    return config.load(None, d)


W = {"id": "apr", "start": "2026-04-01", "end": "2026-04-30"}
KINDS = {"E240N3660": "farm", "E242N3660": "wadi", "E244N3660": "empty", "E246N3660": "cloudy"}


def test_compact_cells_sees_a_blob_not_a_thin_line():
    assert prescan.compact_cells(ndvi_pattern("farm"), 0.3) == 9
    assert prescan.compact_cells(ndvi_pattern("wadi"), 0.3) == 0
    assert prescan.compact_cells(ndvi_pattern("empty"), 0.3) == 0
    nan = ndvi_pattern("farm"); nan[3:7, 4:8] = np.nan
    assert prescan.compact_cells(nan, 0.3) == 0           # no data is never counted as green


def test_config_validates_the_option():
    with pytest.raises(ValueError, match="smart_skip.mode"):
        config.load(None, {"aoi": {"unit": "A"}, "windows": [W], "smart_skip": {"mode": "yes"}})
    with pytest.raises(ValueError, match="min_compact_cells"):
        config.load(None, {"aoi": {"unit": "A"}, "windows": [W], "smart_skip": {"min_compact_cells": 0}})
    assert config.load(None, {"aoi": {"unit": "A"}, "windows": [W]})["smart_skip"]["mode"] == "off"          # off unless asked


def test_scan_keeps_farm_and_unclear_blocks_and_skips_empty_and_wadi(world):
    tmp, b = world
    cfg = cfg_for(tmp, b)
    src = Fake(KINDS)
    dec = prescan.prepare(cfg, src)
    assert {k: (v["action"], v["reason"]) for k, v in dec.items()} == {
        "E240N3660": ("keep", "scan_green"), "E242N3660": ("skip", "scan_empty"), "E244N3660": ("skip", "scan_empty"), "E246N3660": ("keep", "scan_cloudy")}
    n_reads = len(src.reads)
    prescan.prepare(cfg, src)                                           # asked again: nothing is scanned a second time
    assert len(src.reads) == n_reads
    assert os.path.exists(prescan.cache_path(cfg, W))


def test_a_failed_scan_keeps_the_block_and_is_tried_again_next_time(world):
    tmp, b = world
    cfg = cfg_for(tmp, b)
    dec = prescan.prepare(cfg, Fake({**KINDS, "E244N3660": "fail"}))
    assert dec["E244N3660"]["action"] == "scan"                          # not decided: kept in the plan
    assert "E244N3660" in make_plan(cfg, fresh=True).blocks
    dec = prescan.prepare(cfg, Fake(KINDS))
    assert dec["E244N3660"]["action"] == "skip"


def test_protected_blocks_are_never_scanned_or_skipped(world):
    tmp, b = world
    river = gpd.GeoDataFrame(geometry=[LineString([(X0 + 4 * BM + 100, Y0 + 500), (X0 + 4 * BM + 200, Y0 + 900)])], crs=32638)
    rp = tmp / "river.gpkg"; river.to_file(rp, layer="r", driver="GPKG")
    farms = gpd.GeoDataFrame(geometry=[box(X0 + BM + 50, Y0 + 50, X0 + BM + 80, Y0 + 80)], crs=32638)
    fp = tmp / "farms.gpkg"; farms.to_file(fp, layer="f", driver="GPKG")
    keep = gpd.GeoDataFrame(geometry=[box(X0 + 2 * BM + 10, Y0 + 10, X0 + 2 * BM + 20, Y0 + 20)], crs=32638)
    kp = tmp / "keep.gpkg"; keep.to_file(kp, layer="k", driver="GPKG")
    cfg = cfg_for(tmp, b, river={"path": str(rp), "layer": "r"}, river_km=0.5, keep_polygon=str(kp))
    cfg.data["farms"] = {"path": str(fp), "layer": "f"}
    src = Fake({k: "empty" for k in IDS})
    dec = prescan.prepare(cfg, src)
    assert dec["E246N3660"]["reason"] == "river" and dec["E242N3660"]["reason"] == "farms" and dec["E244N3660"]["reason"] == "keep_area"
    assert dec["E240N3660"]["action"] == "skip"                        # the only block with no protection and no green
    assert set(src.reads) == {"E240N3660"}                             # only that one was scanned


def test_a_block_already_in_the_cache_is_protected(world):
    tmp, b = world
    cfg = cfg_for(tmp, b)
    man = Manifest(cfg.path("cache_dir"))
    p = tmp / "c.tif"; p.write_bytes(b"x")
    man.add({"block": "E244N3660", "start": "2026-04-01", "end": "2026-04-30", "product": "ndvi_peak", "path": str(p), "bytes": 1, "params": {}})
    dec = prescan.classify(cfg, IDS, W, man)
    assert dec["E244N3660"] == {"action": "keep", "reason": "cached", "scan": None}


def test_skip_polygon_skips_without_a_scan_but_never_a_protected_block(world):
    tmp, b = world
    sk = gpd.GeoDataFrame(geometry=[box(X0 - 10, Y0 - 10, X0 + 3 * BM + 10, Y0 + BM + 10)], crs=32638)
    sp = tmp / "skip.gpkg"; sk.to_file(sp, layer="s", driver="GPKG")
    keep = gpd.GeoDataFrame(geometry=[box(X0 + 10, Y0 + 10, X0 + 20, Y0 + 20)], crs=32638)
    kp = tmp / "keep.gpkg"; keep.to_file(kp, layer="k", driver="GPKG")
    cfg = cfg_for(tmp, b, skip_polygon=str(sp), keep_polygon=str(kp))
    src = Fake(KINDS)
    dec = prescan.prepare(cfg, src)
    assert dec["E240N3660"]["reason"] == "keep_area"
    assert dec["E242N3660"] == {"action": "skip", "reason": "skip_area", "scan": None}
    assert set(src.reads) == {"E246N3660"}


def test_plan_modes_off_preview_on(world):
    tmp, b = world
    assert len(make_plan(cfg_for(tmp, b, mode="off")).blocks) == 4 and make_plan(cfg_for(tmp, b, mode="off")).smart is None
    cfg = cfg_for(tmp, b, mode="on")
    prescan.prepare(cfg, Fake(KINDS))
    p = make_plan(cfg, fresh=True)
    assert p.blocks == ["E240N3660", "E246N3660"] and p.smart["n_skipped"] == 2
    assert all(len(w.missing) == 2 for w in p.windows)                # the windows only ask for the blocks that are kept
    assert "E242N3660" in format_plan(p) and "skipped" in format_plan(p)
    d = plan_dict(p)["smart"]
    assert d["n_skipped"] == 2 and {x["block"] for x in d["skipped"]} == {"E242N3660", "E244N3660"} and "decisions" not in d
    pv = make_plan(cfg_for(tmp, b, mode="preview"), fresh=True)
    assert len(pv.blocks) == 4 and pv.smart["n_skipped"] == 2 and "would be skipped" in format_plan(pv)      # preview lists but keeps everything


def test_a_run_keeps_its_own_blocks_later_even_if_the_cache_changes(world):
    tmp, b = world
    cfg = cfg_for(tmp, b)
    dec = prescan.prepare(cfg, Fake(KINDS))
    prescan.save_frozen(cfg, W, dec)
    assert make_plan(cfg).blocks == ["E240N3660", "E246N3660"]
    assert make_plan(cfg).smart["skipped"][0]["c22"]["0.3"] == 0              # the scan numbers travel with the frozen decision
    os.remove(prescan.cache_path(cfg, W))                               # the scan results are gone, the run still sees the same blocks
    assert make_plan(cfg).blocks == ["E240N3660", "E246N3660"]
    assert len(make_plan(cfg, fresh=True).blocks) == 4                  # a fresh plan starts from what is known now (nothing scanned: all kept)


def test_everything_empty_is_an_error_with_advice(world):
    tmp, b = world
    cfg = cfg_for(tmp, b)
    prescan.prepare(cfg, Fake({k: "empty" for k in IDS}))
    with pytest.raises(ValueError, match="looks empty"):
        make_plan(cfg, fresh=True)


def test_decision_layer_lists_every_block_with_its_reason(world):
    tmp, b = world
    cfg = cfg_for(tmp, b)
    dec = prescan.prepare(cfg, Fake(KINDS))
    out = str(tmp / "block_decisions.gpkg")
    prescan.write_layer(cfg, dec, out)
    g = gpd.read_file(out, layer="blocks").set_index("block")
    assert list(g.index) == IDS and g.loc["E242N3660", "action"] == "skipped" and g.loc["E240N3660", "reason"] == "scan_green"
    assert g.loc["E240N3660", "compact_cells"] == 9
    cfg2 = cfg_for(tmp, b, mode="preview")
    prescan.write_layer(cfg2, dec, out)
    assert gpd.read_file(out, layer="blocks").set_index("block").loc["E242N3660", "action"] == "would_skip"


def test_offline_runs_ignore_the_option(world):
    tmp, b = world
    cfg = cfg_for(tmp, b)
    cfg.data["download"]["offline"] = True
    assert prescan.prepare(cfg, Fake(KINDS)) is None


def test_farm_blocks_only_skips_the_rest_without_a_scan(world):
    tmp, b = world
    farms = gpd.GeoDataFrame(geometry=[box(X0 + 2 * BM + 100, Y0 + 100, X0 + 2 * BM + 600, Y0 + 600)], crs=32638)
    farms.to_file(tmp / "farms.gpkg", layer="farms", driver="GPKG")
    d = {"cache_dir": str(tmp / "cache"), "work_dir": str(tmp / "work"), "name": "t", "block_m": BM,
         "boundary": {"path": str(b), "layer": "u", "name_field": "nm", "filter": {}}, "aoi": {"unit": "A"}, "windows": [W],
         "farms": {"path": str(tmp / "farms.gpkg"), "layer": "farms"}, "smart_skip": {"mode": "on", "farms_only": True}}
    cfg = config.load(None, d)
    source = Fake(KINDS)
    dec = prescan.prepare(cfg, source=source)
    assert source.reads == []                                     # nothing was looked at
    assert [k for k, v in sorted(dec.items()) if v["action"] == "keep"] == ["E244N3660"]
    assert {v["reason"] for v in dec.values() if v["action"] == "skip"} == {"no_farms"}
    pl = make_plan(cfg, fresh=True)
    assert pl.blocks == ["E244N3660"] and pl.smart["farms_only"]


def test_farm_blocks_only_needs_a_farm_layer():
    with pytest.raises(ValueError, match="farms_only needs"):
        config.load(None, {"aoi": {"unit": "A"}, "windows": [W], "smart_skip": {"mode": "on", "farms_only": True}})

