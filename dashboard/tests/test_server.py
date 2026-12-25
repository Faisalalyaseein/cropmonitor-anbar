"""The NDVI copy, the server's answers and who may reach it. Invented data and accounts only."""
import gzip
import http.client
import json
import re
import threading
from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

from conftest import CRS, X, Y
from dashboard.prepare.build import load_config, prepare
from dashboard.prepare.ndvi import make_copy
from dashboard.server.accounts import Accounts
from dashboard.server.app import Server
from dashboard.server.data import Data
from dashboard.server.edits import Edits


def write_ndvi(path):
    """A 2 km square of NDVI: green in the west, bare in the east, a corner with no data."""
    data = np.full((200, 200), 0.1, "float32")
    data[:, :100] = 0.7
    data[:40, 160:] = -9999
    with rasterio.open(path, "w", driver="GTiff", width=200, height=200, count=1, dtype="float32", nodata=-9999,
                       crs=f"EPSG:{CRS}", transform=from_origin(X, Y + 2000, 10, 10)) as dst:
        dst.write(data, 1)


def test_ndvi_copy_is_light_and_made_once(tmp_path):
    write_ndvi(tmp_path / "ndvi.tif")
    assert make_copy(str(tmp_path / "ndvi.tif"), str(tmp_path / "copy.tif")) is True
    assert make_copy(str(tmp_path / "ndvi.tif"), str(tmp_path / "copy.tif")) is False
    with rasterio.open(tmp_path / "copy.tif") as src:
        assert (src.crs.to_epsg(), src.dtypes[0], src.nodata) == (3857, "uint8", 0)
        values = set(np.unique(src.read(1)))
    assert 0 in values and max(values) <= 255 and len(values) > 2


@pytest.fixture
def served(world):
    write_ndvi(world / "results" / "Test_new" / "ndvi_peak_10m.tif")
    cfg = load_config(world / "dashboard.json")
    prepare(cfg, say=lambda *_: None)
    accounts = Accounts(str(world / "users.sqlite"))
    accounts.create("looker", PASSWORD, "viewer", must_change=False)
    data = Data(cfg)
    edits = Edits(str(world / "edits.sqlite"), cfg["crops"], data.pieces, data.contract_ids)
    server = Server(data, 0, accounts, edits)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.cookie = cookie_of(server, "looker")                 # ask() signs in as this viewer unless told otherwise
    yield server
    server.shutdown()
    server.server_close()


PASSWORD = "invented-pass-1"


def post(server, path, body, **kw):
    status, headers, raw = ask(server, path, method="POST", body=body, **kw)
    return status, headers, json.loads(raw) if headers["Content-Type"].startswith("application/json") else raw


def cookie_of(server, username, password=PASSWORD):
    status, headers, _ = post(server, "/api/login", {"username": username, "password": password}, cookie="")
    assert status == 200
    return headers["Set-Cookie"].split(";")[0]


def ask(server, path, method="GET", host=None, headers=None, body=None, cookie=None, origin=True, rawbody=None):
    port = server.server_address[1]
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)   # otherwise "identity" is sent first
    c.putheader("Host", host or f"127.0.0.1:{port}")
    sent = dict(headers or {})
    cookie = getattr(server, "cookie", "") if cookie is None else cookie
    if cookie:
        sent["Cookie"] = cookie
    payload = rawbody
    if method == "POST" and rawbody is None:
        payload = json.dumps(body or {}).encode("utf-8")
        sent.setdefault("Content-Type", "application/json")
        sent["Content-Length"] = str(len(payload))
        if origin:
            sent.setdefault("Origin", f"http://{host or f'127.0.0.1:{port}'}")
    for k, v in sent.items():
        c.putheader(k, v)
    c.endheaders(payload)
    r = c.getresponse()
    body = r.read()
    c.close()
    return r.status, dict(r.getheaders()), body


def test_listens_on_this_computer_only(served):
    assert served.server_address[0] == "127.0.0.1"


def test_page_and_data(served):
    status, headers, body = ask(served, "/")
    assert status == 200 and "الخارطة".encode() in body and "default-src 'self'" in headers["Content-Security-Policy"]
    for name in ("meta", "fields", "contracts", "nahiyas", "qadaas", "river"):
        status, headers, body = ask(served, "/api/" + name)
        assert status == 200 and json.loads(body), name
    meta = json.loads(ask(served, "/api/meta")[2])
    assert meta["sample_names"] and meta["runs"][0]["ndvi"] and meta["places"][0]["nahia_ar"] == "تجربة"
    assert [r["year"] for r in meta["runs"]] == [2026]

    fields = json.loads(ask(served, "/api/fields")[2])["features"]
    assert len(fields) == 7                                   # six polygons, one of them cut in two
    first = fields[0]
    assert {"id", "k", "in", "f", "c", "r", "irr", "ha", "n", "run", "d"} <= set(first["properties"])
    lon, lat = first["geometry"]["coordinates"][0][0]
    assert 40 < lon < 46 and 30 < lat < 36


