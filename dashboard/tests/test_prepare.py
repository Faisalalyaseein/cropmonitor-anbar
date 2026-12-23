"""Slice 1: preparing the data, on the invented world of conftest.py."""
import json

import numpy as np
import pandas as pd
import geopandas as gpd
import pytest

from conftest import make_run, sq
from dashboard.prepare.build import load_config, prepare
from dashboard.prepare import build
from dashboard.prepare.runs import pick_runs


def run_it(world, **change):
    cfg = load_config(world / "dashboard.json")
    for key, value in change.items():
        cfg[key] = value
    m = prepare(cfg, say=lambda *_: None)
    P = gpd.read_file(world / "out" / "fields.gpkg")
    C = gpd.read_file(world / "out" / m["contracts_file"])
    return m, P, C


def test_latest_finished_run_is_used(world):
    assert [r["run"] for r in pick_runs(str(world / "results"))] == ["Test_new"]
    assert [r["run"] for r in pick_runs(str(world / "results"), ["Test_old"])] == ["Test_old"]
    with pytest.raises(ValueError):
        pick_runs(str(world / "results"), ["half_done"])


def test_cut_keeps_area_and_splits_inside_from_outside(world):
    m, P, _ = run_it(world)
    assert all(c["ok"] for c in m["area_check"])
    assert P.area_ha.sum() == pytest.approx(12 + 5 + 4 + 1 + 0.25 + 4, abs=0.01)
    half = P[P.parent_id == "Test-2026-1"].sort_values("area_ha")
    assert half.inside.tolist() == [1, 0]
    assert half.area_ha.tolist() == pytest.approx([1.0, 4.0], abs=0.01)
    assert half.parent_inside_pct.tolist() == [20.0, 20.0]
    assert half[half.inside == 1].sector_no.iat[0] == 7


def test_reasons_review_and_irrigation(world):
    _, P, _ = run_it(world)
    by = {(r.parent_id[-1], int(r.inside)): r for r in P.itertuples()}
    assert (by["0", 1].reasons, by["0", 1].certainty) == ("", "auto")
    assert (by["1", 0].reasons, by["1", 0].certainty) == ("outside", "review")
    assert (by["2", 0].irr_auto, by["2", 0].reasons) == ("pivot", "outside")
    assert by["3", 1].reasons == "pivot_probable,near_water"
    assert (by["4", 0].is_field, by["4", 0].certainty) == (0, "auto")
    assert (by["5", 0].cultivated, by["5", 0].is_field) == (0, 0)


def test_places_river_dates_and_ids(world):
    _, first, _ = run_it(world)
    _, again, _ = run_it(world)
    assert set(first.nahia) == {"Test"} and set(first.qadaa_ar) == {"قضاء تجربة"}
    assert set(first.year) == {2026} and set(first.season) == {"winter"}
    assert first[first.parent_id == "Test-2026-0"].dist_river_m.iat[0] == 2000
    assert first.uid.is_unique
    assert sorted(first.uid) == sorted(again.uid)


def test_contract_state(world):
    _, _, C = run_it(world)
    state = dict(zip(C.contract_uid, zip(C.status, C.cultivated_pct.round(0))))
    assert state["a"] == ("planted", 52.0)          # 12 ha + the 1 ha pivot of 25 ha
    assert state["b"] == ("partial", 10.0)          # 1 ha of 10 ha: exactly the "partial" threshold
    assert state["c"] == ("not_planted", 0.0)


def test_sample_names_are_flagged_and_real_ones_kept(world):
    m, _, C = run_it(world)
    assert m["contracts_file"] == "contracts_sample.gpkg" and m["sample_names"]
    assert (C.is_sample == 1).all() and C.holder_name.str.endswith("(تجريبي)").all()

    cfg = load_config(world / "dashboard.json")
    cfg["contracts"]["fields"]["holder"] = "owner"
    _, _, C = run_it(world, contracts=cfg["contracts"])
    got = C.set_index("contract_uid")
    assert (got.holder_name["a"], got.is_sample["a"]) == ("اسم حقيقي", 0)
    assert got.holder_name["b"] == got.holder_name["c"] == ""      # a real register: nothing is invented for it
    assert got.is_sample["b"] == 0 and got.is_sample["c"] == 0


def test_inputs_are_not_changed_and_labels_file_survives(world):
    watched = list(world.glob("results/**/*.*")) + [world / "contracts.gpkg"]
    before = {p: p.stat().st_mtime_ns for p in watched}
    (world / "out").mkdir()
    (world / "out" / "edits.gpkg").write_bytes(b"labels")
    run_it(world)
    run_it(world)
    assert {p: p.stat().st_mtime_ns for p in watched} == before
    assert (world / "out" / "edits.gpkg").read_bytes() == b"labels"


