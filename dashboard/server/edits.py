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
# what a person may enter about a contract: name in the page -> column here, longest allowed
HOLDER = {"name": ("name", 100), "farmer": ("farmer_no", 40), "number": ("contract_no", 40), "file": ("file_no", 40),
          "ifraz": ("ifraz", 40)}
EVENTS = ["عقد جديد", "تجديد", "تنازل (نقل لمتعاقد آخر)", "إفراز", "إلغاء", "تعديل آخر"]
TABLES = ("labels", "holders", "shapes", "new_contracts", "events", "visits", "log")
# one answer from the field (visits.py): what was asked about and what was seen there
VISIT = ("vid", "kind", "uid", "contract_uid", "year", "season", "reached", "cls", "crop", "irr", "note", "photo",
         "observer", "visited_at")
VISIT_SAME = ("vid", "reached", "cls", "crop", "irr", "note", "photo", "visited_at")     # the same answer again


def number_key(text):
    """Contract numbers compared without the differences typing brings."""
    return str(text or "").strip().replace(" ", "").translate(str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789"))


class Edits:
    def __init__(self, path, crops, pieces, contracts):
        """`pieces`: field id -> where it is (the keys of PLACE). `contracts`: the contract ids of the prepared data."""
        self.path, self.crops, self.pieces, self.contracts = path, list(crops), pieces, set(contracts)
        self.known = set(pieces)                  # with drawn shapes, also the pieces they made (shapes.py)
        self.source_numbers = {}                  # contract id -> official number in the contracts file (shapes.py)
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with self._db() as db:
            db.execute(f"CREATE TABLE IF NOT EXISTS labels (seq INTEGER PRIMARY KEY AUTOINCREMENT, rid TEXT UNIQUE, "
                       f"batch TEXT, uid TEXT, {', '.join(VALUES + PLACE)}, by TEXT, at TEXT, undone_at TEXT)")
            db.execute("CREATE INDEX IF NOT EXISTS labels_uid ON labels (uid)")
            db.execute("CREATE TABLE IF NOT EXISTS holders (seq INTEGER PRIMARY KEY AUTOINCREMENT, rid TEXT UNIQUE, "
                       "batch TEXT, contract_uid TEXT, name TEXT, by TEXT, at TEXT, undone_at TEXT)")
            have = {r["name"] for r in db.execute("PRAGMA table_info(holders)")}
            for column in ("farmer_no", "contract_no", "file_no", "ifraz"):       # added later: an older file gets them now
                if column not in have:
                    db.execute(f"ALTER TABLE holders ADD COLUMN {column} TEXT")
            db.execute("CREATE TABLE IF NOT EXISTS shapes (seq INTEGER PRIMARY KEY AUTOINCREMENT, batch TEXT UNIQUE, "
                       "tool TEXT, removed TEXT, added TEXT, pivot TEXT, by TEXT, at TEXT, undone_at TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS new_contracts (seq INTEGER PRIMARY KEY AUTOINCREMENT, batch TEXT "
                       "UNIQUE, uid TEXT, geom TEXT, attrs TEXT, by TEXT, at TEXT, undone_at TEXT)")
            # one row per save, whatever it wrote: the order in which undo takes them back
            db.execute("CREATE TABLE IF NOT EXISTS log (seq INTEGER PRIMARY KEY AUTOINCREMENT, batch TEXT UNIQUE, "
                       "by TEXT, undone_at TEXT)")
            have = {r["name"] for r in db.execute("PRAGMA table_info(log)")}
            for column in ("undone_by", "imported"):          # who took it back; which hand-over package brought it
                if column not in have:
                    db.execute(f"ALTER TABLE log ADD COLUMN {column} TEXT")
            db.execute("CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY AUTOINCREMENT, rid TEXT UNIQUE, "
                       "batch TEXT, contract_uid TEXT, kind TEXT, from_name TEXT, to_name TEXT, date TEXT, doc_no TEXT, "
                       "note TEXT, by TEXT, at TEXT, undone_at TEXT)")
            db.execute(f"CREATE TABLE IF NOT EXISTS visits (seq INTEGER PRIMARY KEY AUTOINCREMENT, rid TEXT UNIQUE, "
                       f"batch TEXT, {', '.join(VISIT)}, by TEXT, at TEXT, undone_at TEXT)")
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
        """contract id -> what is now entered about it (the keys of HOLDER), each "" when not entered."""
        rows = db.execute("SELECT * FROM holders WHERE undone_at IS NULL ORDER BY seq")       # the newest entry counts
        out = {r["contract_uid"]: {key: r[column] or "" for key, (column, _) in HOLDER.items()
                                   if key in ("name", "farmer", "number") or r[column]} for r in rows}
        return {uid: entry for uid, entry in out.items() if any(entry.values())}

    def _number_owner(self, db, number, but):
        """The other contract that already has this official number, or None."""
        wanted = number_key(number)
        if not wanted:
            return None
        current = dict(self.source_numbers)
        for r in db.execute("SELECT uid, attrs FROM new_contracts WHERE undone_at IS NULL"):
            current[r["uid"]] = json.loads(r["attrs"]).get("number", "")
        for uid, entry in self._holders(db).items():
            if entry["number"]:
                current[uid] = entry["number"]
        return next((uid for uid, value in current.items() if uid != but and number_key(value) == wanted), None)

    def number_owner(self, number, but=None):
        with self._db() as db:
            return self._number_owner(db, number, but)

    def events(self):
        """contract id -> its transactions, oldest date first."""
        with self._db() as db:
            rows = db.execute("SELECT * FROM events WHERE undone_at IS NULL ORDER BY date, at, seq").fetchall()
        out = {}
        for r in rows:
            out.setdefault(r["contract_uid"], []).append(
                {"kind": r["kind"], "from": r["from_name"] or "", "to": r["to_name"] or "", "date": r["date"] or "",
                 "doc": r["doc_no"] or "", "note": r["note"] or "", "by": r["by"], "at": r["at"]})
        return out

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

    def save(self, uids, change, entry, by, also=None):
        """Apply `change` (what was tapped) to the fields; `entry` is the source, confidence and date that go with it.
        What a field already had and is not part of this change stays.
        `also`: {field: change} saved with it and taken back with it (the other season of a permanent cover)."""
        if not isinstance(uids, list) or not uids or len(uids) > MAX_FIELDS or not all(isinstance(u, str) for u in uids):
            raise Refused(f"اختار من 1 إلى {MAX_FIELDS} حقل")
        uids = list(dict.fromkeys(uids))
        if any(u not in self.pieces for u in uids):
            raise Refused("أكو حقل ما موجود بالبيانات. حدّث الصفحة")
        change = self._clean(change)
        entry = self._clean(entry) if entry else {}
        if not set(entry) <= {"observed", "source", "confidence"}:
            raise Refused("طلب غير صحيح")
        also = {uid: self._clean(c) for uid, c in (also or {}).items() if uid in self.pieces and uid not in uids}
        batch, at = uuid.uuid4().hex, self._now()
        columns = ("rid", "batch", "uid") + VALUES + PLACE + ("by", "at")
        with self._db() as db:
            before = self._current(db, uids + list(also))
            rows = []
            for uid in uids + list(also):
                place = self.pieces[uid]
                old = before.get(uid, {})
                value = {k: old.get(k, "") for k in VALUES}
                value.update(entry)
                value.update(also.get(uid, change))
                if uid in also and not value["note"]:
                    value["note"] = "من تصنيف القطعة بالموسم الثاني"
                value["source"] = value["source"] or SOURCES[0]             # the weakest source unless said otherwise
                value["confidence"] = value["confidence"] or CONFIDENCE[0]
                value["observed"] = value["observed"] or place["image_end"]
                rows.append([uuid.uuid4().hex, batch, uid] + [value[k] for k in VALUES]
                            + [place[k] for k in PLACE] + [by, at])
            db.executemany(f"INSERT INTO labels ({', '.join(columns)}) VALUES ({','.join('?' * len(columns))})", rows)
            db.execute("INSERT INTO log (batch, by) VALUES (?, ?)", (batch, by))
            return self._current(db, uids + list(also))

    # ---------- what the field brought back (visits.py) ----------
    def visits(self):
        """field id or contract id -> what visitors answered about it, oldest first."""
        with self._db() as db:
            rows = db.execute("SELECT * FROM visits WHERE undone_at IS NULL ORDER BY visited_at, seq").fetchall()
        out = {}
        for r in rows:
            out.setdefault(r["uid"] if r["kind"] == "field" else r["contract_uid"], []).append(
                dict({k: r[k] or "" for k in VISIT}, by=r["by"], at=r["at"]))
        return out

    def known_visits(self):
        with self._db() as db:
            rows = db.execute(f"SELECT {', '.join(VISIT_SAME)} FROM visits WHERE undone_at IS NULL").fetchall()
        return {tuple(r[k] or "" for k in VISIT_SAME) for r in rows}

    def save_visits(self, visits, labels, by):
        """One import of field answers, taken back as one. `visits`: dicts with the keys of VISIT.
        `labels`: (uid, change, entry) for the fields whose classification the answers set."""
        batch, at = uuid.uuid4().hex, self._now()
        columns = ("rid", "batch", "uid") + VALUES + PLACE + ("by", "at")
        with self._db() as db:
            before = self._current(db, [uid for uid, _, _ in labels])
            rows = []
            for uid, change, entry in labels:
                place, old = self.pieces[uid], before.get(uid, {})
                value = {k: old.get(k, "") for k in VALUES}
                value.update(entry)
                value.update(change)
                value["observed"] = value["observed"] or place["image_end"]
                rows.append([uuid.uuid4().hex, batch, uid] + [value[k] for k in VALUES]
                            + [place[k] for k in PLACE] + [by, at])
            db.executemany(f"INSERT INTO labels ({', '.join(columns)}) VALUES ({','.join('?' * len(columns))})", rows)
            names = ("rid", "batch") + VISIT + ("by", "at")
            db.executemany(f"INSERT INTO visits ({', '.join(names)}) VALUES ({','.join('?' * len(names))})",
                           [[uuid.uuid4().hex, batch] + [v[k] for k in VISIT] + [by, at] for v in visits])
            db.execute("INSERT INTO log (batch, by) VALUES (?, ?)", (batch, by))

    def save_holder(self, contract_uid, name, by, farmer=None, number=None, file=None, ifraz=None):
        """Who holds a contract and its numbers. What is left out (None) stays as it was; "" takes it away."""
        if not isinstance(contract_uid, str) or contract_uid not in self.contracts:
            raise Refused("العقد مو موجود")
        given = {"name": name, "farmer": farmer, "number": number, "file": file, "ifraz": ifraz}
        if all(v is None for v in given.values()):
            raise Refused("طلب غير صحيح")
        for key, value in given.items():
            if value is not None and (not isinstance(value, str) or len(value.strip()) > HOLDER[key][1]):
                raise Refused("النص طويل أو غير صحيح")
        with self._db() as db:
            batch = uuid.uuid4().hex
            self._write_holder(db, batch, contract_uid, given, by, self._now())
            db.execute("INSERT INTO log (batch, by) VALUES (?, ?)", (batch, by))
            return self._holders(db)

    def _write_holder(self, db, batch, contract_uid, given, by, at):
        now = self._holders(db).get(contract_uid, {})
        entry = {k: (now.get(k, "") if v is None else v.strip()) for k, v in given.items()}
        if given.get("number") and self._number_owner(db, entry["number"], contract_uid):
            raise Refused(f"رقم العقد {entry['number']} مسجل لعقد آخر. الرقم الرسمي ما يتكرر")
        columns = ["rid", "batch", "contract_uid"] + [HOLDER[k][0] for k in entry] + ["by", "at"]
        db.execute(f"INSERT INTO holders ({', '.join(columns)}) VALUES ({','.join('?' * len(columns))})",
                   [uuid.uuid4().hex, batch, contract_uid, *entry.values(), by, at])

    def save_event(self, contract_uid, event, by):
        """One transaction on a contract. A transfer can also make the new person the contract's holder."""
        if not isinstance(contract_uid, str) or contract_uid not in self.contracts:
            raise Refused("العقد مو موجود")
        longest = {"kind": 40, "from": 100, "to": 100, "date": 10, "doc": 60, "note": 500}
        if not isinstance(event, dict) or any(not isinstance(event.get(k, ""), str) or len(event.get(k, "").strip()) > n
                                              for k, n in longest.items()):
            raise Refused("النص طويل أو غير صحيح")
        value = {k: event.get(k, "").strip() for k in longest}
        if value["kind"] not in EVENTS:
            raise Refused("نوع المعاملة مو معروف")
        try:
            day = dt.date.fromisoformat(value["date"])
        except ValueError:
            raise Refused("اكتب تاريخ المعاملة") from None
        if day > dt.date.today():
            raise Refused("تاريخ المعاملة ما يكون بالمستقبل")
        batch, at = uuid.uuid4().hex, self._now()
        with self._db() as db:
            db.execute("INSERT INTO events (rid, batch, contract_uid, kind, from_name, to_name, date, doc_no, note, by, at) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (uuid.uuid4().hex, batch, contract_uid, value["kind"], value["from"], value["to"], value["date"],
                        value["doc"], value["note"], by, at))
            if event.get("holder") is True and value["to"]:
                self._write_holder(db, batch, contract_uid, {"name": value["to"], "farmer": None, "number": None,
                                                             "file": None, "ifraz": None}, by, at)
            db.execute("INSERT INTO log (batch, by) VALUES (?, ?)", (batch, by))

    # ---------- drawn shapes (shapes.py works them out) ----------
    def save_shape(self, tool, removed, added, pivot, came_from, by, contract=None):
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
            if contract:                                   # (uid, geometry, attributes) of an added contract
                db.execute("INSERT INTO new_contracts (batch, uid, geom, attrs, by, at) VALUES (?, ?, ?, ?, ?, ?)",
                           (batch, *contract, by, at))
            db.execute("INSERT INTO log (batch, by) VALUES (?, ?)", (batch, by))

    def shape_ops(self):
        with self._db() as db:
            rows = db.execute("SELECT * FROM shapes WHERE undone_at IS NULL ORDER BY seq").fetchall()
        return [{"batch": r["batch"], "tool": r["tool"], "removed": json.loads(r["removed"]), "added": json.loads(r["added"]),
                 "pivot": json.loads(r["pivot"]) if r["pivot"] else None, "by": r["by"], "at": r["at"]} for r in rows]

    def new_contracts(self):
        with self._db() as db:
            rows = db.execute("SELECT * FROM new_contracts WHERE undone_at IS NULL ORDER BY seq").fetchall()
        return [dict(json.loads(r["attrs"]), uid=r["uid"], geom=r["geom"], batch=r["batch"], by=r["by"], at=r["at"])
                for r in rows]

    # ---------- undo ----------
    def undo(self, by, contract=None):
        """Take back this person's last save. Refused if somebody else changed the same thing after it.
        Returns (records of the fields it touched, holder names, whether shapes changed)."""
        refusal = Refused("ما ينفع التراجع: انعدل نفس الشي بعدك")
        with self._db() as db:
            if contract is None:
                last = db.execute("SELECT batch FROM log WHERE by = ? AND undone_at IS NULL AND imported IS NULL "
                                  "ORDER BY seq DESC LIMIT 1",
                                  (by,)).fetchone()
            else:                                          # taking an added contract away again, however old it is
                last = db.execute("SELECT batch FROM new_contracts WHERE uid = ? AND undone_at IS NULL", (contract,)).fetchone()
                refusal = Refused("انعدلت قطع داخل هذا العقد بعد إضافته. تراجع عنها أولاً")
            if not last:
                raise Refused("ما أكو شي تتراجع عنه" if contract is None else "هذا مو عقد مضاف")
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
            for table in TABLES:
                db.execute(f"UPDATE {table} SET undone_at = ? WHERE batch = ?", (at, batch))
            db.execute("UPDATE log SET undone_by = ? WHERE batch = ?", (by, batch))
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