def test_compressed_when_asked(served):
    status, headers, body = ask(served, "/api/fields", headers={"Accept-Encoding": "gzip, deflate"})
    assert status == 200 and headers["Content-Encoding"] == "gzip"
    assert gzip.decompress(body) == ask(served, "/api/fields")[2]


def test_contracts_carry_the_sample_mark(served):
    contracts = json.loads(ask(served, "/api/contracts")[2])["features"]
    assert contracts and all(f["properties"]["sample"] == 1 and "(تجريبي)" in f["properties"]["holder"] for f in contracts)
    assert {f["properties"]["st"] for f in contracts} <= {"planted", "partial", "not_planted"}


def test_ndvi_tile(served):
    lat_lng = json.loads(ask(served, "/api/meta")[2])["bounds"]
    lat, lon = (lat_lng[0][0] + lat_lng[1][0]) / 2, (lat_lng[0][1] + lat_lng[1][1]) / 2
    z = 12
    x = int((lon + 180) / 360 * 2 ** z)
    y = int((1 - np.arcsinh(np.tan(np.radians(lat))) / np.pi) / 2 * 2 ** z)
    run = json.loads(ask(served, "/api/meta")[2])["runs"][0]
    year, season = run["year"], run["season"]
    status, headers, body = ask(served, f"/tiles/ndvi/{year}/{season}/{z}/{x}/{y}.png")
    assert status == 200 and headers["Content-Type"] == "image/png" and body[:4] == b"\x89PNG"
    assert ask(served, f"/tiles/ndvi/{year}/{season}/{z}/0/0.png")[0] == 204            # nothing there
    assert ask(served, f"/tiles/ndvi/{year}/{season}/3/99999/1.png")[0] == 204           # outside the world's grid
    assert ask(served, f"/tiles/ndvi/{year - 1}/{season}/{z}/{x}/{y}.png")[0] == 204     # another year's picture is not shown
    assert json.loads(ask(served, "/api/meta")[2])["places"][0]["periods"] == [f"{year}|{season}"]


@pytest.mark.parametrize("path", ["/../dashboard.json", "/..%2fdashboard.json", "/api/../../etc/passwd", "/api/nothing",
                                  "/vendor/../../prepare/build.py", "/C:/Windows/win.ini", "/dashboard.json"])
def test_only_the_page_and_the_data_are_served(served, path):
    assert ask(served, path)[0] == 404


def test_another_site_cannot_read_and_nobody_can_write_the_data(served):
    assert ask(served, "/api/contracts", host="evil.example:80")[0] == 403
    assert ask(served, "/api/contracts", method="POST")[0] == 404
    assert ask(served, "/api/contracts", method="DELETE")[0] == 501


def test_missing_data_says_what_to_run(world):
    cfg = load_config(world / "dashboard.json")
    with pytest.raises(FileNotFoundError, match="dashboard.prepare"):
        Data(cfg)


def test_statistics_can_tie_a_piece_to_its_contract(served):
    """The statistics page filters pieces by contract status and counts pivots from their parent polygon."""
    meta = json.loads(ask(served, "/api/meta")[2])
    fields = [f["properties"] for f in json.loads(ask(served, "/api/fields")[2])["features"]]
    contracts = [f["properties"] for f in json.loads(ask(served, "/api/contracts")[2])["features"]]
    areas = {r["run"]: (r["area"], r["year"], r["season"]) for r in meta["runs"]}
    by_key = {(c["id"], c["a"], c["y"], c["s"]): c["st"] for c in contracts}
    inside = [p for p in fields if p["in"]]
    assert inside and all(by_key[(p["cu"], *areas[p["run"]])] == p["st"] for p in inside)
    assert all(not p["cu"] and p["st"] is None for p in fields if not p["in"])
    assert all(0 <= p["pin"] <= 100 and p["g"] is not None for p in fields)
    assert len({(p["run"], p["g"]) for p in fields}) == len(fields) - 1          # one polygon was cut in two


def test_new_page_files_are_served(served):
    for path in ("/stats.js", "/app.js", "/label.js", "/draw.js", "/users.js", "/app.css"):
        assert ask(served, path)[0] == 200, path


def test_the_page_scripts_do_not_reuse_a_name():
    """The scripts share one scope: a name declared twice stops the whole second file from loading."""
    web = Path(__file__).resolve().parents[1] / "web"
    order = re.findall(r'<script src="(\w+\.js)">', (web / "index.html").read_text(encoding="utf-8"))
    names = [n for f in order for n in re.findall(r"^(?:async )?(?:function|const|let|var|class) +(\w+)", (web / f).read_text(encoding="utf-8"), re.M)]
    assert len(order) >= 5 and sorted({n for n in names if names.count(n) > 1}) == []
