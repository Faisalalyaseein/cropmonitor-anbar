"""An analysis of other dates stands beside the two seasons, never in their place."""
import json
import shutil

from dashboard.prepare.build import load_config, prepare
from dashboard.prepare.runs import period_of, pick_runs
from dashboard.server.data import Data


def test_period_follows_the_dates_of_the_images():
    assert period_of("winter", "2026-04-01", "2026-04-30") == "winter"
    assert period_of("winter", "2026-04-23", "2026-05-05") == "winter"
    assert period_of("summer", "2026-07-01", "2026-07-31") == "summer"
    assert period_of("winter", "2026-12-01", "2026-12-28") == "m12"
    assert period_of("winter", "2027-02-10", "2027-02-28") == "m02"
    assert period_of("summer", "2026-09-01", "2026-09-30") == "m09"
    assert period_of("winter", None, "2026-12-28") == "m12"


def test_a_december_analysis_keeps_april_and_can_be_compared(world):
    results = world / "results"
    april = next(p for p in results.iterdir() if (p / "run_summary.json").is_file())
    from test_server import write_ndvi
    write_ndvi(april / "ndvi_peak_10m.tif")
    early = results / "Early"
    shutil.copytree(april, early)
    summary = json.loads((early / "run_summary.json").read_text(encoding="utf-8"))
    summary["main_window"] = {"start": "2026-12-01", "end": "2026-12-28"}
    summary["finished"] = "2026-12-30T10:00:00"
    (early / "run_summary.json").write_text(json.dumps(summary), encoding="utf-8")

    assert sorted({r["season"] for r in pick_runs(str(results))}) == ["m12", "winter"]
    cfg = load_config(world / "dashboard.json")
    manifest = prepare(cfg, say=lambda *_: None)
    assert sorted({r["season"] for r in manifest["runs"]}) == ["m12", "winter"]
    contracts = Data(cfg).contracts
    assert set(contracts.season) == {"winter", "m12"} and contracts.ndvi_med.notna().any()
    april_rows = contracts[contracts.season == "winter"].set_index("contract_uid")
    december = contracts[contracts.season == "m12"].set_index("contract_uid")
    assert (april_rows.ndvi_med.dropna() == december.ndvi_med.dropna()).all()     # the same picture was copied
