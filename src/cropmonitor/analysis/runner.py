"""Runs the analysis stages in order and repeats only what changed.

Every stage has a fingerprint: its own parameters, the fingerprints of the stages it depends on, and (for the first stages) the input files.
`analysis_state.json` in the run folder keeps the fingerprints. A stage is skipped when its fingerprint and output file are unchanged, so changing a
threshold re-runs only that stage and the ones after it, and nothing is downloaded. `force` names stages to repeat.
"""
import hashlib
import json
import os
import time
from typing import Callable, Optional

from .. import __version__, stamp
from ..plan import make_plan
from . import algae, ancillary, classes, extras, farms, mosaic, patches, pivots, water, wadi, wetfeat
from .ctx import Ctx

# name: (function, depends on, parameter groups it uses, file that must exist)
STAGES = {
    "mosaic": (mosaic.run, [], ["green_min"], "ndvi_peak_10m.tif"),
    "ancillary": (ancillary.run, [], [], "wet_sources_20m.tif"),
    "water": (water.run, ["ancillary"], ["water"], "water_wetland_20m.tif"),
    "patches": (patches.run, ["mosaic"], ["green_min", "patches"], "analysis.gpkg"),
    "pivots": (pivots.run, ["mosaic"], ["green_min", "pivots"], "analysis.gpkg"),
    "algae": (algae.run, ["mosaic", "water"], ["green_min", "algae"], "analysis.gpkg"),
    "wetfeat": (wetfeat.run, ["ancillary", "patches", "pivots"], ["wet"], "analysis.gpkg"),
    "classes_pre": (classes.run_pre, ["mosaic", "wetfeat", "algae"], ["classes"], "analysis.gpkg"),
    "wadi": (wadi.run, ["classes_pre", "ancillary"], ["wadi"], "wadi_corridor_20m.tif"),
    "classes": (classes.run, ["classes_pre", "wadi"], ["classes"], "winter_classes.tif"),
    "extras": (extras.run, ["mosaic"], [], extras.OUT),          # only when the run asks for extra indices (config extra_indices)
}
ORDER = list(STAGES)
OPTIONAL = {"extras": lambda cfg: bool(cfg["extra_indices"])}      # stages that run only when this is true; a run that never asked for them is unchanged


def active(cfg) -> list:
    """The stages this run uses, in order."""
    return [n for n in ORDER if n not in OPTIONAL or OPTIONAL[n](cfg)]


def _h(obj) -> str:
    return hashlib.sha1(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:12]


def wanted_names(ctx: Ctx) -> list:
    return extras.wanted(ctx)


def fingerprints(ctx: Ctx) -> dict:
    fp = {}
    base = {"aoi": _h(ctx.aoi.geometry.wkt), "blocks": ctx.plan.blocks, "clip": bool(ctx.cfg["clip_to_boundary"]), "jan": bool(ctx.jan_window)}
    for name in active(ctx.cfg):
        _, deps, groups, _ = STAGES[name]
        own = {g: ctx.params[g] for g in groups}
        extra = None
        if name == "mosaic":
            extra = mosaic.signature(ctx)
        elif name == "extras":
            extra = [wanted_names(ctx), extras.signature(ctx)]
        parts = [name, own, [fp[d] for d in deps], extra, base if name in ("mosaic", "ancillary", "classes_pre", "classes") else None]
        if stamp.STAGE_VERSION.get(name, 1) > 1:        # only added when raised, so runs made before keep their fingerprints (and are not repeated for nothing)
            parts.append(stamp.STAGE_VERSION[name])
        fp[name] = _h(parts)
    return fp


def run_analysis(cfg, plan=None, ancillary_source=None, progress: Optional[Callable[[dict], None]] = None, force=(), only_until: Optional[str] = None) -> dict:
    plan = plan or make_plan(cfg)
    ctx = Ctx.make(cfg, plan, progress)
    state_path = ctx.path("analysis_state.json")
    state = json.load(open(state_path, encoding="utf-8")) if os.path.exists(state_path) else {}
    fp = fingerprints(ctx)
    ran, skipped = [], []
    order = active(cfg)
    stages = order[:order.index(only_until) + 1] if only_until else order
    forced = set(force)
    for name in stages:
        fn, deps, _, out = STAGES[name]
        up_to_date = (name not in forced and state.get(name, {}).get("hash") == fp[name] and os.path.exists(ctx.path(out))
                      and not any(d in ran for d in deps))
        if up_to_date:
            skipped.append(name); ctx.progress({"event": "analysis", "stage": name, "msg": "unchanged, skipped"})
            continue
        ctx.progress({"event": "analysis", "stage": name, "msg": "start"})
        t = time.time()
        fn(ctx, ancillary_source) if name == "ancillary" else fn(ctx)
        state[name] = {"hash": fp[name], "seconds": round(time.time() - t, 1), "finished": time.strftime("%Y-%m-%dT%H:%M:%S")}
        json.dump(state, open(state_path, "w", encoding="utf-8"), indent=1)
        ran.append(name)
    farm_info = farms.run(ctx) if only_until is None else {}
    summary = {"smart_skip": None if not plan.smart else {k: v for k, v in plan.smart.items() if k != "decisions"},
               "farms": farm_info or None, "name": cfg["name"], "aoi": ctx.aoi.name, "aoi_area_ha": round(ctx.aoi.area_ha, 1), "blocks": plan.blocks,
               "main_window": ctx.main_window, "jan_window": ctx.jan_window, "clip_to_boundary": bool(cfg["clip_to_boundary"]),
               "params": ctx.params, "stages_run": ran, "stages_skipped": skipped, "finished": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "engine_version": __version__, "schema": stamp.SCHEMA,
               "extra_indices": extras.present(ctx.path(extras.OUT)),
               "sources": ["Sentinel-2 L2A (ESA/Copernicus, via Microsoft Planetary Computer)", ancillary.SOURCES["jrc"], ancillary.SOURCES["worldcover"],
                           ancillary.SOURCES["iolulc"], ancillary.SOURCES["dem"]],
               "caveat": "All thresholds are assumptions, not validated. No accuracy figure exists until the labelled sample has been assessed."}
    if only_until is None:
        json.dump(summary, open(ctx.path("run_summary.json"), "w", encoding="utf-8"), indent=1, default=str)
    return summary
