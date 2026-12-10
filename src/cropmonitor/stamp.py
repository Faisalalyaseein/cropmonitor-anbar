"""What version made the results of a run, and whether they are older than this package.

`run_summary.json` carries `engine_version` and `schema`. SCHEMA is bumped by hand when a new release adds or changes what a finished run contains
(a table column, a layer, a report section), so the plugin can say "this run is older: update it". Updating re-processes from the cache
(nothing is downloaded) and keeps a copy of the old results.

STAGE_VERSION: a stage listed here with a number above 1 is repeated once on every run that was made before that number existed
(its fingerprint changes). Leave it empty unless a stage itself changed what it writes.
"""
import json
import os

from . import __version__

SCHEMA = 3
# 1 = 0.2.x (areas, pivots, map, report)   2 = 0.3.0 (farms table: planted, area, NDVI, pivots, image dates)   3 = 0.4.0 (stamped, can be updated)
STAGE_VERSION = {}


def read(run_dir: str) -> dict:
    """{'engine_version': str|None, 'schema': int|None, 'has_results': bool} for a run folder. Never raises."""
    p = os.path.join(run_dir, "run_summary.json")
    out = {"engine_version": None, "schema": None, "has_results": os.path.exists(p)}
    if not out["has_results"]:
        return out
    try:
        d = json.load(open(p, encoding="utf-8"))
        out["engine_version"] = d.get("engine_version")
        out["schema"] = d.get("schema")
    except (OSError, ValueError):
        pass
    return out


def status(run_dir: str) -> str:
    """'none' (no results), 'current', 'old' (made by an older schema) or 'unknown' (made before the stamp existed)."""
    r = read(run_dir)
    if not r["has_results"]:
        return "none"
    if r["schema"] is None:
        return "unknown"
    return "current" if int(r["schema"]) >= SCHEMA else "old"


def needs_update(run_dir: str) -> bool:
    return status(run_dir) in ("old", "unknown")
