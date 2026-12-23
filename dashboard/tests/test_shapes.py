"""Slice 5: a pivot circle, a cut and a merge. Invented data only."""
import json

import geopandas as gpd
import pyogrio
import pytest
from shapely.geometry import Point

from conftest import CRS, X, Y
from dashboard.server.shapes import Shapes
from test_accounts import people  # noqa: F401  (a server with a viewer, an admin and a super admin)
from test_edits import editor, entered, label  # noqa: F401
from test_server import ask, cookie_of, post, served  # noqa: F401

SEASON = {"year": 2026, "season": "winter"}


def at(x, y):
    """A point of the invented world (metres) as the page sends it: [lat, lng]."""
    p = gpd.GeoSeries([Point(X + x, Y + y)], crs=CRS).to_crs(4326).iloc[0]
    return [p.y, p.x]


def shape(server, body, **kw):
    return post(server, "/api/shape", dict(SEASON, **body), **kw)


def pieces(server):
    """What the page would show now: id -> properties."""
    base = {f["properties"]["id"]: f["properties"] for f in json.loads(ask(server, "/api/fields")[2])["features"]}
    state = entered(server)["shapes"]
    for uid in state["removed"]:
        del base[uid]
    base.update({f["properties"]["id"]: f["properties"] for f in state["added"]["features"]})
    return base


def planted(server, contract=None):
    return sum(p["ha"] for p in pieces(server).values() if p["k"] <= 3 and (contract is None or p["cu"] == contract))


def find(server, ha, contract):
    return next(uid for uid, p in pieces(server).items() if abs(p["ha"] - ha) < .01 and p["cu"] == contract)


def test_a_circle_makes_one_round_field(editor):
    a = find(editor, 12, "a")
    status, _, answer = shape(editor, {"tool": "circle", "size": 50, "centre": at(200, 150)})
    assert status == 200 and answer["done"]["removed"] == 1
    now = pieces(editor)
    assert a not in now
    pivot = [p for p in now.values() if p.get("pv") == 50]
    assert len(pivot) == 1 and (pivot[0]["k"], pivot[0]["irr"], pivot[0]["cu"], pivot[0]["st"]) == (1, "pivot", "a", "planted")
    assert pivot[0]["ha"] == pytest.approx(12.5, abs=.05)                   # exactly the standard size: 50 dunum
    assert 10 < pivot[0]["green"] < 12                                      # what was detected inside it
    assert any(p["cu"] == "a" and p["k"] == 3 and p["ha"] < 2 for p in now.values())      # the corners stay a field
    outline = next(f["geometry"] for f in entered(editor)["shapes"]["added"]["features"] if f["properties"]["pv"] == 50)
    assert len(outline["coordinates"][0]) > 30                              # it stays round on the map


def test_a_circle_that_is_mostly_bare_ground_is_refused(editor):
    before = set(pieces(editor))
    status, _, answer = shape(editor, {"tool": "circle", "size": 80, "centre": at(560, 100)})
    assert status == 400 and "نصف" in answer["error"] and set(pieces(editor)) == before


def test_a_second_circle_leaves_the_first_alone(editor):
    shape(editor, {"tool": "circle", "size": 50, "centre": at(200, 150)})
    first = {uid: p["ha"] for uid, p in pieces(editor).items() if p.get("pv")}
    assert shape(editor, {"tool": "circle", "size": 50, "centre": at(420, 150)})[0] in (200, 400)
    assert {uid: p["ha"] for uid, p in pieces(editor).items() if uid in first} == first


def test_cut_keeps_area_and_what_was_entered(editor):
    a = find(editor, 12, "a")
    label(editor, [a], {"cls": "ANN", "crop": "حنطة"})
    before = planted(editor)
    status, _, answer = shape(editor, {"tool": "cut", "line": [at(200, -50), at(200, 350)], "uids": [a]})
    assert status == 200 and len(answer["done"]["added"]) == 2
    assert planted(editor) == pytest.approx(before, abs=.001)
    assert all(answer["records"][u]["crop"] == "حنطة" for u in answer["done"]["added"])
    assert sorted(round(pieces(editor)[u]["ha"]) for u in answer["done"]["added"]) == [6, 6]
    assert label(editor, [a], {"cls": "NOT"})[0] == 400                     # it is not there any more
    status, _, undone = post(editor, "/api/undo", {})
    assert status == 200 and undone["shapes"]["removed"] == [] and a in pieces(editor)
    assert entered(editor)["labels"][a]["crop"] == "حنطة" and len(entered(editor)["labels"]) == 1


