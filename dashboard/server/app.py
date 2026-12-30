"""The web server. It listens on this computer only. The prepared data is read-only; the writes are to the accounts
and to what people enter on the fields (edits.py).

Every request passes through `who()`, so that is the one place where the sign-in is read. What a role may do is checked
here on the server; hiding a button in the page is only for tidiness.
"""
import getpass
import gzip
import json
import os
import re
import threading
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import columns, handover, visits
from .accounts import RANK, Refused
from .edits import EVENTS
from .shapes import Shapes, follow

WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".png": "image/png", ".ttf": "font/ttf", ".svg": "image/svg+xml"}
TILE = re.compile(r"^/tiles/(ndvi|tc)/(\d{4})/(winter|summer|[me]\d\d)/(\d{1,2})/(\d{1,7})/(\d{1,7})\.png$")
POLICY = ("default-src 'self'; img-src 'self' data: https://server.arcgisonline.com https://tile.openstreetmap.org; "
          "connect-src 'self' https://nominatim.openstreetmap.org; "      # the search by place name
          "style-src 'self' 'unsafe-inline'; frame-ancestors 'self'")
JSON = "application/json; charset=utf-8"
MAX_BODY = 4096
MAX_LABEL_BODY = 256 * 1024       # a save can name thousands of fields


def cookie_name(server):
    return f"cm_session_{server.server_address[1]}"       # cookies ignore the port, so the port is in the name


def token_of(handler):
    try:
        morsel = SimpleCookie(handler.headers.get("Cookie") or "").get(cookie_name(handler.server))
    except CookieError:
        return None
    return morsel.value if morsel else None


def who(handler):
    """The signed-in user, or None. With sign-in switched off, whoever uses this computer."""
    if not handler.server.login:
        return handler.server.local_user
    return handler.server.accounts.user(token_of(handler))


def local_user():
    """Who is recorded on an entry when there is no sign-in: the Windows account. An admin, not a super admin: there
    are no accounts to manage."""
    try:
        name = getpass.getuser()
    except Exception:
        name = "local"
    return {"id": 0, "username": name, "name": name, "role": "admin", "active": True, "must_change": False, "local": True}


