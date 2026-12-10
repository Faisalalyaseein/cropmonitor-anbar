import json
import os
import re

from cropmonitor import stamp


def _write(d, **kw):
    os.makedirs(d, exist_ok=True)
    json.dump(kw, open(os.path.join(d, "run_summary.json"), "w", encoding="utf-8"))


def test_status_levels(tmp_path):
    assert stamp.status(str(tmp_path / "none")) == "none"
    _write(str(tmp_path / "unk"), name="x")                               # made before runs were stamped
    assert stamp.status(str(tmp_path / "unk")) == "unknown" and stamp.needs_update(str(tmp_path / "unk"))
    _write(str(tmp_path / "old"), engine_version="0.2.0", schema=stamp.SCHEMA - 1)
    assert stamp.status(str(tmp_path / "old")) == "old"
    _write(str(tmp_path / "cur"), engine_version="x", schema=stamp.SCHEMA)
    assert stamp.status(str(tmp_path / "cur")) == "current" and not stamp.needs_update(str(tmp_path / "cur"))


def test_broken_summary_is_not_a_crash(tmp_path):
    d = tmp_path / "bad"; d.mkdir()
    (d / "run_summary.json").write_text("{not json", encoding="utf-8")
    assert stamp.status(str(d)) == "unknown"


def test_plugin_schema_matches_engine():
    """The plugin keeps its own copy of the schema number (it cannot import the engine); the two must agree."""
    src = open(os.path.join(os.path.dirname(__file__), "..", "qgis_plugin", "cropmonitor_qgis", "results.py"), encoding="utf-8").read()
    assert int(re.search(r"^RUN_SCHEMA = (\d+)", src, re.M).group(1)) == stamp.SCHEMA
