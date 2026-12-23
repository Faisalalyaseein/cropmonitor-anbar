"""What people enter on top of the detected fields: crop or class, irrigation, contract holder names, and drawn shapes.

Nothing is overwritten or deleted. Every save adds rows that share one `batch`; the current value of a field is its
newest row that has not been undone, and undo only marks a batch. The engine's results and the contracts file are
never written. Each row also keeps where the field was (centre, area, run), so that a label can be matched again if a
later engine run gives the field another id.
"""
import datetime as dt
import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager

from .accounts import Refused

CLASSES = {"ANN": "محصول موسمي", "PER": "بستان / أشجار", "REE": "قصب / بردي", "NAT": "أدغال / نبت طبيعي",
           "FAL": "بور / محروثة", "BAR": "أرض جرداء", "WAT": "ماء", "BLT": "مبانٍ", "NOT": "كشف خاطئ", "UND": "غير محدد"}
IRRIGATION = {"pivot": "محوري", "sprinkler": "مرشات", "surface": "سيحي", "drip": "تنقيط", "unknown": "غير معروف"}
SOURCES = ["تفسير خبير من الصورة", "زيارة ميدانية", "إفادة المزارع", "سجل رسمي", "صورة جوية عالية الدقة"]
CONFIDENCE = ["مرجّح", "أكيد", "غير متأكد"]
MAX_FIELDS = 5000
VALUES = ("cls", "crop", "irr", "observed", "source", "confidence", "note")
PLACE = ("run", "run_area", "year", "season", "contract_uid", "x", "y", "area_ha", "image_start", "image_end")


