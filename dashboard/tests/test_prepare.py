"""Slice 1: preparing the data, on the invented world of conftest.py."""
import json

import pandas as pd
import geopandas as gpd
import pytest

from conftest import make_run, sq
from dashboard.prepare.build import load_config, prepare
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
    assert got.is_sample["b"] == 1 and got.is_sample["c"] == 1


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