class Handler(BaseHTTPRequestHandler):
    server_version = "CropMonitorDashboard"
    sys_version = ""
    timeout = 30

    def log_message(self, fmt, *args):
        pass

    def _send(self, status, body=b"", kind="text/plain; charset=utf-8", cache="no-store", packed=None, cookie=None):
        headers = {"Content-Type": kind, "Cache-Control": cache, "X-Content-Type-Options": "nosniff",
                   "Referrer-Policy": "strict-origin-when-cross-origin", "Content-Security-Policy": POLICY}
        if packed is not None and "gzip" in (self.headers.get("Accept-Encoding") or ""):
            body = packed
            headers["Content-Encoding"] = "gzip"
        if cookie is not None:
            headers["Set-Cookie"] = cookie
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status, value, cookie=None):
        self._send(status, json.dumps(value, ensure_ascii=False).encode("utf-8"), JSON, cookie=cookie)

    def _our_address(self):
        # A page on another site can point its own name at 127.0.0.1 and read the answers. Only our own address is served.
        port = self.server.server_address[1]
        return (self.headers.get("Host") or "") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def _refuse_data(self, user, role="viewer"):
        """Answers and returns True when this person may not have what needs `role`."""
        if not user:
            self._json(HTTPStatus.UNAUTHORIZED, {"error": "سجل دخول"})
        elif user["must_change"]:
            self._json(HTTPStatus.FORBIDDEN, {"error": "غير كلمة السر أولاً"})
        elif RANK[user["role"]] < RANK[role]:
            self._json(HTTPStatus.FORBIDDEN, {"error": "ما عندك صلاحية"})
        else:
            return False
        return True

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self._our_address():
            return self._send(HTTPStatus.FORBIDDEN, b"forbidden")
        path = self.path.split("?")[0]
        user = who(self)
        if path.startswith("/api/"):
            return self._api(path[5:], user)
        tile = TILE.match(path)
        if tile:
            if self._refuse_data(user):
                return
            kind, year, season, z, x, y = tile.groups()
            png = self.server.data.tile(kind, int(year), season, int(z), int(x), int(y))
            if png is None:
                return self._send(HTTPStatus.NO_CONTENT, cache="private, max-age=3600")
            return self._send(HTTPStatus.OK, png, "image/png", cache="private, max-age=3600")
        if path in ("/", "/index.html", "/login.html"):
            if path == "/login.html" and self.server.login:
                pass
            else:
                path = "/index.html" if user and not user["must_change"] else "/login.html"
        return self._static(path)

    def _api(self, name, user):
        accounts = self.server.accounts
        if name == "me":
            return self._json(HTTPStatus.OK, {"user": user, "setup": self.server.login and accounts.empty()})
        if name == "users":
            if not self._refuse_data(user, "super"):
                self._json(HTTPStatus.OK, accounts.users())
            return
        if name == "handover":
            if not self._refuse_data(user, "admin"):
                body, filename = handover.pack(self.server.edits, self.server.data, user["username"])
                self.send_response(HTTPStatus.OK)
                for key, value in (("Content-Type", "application/octet-stream"), ("Content-Length", str(len(body))),
                                   ("Content-Disposition", f'attachment; filename="{filename}"'), ("Cache-Control", "no-store")):
                    self.send_header(key, value)
                self.end_headers()
                self.wfile.write(body)
            return
        if name == "columns":
            if not self._refuse_data(user, "admin"):
                try:
                    self._json(HTTPStatus.OK, columns.describe(self.server))
                except Refused as e:
                    self._json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
            return
        if name == "columns/status":
            if not self._refuse_data(user):
                self._json(HTTPStatus.OK, self.server.building)
            return
        if name == "labels":
            if not self._refuse_data(user):
                edits = self.server.edits
                labels, holders = edits.all()
                shapes = self.server.shapes
                self._json(HTTPStatus.OK, {"lists": dict(edits.lists(), pivot_sizes=shapes.sizes, events=EVENTS),
                                           "labels": labels, "holders": holders, "shapes": shapes.state(),
                                           "events": edits.events(), "visits": edits.visits()})
            return
        if name in self.server.data.json:
            if not self._refuse_data(user):
                self._send(HTTPStatus.OK, self.server.data.json[name], JSON, packed=self.server.packed[name])
            return
        return self._send(HTTPStatus.NOT_FOUND, b"not found")

    def _take_package(self):
        """A hand-over package from the page: the only request that is not JSON."""
        length = self.headers.get("Content-Length") or "0"
        if not length.isdigit() or not 0 < int(length) <= handover.MAX_BYTES:
            return self._send(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, b"too large")
        raw = self.rfile.read(int(length))
        if not self._our_address() or self.headers.get("Origin") != f"http://{self.headers.get('Host')}":
            return self._send(HTTPStatus.FORBIDDEN, b"forbidden")
        if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/octet-stream":
            return self._send(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, b"package only")
        user = who(self)
        if self._refuse_data(user, "admin"):
            return
        try:
            report = handover.take(self.server.shapes, raw, user["username"])
        except Refused as e:
            return self._json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
        edits = self.server.edits
        labels, holders = edits.all()
        return self._json(HTTPStatus.OK, {"report": report, "records": labels, "holders": holders, "events": edits.events(),
                                          "visits": edits.visits(), "shapes": self.server.shapes.state()})

    def _take_visits(self):
        """The field's answers: visits.gpkg, or the project folder zipped."""
        length = self.headers.get("Content-Length") or "0"
        if not length.isdigit() or not 0 < int(length) <= visits.MAX_BYTES:
            return self._send(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, b"too large")
        raw = self.rfile.read(int(length))
        if not self._our_address() or self.headers.get("Origin") != f"http://{self.headers.get('Host')}":
            return self._send(HTTPStatus.FORBIDDEN, b"forbidden")
        if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/octet-stream":
            return self._send(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, b"file only")
        user = who(self)
        if self._refuse_data(user, "admin"):
            return
        try:
            report = visits.take(self.server.shapes, raw, user["username"], force=self.path.endswith("?force=1"))
        except Refused as e:
            return self._json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
        edits = self.server.edits
        return self._json(HTTPStatus.OK, {"report": report, "records": edits.all()[0], "visits": edits.visits()})

    def do_POST(self):
        if self.path == "/api/handover":
            return self._take_package()
        if self.path.split("?")[0] == "/api/visit/import":
            return self._take_visits()
        length = self.headers.get("Content-Length") or "0"
        limit = MAX_LABEL_BODY if self.path in ("/api/labels", "/api/shape", "/api/contract", "/api/visit/export", "/api/columns") else MAX_BODY
        if not length.isdigit() or int(length) > limit:
            return self._send(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, b"too large")
        raw = self.rfile.read(int(length))
        # Writing is accepted only from our own page: the browser says where a request comes from in Origin.
        if not self._our_address() or self.headers.get("Origin") != f"http://{self.headers.get('Host')}":
            return self._send(HTTPStatus.FORBIDDEN, b"forbidden")
        if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
            return self._send(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, b"json only")
        try:
            body = json.loads(raw or b"{}")
            assert isinstance(body, dict)
        except (ValueError, AssertionError):
            return self._send(HTTPStatus.BAD_REQUEST, b"bad request")
        try:
            self._post(self.path.split("?")[0], body)
        except Refused as e:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(e)})

    def _post(self, path, body):
        accounts = self.server.accounts
        name, token = cookie_name(self.server), token_of(self)
        if path == "/api/login":
            new = accounts.sign_in(body.get("username"), body.get("password"))
            accounts.sign_out(token)
            return self._json(HTTPStatus.OK, {"user": accounts.user(new)},
                              cookie=f"{name}={new}; Path=/; HttpOnly; SameSite=Strict")
        if path == "/api/logout":
            accounts.sign_out(token)
            return self._json(HTTPStatus.OK, {}, cookie=f"{name}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0")
        user = who(self)
        if path == "/api/password":
            if not user:
                return self._json(HTTPStatus.UNAUTHORIZED, {"error": "سجل دخول"})
            accounts.change_password(token, body.get("old"), body.get("new"))
            return self._json(HTTPStatus.OK, {})
        if path in ("/api/users/create", "/api/users/update"):
            if self._refuse_data(user, "super"):
                return
            if path.endswith("create"):
                accounts.create(body.get("username"), body.get("password"), body.get("role"), body.get("name"),
                                by=user["username"])
            else:
                role, active, password = body.get("role"), body.get("active"), body.get("password")
                if not isinstance(body.get("id"), int) or not (role is None or isinstance(role, str)) \
                        or not (active is None or isinstance(active, bool)):
                    raise Refused("طلب غير صحيح")
                accounts.update(user, body["id"], role=role, active=active, password=password)
            return self._json(HTTPStatus.OK, accounts.users())
        if self.server.building["running"] and path not in ("/api/coords", "/api/fit"):
            raise Refused("البيانات دتتجهز من جديد، انتظر دقيقة وحدّث الصفحة")
        if path == "/api/columns":
            if self._refuse_data(user, "admin"):
                return
            columns.save(self.server, body.get("map"), user["username"])
            return self._json(HTTPStatus.OK, self.server.building)
        if path == "/api/coords":                             # nothing is saved: anyone who may look may search
            if self._refuse_data(user):
                return
            return self._json(HTTPStatus.OK, self.server.shapes.locate(body))
        if path == "/api/visit/export":
            if self._refuse_data(user, "admin"):
                return
            out, filename = visits.pack(self.server.shapes, body.get("places"), body.get("year"), body.get("season"),
                                        user["username"])
            self.send_response(HTTPStatus.OK)
            for key, value in (("Content-Type", "application/zip"), ("Content-Length", str(len(out))),
                               ("Content-Disposition", f'attachment; filename="{filename}"'), ("Cache-Control", "no-store")):
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(out)
            return
        if path in ("/api/contract", "/api/contract/remove"):
            if self._refuse_data(user, "admin"):
                return
            shapes = self.server.shapes
            if path == "/api/contract" and body.get("preview"):
                return self._json(HTTPStatus.OK, shapes.contract_preview(body))
            done = None
            if path == "/api/contract":
                done = shapes.contract_add(body, by=user["username"])
            else:
                shapes.contract_remove(body.get("contract"), by=user["username"])
            labels, holders = self.server.edits.all()
            return self._json(HTTPStatus.OK, {"done": done, "records": labels, "holders": holders, "shapes": shapes.state()})
        if path == "/api/event":
            if self._refuse_data(user, "admin"):
                return
            edits = self.server.edits
            edits.save_event(body.get("contract"), body.get("event"), by=user["username"])
            return self._json(HTTPStatus.OK, {"events": edits.events(), "holders": edits.all()[1]})
        if path in ("/api/labels", "/api/holder", "/api/undo", "/api/shape", "/api/fit"):
            if self._refuse_data(user, "admin"):
                return
            edits = self.server.edits
            if path == "/api/labels":
                uids, change = body.get("uids"), body.get("change")
                also, larger = {}, 0
                if isinstance(uids, list) and isinstance(change, dict) and all(isinstance(u, str) for u in uids):
                    with self.server.shapes.lock:
                        also, larger = follow(self.server.shapes.current, uids, change, edits.all()[0])
                records = edits.save(uids, change, body.get("entry"), by=user["username"], also=also)
                with self.server.shapes.lock:
                    self.server.shapes.export()              # the GeoPackage copy carries the labels too
                return self._json(HTTPStatus.OK, {"records": records, "followed": len(set(records) - set(uids)), "larger": larger})
            if path == "/api/holder":
                return self._json(HTTPStatus.OK, {"holders": edits.save_holder(body.get("contract"), body.get("name"), by=user["username"],
                                                                               farmer=body.get("farmer"), number=body.get("number"),
                                                                               file=body.get("file"), ifraz=body.get("ifraz"))})
            shapes = self.server.shapes
            if path == "/api/fit":                           # only a suggestion: nothing is saved
                return self._json(HTTPStatus.OK, shapes.suggest(body))
            if path == "/api/shape":
                if body.get("preview"):                      # what it would do, for the person to confirm
                    return self._json(HTTPStatus.OK, shapes.preview(body))
                done = shapes.apply(body, by=user["username"])
                return self._json(HTTPStatus.OK, {"done": done, "records": edits.all()[0], "shapes": shapes.state()})
            records, holders, was_shape = shapes.undo(by=user["username"])
            return self._json(HTTPStatus.OK, {"records": records, "holders": holders, "events": edits.events(),
                                              "visits": edits.visits(), "shapes": shapes.state() if was_shape else None})
        return self._send(HTTPStatus.NOT_FOUND, b"not found")

    def _static(self, path):
        file = os.path.realpath(os.path.join(WEB, path.lstrip("/")))
        kind = TYPES.get(os.path.splitext(file)[1].lower())
        if not kind or os.path.commonpath([file, os.path.realpath(WEB)]) != os.path.realpath(WEB) or not os.path.isfile(file):
            return self._send(HTTPStatus.NOT_FOUND, b"not found")
        with open(file, "rb") as f:
            return self._send(HTTPStatus.OK, f.read(), kind)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False       # on Windows, reuse would let a second copy take the same port silently

    def __init__(self, data, port, accounts, edits, login=True, config_path=""):
        self.config_path = config_path                        # where a change of the column mapping is saved
        self.building, self.building_lock = {"running": False, "error": ""}, threading.Lock()
        self.data = data
        self.login = login                # off only while the server listens on this computer alone (see __init__ below)
        self.local_user = local_user()
        self.accounts = accounts
        self.edits = edits
        self.shapes = Shapes(data, edits, data.pivot_sizes, data.manifest["min_field_ha"])
        self.packed = {name: gzip.compress(body, 5) for name, body in data.json.items()}
        super().__init__(("127.0.0.1", port), Handler)

    def use(self, data, edits, shapes):
        """The data was prepared again: serve it from now on."""
        packed = {name: gzip.compress(body, 5) for name, body in data.json.items()}
        self.data, self.packed, self.edits, self.shapes = data, packed, edits, shapes