class Edits:
    def __init__(self, path, crops, pieces, contracts):
        """`pieces`: field id -> where it is (the keys of PLACE). `contracts`: the contract ids of the prepared data."""
        self.path, self.crops, self.pieces, self.contracts = path, list(crops), pieces, set(contracts)
        self.known = set(pieces)                  # with drawn shapes, also the pieces they made (shapes.py)
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with self._db() as db:
            db.execute(f"CREATE TABLE IF NOT EXISTS labels (seq INTEGER PRIMARY KEY AUTOINCREMENT, rid TEXT UNIQUE, "
                       f"batch TEXT, uid TEXT, {', '.join(VALUES + PLACE)}, by TEXT, at TEXT, undone_at TEXT)")
            db.execute("CREATE INDEX IF NOT EXISTS labels_uid ON labels (uid)")
            db.execute("CREATE TABLE IF NOT EXISTS holders (seq INTEGER PRIMARY KEY AUTOINCREMENT, rid TEXT UNIQUE, "
                       "batch TEXT, contract_uid TEXT, name TEXT, by TEXT, at TEXT, undone_at TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS shapes (seq INTEGER PRIMARY KEY AUTOINCREMENT, batch TEXT UNIQUE, "
                       "tool TEXT, removed TEXT, added TEXT, pivot TEXT, by TEXT, at TEXT, undone_at TEXT)")
            # one row per save, whatever it wrote: the order in which undo takes them back
            db.execute("CREATE TABLE IF NOT EXISTS log (seq INTEGER PRIMARY KEY AUTOINCREMENT, batch TEXT UNIQUE, "
                       "by TEXT, undone_at TEXT)")
            db.execute("INSERT OR IGNORE INTO log (batch, by) SELECT batch, by FROM (SELECT batch, by, at FROM labels "
                       "WHERE undone_at IS NULL UNION SELECT batch, by, at FROM holders WHERE undone_at IS NULL) ORDER BY at")

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:                            # one save is all of its rows or none
                yield db
        finally:
            db.close()

    @staticmethod
    def _now():
        return time.strftime("%Y-%m-%d %H:%M:%S")

    # ---------- reading ----------
    @staticmethod
    def _record(row):
        return dict({k: row[k] or "" for k in VALUES}, by=row["by"], at=row["at"])

    def _current(self, db, uids=None):
        where, args = "undone_at IS NULL", []
        out = {}
        if uids is None:
            rows = db.execute(f"SELECT * FROM labels WHERE {where} ORDER BY seq", args)
            return {r["uid"]: self._record(r) for r in rows}
        for i in range(0, len(uids), 500):
            part = uids[i:i + 500]
            rows = db.execute(f"SELECT * FROM labels WHERE {where} AND uid IN ({','.join('?' * len(part))}) ORDER BY seq", part)
            out.update({r["uid"]: self._record(r) for r in rows})
        return out

    def _holders(self, db):
        rows = db.execute("SELECT contract_uid, name FROM holders WHERE undone_at IS NULL ORDER BY seq")
        return {r["contract_uid"]: r["name"] for r in rows if r["name"]}

    def all(self):
        with self._db() as db:
            return self._current(db), self._holders(db)

    def orphans(self):
        """Labelled fields that the prepared data no longer has (an engine run changed them)."""
        return sum(1 for uid in self.all()[0] if uid not in self.known)

    def lists(self):
        return {"crops": self.crops, "classes": CLASSES, "irrigation": IRRIGATION, "sources": SOURCES, "confidence": CONFIDENCE}

    # ---------- writing ----------
    def _clean(self, change):
        """Only the keys a person may set, each with an allowed value."""
        if not isinstance(change, dict) or not change or not set(change) <= set(VALUES):
            raise Refused("طلب غير صحيح")
        if any(not isinstance(v, str) for v in change.values()):
            raise Refused("طلب غير صحيح")
        out = dict(change)
        if "cls" in out:
            if out["cls"] not in CLASSES:
                raise Refused("الصنف مو معروف")
            if out["cls"] == "ANN" and out.get("crop") not in self.crops:
                raise Refused("المحصول مو بالقائمة")
            if out["cls"] != "ANN":
                out["crop"] = ""
        elif "crop" in out:
            raise Refused("طلب غير صحيح")
        if out.get("irr") and out["irr"] not in IRRIGATION:
            raise Refused("نوع الري مو معروف")
        if out.get("source") and out["source"] not in SOURCES:
            raise Refused("المصدر مو معروف")
        if out.get("confidence") and out["confidence"] not in CONFIDENCE:
            raise Refused("درجة الثقة مو معروفة")
        if out.get("observed"):
            try:
                day = dt.date.fromisoformat(out["observed"])
            except ValueError:
                raise Refused("التاريخ غير صحيح") from None
            if day > dt.date.today():
                raise Refused("تاريخ المشاهدة ما يكون بالمستقبل")
        out["note"] = out.get("note", "")[:500] if "note" in out else None
        return {k: v for k, v in out.items() if v is not None}

    def save(self, uids, change, entry, by):
        """Apply `change` (what was tapped) to the fields; `entry` is the source, confidence and date that go with it.
        What a field already had and is not part of this change stays."""
        if not isinstance(uids, list) or not uids or len(uids) > MAX_FIELDS or not all(isinstance(u, str) for u in uids):
            raise Refused(f"اختار من 1 إلى {MAX_FIELDS} حقل")
        uids = list(dict.fromkeys(uids))
        if any(u not in self.pieces for u in uids):
            raise Refused("أكو حقل ما موجود بالبيانات. حدّث الصفحة")
        change = self._clean(change)
        entry = self._clean(entry) if entry else {}
        if not set(entry) <= {"observed", "source", "confidence"}:
            raise Refused("طلب غير صحيح")
        batch, at = uuid.uuid4().hex, self._now()
        columns = ("rid", "batch", "uid") + VALUES + PLACE + ("by", "at")
        with self._db() as db:
            before = self._current(db, uids)
            rows = []
            for uid in uids:
                place = self.pieces[uid]
                old = before.get(uid, {})
                value = {k: old.get(k, "") for k in VALUES}
                value.update(entry)
                value.update(change)
                value["source"] = value["source"] or SOURCES[0]             # the weakest source unless said otherwise
                value["confidence"] = value["confidence"] or CONFIDENCE[0]
                value["observed"] = value["observed"] or place["image_end"]
                rows.append([uuid.uuid4().hex, batch, uid] + [value[k] for k in VALUES]
                            + [place[k] for k in PLACE] + [by, at])
            db.executemany(f"INSERT INTO labels ({', '.join(columns)}) VALUES ({','.join('?' * len(columns))})", rows)
            db.execute("INSERT INTO log (batch, by) VALUES (?, ?)", (batch, by))
            return self._current(db, uids)

    def save_holder(self, contract_uid, name, by):
        if not isinstance(contract_uid, str) or contract_uid not in self.contracts:
            raise Refused("العقد مو موجود")
        if not isinstance(name, str) or len(name.strip()) > 100:
            raise Refused("الاسم طويل أو غير صحيح")
        with self._db() as db:
            batch = uuid.uuid4().hex
            db.execute("INSERT INTO holders (rid, batch, contract_uid, name, by, at) VALUES (?, ?, ?, ?, ?, ?)",
                       (uuid.uuid4().hex, batch, contract_uid, name.strip(), by, self._now()))
            db.execute("INSERT INTO log (batch, by) VALUES (?, ?)", (batch, by))
            return self._holders(db)

    # ---------- drawn shapes (shapes.py works them out) ----------
    def save_shape(self, tool, removed, added, pivot, came_from, by):
        """One drawing operation. A new piece keeps what was entered on the pieces it came from, when they all agree."""
        batch, at = uuid.uuid4().hex, self._now()
        columns = ("rid", "batch", "uid") + VALUES + PLACE + ("by", "at")
        with self._db() as db:
            before = self._current(db, sorted({u for sources in came_from.values() for u in sources}))
            rows = []
            for piece in added:
                old = [before.get(u) for u in came_from.get(piece["uid"], [])]
                if not old or not all(old) or len({(r["cls"], r["crop"], r["irr"]) for r in old}) > 1:
                    continue
                value = dict(old[0])
                if pivot and piece["parent_id"] == pivot["id"]:
                    value["irr"] = ""                              # it is under the drawn pivot now
                elif pivot and value["irr"] == "pivot" and piece.get("beside"):
                    value["irr"] = ""                              # the part left outside the circle is not the pivot
                rows.append([uuid.uuid4().hex, batch, piece["uid"]] + [value[k] for k in VALUES]
                            + [None] * len(PLACE) + [value["by"], value["at"]])
            db.executemany(f"INSERT INTO labels ({', '.join(columns)}) VALUES ({','.join('?' * len(columns))})", rows)
            db.execute("INSERT INTO shapes (batch, tool, removed, added, pivot, by, at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (batch, tool, json.dumps(removed), json.dumps(added, ensure_ascii=False),
                        json.dumps(pivot) if pivot else "", by, at))
            db.execute("INSERT INTO log (batch, by) VALUES (?, ?)", (batch, by))

    def shape_ops(self):
        with self._db() as db:
            rows = db.execute("SELECT * FROM shapes WHERE undone_at IS NULL ORDER BY seq").fetchall()
        return [{"batch": r["batch"], "tool": r["tool"], "removed": json.loads(r["removed"]), "added": json.loads(r["added"]),
                 "pivot": json.loads(r["pivot"]) if r["pivot"] else None, "by": r["by"], "at": r["at"]} for r in rows]

    # ---------- undo ----------
    def undo(self, by):
        """Take back this person's last save. Refused if somebody else changed the same thing after it.
        Returns (records of the fields it touched, holder names, whether shapes changed)."""
        refusal = Refused("ما ينفع التراجع: انعدل نفس الشي بعدك")
        with self._db() as db:
            last = db.execute("SELECT batch FROM log WHERE by = ? AND undone_at IS NULL ORDER BY seq DESC LIMIT 1", (by,)).fetchone()
            if not last:
                raise Refused("ما أكو شي تتراجع عنه")
            batch = last["batch"]
            for table, key in (("labels", "uid"), ("holders", "contract_uid")):
                if db.execute(f"SELECT COUNT(*) FROM {table} a JOIN {table} b ON a.{key} = b.{key} AND b.seq > a.seq "
                              "WHERE a.batch = ? AND b.undone_at IS NULL AND b.batch != ?", (batch, batch)).fetchone()[0]:
                    raise refusal
            shape = db.execute("SELECT seq, added FROM shapes WHERE batch = ?", (batch,)).fetchone()
            keys = [r[0] for r in db.execute("SELECT uid FROM labels WHERE batch = ?", (batch,))]
            if shape:
                made = {p["uid"] for p in json.loads(shape["added"])}
                later = db.execute("SELECT removed FROM shapes WHERE seq > ? AND undone_at IS NULL", (shape["seq"],)).fetchall()
                labelled = db.execute(f"SELECT COUNT(*) FROM labels WHERE undone_at IS NULL AND batch != ? "
                                      f"AND uid IN ({','.join('?' * len(made))})", (batch, *made)).fetchone()[0]
                if labelled or any(made & set(json.loads(r["removed"])) for r in later):
                    raise refusal
            at = self._now()
            for table in ("labels", "holders", "shapes", "log"):
                db.execute(f"UPDATE {table} SET undone_at = ? WHERE batch = ?", (at, batch))
            now = self._current(db, keys)
            return {k: now.get(k) for k in keys}, self._holders(db), bool(shape)

    def backup(self, folder):
        """A dated copy, made when the server starts. Old copies are kept."""
        with self._db() as db:
            if not db.execute("SELECT COUNT(*) FROM log").fetchone()[0]:
                return None
        os.makedirs(folder, exist_ok=True)
        target = os.path.join(folder, time.strftime("edits_%Y%m%d_%H%M%S.sqlite"))
        source, copy = sqlite3.connect(self.path), sqlite3.connect(target)
        try:
            source.backup(copy)
        finally:
            source.close()
            copy.close()
        return target
