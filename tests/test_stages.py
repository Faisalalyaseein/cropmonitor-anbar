import datetime as dt
import importlib.util
import os

from dashboard.prepare.runs import period_of

spec = importlib.util.spec_from_file_location(
    "stages", os.path.join(os.path.dirname(__file__), "..", "qgis_plugin", "cropmonitor_qgis", "stages.py"))
stages = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stages)

PERIOD = {"final": "winter", "mid": "m02", "early": "m12", "base": "m11"}


def test_each_stage_lands_in_the_period_the_dashboard_expects():
    for year in (2026, 2027, 2028):
        for stage, period in PERIOD.items():
            a, b = stages.window("winter", stage, year)
            assert period_of("winter", a.isoformat(), b.isoformat()) == period
        a, b = stages.window("summer", "final", year)
        assert period_of("summer", a.isoformat(), b.isoformat()) == "summer"


def test_december_belongs_to_the_next_harvest():
    assert stages.window("winter", "early", 2027) == (dt.date(2026, 12, 1), dt.date(2026, 12, 24))
    assert stages.window("winter", "mid", 2028)[1] == dt.date(2028, 2, 29)


def test_only_started_stages_are_offered():
    today = dt.date(2026, 12, 31)
    assert stages.years("winter", today, 2017)[:2] == [2027, 2026]
    assert stages.available("winter", "early", 2027, today) and not stages.available("winter", "final", 2027, today)
    assert stages.newest("winter", today) == (2027, "early")
    assert stages.newest("winter", today, 2026) == (2026, "final")
    assert stages.newest("summer", today) == (2026, "final")
    assert stages.newest("winter", dt.date(2027, 4, 2)) == (2027, "final")
    assert stages.years("winter", dt.date(2026, 10, 31), 2017)[0] == 2026
