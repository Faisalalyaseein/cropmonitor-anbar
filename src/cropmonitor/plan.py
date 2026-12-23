"""The plan: what this run needs, what is already on this computer, what is missing. Never downloads anything."""
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from . import aoi as aoi_mod
from .cache import Manifest, SATISFIES, SIZE_REFERENCE
from .grid import block_id, blocks_for


@dataclass
class WindowPlan:
    id: str
    start: str
    end: str
    cached: List[str] = field(default_factory=list)
    missing: List[str] = field(default_factory=list)
    sources: Dict[str, str] = field(default_factory=dict)      # block -> file path of the cached item
    level: str = "basic"
    mean_mb: float = 0.0              # measured size of one block of this level (0 = unknown)


@dataclass
class Plan:
    name: str
    aoi_name: str
    aoi_area_ha: float
    crs: int
    indices: str
    block_m: int
    blocks: List[str]
    windows: List[WindowPlan]
    mean_mb_per_block: float = 0.0    # kept for the run's main level; the estimate itself uses each window's own level
    n_extra_missing: int = 0          # blocks that still lack the extra-index composite (download.extra_indices; counted only when it is not empty)
    extra_names: List[str] = field(default_factory=list)
    n_truecolor_missing: int = 0      # blocks that still lack the true-colour image (only counted when download.truecolor is on)
    offline: bool = False             # download.offline: nothing is downloaded, only blocks already on this computer are analysed
    skipped: List[str] = field(default_factory=list)      # offline only: blocks of the area that are not on this computer (left out of the analysis)
    max_dates: int = 8                # clearest days read per block (download.max_dates), needed for the estimate
    smart: Optional[dict] = None      # smart block skipping (config smart_skip): what was protected, scanned, skipped and why; None when the option is off

    @property
    def n_missing(self) -> int:
        return sum(len(w.missing) for w in self.windows)

    @property
    def est_missing_mb(self):
        """Download size is only estimated when the cache has examples of the product; otherwise None (unknown, not guessed)."""
        if any(w.missing and not w.mean_mb for w in self.windows):
            return None
        return sum(len(w.missing) * w.mean_mb for w in self.windows)


def tc_path(cache_dir: str, w: dict, bid: str) -> str:
    import os
    return os.path.join(cache_dir, "composites", f"{w['start']}_{w['end']}", f"{bid}_tc.tif")


def main_window(cfg) -> dict:
    mw = (cfg["analysis"] or {}).get("main_window")
    return next((w for w in cfg.windows if w["id"] == mw), cfg.windows[0])


def make_plan(cfg, fresh: bool = False) -> Plan:
    """fresh=True works the smart-skip decisions out again from the files on this computer; otherwise a run that already started keeps the blocks it chose
    (smart_skip.json in its folder), so its analysis, report and update always see the same blocks."""
    area = aoi_mod.load_aoi(cfg)
    bl = blocks_for(area.geometry, cfg["block_m"])
    ids = [block_id(b, cfg["block_m"]) for b in bl]
    man = Manifest(cfg.path(cfg["cache_dir"]))
    smart = None
    ss = cfg["smart_skip"]
    if ss["mode"] != "off" and not cfg["download"].get("offline"):         # offline already uses only what is here
        from . import prescan
        w0 = main_window(cfg)
        fz = None if fresh or ss["mode"] != "on" else prescan.load_frozen(cfg, w0)
        if fz:
            dec = {b: {"action": "skip" if b in fz["skipped"] else "keep", "reason": fz["skipped"].get(b) or fz["kept"].get(b, "kept"), "scan": ({"status": "ok", **fz["scans"][b]} if b in fz.get("scans", {}) else None)} for b in ids}
        else:
            dec = prescan.classify(cfg, ids, w0, man)
        smart = dict(prescan.summary(dec, ss["mode"]), decisions=dec, farms_only=bool(ss.get("farms_only")))
        if ss["mode"] == "on":
            ids = [b for b in ids if dec[b]["action"] != "skip"]
            if not ids:
                raise ValueError("No block of this area touches the farm layer, so nothing is left to analyse. Choose another farm layer or turn the option off." if ss.get("farms_only")
                                 else "Every block of this area looks empty in these dates, so nothing is left to analyse. Use the 'show only' mode to see the list, or turn the option off.")
    def mb_for(level):
        for prod in SIZE_REFERENCE[level]:          # the product that matches the level best (basic: ndvi_peak first), not a mixture
            st = man.stats(prod)
            if st["n"]:
                return st["mean_bytes"] / 1e6
        return 0.0
    wps = []
    for w in cfg.windows:
        lvl = cfg.level(w)
        wp = WindowPlan(w["id"], w["start"], w["end"], level=lvl, mean_mb=mb_for(lvl))
        for bid in ids:
            it = man.find(bid, w["start"], w["end"], lvl)
            if it:
                wp.cached.append(bid); wp.sources[bid] = it["path"]
            else:
                wp.missing.append(bid)
        wps.append(wp)
    skipped = []
    offline = bool(cfg["download"].get("offline"))
    if offline:           # use only what is already here: keep the blocks that have every window, set the others aside
        import os
        anc = lambda b: all(os.path.exists(os.path.join(man.dir, "ancillary", k, f"{b}.tif")) for k in ("wet20", "dem20"))     # water and DEM tiles are fetched online when missing, so offline needs them too
        have = [b for b in ids if all(b in wp.cached for wp in wps) and anc(b)]
        skipped = [b for b in ids if b not in have]
        if not have:
            raise ValueError("Nothing for this area and these dates is on this computer, so there is nothing to analyse without downloading. Turn off 'use only what is on this computer' to download it.")
        for wp in wps:
            wp.cached = [b for b in wp.cached if b in have]
            wp.missing = []
            wp.sources = {b: s for b, s in wp.sources.items() if b in have}
        ids = have
    p = Plan(cfg["name"], area.name, area.area_ha, cfg["crs"], cfg["indices"], cfg["block_m"], ids, wps, mb_for(cfg["indices"]))
    p.offline, p.skipped, p.max_dates = offline, skipped, int(cfg["download"]["max_dates"])
    p.smart = smart
    if cfg["download"].get("truecolor") and not offline:
        import os
        mw = main_window(cfg)
        p.n_truecolor_missing = sum(1 for b in ids if not os.path.exists(tc_path(man.dir, mw, b)))
    xn = sorted(cfg["extra_indices"])
    if xn and not offline:
        mw = main_window(cfg)
        p.extra_names = xn
        p.n_extra_missing = sum(1 for b in ids if not man.find_extra(b, mw["start"], mw["end"], xn))
    return p


