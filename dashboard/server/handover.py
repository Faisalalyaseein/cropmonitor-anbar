"""Handing the entered data from one computer to another, by flash drive.

A package holds what people entered (crops, names and numbers, drawn shapes, added contracts, transactions) with who and
when. It holds no detected fields and no pictures: those come from the analysis results, which both computers need.
Taking a package in adds what this computer does not have yet. Nothing already here is replaced or deleted: when both
have an entry for the same thing, the newer one is shown and the older one stays in the file.
"""
import datetime as dt
import io
import json
import os
import re
import sqlite3
import tempfile
import zipfile

from .accounts import Refused
from .edits import TABLES

MAX_BYTES = 64 * 1024 * 1024
ENTRIES, ABOUT = "entries.sqlite", "about.json"


def pack(edits, data, by):
    """(the package as bytes, a file name for it)."""
    with tempfile.TemporaryDirectory() as folder:
        copy = os.path.join(folder, ENTRIES)
        source, target = sqlite3.connect(edits.path), sqlite3.connect(copy)
        try:
            source.backup(target)
        finally:
            source.close()
            target.close()
        made = dt.datetime.now()
        about = {"kind": "cropmonitor-handover", "version": 1, "made": made.isoformat(timespec="seconds"), "by": by,
                 "data_prepared": data.manifest["made"], "runs": [r["run"] for r in data.manifest["runs"]]}
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(copy, ENTRIES)
            z.writestr(ABOUT, json.dumps(about, ensure_ascii=False, indent=2))
    name = re.sub(r"[^A-Za-z0-9_-]+", "-", by).strip("-") or "user"
    return out.getvalue(), f"cropmonitor-entries_{made:%Y%m%d_%H%M}_{name}.zip"


def _open(raw, folder):
    """The package's two files, checked. It comes from a flash drive, so nothing in it is taken for granted."""
    bad = Refused("هذا مو ملف حزمة تسليم صحيح")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            if sorted(z.namelist()) != sorted([ENTRIES, ABOUT]) or sum(i.file_size for i in z.infolist()) > 4 * MAX_BYTES:
                raise bad
            about = json.loads(z.read(ABOUT).decode("utf-8"))
            path = os.path.join(folder, ENTRIES)
            with open(path, "wb") as f:
                f.write(z.read(ENTRIES))
        if about.get("kind") != "cropmonitor-handover":
            raise bad
        return about, path
    except (zipfile.BadZipFile, KeyError, ValueError, AttributeError):
        raise bad from None


def _columns(db, schema, table):
    return [r[1] for r in db.execute(f"PRAGMA {schema}.table_info({table})")]


def take(shapes, raw, by):
    """Adds the package's entries to this computer's file. Returns what it did, for the page."""
    edits = shapes.edits
    with tempfile.TemporaryDirectory() as folder, shapes.lock:
        about, path = _open(raw, folder)
        label = f"{str(about.get('by', ''))[:40]} {str(about.get('made', ''))[:19]}".strip() or "حزمة"
        keep = os.path.join(os.path.dirname(os.path.abspath(edits.path)), "backups")
        os.makedirs(keep, exist_ok=True)
        before = os.path.join(keep, f"edits_before_import_{dt.datetime.now():%Y%m%d_%H%M%S_%f}.sqlite")
        _copy(edits.path, before)
        db = sqlite3.connect(edits.path, timeout=10)
        try:
            db.execute("ATTACH DATABASE ? AS incoming", (path,))
            new, undone = _merge(db, label)
            db.commit()
        except sqlite3.DatabaseError:
            db.rollback()
            raise Refused("الحزمة تالفة أو من نسخة ما تتوافق") from None
        finally:
            db.close()
        try:
            shapes.refresh()
        except Exception:                     # an entry that cannot be replayed: put the file back as it was
            _copy(before, edits.path)
            shapes.refresh()
            raise Refused("بالحزمة رسم أو عقد تالف، فما انضاف منها شي") from None
        shapes.export()
    missing = sorted(set(about.get("runs") or []) - {r["run"] for r in shapes.data.manifest["runs"]})
    return {"from": label, "added": new, "undone": undone, "orphaned": shapes.orphaned, "unmatched": edits.orphans(),
            "missing_runs": [str(r)[:80] for r in missing][:10]}


def _copy(source, target):
    a, b = sqlite3.connect(source), sqlite3.connect(target)
    try:
        a.backup(b)
    finally:
        a.close()
        b.close()


def _merge(db, label):
    """Rows of the saves this file does not have, in the order they were made there. Returns (saves added, undos taken)."""
    mine = {r[0] for r in db.execute("SELECT batch FROM main.log")}
    theirs_log = _columns(db, "incoming", "log")
    wanted = "batch, by, undone_at" + (", undone_by" if "undone_by" in theirs_log else ", NULL")
    log = db.execute(f"SELECT {wanted} FROM incoming.log ORDER BY seq").fetchall()
    shared = {}                                # table -> columns both files have, without the local row number
    for table in TABLES[:-1]:
        there = set(_columns(db, "incoming", table))
        shared[table] = [c for c in _columns(db, "main", table) if c != "seq" and c in there]
    new = undone = 0
    for batch, by, undone_at, undone_by in log:
        if not isinstance(batch, str) or not re.fullmatch(r"[0-9a-f]{32}", batch):
            continue
        if batch in mine:
            if undone_at and db.execute("SELECT 1 FROM main.log WHERE batch = ? AND undone_at IS NULL", (batch,)).fetchone():
                for table in TABLES:
                    db.execute(f"UPDATE main.{table} SET undone_at = ? WHERE batch = ?", (undone_at, batch))
                db.execute("UPDATE main.log SET undone_by = ? WHERE batch = ?", (undone_by, batch))
                undone += 1
            continue
        for table, columns in shared.items():
            if columns:
                names = ", ".join(columns)
                db.execute(f"INSERT OR IGNORE INTO main.{table} ({names}) SELECT {names} FROM incoming.{table} "
                           f"WHERE batch = ? ORDER BY seq", (batch,))
        db.execute("INSERT INTO main.log (batch, by, undone_at, undone_by, imported) VALUES (?, ?, ?, ?, ?)",
                   (batch, by, undone_at, undone_by, label))
        new += 1
    if new:
        for table in shared:
            _by_time(db, table)
    return new, undone


def _by_time(db, table):
    """Row numbers put back in the order the entries were made, so that the newer of two entries is the one shown
    whichever computer it came from. Only an import does this; on one computer the numbers already are in that order."""
    order = [r[0] for r in db.execute(f"SELECT seq FROM main.{table} ORDER BY at, seq")]
    db.execute(f"UPDATE main.{table} SET seq = -seq")
    db.executemany(f"UPDATE main.{table} SET seq = ? WHERE seq = ?", [(i, -old) for i, old in enumerate(order, 1)])
