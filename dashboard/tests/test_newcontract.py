"""A contract added by hand from coordinates, and the search by coordinates. Invented data only."""
import json
import sqlite3

import pyogrio
import pytest

from conftest import X, Y, make_run, sq
from dashboard.export import export
from dashboard.prepare.build import load_config, prepare
from dashboard.server.data import Data
from dashboard.server.edits import Edits
from dashboard.server.shapes import Shapes
from test_accounts import people  # noqa: F401  (a server with a viewer, an admin and a super admin)
from test_edits import editor, entered, label  # noqa: F401
from test_server import ask, cookie_of, post, served  # noqa: F401
from test_shapes import pieces, planted

WHO = {"name": "متعاقد مخترع", "par": "9", "sec": "7", "div": "شعبة", "land": "صحراوي"}


def corners(x0, y0, x1, y1):
    """Four corners of the invented world as a person types them in UTM 38N."""
    return [[X + x0, Y + y0], [X + x1, Y + y0], [X + x1, Y + y1], [X + x0, Y + y1]]


def add(server, box, attrs=None, preview=False, crs="38", **kw):
    body = {"crs": crs, "points": corners(*box) if isinstance(box, tuple) else box, "attrs": WHO if attrs is None else attrs}
    if preview:
        body["preview"] = True
    return post(server, "/api/contract", body, **kw)


def contracts(server):
    """The added contracts as the page gets them."""
    return [f["properties"] for f in entered(server)["shapes"]["contracts"]["features"]]


def test_a_place_typed_in_any_form(editor):
    status, _, utm = post(editor, "/api/coords", {"crs": "38", "x": X + 100, "y": Y + 100})
    assert status == 200 and utm["zone"] == "38" and utm["in_anbar"] and utm["38"] == pytest.approx([X + 100, Y + 100], abs=1)
    back = post(editor, "/api/coords", {"lat": utm["lat"], "lng": utm["lng"]})[2]
    assert back["38"] == pytest.approx(utm["38"], abs=1)
    other = post(editor, "/api/coords", {"crs": "37", "x": utm["37"][0], "y": utm["37"][1]})[2]
    assert other["38"] == pytest.approx(utm["38"], abs=1)
    assert post(editor, "/api/coords", {"crs": "37", "x": X + 100, "y": Y + 100})[2]["in_anbar"] is False    # wrong zone shows
    assert post(editor, "/api/coords", {"crs": "38", "x": 43.3, "y": 33.4})[0] == 400


def test_preview_tells_the_place_and_saves_nothing(editor):
    status, _, seen = add(editor, (950, 950, 1250, 1250), preview=True)
    assert status == 200 and seen["nahia_ar"] == "تجربة" and seen["qadaa_ar"] == "قضاء تجربة"
    assert seen["dunum"] == pytest.approx(36, abs=.2) and seen["geometry"]["type"] == "Polygon" and not seen["warnings"]
    assert contracts(editor) == []


def test_an_added_contract_takes_the_ground_under_it(editor):
    before, total = set(pieces(editor)), planted(editor)
    status, _, answer = add(editor, (950, 950, 1250, 1250))
    assert status == 200
    new = answer["done"]
    c, = contracts(editor)
    assert (c["id"], c["holder"], c["par"], c["sec"], c["div"], c["land"], c["new"], c["sample"]) == \
        (new, WHO["name"], "9", "7", "شعبة", "صحراوي", 1, 0)
    assert (c["st"], c["nar"], c["by"], c["a"]) == ("partial", "تجربة", "editor", "Test")
    assert c["got"] == pytest.approx(4, abs=.05) and c["pct"] == pytest.approx(44.4, abs=.5)
    inside = [p for p in pieces(editor).values() if p["cu"] == new]
    assert len(inside) == 1 and (inside[0]["in"], inside[0]["st"], inside[0]["par"]) == (1, "partial", "9")
    assert "outside" not in inside[0]["r"]
    assert planted(editor) == pytest.approx(total, abs=.01) and len(pieces(editor)) == len(before)
    assert entered(editor)["labels"] == {}


def test_a_field_across_the_boundary_is_cut(editor):
    total = planted(editor)
    new = add(editor, (700, -50, 900, 250))[2]["done"]
    parts = [p for p in pieces(editor).values() if abs(p["ha"] - 2) < .05]        # 550..800 cut at 700 (the B part is apart)
    assert {p["cu"] for p in parts} >= {new, ""}
    assert planted(editor) == pytest.approx(total, abs=.01)


def test_the_same_ground_is_not_registered_twice(editor):
    status, _, answer = add(editor, (50, 50, 350, 350))
    assert status == 400 and "مسجل أصلاً" in answer["error"] and "7" in answer["error"]
    status, _, seen = add(editor, (550, 300, 850, 500), preview=True)             # a sixth of it lies on contract B
    assert status == 200 and "للعقد القديم" in seen["warnings"][0]
    assert contracts(editor) == []


@pytest.mark.parametrize("points,word", [
    (corners(950, 950, 1250, 1250)[:2], "3"),
    ([[X + 900, Y + 900], [X + 1200, Y + 1200], [X + 1200, Y + 900], [X + 900, Y + 1200]], "تعبر بعضها"),
    (corners(900, 900, 920, 920), "دونم"),
    (corners(90000, 90000, 90300, 90300), "برا الأنبار"),
    ([[1, 2], [3, 4], [5, 6]], "UTM"),
])
def test_wrong_corners_are_explained(editor, points, word):
    status, _, answer = add(editor, points)
    assert status == 400 and word in answer["error"] and contracts(editor) == []


