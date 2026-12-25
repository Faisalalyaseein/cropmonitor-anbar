"""Before a run: what would make it stop half way or leave part of the area out. After a run: what was not seen.
No QGIS here: the panel shows the answers, and the tests call these directly."""
import datetime as dt
import os
import sqlite3

SEEN_PCT = 80          # a farm with less of it seen in the images cannot be trusted as "not planted" (as the dashboard)
LATE_DAYS = 15         # the newest image this much before the end date: the end of the window is not covered
SPARE_MB = 2000        # free disk to keep beside the download


def free_mb(folder):
    """Free megabytes on the drive of `folder` (or of its nearest existing parent). None if it cannot be told."""
    import shutil
    while folder and not os.path.isdir(folder):
        up = os.path.dirname(folder)
        folder = "" if up == folder else up
    try:
        return shutil.disk_usage(folder).free / 1e6 if folder else None
    except OSError:
        return None


def checks(spec, plan, availability, disk_mb):
    """[(level, text key, values)] with level "block" (the run cannot work), "warn" (ask first) or "note".
    `plan` is the plan command's answer, `availability` the catalogue's (None if it could not be asked)."""
    out = []
    offline = bool(plan.get("offline"))
    missing = plan.get("n_missing", 0)
    if offline:
        have, skipped = plan.get("n_blocks", 0), plan.get("n_skipped", 0)
        if not have:
            out.append(("block", "pf_offline_nothing", {}))
        elif skipped:
            out.append(("warn", "pf_offline_part", {"n": skipped, "of": have + skipped}))
    elif availability is None:
        out.append(("block", "pf_no_net", {"n": missing}) if missing else ("note", "pf_net_cached", {}))
    else:
        for w in availability.get("windows", []):
            if not w.get("n_images"):
                out.append(("block" if missing else "warn", "pf_no_images", {"a": w["start"], "b": w.get("requested_end", w["end"])}))
                continue
            if w.get("requested_end", w["end"]) > w["end"]:
                out.append(("warn", "pf_future", {"b": w["requested_end"], "d": w["end"]}))
            elif w.get("last") and (dt.date.fromisoformat(w["end"]) - dt.date.fromisoformat(w["last"])).days > LATE_DAYS:
                out.append(("warn", "pf_last", {"last": w["last"], "b": w["end"]}))
            if w.get("n_images") and not w.get("n_clear_days"):
                out.append(("warn", "pf_cloudy", {"a": w["start"], "b": w["end"]}))
    if spec.get("smart") == "on":
        out.append(("warn", "pf_scan_farms" if spec.get("has_farms") else "pf_scan", {}))
    if not spec.get("has_farms"):
        out.append(("note", "pf_no_farms", {}))
    if spec.get("smart") == "farms":
        out.append(("note", "pf_farms_only", {}))
    need = ((plan.get("estimate") or {}).get("mb") or [0, 0])[1]
    if disk_mb is not None:
        if disk_mb < need + 200:
            out.append(("block", "pf_disk", {"free": round(disk_mb), "need": round(need)}))
        elif disk_mb < need + SPARE_MB:
            out.append(("warn", "pf_disk_low", {"free": round(disk_mb), "need": round(need)}))
    return out


def coverage(run_dir):
    """How much of the farm layer the run actually saw: {"farms": n, "unseen": n, "unseen_idle": n}, or None."""
    path = os.path.join(run_dir, "analysis.gpkg")
    if not os.path.isfile(path):
        return None
    db = None
    try:
        db = sqlite3.connect(path)
        total, unseen, idle = db.execute(
            "SELECT COUNT(*), SUM(COALESCE(observed_pct, 0) < ?), SUM(COALESCE(observed_pct, 0) < ? AND COALESCE(planted, 0) = 0) "
            "FROM farms", (SEEN_PCT, SEEN_PCT)).fetchone()
    except sqlite3.Error:
        return None                                    # a run without a farm layer
    finally:
        if db is not None:
            db.close()
    return {"farms": total, "unseen": unseen or 0, "unseen_idle": idle or 0} if total else None