# Typical figures measured on real downloads (Al-Garma, Dec 2026). They are approximate: the real size depends on cloud, on how many
# Sentinel-2 tiles overlap the block (2 to 5 pieces per day) and on how much of each picture is usable.
TYPICAL = {"basic": {"comp_mb": 28, "date_mb": 10, "dl_min": (0.7, 1.8)},      # dl_min: minutes per block for 3 days / for 8 days
           "full": {"comp_mb": 96, "date_mb": 60, "dl_min": (1.3, 3.2)}}
# Extra indices, measured once (one 20 km block, one day, 7 indices, 10 Dec 2026): about 7 MB per index per day in the single-image file and 13 MB per index in the
# composite; the whole extras step took roughly a minute. The minutes are a guess scaled from that one run.
EXTRA_MB_PER_INDEX_COMP, EXTRA_MB_PER_INDEX_DATE = 13.4, 7.2
EXTRA_MIN_BASE, EXTRA_MIN_PER_INDEX = 0.3, 0.1
TC_MB, TC_MIN = 9, 0.5          # one true-colour image per block
ANALYSIS_MIN = 0.7              # analysis minutes per block


def estimate(p: Plan) -> dict:
    """Rough size, number of images and time of what is still missing. Always a range, never a measured promise."""
    import datetime as dt
    img_lo = img_hi = 0
    mb = 0.0
    minutes = 0.0
    for w in p.windows:
        nm = len(w.missing)
        if not nm:
            continue
        days = (dt.date.fromisoformat(w.end) - dt.date.fromisoformat(w.start)).days + 1
        nd = max(1, min(p.max_dates, -(-days * 2 // 5)))             # Sentinel-2 passes about every 2.5 days over Anbar
        T = TYPICAL[w.level]
        img_lo += nm * nd * 2; img_hi += nm * nd * 5
        mb += nm * (T["comp_mb"] + nd * T["date_mb"])
        minutes += nm * T["dl_min"][0 if p.max_dates <= 3 else 1]
    if p.n_extra_missing:                  # one more read of the scenes the main window used, with the bands the chosen indices need
        mw = next((w for w in p.windows), None)
        days = (dt.date.fromisoformat(mw.end) - dt.date.fromisoformat(mw.start)).days + 1 if mw else 30
        nd = max(1, min(p.max_dates, -(-days * 2 // 5)))
        k = len(p.extra_names)
        mb += p.n_extra_missing * k * (EXTRA_MB_PER_INDEX_COMP + nd * EXTRA_MB_PER_INDEX_DATE)
        minutes += p.n_extra_missing * (EXTRA_MIN_BASE + EXTRA_MIN_PER_INDEX * k) * nd
    mb += p.n_truecolor_missing * TC_MB
    minutes += p.n_truecolor_missing * TC_MIN + len(p.blocks) * ANALYSIS_MIN
    return {"images": [img_lo, img_hi], "mb": [round(mb * 0.6), round(mb * 1.4)], "minutes": max(2, round(minutes)), "approximate": True}


def format_plan(p: Plan) -> str:
    L = [f"Run: {p.name}", f"Area: {p.aoi_name} ({p.aoi_area_ha:,.0f} ha), CRS EPSG:{p.crs}",
         f"Blocks of {p.block_m // 1000} km: {len(p.blocks)}   indices: {p.indices}", ""]
    for w in p.windows:
        done = len(w.cached)
        L.append(f"Window {w.id} ({w.start} to {w.end}, {w.level}): {done} of {len(p.blocks)} blocks already on this computer, {len(w.missing)} missing")
        if w.missing:
            L.append("  missing: " + ", ".join(w.missing))
    if p.n_extra_missing:
        L.append(f"Extra indices ({', '.join(p.extra_names)}): {p.n_extra_missing} of {len(p.blocks)} blocks still to build.")
    if p.smart:
        sm = p.smart
        L.append(f"Smart skipping ({sm['mode']}): {sm['n_protected']} block(s) protected (river, farms, contracts, your areas or already here), {sm['n_scan_kept']} kept after the scan, "
                 f"{sm['n_skipped']} {'skipped' if sm['mode'] == 'on' else 'would be skipped'}, {sm['n_to_scan']} still to scan (about {max(1, round(sm['n_to_scan'] * 0.25))} minutes).")
        for x in sm["skipped"]:
            L.append(f"  {'skipped' if sm['mode'] == 'on' else 'would skip'} {x['block']}: {x['reason']}" + (f" (compact green cells {x['c22'].get('0.3')} at NDVI 0.3)" if x.get("c22") else ""))
    L.append("")
    if p.offline:
        L.append(f"Offline: only what is on this computer is used: {len(p.blocks)} block(s) analysed, {len(p.skipped)} left out"
                 + (f" ({', '.join(p.skipped)})" if p.skipped else "") + ". Nothing is downloaded.")
    elif p.n_missing == 0 and not p.n_extra_missing:
        L.append("Nothing to download. The analysis can start now.")
    else:
        e = estimate(p)
        L.append(f"To download: {p.n_missing} block-window(s). Roughly {e['images'][0]} to {e['images'][1]} images, {e['mb'][0]:,} to {e['mb'][1]:,} MB on disk, about {e['minutes']} minutes in total. These are rough estimates.")
    return "\n".join(L)


def plan_dict(p: Plan) -> dict:
    """A plain summary for programs (the QGIS plugin): counts, missing blocks, and the size only when it was measured."""
    return {"name": p.name, "aoi_name": p.aoi_name, "aoi_area_ha": round(p.aoi_area_ha, 1), "n_blocks": len(p.blocks), "n_missing": p.n_missing, "n_truecolor_missing": p.n_truecolor_missing, "n_extra_missing": p.n_extra_missing, "extra_indices": p.extra_names, "offline": p.offline, "n_skipped": len(p.skipped), "skipped": p.skipped,
            "est_missing_mb": None if p.est_missing_mb is None else round(p.est_missing_mb), "estimate": estimate(p),
            "smart": None if not p.smart else {k: v for k, v in p.smart.items() if k not in ("decisions", "kept")},
            "windows": [{"id": w.id, "start": w.start, "end": w.end, "level": w.level, "cached": len(w.cached), "missing": len(w.missing)} for w in p.windows]}


def availability(cfg, source=None) -> dict:
    """What the Sentinel-2 catalogue (Planetary Computer) holds for this area and these dates. Asks the catalogue only (a few KB), downloads no imagery.
    `source` is for tests (any object with .search(bbox4326, start, end))."""
    import datetime as dt
    from .download import _bbox4326
    area = aoi_mod.load_aoi(cfg)
    bbox = _bbox4326(area.geometry.bounds, cfg["crs"])
    if source is None:
        from .s2 import PlanetaryComputer
        source = PlanetaryComputer(cfg["crs"])
    today = dt.date.today().isoformat()
    out = []
    for w in cfg.windows:
        end = min(w["end"], today)
        items = source.search(bbox, w["start"], end, 100.0) if w["start"] <= end else []
        by = {}
        for it in items:
            by.setdefault(it.date, []).append(it.cloud)
        days = sorted(by)
        clear = [d for d in days if sum(by[d]) / len(by[d]) < 20]
        out.append({"id": w["id"], "start": w["start"], "end": end, "requested_end": w["end"], "n_images": len(items), "n_days": len(days),
                    "n_clear_days": len(clear), "first": days[0] if days else None, "last": days[-1] if days else None,
                    "min_cloud": round(min(sum(v) / len(v) for v in by.values()), 1) if by else None})
    return {"windows": out, "today": today}
