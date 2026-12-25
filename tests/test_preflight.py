"""The plugin's check before a run and its coverage line. The module has no QGIS in it, so it is loaded by path."""
import importlib.util
import os
import sqlite3

_spec = importlib.util.spec_from_file_location(
    "preflight", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "qgis_plugin", "cropmonitor_qgis", "preflight.py"))
preflight = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(preflight)

GOOD = {"windows": [{"start": "2026-04-15", "end": "2026-05-04", "requested_end": "2026-05-04", "n_images": 12,
                     "n_clear_days": 4, "last": "2026-05-02"}]}
PLAN = {"n_blocks": 4, "n_missing": 2, "offline": False, "estimate": {"mb": [100, 500]}}
SPEC = {"smart": "off", "has_farms": True}


def keys(spec=SPEC, plan=PLAN, found=GOOD, disk=50000):
    return [(level, key) for level, key, _ in preflight.checks(spec, plan, found, disk)]


def test_nothing_to_say_when_all_is_well():
    assert keys() == []


def test_what_stops_a_run():
    none = {"windows": [dict(GOOD["windows"][0], n_images=0)]}
    assert ("block", "pf_no_images") in keys(found=none)
    assert ("block", "pf_no_net") in keys(found=None)
    assert ("block", "pf_disk") in keys(disk=600)
    assert ("block", "pf_offline_nothing") in keys(plan=dict(PLAN, offline=True, n_blocks=0, n_skipped=4), found=None)


def test_what_leaves_part_of_the_area_out():
    assert keys(plan=dict(PLAN, offline=True, n_missing=0, n_skipped=3), found=None) == [("warn", "pf_offline_part")]
    assert ("warn", "pf_scan_farms") in keys(spec={"smart": "on", "has_farms": True})
    assert ("note", "pf_no_farms") in keys(spec={"smart": "off", "has_farms": False})
    early = {"windows": [dict(GOOD["windows"][0], last="2026-04-16")]}
    assert ("warn", "pf_last") in keys(found=early)
    future = {"windows": [dict(GOOD["windows"][0], requested_end="2027-01-30")]}
    assert ("warn", "pf_future") in keys(found=future)
    assert ("warn", "pf_disk_low") in keys(disk=1500)


def test_no_internet_is_fine_when_everything_is_here():
    assert keys(plan=dict(PLAN, n_missing=0), found=None) == [("note", "pf_net_cached")]


def test_coverage_counts_the_farms_not_seen(tmp_path):
    assert preflight.coverage(str(tmp_path)) is None
    db = sqlite3.connect(tmp_path / "analysis.gpkg")
    db.execute("CREATE TABLE farms (observed_pct REAL, planted INTEGER)")
    db.executemany("INSERT INTO farms VALUES (?, ?)", [(100, 1), (50, 1), (0, 0), (None, None), (90, 0)])
    db.commit()
    db.close()
    assert preflight.coverage(str(tmp_path)) == {"farms": 5, "unseen": 3, "unseen_idle": 2}
