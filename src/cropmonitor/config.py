"""Run configuration: one JSON file describes a run (area, window, folders). Defaults here; the file overrides them.

Example: configs/ramadi_winter2026.json. Paths may be absolute or relative to the config file.
"""
import json
import os
from dataclasses import dataclass, field
from typing import Optional

DEFAULTS = {
    "name": "run",
    "cache_dir": "cache",
    "work_dir": "runs_v1",
    "crs": 32638,                 # one CRS for all of Anbar so blocks are shared between neighbouring areas
    "block_m": 20000,
    "indices": "basic",           # basic = NDVI only, full = NDVI NDRE NDMI MNDWI BSI
    "boundary": {"path": "db/agricontract_monitor.gpkg", "layer": "ref_admin3", "name_field": "adm3_name", "filter": {"adm1_name": "Al-Anbar"}},
    "aoi": {},                    # {"unit": "..."} or {"units": [...]} or {"bbox": [minx, miny, maxx, maxy]} or {"polygon_file": "...", "layer": "..."}
    "windows": [],                # [{"id": "apr", "start": "2026-04-01", "end": "2026-04-30"}]; a window may set its own "indices" (e.g. January needs "full")
    "extra_indices": [],          # extra indices of the main window, chosen by group: ndwi mndwi ndmi (water, moisture) / ndre (chlorophyll) / bsi (bare soil) / evi
    "download": {"max_dates": 8, "truecolor": False, "offline": False},   # max_dates: clearest days read per block (quick mode = 3); truecolor: also build a true-colour image; offline: never download, analyse only the blocks already cached
    "season": "winter",           # winter or summer: only changes labels and the summary text; the dates and the January reference are set by the windows
    "smart_skip": {               # optional second way to choose blocks: skip places with no farming. mode off (default), preview (scan and list only, nothing downloaded) or on
        "mode": "off", "farms_only": False, "river": None, "river_km": 20, "keep_polygon": None, "skip_polygon": None,
        "scan_dates": 2, "ndvi": 0.3, "min_compact_cells": 1, "min_valid_pct": 50},
    "farms": None,                # optional {"path": ..., "layer": ..., "name_field": ...}: count pivots per farm
    "contracts": None,            # optional {"path": ..., "layer": ...}
    "clip_to_boundary": False,
    "analysis": {},               # {"main_window": id, "jan_window": id, "params": {...thresholds...}}
    "report": {"units": None, "language": "both"},       # units: {"path","layer","name_field","filter"} replaces the default (the boundary units that touch the area)
    "export": {"mode": "aggregated", "include_raster": False},     # aggregated = unit totals only; detailed = field polygons and contracts (restricted)
}
INDICES = ("basic", "full")


@dataclass
class Config:
    data: dict = field(default_factory=dict)
    base_dir: str = "."

    def __getitem__(self, k):
        return self.data[k]

    def path(self, key_or_value) -> str:
        v = self.data[key_or_value] if key_or_value in self.data else key_or_value
        return v if os.path.isabs(v) else os.path.normpath(os.path.join(self.base_dir, v))

    @property
    def windows(self):
        return self.data["windows"]

    def level(self, window) -> str:
        """Indices level of one window: its own `indices` if set, else the run's."""
        return window.get("indices", self.data["indices"])


def load(path: Optional[str] = None, overrides: Optional[dict] = None) -> Config:
    data = json.loads(json.dumps(DEFAULTS))
    base = os.getcwd()
    if path:
        base = os.path.dirname(os.path.abspath(path))
        with open(path, encoding="utf-8") as f:
            user = json.load(f)
        _merge(data, user)
    if overrides:
        _merge(data, overrides)
    problems = validate(data)
    if problems:
        raise ValueError("Config problems:\n- " + "\n- ".join(problems))
    return Config(data, base)


def _merge(a, b):
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(a.get(k), dict) and k not in ("aoi", "boundary"):
            _merge(a[k], v)
        else:
            a[k] = v


def validate(d) -> list:
    out = []
    if d["indices"] not in INDICES:
        out.append(f"indices must be one of {INDICES}")
    aoi = d.get("aoi") or {}
    if not any(k in aoi for k in ("unit", "units", "bbox", "polygon_file")):
        out.append("aoi needs one of: unit, units, bbox, polygon_file")
    if not d.get("windows"):
        out.append("windows is empty: give at least one {id, start, end}")
    for w in d.get("windows", []):
        if not all(k in w for k in ("id", "start", "end")) or w["start"] > w["end"]:
            out.append(f"window {w!r}: needs id, start <= end (YYYY-MM-DD)")
        if w.get("indices", "basic") not in INDICES:
            out.append(f"window {w.get('id')!r}: indices must be one of {INDICES}")
    from .s2 import INDEX_BANDS
    bad = [n for n in (d.get("extra_indices") or []) if n not in INDEX_BANDS]
    if bad or not isinstance(d.get("extra_indices"), list):
        out.append(f"extra_indices must be a list of names from {sorted(INDEX_BANDS)}" + (f" (not: {bad})" if bad else ""))
    if d["report"].get("language") not in ("ar", "en", "both"):
        out.append("report.language must be ar, en or both")
    if d["export"].get("mode") not in ("aggregated", "detailed"):
        out.append("export.mode must be aggregated or detailed")
    if not isinstance(d["download"].get("max_dates"), int) or not 1 <= d["download"]["max_dates"] <= 12:
        out.append("download.max_dates must be a whole number from 1 to 12")
    if d.get("season") not in ("winter", "summer"):
        out.append("season must be winter or summer")
    if d.get("farms") and not d["farms"].get("path"):
        out.append("farms needs a path (and optionally layer, name_field)")
    ss = d["smart_skip"]
    if ss.get("mode") not in ("off", "preview", "on"):
        out.append("smart_skip.mode must be off, preview or on")
    if not isinstance(ss.get("farms_only"), bool):
        out.append("smart_skip.farms_only must be true or false")
    elif ss["farms_only"] and ss.get("mode") != "off" and not (d.get("farms") or d.get("contracts")):
        out.append("smart_skip.farms_only needs a farms or contracts layer")
    if ss.get("ndvi") not in (0.25, 0.3, 0.35):
        out.append("smart_skip.ndvi must be 0.25, 0.3 or 0.35")
    if not isinstance(ss.get("scan_dates"), int) or not 1 <= ss["scan_dates"] <= 4:
        out.append("smart_skip.scan_dates must be a whole number from 1 to 4")
    if not isinstance(ss.get("min_compact_cells"), int) or ss["min_compact_cells"] < 1:
        out.append("smart_skip.min_compact_cells must be a whole number, at least 1 (0 would keep every block)")
    if not isinstance(ss.get("river_km"), (int, float)) or ss["river_km"] < 0:
        out.append("smart_skip.river_km must be a number, 0 or more")
    if d["block_m"] <= 0:
        out.append("block_m must be positive")
    return out
