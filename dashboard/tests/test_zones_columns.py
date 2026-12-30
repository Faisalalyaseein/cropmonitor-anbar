"""The layers a person links besides the contracts, their own fields, and changing the mapping from the page. Invented data."""
import json
import threading
import time

import geopandas as gpd
import pyogrio

from conftest import CRS, sq
from dashboard import export
from dashboard.prepare import fields, zones
from dashboard.prepare.build import load_config, prepare
from dashboard.server.accounts import Accounts
from dashboard.server.app import Server
from dashboard.server.data import Data
from dashboard.server.edits import Edits
from test_server import PASSWORD, ask, cookie_of, post


def link(world, mapping=None, layers=True):
    """Adds two irrigation projects (west and east of x = 500) and, optionally, a mapping to the settings."""
    gpd.GeoDataFrame({"اسم": ["الغربي", "الشرقي"], "رمز": [11, 12]},
                     geometry=[sq(-500, -500, 500, 2500), sq(500, -500, 2500, 2500)], crs=CRS
                     ).to_file(world / "projects.gpkg", layer="projects")
    cfg = json.loads((world / "dashboard.json").read_text(encoding="utf-8"))
    cfg["contracts"]["map"] = mapping or {}
    if layers:
        cfg["zones"] = {"project": {"path": str(world / "projects.gpkg"), "layer": "projects", "name": "اسم", "id": "رمز"},
                        "sector": {"path": str(world / "gone.gpkg"), "layer": "x", "name": "n"}}
    (world / "dashboard.json").write_text(json.dumps(cfg), encoding="utf-8")
    return load_config(world / "dashboard.json")


def test_own_fields_get_stable_keys():
    mapping = {"x:ب": "B", "holder": "h", "x:أ": "A", "x:  ": "C", "x:د": fields.NONE}
    assert fields.extras(mapping) == [("x1", "أ", "A"), ("x2", "ب", "B")]


def test_zones_and_own_fields_reach_the_data_and_the_export(world):
    cfg = link(world, {"official_id": "parcel_no", "x:المالك": "owner"})
    said = []
    m = prepare(cfg, say=said.append)
    assert m["zones_loaded"] == ["project"] and m["contract_extra"] == [{"key": "x1", "label": "المالك"}]
    assert any("sector layer" in line for line in said)                  # the missing file is reported, not fatal
    data = Data(cfg)
    meta = json.loads(data.json["meta"])
    assert meta["zones"] == {"project": ["الشرقي", "الغربي"]} and meta["extra"][0]["label"] == "المالك"
    assert len(json.loads(data.json["zones"])["features"]) == 2
    contracts = {f["properties"]["id"]: f["properties"] for f in json.loads(data.json["contracts"])["features"]}
    assert contracts["a"]["oid"] == "1" and contracts["a"]["x1"] == "اسم حقيقي" and contracts["a"]["zp"] == "الغربي"
    assert contracts["c"]["zp"] == "الشرقي"
    pieces = [f["properties"] for f in json.loads(data.json["fields"])["features"]]
    assert {p["zp"] for p in pieces} == {"الغربي", "الشرقي"}
    out = str(world / "out.gpkg")
    export.export(cfg, out, edits_db=str(world / "e.sqlite"), say=lambda *_: None)
    C = pyogrio.read_dataframe(out, layer="contracts", read_geometry=False)
    assert list(C.columns)[:2] == ["contract_uid", "official_id"] and "المالك" in C.columns and "x1" not in C.columns
    F = pyogrio.read_dataframe(out, layer="fields", read_geometry=False)
    assert set(F.irrigation_project) == {"الغربي", "الشرقي"}
    assert "zone_project" in pyogrio.read_dataframe(out, layer="contract_seasons", read_geometry=False).columns


def test_a_place_outside_every_zone_has_none():
    Z = {"project": gpd.GeoDataFrame({"name": ["p"], "code": ["1"]}, geometry=[sq(0, 0, 100, 100)], crs=CRS)}
    F = zones.assign(gpd.GeoDataFrame(geometry=[sq(10, 10, 20, 20), sq(500, 500, 600, 600)], crs=CRS), Z)
    assert list(F.zone_project) == ["p", ""] and list(F.zone_project_id) == ["1", ""] and list(F.zone_sector) == ["", ""]


def test_the_mapping_is_changed_from_the_page(world):
    cfg = link(world, layers=False)
    prepare(cfg, say=lambda *_: None)
    accounts = Accounts(str(world / "users.sqlite"))
    for name, role in (("looker", "viewer"), ("boss", "admin")):
        accounts.create(name, PASSWORD, role, must_change=False)
    data = Data(cfg)
    edits = Edits(str(world / "edits.sqlite"), cfg["crops"], data.pieces, data.contract_ids)
    server = Server(data, 0, accounts, edits, config_path=str(world / "dashboard.json"))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        server.cookie = cookie_of(server, "looker")
        assert ask(server, "/api/columns")[0] == 403
        server.cookie = cookie_of(server, "boss")
        status, _, raw = ask(server, "/api/columns")
        shown = json.loads(raw)
        assert status == 200 and shown["count"] == 3 and "owner" in shown["columns"]
        assert post(server, "/api/columns", {"map": {"holder": "no such column"}})[0] == 400
        assert post(server, "/api/columns", {"map": {"nonsense": "owner"}})[0] == 400
        assert post(server, "/api/columns", {"map": {"holder": "owner", "x:رمز": "parcel_no"}})[0] == 200
        for _ in range(240):
            if not server.building["running"]:
                break
            time.sleep(0.5)
        assert server.building == {"running": False, "error": ""}
        rows = json.loads(ask(server, "/api/contracts")[2])["features"]
        a = next(f["properties"] for f in rows if f["properties"]["id"] == "a")
        assert a["holder"] == "اسم حقيقي" and a["x1"] == "1"
        assert json.loads((world / "contracts.columns.json").read_text(encoding="utf-8"))["map"]["holder"] == "owner"
    finally:
        server.shutdown()
        server.server_close()


def test_the_season_path_of_a_contract():
    import pandas as pd

    from dashboard.prepare.season_path import add, season_path
    assert season_path("emerged", "not_yet", "partial") == "early_kept"
    assert season_path("not_yet", "emerged", "not_planted") == "lost"
    assert season_path("not_yet", "emerged", "planted") == "late_kept"
    assert season_path("not_yet", "not_yet", "planted") == "april_only"
    assert season_path("not_yet", "not_yet", "not_planted") == "nothing"
    assert season_path("green_before", "not_yet", "planted") == "green_before"
    assert season_path("outside_run", "emerged", "planted") == "not_observed"
    rows = [("a", 2026, "e12", "emerged"), ("a", 2027, "e02", "not_yet"), ("a", 2027, "winter", "planted"),
            ("b", 2027, "winter", "planted"), ("b", 2027, "e02", "emerged"), ("a", 2026, "winter", "planted")]
    S = add(pd.DataFrame(rows, columns=["contract_uid", "year", "season", "status"]).assign(area_in_run_ha=1.0))
    of = S.set_index(["contract_uid", "year", "season"])
    assert of.season_path["a", 2027, "winter"] == "early_kept"
    assert of.season_path["b", 2027, "winter"] == "" and of.path_missing["b", 2027, "winter"] == "e12"
    assert of.season_path["a", 2026, "winter"] == "" and of.path_missing["a", 2026, "winter"] == ""    # no early analysis
    assert (S[S.season != "winter"].season_path == "").all()
