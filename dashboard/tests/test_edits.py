"""Slice 4: entering crops and irrigation, holder names, undo, and who may do it. Invented data only."""
import json

import pytest

from dashboard.server.edits import CONFIDENCE, SOURCES, Edits
from test_accounts import people  # noqa: F401  (a server with a viewer, an admin and a super admin)
from test_server import ask, cookie_of, post, served  # noqa: F401


@pytest.fixture
def editor(people):
    people.cookie = cookie_of(people, "editor")            # ask() and post() now act as the admin
    people.uids = [f["properties"]["id"] for f in json.loads(ask(people, "/api/fields")[2])["features"]]
    return people


def label(server, uids, change, entry=None, **kw):
    return post(server, "/api/labels", {"uids": uids, "change": change, "entry": entry or {}}, **kw)


def entered(server):
    return json.loads(ask(server, "/api/labels")[2])


def test_one_tap_records_who_when_and_the_weakest_source(editor):
    uid = editor.uids[0]
    status, _, answer = label(editor, [uid], {"cls": "ANN", "crop": "حنطة"})
    assert status == 200
    rec = answer["records"][uid]
    assert (rec["cls"], rec["crop"], rec["by"], rec["source"], rec["confidence"]) == ("ANN", "حنطة", "editor", SOURCES[0], CONFIDENCE[0])
    assert rec["observed"] == "2026-04-20" or rec["observed"] >= "2026-01-01"      # the run's image date
    assert entered(editor)["labels"][uid]["crop"] == "حنطة"


def test_a_change_keeps_what_it_does_not_touch(editor):
    uid = editor.uids[0]
    label(editor, [uid], {"cls": "ANN", "crop": "شعير"}, {"source": SOURCES[1], "confidence": CONFIDENCE[1], "observed": "2026-04-01"})
    rec = label(editor, [uid], {"irr": "sprinkler"})[2]["records"][uid]
    assert (rec["crop"], rec["irr"], rec["source"], rec["observed"]) == ("شعير", "sprinkler", SOURCES[1], "2026-04-01")
    rec = label(editor, [uid], {"cls": "REE"})[2]["records"][uid]
    assert (rec["cls"], rec["crop"], rec["irr"]) == ("REE", "", "sprinkler")


def test_many_fields_at_once_and_undo_one_step_at_a_time(editor):
    uids = editor.uids[:3]
    label(editor, uids[:1], {"cls": "ANN", "crop": "حنطة"})
    assert len(label(editor, uids, {"cls": "FAL"})[2]["records"]) == 3
    records = post(editor, "/api/undo", {})[2]["records"]
    assert records[uids[0]]["crop"] == "حنطة" and records[uids[1]] is None
    assert post(editor, "/api/undo", {})[2]["records"] == {uids[0]: None}
    assert entered(editor)["labels"] == {}
    status, _, answer = post(editor, "/api/undo", {})
    assert status == 400 and answer["error"]
    with editor.edits._db() as db:                         # undone rows stay in the file
        assert db.execute("SELECT COUNT(*) FROM labels").fetchone()[0] == 4


def test_undo_will_not_wipe_what_somebody_else_saved_after(editor):
    uid = editor.uids[0]
    boss = cookie_of(editor, "boss")
    label(editor, [uid], {"cls": "ANN", "crop": "حنطة"})
    label(editor, [uid], {"cls": "ANN", "crop": "شعير"}, cookie=boss)
    assert post(editor, "/api/undo", {})[0] == 400
    assert entered(editor)["labels"][uid]["crop"] == "شعير"
    assert post(editor, "/api/undo", {}, cookie=boss)[2]["records"][uid]["crop"] == "حنطة"


@pytest.mark.parametrize("change", [{}, {"cls": "XXX"}, {"cls": "ANN", "crop": "قهوة"}, {"cls": "ANN"}, {"irr": "rain"},
                                    {"crop": "حنطة"}, {"by": "someone"}, {"cls": 3}, {"observed": "2999-01-01"},
                                    {"observed": "yesterday"}, {"source": "rumour"}])
def test_only_allowed_values_are_saved(editor, change):
    assert label(editor, editor.uids[:1], change)[0] == 400
    assert entered(editor)["labels"] == {}


def test_unknown_fields_are_refused_and_nothing_half_saved(editor):
    assert label(editor, [editor.uids[0], "not-a-field"], {"cls": "NOT"})[0] == 400
    assert label(editor, [], {"cls": "NOT"})[0] == 400
    assert entered(editor)["labels"] == {}