def test_a_line_that_stops_inside_cuts_nothing(editor):
    status, _, answer = shape(editor, {"tool": "cut", "line": [at(200, -50), at(200, 100)]})
    assert status == 400 and answer["error"] and entered(editor)["shapes"]["removed"] == []


def test_merge_only_inside_one_contract_and_close_by(editor):
    a, b = find(editor, 12, "a"), find(editor, 1, "b")
    parts = shape(editor, {"tool": "cut", "line": [at(200, -50), at(200, 350)], "uids": [a]})[2]["done"]["added"]
    assert shape(editor, {"tool": "merge", "uids": [parts[0], b]})[0] == 400            # another contract
    assert shape(editor, {"tool": "merge", "uids": [parts[0]]})[0] == 400
    far = find(editor, 1, "a")                                                          # the pivot piece 100 m away
    assert shape(editor, {"tool": "merge", "uids": [parts[0], far]})[0] == 400
    before = planted(editor)
    status, _, answer = shape(editor, {"tool": "merge", "uids": parts})
    assert status == 200 and pieces(editor)[answer["done"]["added"][0]]["ha"] == pytest.approx(12, abs=.001)
    assert planted(editor) == pytest.approx(before, abs=.001)


def test_undo_will_not_pull_the_ground_from_under_somebody_else(editor):
    a = find(editor, 12, "a")
    parts = shape(editor, {"tool": "cut", "line": [at(200, -50), at(200, 350)], "uids": [a]})[2]["done"]["added"]
    boss = cookie_of(editor, "boss")
    assert label(editor, [parts[0]], {"cls": "NOT"}, cookie=boss)[0] == 200
    assert post(editor, "/api/undo", {})[0] == 400
    assert post(editor, "/api/undo", {}, cookie=boss)[0] == 200
    assert shape(editor, {"tool": "merge", "uids": parts}, cookie=boss)[0] == 200
    assert post(editor, "/api/undo", {})[0] == 400
    post(editor, "/api/undo", {}, cookie=boss)
    assert post(editor, "/api/undo", {})[0] == 200 and a in pieces(editor)


@pytest.mark.parametrize("body", [{"tool": "circle", "size": 70, "centre": [33, 42]}, {"tool": "circle", "size": 80, "centre": ["a", 1]},
                                  {"tool": "circle", "size": 80}, {"tool": "cut", "line": [[33, 42]]},
                                  {"tool": "cut", "line": "x"}, {"tool": "merge", "uids": ["nope", "nope2"]}, {"tool": "erase"},
                                  {"tool": "circle", "size": 80, "centre": [0, 0]}])
def test_bad_requests_change_nothing(editor, body):
    assert shape(editor, body)[0] == 400
    assert entered(editor)["shapes"]["removed"] == []


def test_a_viewer_cannot_draw(editor):
    looker = cookie_of(editor, "looker")
    assert shape(editor, {"tool": "circle", "size": 80, "centre": at(200, 150)}, cookie=looker)[0] == 403
    assert shape(editor, {"tool": "circle", "size": 80, "centre": at(200, 150)}, origin=False)[0] == 403


def test_shapes_survive_a_restart_and_a_new_engine_run(editor):
    a = find(editor, 12, "a")
    shape(editor, {"tool": "cut", "line": [at(200, -50), at(200, 350)], "uids": [a]})
    old = editor.shapes
    again = Shapes(old.data, old.edits, old.sizes, old.min_field_ha)
    assert set(again.current) == set(old.current) and again.orphaned == 0
    frame = old.data.frame
    old.data.frame = frame[frame.uid != a]                                  # the engine no longer draws that field so
    dropped = Shapes(old.data, old.edits, old.sizes, old.min_field_ha)
    old.data.frame = frame
    assert dropped.orphaned == 1 and dropped.added == {}


def test_the_geopackage_copy_follows(editor):
    path = editor.shapes.folder + "/edits.gpkg"
    shape(editor, {"tool": "circle", "size": 50, "centre": at(200, 150)})
    fields = pyogrio.read_dataframe(path, layer="edited_fields")
    assert fields.crs.to_epsg() == CRS and (fields.pivot_size == 50).sum() == 1
    assert set(fields.geom_type) == {"MultiPolygon"}
    assert [name for name, _ in pyogrio.list_layers(path)] == ["edited_fields"]      # no separate circle layer
    pivot = fields.uid[fields.pivot_size == 50].iloc[0]
    label(editor, [pivot], {"cls": "ANN", "crop": "شعير"})
    assert "شعير" in set(pyogrio.read_dataframe(path, layer="edited_fields").crop)
    post(editor, "/api/undo", {})
    post(editor, "/api/undo", {})
    assert len(pyogrio.read_dataframe(path, layer="edited_fields")) == 0
