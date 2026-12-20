"""Command line: cropmonitor units | plan | cache-index | download | analyse | update. (report, run, plugin come in later slices.)"""
import argparse
import json
import os
import sys

from . import __version__
from . import aoi as aoi_mod
from . import config as config_mod
from .cache import Manifest, index_legacy_run
from .plan import format_plan, make_plan, plan_dict


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="cropmonitor", description="Winter-crop mapping from Sentinel-2 for Anbar")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    u = sub.add_parser("units", help="list the units (nahias etc.) of the boundary layer"); u.add_argument("--config", required=True)
    p = sub.add_parser("plan", help="what is needed, what is cached, what is missing (no download)")
    p.add_argument("--config", required=True); p.add_argument("--json", action="store_true")
    v = sub.add_parser("availability", help="ask the Sentinel-2 catalogue what exists for this area and these dates (no imagery is downloaded)")
    v.add_argument("--config", required=True)
    c = sub.add_parser("cache-index", help="register results of the earlier scripts in the cache index (nothing is copied)")
    c.add_argument("--config", required=True); c.add_argument("--legacy-run", required=True)
    mg = sub.add_parser("cache-merge", help="add the composites, scenes and water/DEM tiles of another cache folder to this cache (files are copied, nothing is downloaded)")
    mg.add_argument("--cache", required=True, help="the cache folder to add to (yours)"); mg.add_argument("--from", dest="src", required=True, help="the other person's cache folder")
    mg.add_argument("--dry-run", action="store_true", help="only count what would be added")
    mg.add_argument("--no-scenes", action="store_true", help="leave out the single-image files (about half the size); the analysis only needs the composites")
    d = sub.add_parser("download", help="download what is missing (resumable); asks before starting unless --yes")
    d.add_argument("--config", required=True); d.add_argument("--yes", action="store_true")
    n = sub.add_parser("analyse", help="winter-crop map from the downloaded images; repeats only the stages whose inputs or thresholds changed")
    n.add_argument("--config", required=True)
    n.add_argument("--force", default="", help="comma list of stages to repeat even if unchanged")
    n.add_argument("--until", default=None, help="stop after this stage")
    rp = sub.add_parser("report", help="write report.html for a finished run (areas, flags, map, accuracy plan); needs the analysis done")
    rp.add_argument("--config", required=True); rp.add_argument("--lang", default="ar", choices=["ar", "en"])
    up = sub.add_parser("update", help="bring a finished run up to this version from the cache (no download); the old results are kept in _previous")
    up.add_argument("--config", required=True, help="the config.json inside the run folder")
    up.add_argument("--lang", default="ar", choices=["ar", "en"]); up.add_argument("--dry-run", action="store_true", help="only say what would be repeated")
    up.add_argument("--json-lines", action="store_true"); up.add_argument("--force", default="", help="comma list of stages to repeat even if unchanged")
    up.add_argument("--cache", default=None, help="this computer's cache folder, if the run was made elsewhere"); up.add_argument("--boundary", default=None, help="boundary file to use if the one in the config is gone")
    ps = sub.add_parser("prescan", help="smart block skipping: scan the blocks that need it (small reads at 160 m) and list what would be skipped; no full download")
    ps.add_argument("--config", required=True); ps.add_argument("--json-lines", action="store_true")
    r = sub.add_parser("run", help="plan, download what is missing, then analyse (what the QGIS plugin calls)")
    r.add_argument("--config", required=True)
    r.add_argument("--json-lines", action="store_true", help="one JSON event per line, for programs")
    r.add_argument("--lang", default="ar", choices=["ar", "en"], help="language the report opens in (it carries both)")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "units":
            cfg = config_mod.load(a.config, {"aoi": {"bbox": [0, 0, 1, 1]}, "windows": [{"id": "x", "start": "2000-01-01", "end": "2000-01-02"}]})
            print("\n".join(aoi_mod.list_units(cfg)))
        elif a.cmd == "plan":
            cfg = config_mod.load(a.config)
            pl = make_plan(cfg, fresh=True)
            print(json.dumps(plan_dict(pl), indent=1) if a.json else format_plan(pl))
        elif a.cmd == "prescan":
            from . import prescan
            cfg = config_mod.load(a.config)
            if cfg["smart_skip"]["mode"] == "off":
                raise ValueError("smart_skip.mode is off in this config: set it to preview or on first")
            out = (lambda e: print(json.dumps(e, default=str), flush=True)) if a.json_lines else _show
            prescan.prepare(cfg, progress=out)
            pl = make_plan(cfg, fresh=True)
            print(json.dumps(plan_dict(pl)["smart"], indent=1) if a.json_lines else format_plan(pl))
        elif a.cmd == "availability":
            from .plan import availability
            print(json.dumps(availability(config_mod.load(a.config)), indent=1))
        elif a.cmd == "cache-merge":
            from .cache import Manifest, merge_from
            r = merge_from(Manifest(a.cache), a.src, dry_run=a.dry_run, scenes=not a.no_scenes)
            print(("Would add" if a.dry_run else "Added") + f": {r['added']} items and {r['ancillary']} water/DEM tiles ({r['bytes'] / 1e9:.2f} GB); already here and kept: {r['kept']}"
                  + (f" ({r['differ']} of them differ in size: check)" if r["differ"] else "") + (f"; listed but not found there: {r['missing']}" if r["missing"] else "")
                  + (f"; indexed outside that cache folder, not copied: {r['outside']}" if r["outside"] else ""))
        elif a.cmd == "cache-index":
            cfg = config_mod.load(a.config)
            m = Manifest(cfg.path(cfg["cache_dir"]))
            n = index_legacy_run(m, cfg.path(a.legacy_run), cfg["block_m"]); m.save()
            print(f"Indexed {n} composite files into {m.path}")
        elif a.cmd == "download":
            return _download(a)
        elif a.cmd == "analyse":
            return _analyse(a)
        elif a.cmd == "report":
            print(_report(config_mod.load(a.config), a.lang))
        elif a.cmd == "run":
            return _run(a)
        elif a.cmd == "update":
            return _update(a)
    except (ValueError, FileNotFoundError, KeyError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    return 0


def _show(e: dict):
    ev = e["event"]
    if ev == "block_start":
        print(f"[{e['n']}/{e['of']}] block {e['block']} window {e['window']} ...", flush=True)
    elif ev == "block_dates":
        print(f"    {e['n_items']} scenes found, {e['n_dates']} dates kept", flush=True)
    elif ev == "date_skipped":
        print(f"    {e['date']}: only {e['valid_pct']}% valid, skipped", flush=True)
    elif ev == "scene_failed":
        print(f"    scene {e['item']} failed: {e['error']}", flush=True)
    elif ev == "block_failed":
        print(f"    block {e['block']} failed: {e['error']} (will be retried next time)", flush=True)
    elif ev == "prescan_start":
        print(f"Pre-scan of {e['n']} block(s), about {e['minutes']} minutes (small reads at 160 m, no full download) ...", flush=True)
    elif ev == "prescan_block":
        print(f"    pre-scan {e['n']}/{e['of']} {e['block']}: " + (f"error {e['error']} (the block is kept)" if e.get("error") else f"{e['status']}, compact green cells {e.get('c22')}"), flush=True)
    elif ev == "analysis":
        print(f"[{e['stage']}] {e['msg']}", flush=True)
    elif ev == "block_done":
        r = e["result"]
        print("    done: " + (f"{r['n_dates']} dates, {r['n_scenes']} scenes ({r['n_scenes_reused']} reused), {r['bytes'] / 1e6:.1f} MB" if r else "no usable data"), flush=True)


def _run(a) -> int:
    """plan -> download (only what is missing) -> analyse. With --json-lines every event is one JSON line so a program can show progress."""
    from .analysis import run_analysis
    from .download import Downloader
    out = (lambda e: print(json.dumps(e, default=str), flush=True)) if a.json_lines else _show
    try:
        cfg = config_mod.load(a.config)
        ss = cfg["smart_skip"]["mode"]
        if ss != "off" and not cfg["download"].get("offline"):         # optional: judge the blocks first (small reads), then plan only the ones worth downloading
            from . import prescan
            dec = prescan.prepare(cfg, progress=out)
            pl = make_plan(cfg, fresh=True)
            run_dir = os.path.join(cfg.path(cfg["work_dir"]), cfg["name"])
            prescan.write_layer(cfg, dec, os.path.join(run_dir, "block_decisions.gpkg"))
            if ss == "on":
                from .plan import main_window
                prescan.save_frozen(cfg, main_window(cfg), dec)
            out({"event": "smart", **{k: v for k, v in plan_dict(pl)["smart"].items()}, "layer": os.path.join(run_dir, "block_decisions.gpkg")})
            if ss == "preview":
                out({"event": "smart_preview", "layer": os.path.join(run_dir, "block_decisions.gpkg"), **plan_dict(pl)["smart"]})
                return 0
        else:
            pl = make_plan(cfg)
        out({"event": "plan", **plan_dict(pl)})
        if pl.n_missing:
            st = Downloader(cfg, progress=out).run(pl, os.path.join(cfg.path(cfg["work_dir"]), cfg["name"], "state.json"))
            if st["status"] != "complete":
                out({"event": "error", "message": "download incomplete: " + ", ".join(st["not_done"]) + ". Run again to continue (nothing already downloaded is repeated)."})
                return 1
        if pl.n_truecolor_missing:           # the true-colour image is a nice-to-have: a failure here never stops the analysis
            try:
                Downloader(cfg, progress=out).truecolor_pass(pl)
            except Exception as e:
                out({"event": "log", "message": "true colour not finished: " + str(e)[:150]})
        if pl.n_extra_missing:           # extra indices are optional like the true colour: a failure here never stops the analysis
            try:
                Downloader(cfg, progress=out).extras_pass(pl)
            except Exception as e:
                out({"event": "log", "message": "extra indices not finished: " + str(e)[:150]})
        sm = run_analysis(cfg, progress=out)
        try:           # the report is a nice-to-have: a failure here never turns a finished analysis into an error
            out({"event": "report", "path": _report(cfg, getattr(a, "lang", "ar"))})
        except Exception as e:
            out({"event": "log", "message": "report not written: " + str(e)[:200]})
        out({"event": "finished", "results": os.path.join(cfg.path(cfg["work_dir"]), cfg["name"]), "stages_run": sm["stages_run"]})
        return 0
    except Exception as e:           # the plugin shows this text; the log keeps the full traceback on stderr
        import traceback
        traceback.print_exc()
        out({"event": "error", "message": f"{type(e).__name__}: {e}"})
        return 1


def _update(a) -> int:
    from .update import update_run
    out = (lambda e: print(json.dumps(e, default=str), flush=True)) if a.json_lines else _show
    try:
        info = update_run(a.config, a.lang, a.dry_run, [x for x in a.force.split(",") if x], a.cache, a.boundary, out)
        if not a.json_lines:
            print(f"{'Would repeat' if a.dry_run else 'Repeated'}: {(', '.join(info['stages']) if a.dry_run else ', '.join(info.get('stages_run') or [])) or 'no analysis stage (only the farms table and the report)'}; "
                  f"from version {info['from_version'] or 'unknown'} to {info['to_version']}." + (f" Old results: {info['archived_to']}" if info.get("archived_to") else ""))
        return 0
    except Exception as e:
        out({"event": "error", "message": f"{type(e).__name__}: {e}"}) if a.json_lines else print(f"Error: {e}", file=sys.stderr)
        return 1


def _report(cfg, lang="ar") -> str:
    from .analysis.ctx import Ctx
    from .report import page
    ctx = Ctx.make(cfg, make_plan(cfg))
    if not os.path.exists(ctx.path("winter_classes.tif")):
        raise ValueError("no finished analysis for this run yet (winter_classes.tif is missing): run the analysis first")
    return page.write(ctx, lang)


def _analyse(a) -> int:
    from .analysis import run_analysis
    cfg = config_mod.load(a.config)
    force = [x for x in a.force.split(",") if x]
    sm = run_analysis(cfg, progress=_show, force=force, only_until=a.until)
    print(f"Stages run: {', '.join(sm['stages_run']) or 'none'}; unchanged: {', '.join(sm['stages_skipped']) or 'none'}.")
    if not a.until:
        print(f"Results in {os.path.join(cfg.path(cfg['work_dir']), cfg['name'])} (areas.csv, pivots.csv, winter_classes.tif, analysis.gpkg layer winter_crops).")
    return 0


def _download(a) -> int:
    from .download import Downloader
    cfg = config_mod.load(a.config)
    pl = make_plan(cfg)
    print(format_plan(pl))
    if pl.n_missing == 0:
        return 0
    if not a.yes and input("Start the download? [y/N] ").strip().lower() not in ("y", "yes"):
        print("Stopped. Nothing was downloaded.")
        return 0
    st = Downloader(cfg, progress=_show).run(pl, os.path.join(cfg.path(cfg["work_dir"]), cfg["name"], "state.json"))
    print(f"Download {st['status']}: {st['done']} of {st['total']} block-windows, {st['bytes_written'] / 1e6:.0f} MB written.")
    if st["status"] != "complete":
        print("Not finished: " + ", ".join(st["not_done"]) + ". Run the same command again to continue.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