def test_a_viewer_may_read_but_not_enter(editor):
    looker = cookie_of(editor, "looker")
    contract = json.loads(ask(editor, "/api/contracts")[2])["features"][0]["properties"]["id"]
    assert label(editor, editor.uids[:1], {"cls": "NOT"}, cookie=looker)[0] == 403
    assert post(editor, "/api/holder", {"contract": contract, "name": "x"}, cookie=looker)[0] == 403
    assert post(editor, "/api/undo", {}, cookie=looker)[0] == 403
    assert ask(editor, "/api/labels", cookie=looker)[0] == 200
    assert ask(editor, "/api/labels", cookie="")[0] == 401
    assert label(editor, editor.uids[:1], {"cls": "NOT"}, origin=False)[0] == 403


def test_holder_name_is_kept_apart_and_can_be_undone(editor):
    contract = json.loads(ask(editor, "/api/contracts")[2])["features"][0]["properties"]["id"]
    assert post(editor, "/api/holder", {"contract": contract, "name": " اسم مدخل "})[2]["holders"] == {contract: {"name": "اسم مدخل", "farmer": "", "number": ""}}
    assert post(editor, "/api/holder", {"contract": "nope", "name": "x"})[0] == 400
    served_names = [f["properties"]["holder"] for f in json.loads(ask(editor, "/api/contracts")[2])["features"]]
    assert "اسم مدخل" not in served_names                   # the prepared contracts are not rewritten
    assert post(editor, "/api/undo", {})[2]["holders"] == {}


def test_a_large_selection_fits_in_one_save(editor):
    status = label(editor, editor.uids[:1] * 2000, {"cls": "NOT"})[0]
    assert status == 200 and len(entered(editor)["labels"]) == 1


def test_labels_survive_a_restart_and_a_dated_copy_is_made(editor, tmp_path):
    label(editor, editor.uids[:2], {"cls": "PER"})
    old = editor.edits
    again = Edits(old.path, old.crops, old.pieces, old.contracts)
    assert len(again.all()[0]) == 2 and again.orphans() == 0
    copy = again.backup(str(tmp_path / "backups"))
    assert len(Edits(copy, old.crops, old.pieces, old.contracts).all()[0]) == 2
    assert Edits(old.path, old.crops, {}, old.contracts).orphans() == 2      # a new engine run dropped them
    empty = Edits(str(tmp_path / "empty.sqlite"), old.crops, {}, [])
    assert empty.backup(str(tmp_path / "none")) is None


def test_contract_and_farmer_numbers_are_added_without_losing_the_name(editor):
    contract = json.loads(ask(editor, "/api/contracts")[2])["features"][0]["properties"]["id"]
    post(editor, "/api/holder", {"contract": contract, "name": "اسم مدخل"})
    got = post(editor, "/api/holder", {"contract": contract, "farmer": " F-7 ", "number": "24/35"})[2]["holders"]
    assert got == {contract: {"name": "اسم مدخل", "farmer": "F-7", "number": "24/35"}}
    assert post(editor, "/api/holder", {"contract": contract})[0] == 400
    assert post(editor, "/api/holder", {"contract": contract, "farmer": "x" * 41})[0] == 400
    assert post(editor, "/api/undo", {})[2]["holders"] == {contract: {"name": "اسم مدخل", "farmer": "", "number": ""}}


def test_an_older_edits_file_gets_the_new_columns(tmp_path):
    import sqlite3
    from dashboard.server.edits import Edits
    path = tmp_path / "edits.sqlite"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE holders (seq INTEGER PRIMARY KEY AUTOINCREMENT, rid TEXT UNIQUE, batch TEXT, "
               "contract_uid TEXT, name TEXT, by TEXT, at TEXT, undone_at TEXT)")
    db.execute("INSERT INTO holders (rid, batch, contract_uid, name, by, at) VALUES ('r', 'b', 'c', 'قديم', 'x', 'y')")
    db.commit(); db.close()
    edits = Edits(str(path), [], {}, {"c"})
    assert edits.all()[1] == {"c": {"name": "قديم", "farmer": "", "number": ""}}
    assert edits.save_holder("c", None, "x", number="5")["c"] == {"name": "قديم", "farmer": "", "number": "5"}