def test_area_mismatch_is_reported(world):
    wrong = pd.Series([999.0], index=[3])
    make_run(world / "results", "Test_bad", [(3, "", sq(0, 0, 400, 300))], "2026-07-01T00:00:00", areas_csv=wrong)
    m, _, _ = run_it(world)
    assert not all(c["ok"] for c in m["area_check"])


def test_wrong_column_name_stops_with_a_message(world):
    cfg = load_config(world / "dashboard.json")
    cfg["contracts"]["fields"]["holder"] = "no_such_column"
    with pytest.raises(ValueError, match="no_such_column"):
        run_it(world, contracts=cfg["contracts"])


def test_without_a_contracts_file_the_dashboard_still_works(world):
    """A computer that has results but no contracts file must still get a dashboard."""
    from dashboard.export import export
    from dashboard.server.data import Data
    cfg = load_config(world / "dashboard.json")
    cfg["contracts"]["path"] = ""
    m = prepare(cfg, say=lambda *_: None)
    assert (m["contracts_file"], m["contracts_source"], m["sample_names"], m["totals"]["contracts"]) == ("", "", False, 0)
    assert all(c["ok"] for c in m["area_check"])
    P = gpd.read_file(world / "out" / "fields.gpkg")
    assert (P.inside == 0).all() and not P.reasons.fillna("").str.contains("outside").any()      # unknown, not "outside"
    data = Data(cfg)
    meta = json.loads(data.json["meta"])
    assert meta["has_contracts"] is False and json.loads(data.json["contracts"])["features"] == []
    assert len(json.loads(data.json["fields"])["features"]) == len(P)
    done = export(cfg, str(world / "out" / "corrected.gpkg"), say=lambda *_: None)
    assert done["fields"] == len(P) and done["contracts"] == 0


def test_an_empty_contracts_path_in_the_settings_stays_empty(world):
    cfg = json.loads((world / "dashboard.json").read_text(encoding="utf-8"))
    cfg["contracts"]["path"] = ""
    (world / "dashboard.json").write_text(json.dumps(cfg), encoding="utf-8")
    assert load_config(world / "dashboard.json")["contracts"]["path"] == ""


def test_contracts_are_taken_from_the_analysis_runs(world):
    """A computer with analyses but no contracts file set: the farm copy each run keeps is the contracts."""
    run = world / "results" / "Test_new"
    gpd.read_file(world / "contracts.gpkg", layer="core_contracts").to_file(run / "farms_in.gpkg", layer="farms_in")
    cfg = load_config(world / "dashboard.json")
    cfg["contracts"]["path"] = "runs"
    m = prepare(cfg, say=lambda *_: None)
    assert m["contracts_source"] == "runs" and m["totals"]["contracts"] == 3
    C = gpd.read_file(world / "out" / m["contracts_file"])
    assert set(C.contract_uid) == {"a", "b", "c"} and set(C.parcel_no) == set(gpd.read_file(run / "farms_in.gpkg").parcel_no.astype(str))


def test_a_farm_layer_with_arabic_columns_works(world):
    """The directorate's own file has Arabic column names and no unit_uuid."""
    C = gpd.read_file(world / "contracts.gpkg", layer="core_contracts")
    raw = gpd.GeoDataFrame({"رقم_القطعه": ["12", "13", "14"], "رقم_المقاطعة": [7.0, 7.0, None], "شهرتها": ["اسم", "اسم", None],
                            "المساحه_بالدونم": ["100", "x", None]}, geometry=C.geometry.values[:3], crs=C.crs)
    raw.to_file(world / "raw.gpkg", layer="farms")
    cfg = load_config(world / "dashboard.json")
    cfg["contracts"]["path"] = str(world / "raw.gpkg")
    m = prepare(cfg, say=lambda *_: None)
    got = gpd.read_file(world / "out" / m["contracts_file"]).set_index("parcel_no")
    assert sorted(got.index) == ["12", "13", "14"] and got.sector_no["12"] == "7" and got.sector_name["13"] == "اسم"
    assert got.declared_dunum["12"] == 100 and got.contract_uid.str.startswith("g-").all() and (got.is_sample == 1).all()


