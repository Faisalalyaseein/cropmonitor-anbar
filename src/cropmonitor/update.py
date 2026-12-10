"""Update a finished run to the current version of the tool, from the cache: nothing is downloaded.

New releases may add to what a run contains (a table column, a layer, a report section). An older run keeps what it had. `update_run` repeats the analysis
on the same area and dates using only what is already in the cache, so the new features appear, and writes the report again. Before anything is
overwritten the old results are copied to `<run>/_previous/<time>_v<old version>/`. If any block of the run is no longer in the cache nothing is
changed (a partial update would silently change the area).
"""
import json
import os
import shutil
import time
from typing import Callable, Optional

from . import __version__, stamp
from . import config as config_mod
from .plan import make_plan

SMALL_FILES = ("run_summary.json", "analysis_state.json", "report.html", "areas.csv", "pivots.csv", "pivots_per_farm.csv", "pivot_list.csv", "analysis.gpkg")
MAX_COPY_MB = 400           # a stage output bigger than this is not copied (it is rebuilt from the cache anyway)


def _config(config_path: str, cache: Optional[str], boundary: Optional[str]):
    """The run's own config, forced offline, pointed at this run folder (it may have been moved) and, if given, at this computer's cache and boundary."""
    path = os.path.abspath(config_path)
    run_dir = os.path.dirname(path)
    raw = json.load(open(path, encoding="utf-8"))
    ov = {"download": {"offline": True, "truecolor": False}}
    if os.path.normcase(os.path.join(os.path.abspath(raw.get("work_dir", ".")), raw.get("name", ""))) != os.path.normcase(run_dir):
        ov["work_dir"], ov["name"] = os.path.dirname(run_dir), os.path.basename(run_dir)
    if cache:
        ov["cache_dir"] = cache
    b = dict(raw.get("boundary") or {})
    if boundary and b and not os.path.exists(b.get("path", "")):
        b["path"] = boundary
        ov["boundary"] = b
    return config_mod.load(path, ov), run_dir


def _stages_to_repeat(cfg, plan, force=()):
    """Names of the stages whose fingerprint or output changed, plus every stage after a repeated one (the same rule run_analysis uses)."""
    from .analysis.ctx import Ctx
    from .analysis import runner
    ctx = Ctx.make(cfg, plan)
    sp = ctx.path("analysis_state.json")
    state = json.load(open(sp, encoding="utf-8")) if os.path.exists(sp) else {}
    fp = runner.fingerprints(ctx)
    ran, forced = [], set(force)
    for name in runner.active(cfg):
        _, deps, _, out = runner.STAGES[name]
        ok = name not in forced and state.get(name, {}).get("hash") == fp[name] and os.path.exists(ctx.path(out)) and not any(d in ran for d in deps)
        if not ok:
            ran.append(name)
    return ran, ctx


def _archive(ctx, run_dir: str, old: dict, stages) -> str:
    from .analysis import runner
    dest = os.path.join(run_dir, "_previous", time.strftime("%Y%m%d_%H%M%S") + "_v" + str(old.get("engine_version") or "unknown"))
    os.makedirs(dest, exist_ok=True)
    names = list(SMALL_FILES) + [runner.STAGES[s][3] for s in stages]
    for n in dict.fromkeys(names):
        p = os.path.join(run_dir, n)
        if os.path.isfile(p) and os.path.getsize(p) <= MAX_COPY_MB * 1e6:
            shutil.copy2(p, os.path.join(dest, n))
    return dest


def update_run(config_path: str, lang: str = "ar", dry_run: bool = False, force=(), cache: Optional[str] = None, boundary: Optional[str] = None,
               progress: Optional[Callable[[dict], None]] = None) -> dict:
    from .analysis import run_analysis
    out = progress or (lambda e: None)
    cfg, run_dir = _config(config_path, cache, boundary)
    old = stamp.read(run_dir)
    if not old["has_results"]:
        raise ValueError("this run has no finished results (run_summary.json is missing): run it normally first, there is nothing to update")
    try:
        plan = make_plan(cfg)          # offline: raises if nothing is on this computer
    except ValueError as e:
        if "Nothing for this area" in str(e):
            raise ValueError("none of the images of this run are in the cache (" + cfg.path(cfg["cache_dir"]) + "), so it cannot be updated without downloading. Nothing was changed. "
                             "Choose the right cache folder in the settings, copy the images into it (cache merge), or run the area again.")
        raise
    if plan.skipped:
        raise ValueError(f"{len(plan.skipped)} of the blocks of this run are not in the cache any more ({', '.join(plan.skipped[:4])}{' ...' if len(plan.skipped) > 4 else ''}), "
                         "so the run cannot be updated without downloading. Nothing was changed. Copy the missing images to the cache (cache merge), or run the area again.")
    stages, ctx = _stages_to_repeat(cfg, plan, force)
    info = {"run": cfg["name"], "from_version": old["engine_version"], "from_schema": old["schema"], "to_version": __version__, "to_schema": stamp.SCHEMA,
            "blocks": len(plan.blocks), "stages": stages, "dry_run": dry_run}
    out({"event": "update_plan", **info})
    if dry_run:
        return info
    info["archived_to"] = _archive(ctx, run_dir, old, stages)
    out({"event": "log", "message": "old results copied to " + info["archived_to"]})
    sm = run_analysis(cfg, plan, progress=out, force=force)
    info["stages_run"] = sm["stages_run"]
    try:
        from .cli import _report
        info["report"] = _report(cfg, lang)
        out({"event": "report", "path": info["report"]})
    except Exception as e:          # the report is a nice-to-have: the updated analysis stays
        info["report_error"] = str(e)[:200]
        out({"event": "log", "message": "report not written: " + str(e)[:200]})
    out({"event": "finished", "results": run_dir, "stages_run": sm["stages_run"], "updated": True})
    return info
