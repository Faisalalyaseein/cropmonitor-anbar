"""Find the finished engine runs and pick the one to show per area, year and season."""
import json
import os

import pyogrio


def _json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def read_run(folder):
    """Run description, or None when the folder is not a finished run."""
    need = [os.path.join(folder, f) for f in ("analysis.gpkg", "run_summary.json", "config.json")]
    if not all(os.path.isfile(p) for p in need):
        return None
    if "winter_crops" not in [name for name, _ in pyogrio.list_layers(need[0])]:
        return None
    summary, cfg = _json(need[1]), _json(need[2])
    window = summary.get("main_window") or {}
    if not summary.get("finished") or not window.get("end"):
        return None
    name = os.path.basename(folder)
    boundary, unit = cfg.get("boundary") or {}, (cfg.get("aoi") or {}).get("unit")
    ndvi = os.path.join(folder, "ndvi_peak_10m.tif")
    return {
        "run": name,
        "folder": folder,
        "area": unit or summary.get("aoi") or name,
        "layer": boundary.get("layer"),
        "field": boundary.get("name_field"),
        "season": cfg.get("season") or "winter",
        "year": int(window["end"][:4]),
        "image_start": window.get("start"),
        "image_end": window["end"],
        "finished": summary["finished"],
        "report": (summary.get("params") or {}).get("report") or {},
        "sources": summary.get("sources") or [],
        "ndvi": ndvi if os.path.isfile(ndvi) else None,
        "cache_dir": cfg.get("cache_dir") or "",
        "farm_blocks_only": bool((cfg.get("smart_skip") or {}).get("farms_only") and (cfg.get("smart_skip") or {}).get("mode") == "on"),
    }


def pick_runs(results_dir, only=None):
    """The latest finished run per (area, year, season). `only` = folder names to use instead of that rule."""
    found = []
    for name in sorted(os.listdir(results_dir)):
        if only and name not in only:
            continue
        run = read_run(os.path.join(results_dir, name))
        if run:
            found.append(run)
    if only:
        missing = set(only) - {r["run"] for r in found}
        if missing:
            raise ValueError("Runs named in dashboard.json are not finished runs: " + ", ".join(sorted(missing)))
        return found
    latest = {}
    for r in found:
        key = (r["area"], r["year"], r["season"])
        if key not in latest or r["finished"] > latest[key]["finished"]:
            latest[key] = r
    return sorted(latest.values(), key=lambda r: (r["year"], r["season"], r["area"]))