def test_details_are_needed_and_checked(editor):
    for attrs in ({}, {"sec": "7"}, {"name": "x", "land": "?"}, {"name": "x", "dec": "abc"}, {"name": "x", "color": "red"}):
        assert add(editor, (950, 950, 1250, 1250), attrs=attrs)[0] == 400
    assert add(editor, (950, 950, 1250, 1250), attrs={"number": "55", "dec": "36.5"})[0] == 200
    assert contracts(editor)[0]["dec"] == 36.5 and contracts(editor)[0]["cn"] == "55"


def test_a_viewer_may_search_but_not_add(editor):
    looker = cookie_of(editor, "looker")
    assert post(editor, "/api/coords", {"crs": "38", "x": X, "y": Y}, cookie=looker)[0] == 200
    assert add(editor, (950, 950, 1250, 1250), cookie=looker)[0] == 403
    assert post(editor, "/api/contract/remove", {"contract": "new-x"}, cookie=looker)[0] == 403


def test_removing_and_undoing_put_the_fields_back(editor):
    before = set(pieces(editor))
    new = add(editor, (950, 950, 1250, 1250))[2]["done"]
    assert post(editor, "/api/holder", {"contract": new, "number": "77"})[0] == 200        # it takes numbers like any other
    assert post(editor, "/api/contract/remove", {"contract": "a"})[0] == 400               # the file's own contracts stay
    assert post(editor, "/api/contract/remove", {"contract": new})[0] == 200
    assert contracts(editor) == [] and set(pieces(editor)) == before
    add(editor, (950, 950, 1250, 1250))
    assert post(editor, "/api/undo", {})[0] == 200
    assert contracts(editor) == [] and set(pieces(editor)) == before


def test_the_file_says_who_added_and_who_removed(editor, world):
    new = add(editor, (950, 950, 1250, 1250))[2]["done"]
    boss = cookie_of(editor, "boss")
    assert post(editor, "/api/contract/remove", {"contract": new}, cookie=boss)[0] == 200
    with sqlite3.connect(world / "edits.sqlite") as db:
        by, at = db.execute("SELECT by, at FROM new_contracts WHERE uid = ?", (new,)).fetchone()
        removed_by, removed_at = db.execute("SELECT l.undone_by, l.undone_at FROM log l JOIN new_contracts c "
                                            "ON c.batch = l.batch WHERE c.uid = ?", (new,)).fetchone()
    assert by == "editor" and at and removed_by == "boss" and removed_at


def test_a_contract_with_entries_inside_is_not_taken_away_silently(editor):
    new = add(editor, (950, 950, 1250, 1250))[2]["done"]
    uid = next(uid for uid, p in pieces(editor).items() if p["cu"] == new)
    assert label(editor, [uid], {"cls": "ANN", "crop": "حنطة"})[0] == 200
    status, _, answer = post(editor, "/api/contract/remove", {"contract": new})
    assert status == 400 and "تراجع عنها أولاً" in answer["error"] and len(contracts(editor)) == 1


def test_it_survives_a_restart_and_new_engine_results(editor, world):
    new = add(editor, (950, 950, 1250, 1250))[2]["done"]
    cfg = load_config(world / "dashboard.json")

    def reopened():
        data = Data(cfg)
        return Shapes(data, Edits(str(world / "edits.sqlite"), cfg["crops"], data.pieces, data.contract_ids),
                      data.pivot_sizes, data.manifest["min_field_ha"])

    assert [r["contract_uid"] for r in reopened().contract_rows] == [new]
    # the engine runs again and finds the pivot a little differently: the contract stays and cuts the new field
    make_run(world / "results", "Test_newer", [(1, "", sq(1000, 1000, 1220, 1220))], "2026-07-01T00:00:00")
    prepare(cfg, say=lambda *_: None)
    again = reopened()
    assert again.orphaned == 0 and again.contract_rows[0]["cultivated_ha"] == pytest.approx(4.84, abs=.05)
    assert [r["contract_uid"] for r in again.current.values() if r["area_ha"] > 4] == [new]


def test_the_export_marks_it_as_added(editor, world, tmp_path):
    new = add(editor, (950, 950, 1250, 1250))[2]["done"]
    cfg = load_config(world / "dashboard.json")
    out = tmp_path / "corrected.gpkg"
    export(cfg, str(out), edits_db=str(world / "edits.sqlite"), say=lambda *_: None)
    C = pyogrio.read_dataframe(out, layer="contracts")
    mine = C[C.contract_uid == new].iloc[0]
    assert (mine.added_by_hand, mine.holder_name, mine.entered_by) == (1, WHO["name"], "editor")
    assert C[C.contract_uid == "a"].added_by_hand.iloc[0] == 0


def test_without_a_contracts_file_nothing_is_added(world):
    cfg = load_config(world / "dashboard.json")
    cfg["contracts"]["path"] = ""
    prepare(cfg, say=lambda *_: None)
    data = Data(cfg)
    shapes = Shapes(data, Edits(str(world / "edits.sqlite"), cfg["crops"], data.pieces, data.contract_ids),
                    data.pivot_sizes, data.manifest["min_field_ha"])
    with pytest.raises(Exception, match="ملف العقود"):
        shapes.contract_preview({"crs": "38", "points": corners(950, 950, 1250, 1250)})