def test_a_file_without_parcel_numbers_is_refused(world):
    C = gpd.read_file(world / "contracts.gpkg", layer="core_contracts")
    gpd.GeoDataFrame({"name": ["x"]}, geometry=C.geometry.values[:1], crs=C.crs).to_file(world / "bounds.gpkg", layer="admin")
    cfg = load_config(world / "dashboard.json")
    cfg["contracts"]["path"] = str(world / "bounds.gpkg")
    with pytest.raises(ValueError):
        prepare(cfg, say=lambda *_: None)


def test_a_run_on_the_persons_own_polygons_can_be_shown(world):
    """A run made on a polygon layer (not a nahia or qadaa) has no outline in the boundaries file."""
    path = world / "results" / "Test_new" / "config.json"
    run = json.loads(path.read_text(encoding="utf-8"))
    run["boundary"] = {"path": "gone.gpkg", "layer": "aoi", "name_field": "fid", "filter": {}}
    run["aoi"] = {"polygon_file": "gone.gpkg", "layer": "aoi", "name": "my_area"}
    path.write_text(json.dumps(run), encoding="utf-8")
    m, P, _ = run_it(world)
    assert all(c["ok"] for c in m["area_check"]) and len(P)


def test_true_colour_is_taken_from_the_download_cache(world):
    """The blocks the engine built for the run's dates become one picture on the grid of the NDVI copy."""
    import rasterio
    from conftest import CRS, X, Y
    from test_server import write_ndvi
    from dashboard.server.data import Data
    run = world / "results" / "Test_new"
    write_ndvi(run / "ndvi_peak_10m.tif")
    summary = json.loads((run / "run_summary.json").read_text(encoding="utf-8"))
    window = summary["main_window"]
    with rasterio.open(run / "ndvi_peak_10m.tif") as src:
        left, bottom, right, top = src.bounds
    blocks = world / "cache" / "composites" / f"{window['start']}_{window['end']}"
    blocks.mkdir(parents=True)
    size = (int((top - bottom) / 10), int((right - left) / 10))
    with rasterio.open(blocks / "b_tc.tif", "w", driver="GTiff", width=size[1], height=size[0], count=3, dtype="uint8", crs=CRS,
                       transform=rasterio.transform.from_bounds(left, bottom, right, top, size[1], size[0])) as dst:
        for band, value in enumerate((200, 120, 40), 1):
            dst.write(np.full(size, value, "uint8"), band)
    cfg = load_config(world / "dashboard.json")
    m = prepare(cfg, say=lambda *_: None)
    assert m["format"] == 5 and m["runs"][0]["truecolor"] == "tc/Test_new.tif"
    data = Data(cfg)
    meta = json.loads(data.json["meta"])["runs"][0]
    assert meta["truecolor"] and meta["ndvi"] and meta["bounds"] and meta["name"]
    west, south, east, north = data.images[("tc", meta["year"], meta["season"])][0][1]
    z = 14
    x = int(((west + east) / 2 + 20037508.342789244) / (2 * 20037508.342789244) * 2 ** z)
    y = int((20037508.342789244 - (south + north) / 2) / (2 * 20037508.342789244) * 2 ** z)
    png = data.tile("tc", meta["year"], meta["season"], z, x, y)
    with rasterio.io.MemoryFile(png) as f, f.open() as tile:
        rgba = tile.read()
    shown = rgba[3] == 255
    assert shown.any() and abs(int(np.median(rgba[0][shown])) - 177) < 12 and abs(int(np.median(rgba[2][shown])) - 16) < 12   # 200 and 40, darkened
    assert data.tile("tc", 1999, meta["season"], z, x, y) is None


def _farms(tmp_path, **columns):
    square = [sq(i * 200, 0, i * 200 + 100, 100) for i in range(2)]
    frame = gpd.GeoDataFrame(dict({"رقم_القطعه": ["1", "2"]}, **columns), geometry=square, crs=32638)
    frame.to_file(tmp_path / "farms.gpkg", layer="farms", driver="GPKG")
    return build.with_holder_names(build.read_farm_layer(tmp_path / "farms.gpkg", "farms"))


def test_names_and_numbers_are_read_from_the_register_columns(tmp_path):
    C = _farms(tmp_path, **{"إسم المتعاقد": ["سالم", None], "رقم العقد": ["24/35", "7"]})     # hamza and spaces differ
    assert list(C.holder_name) == ["سالم", ""]                  # a missing name stays empty, nothing is invented
    assert list(C.contract_no) == ["24/35", "7"] and list(C.is_sample) == [0, 0]


def test_a_file_without_names_or_numbers_gets_flagged_sample_names(tmp_path):
    C = _farms(tmp_path)
    assert list(C.is_sample) == [1, 1] and all("تجريبي" in n for n in C.holder_name)
    assert list(C.contract_no) == ["", ""]
