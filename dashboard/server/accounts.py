"""Accounts, passwords and sign-in sessions.

Passwords are kept only as scrypt hashes with their own salt. Accounts are never deleted, only switched off, so that
later records still point at a real person. Sessions live in memory: stopping the server signs everybody out.
"""
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager

RANK = {"viewer": 1, "admin": 2, "super": 3}
NAME = re.compile(r"[a-z0-9._-]{3,30}")
MIN_PASSWORD = 8
MAX_TRIES = 5                   # wrong passwords in a row for one name ...
LOCK_SECONDS = 5 * 60           # ... then that name waits this long
IDLE_SECONDS = 8 * 3600         # a session left unused for this long ends

WRONG = "اسم المستخدم أو كلمة السر غلط"
LOCKED = "محاولات غلط كثيرة. انتظر 5 دقائق وجرب مرة ثانية"


class Refused(Exception):
    """A request that is not accepted. The message is shown to the person."""


def _hash(password, salt):
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1, maxmem=2 ** 26)


def _check_password(password):
    if not isinstance(password, str) or not MIN_PASSWORD <= len(password) <= 200:
        raise Refused(f"كلمة السر لازم تكون {MIN_PASSWORD} أحرف على الأقل")


class Accounts:
    def __init__(self, path, clock=time.time):
        self.path = path
        self.clock = clock
        self._sessions = {}                     # token -> [user id, last used]
        self._wrong = {}                        # user name -> [wrong tries, time of the last one]
        self._lock = threading.RLock()
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with self._db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, "
                       "name TEXT NOT NULL, role TEXT NOT NULL, salt BLOB NOT NULL, hash BLOB NOT NULL, "
                       "active INTEGER NOT NULL, must_change INTEGER NOT NULL, created_at TEXT, created_by TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS log (at TEXT, who TEXT, action TEXT, target TEXT)")

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:                            # commits, or rolls back on an error
                yield db
        finally:
            db.close()

    def _now(self):
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.clock()))

    def _log(self, db, who, action, target=""):
        db.execute("INSERT INTO log VALUES (?, ?, ?, ?)", (self._now(), who, action, target))

    @staticmethod
    def _public(row):
        return {"id": row["id"], "username": row["username"], "name": row["name"], "role": row["role"],
                "active": bool(row["active"]), "must_change": bool(row["must_change"])}

    # ---------- accounts ----------
    def empty(self):
        with self._db() as db:
            return db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0

    def users(self):
        with self._db() as db:
            return [self._public(r) for r in db.execute("SELECT * FROM users ORDER BY id")]

    def find(self, username):
        with self._db() as db:
            row = db.execute("SELECT * FROM users WHERE username = ?", (str(username).strip().lower(),)).fetchone()
            return self._public(row) if row else None

    def create(self, username, password, role, name="", by="command", must_change=True):
        username = str(username or "").strip().lower()
        name = str(name or "").strip()[:60]
        if not NAME.fullmatch(username):
            raise Refused("اسم المستخدم من 3 إلى 30 حرف إنكليزي صغير أو رقم، ويجوز . و - و _")
        if role not in RANK:
            raise Refused("الدور مو معروف")
        _check_password(password)
        salt = secrets.token_bytes(16)
        try:
            with self._db() as db:
                cur = db.execute("INSERT INTO users (username, name, role, salt, hash, active, must_change, created_at, "
                                 "created_by) VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?)",
                                 (username, name or username, role, salt, _hash(password, salt), int(must_change),
                                  self._now(), by))
                self._log(db, by, "create " + role, username)
                return cur.lastrowid
        except sqlite3.IntegrityError:
            raise Refused("اسم المستخدم مستعمل") from None

    def update(self, actor, user_id, role=None, active=None, password=None):
        """A super admin changes another account. Never their own role or switch, so one super admin always remains."""
        with self._db() as db:
            row = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if not row:
                raise Refused("الحساب مو موجود")
            if row["id"] == actor["id"]:
                raise Refused("حسابك ما يتغير من هنا")
            if role is not None:
                if role not in RANK:
                    raise Refused("الدور مو معروف")
                db.execute("UPDATE users SET role = ? WHERE id = ?", (role, user_id))
                self._log(db, actor["username"], "role " + role, row["username"])
            if active is not None:
                db.execute("UPDATE users SET active = ? WHERE id = ?", (int(bool(active)), user_id))
                self._log(db, actor["username"], "switch on" if active else "switch off", row["username"])
            if password is not None:
                _check_password(password)
                salt = secrets.token_bytes(16)
                db.execute("UPDATE users SET salt = ?, hash = ?, must_change = 1 WHERE id = ?",
                           (salt, _hash(password, salt), user_id))
                self._log(db, actor["username"], "reset password", row["username"])
                self._wrong.pop(row["username"], None)
        if active is False or password is not None:
            self._drop(user_id)

    def reset_from_command(self, username, password):
        """For a forgotten password, run by whoever has this computer. Also switches the account on again."""
        user = self.find(username)
        if not user:
            raise Refused("الحساب مو موجود")
        _check_password(password)
        salt = secrets.token_bytes(16)
        with self._db() as db:
            db.execute("UPDATE users SET salt = ?, hash = ?, active = 1, must_change = 0 WHERE id = ?",
                       (salt, _hash(password, salt), user["id"]))
            self._log(db, "command", "reset password", user["username"])
        self._drop(user["id"])

    def change_password(self, token, old, new):
        """The signed-in person changes their own password. Their other sessions end."""
        user = self.user(token)
        if not user:
            raise Refused("سجل دخول مرة ثانية")
        with self._db() as db:
            row = db.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
            self._not_locked(row["username"])
            if not isinstance(old, str) or not hmac.compare_digest(_hash(old, row["salt"]), row["hash"]):
                self._miss(row["username"])
                raise Refused("كلمة السر الحالية غلط")
            _check_password(new)
            if new == old:
                raise Refused("كلمة السر الجديدة لازم تختلف عن الحالية")
            salt = secrets.token_bytes(16)
            db.execute("UPDATE users SET salt = ?, hash = ?, must_change = 0 WHERE id = ?",
                       (salt, _hash(new, salt), user["id"]))
            self._log(db, row["username"], "change own password", row["username"])
        self._drop(user["id"], keep=token)

    # ---------- signing in ----------
    def _not_locked(self, username):
        with self._lock:
            tries, last = self._wrong.get(username, (0, 0))
            if tries >= MAX_TRIES:
                if self.clock() - last < LOCK_SECONDS:
                    raise Refused(LOCKED)
                self._wrong.pop(username, None)

    def _miss(self, username):
        with self._lock:
            self._wrong[username] = [self._wrong.get(username, (0, 0))[0] + 1, self.clock()]

    def sign_in(self, username, password):
        username = str(username or "").strip().lower()[:60]
        password = password if isinstance(password, str) else ""
        self._not_locked(username)
        with self._db() as db:
            row = db.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
            # an unknown name costs the same work as a wrong password, and gets the same answer
            good = hmac.compare_digest(_hash(password, row["salt"] if row else b"0" * 16), row["hash"] if row else b"")
            if not (row and good and row["active"]):
                self._miss(username)
                self._log(db, username, "sign in refused")
                db.commit()
                raise Refused(WRONG)
            self._log(db, username, "sign in")
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._wrong.pop(username, None)
            self._sessions[token] = [row["id"], self.clock()]
        return token

    def user(self, token):
        """Who holds this session, read from the file each time so a change of role or a switch-off counts at once."""
        with self._lock:
            session = self._sessions.get(token or "")
            if not session:
                return None
            if self.clock() - session[1] > IDLE_SECONDS:
                del self._sessions[token]
                return None
            session[1] = self.clock()
            user_id = session[0]
        with self._db() as db:
            row = db.execute("SELECT * FROM users WHERE id = ? AND active = 1", (user_id,)).fetchone()
        return self._public(row) if row else None

    def sign_out(self, token):
        with self._lock:
            self._sessions.pop(token or "", None)

    def _drop(self, user_id, keep=None):
        with self._lock:
            for token in [t for t, s in self._sessions.items() if s[0] == user_id and t != keep]:
                del self._sessions[token]
