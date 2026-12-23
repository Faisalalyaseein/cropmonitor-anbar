"""The contract's numbers, its transactions, and handing the entries to another computer."""
import pytest

from conftest import sq
from dashboard.prepare.build import load_config, prepare
from dashboard.server import handover
from dashboard.server.accounts import Refused
from dashboard.server.data import Data
from dashboard.server.edits import Edits
from dashboard.server.shapes import Shapes

MOVE = {"kind": "تنازل (نقل لمتعاقد آخر)", "date": "2026-02-01", "from": "الأول", "to": "الثاني", "doc": "55", "note": ""}


@pytest.fixture
def cfg(world):
    cfg = load_config(world / "dashboard.json")
    prepare(cfg, say=lambda *_: None)
    return cfg


def corners(x0, y0, x1, y1):
    g = sq(x0, y0, x1, y1)
    return [list(p) for p in g.exterior.coords[:-1]]


def computer(cfg, folder):
    """A computer's own entries over the same prepared data."""
    data = Data(cfg)
    folder.mkdir(parents=True, exist_ok=True)
    edits = Edits(folder / "edits.sqlite", cfg["crops"], data.pieces, data.contract_ids)
    return Shapes(data, edits, data.pivot_sizes, data.manifest["min_field_ha"])


def test_file_number_and_ifraz_are_kept(cfg, tmp_path):
    edits = computer(cfg, tmp_path / "one").edits
    edits.save_holder("a", None, "tester", number="10", file="أ/7", ifraz="3")
    assert edits.all()[1]["a"] == {"name": "", "farmer": "", "number": "10", "file": "أ/7", "ifraz": "3"}
    edits.save_holder("a", "اسم", "tester")
    assert edits.all()[1]["a"]["file"] == "أ/7"                      # what was not sent stays


def test_an_official_number_belongs_to_one_contract(cfg, tmp_path):
    edits = computer(cfg, tmp_path / "one").edits
    edits.save_holder("a", None, "tester", number="1234")
    with pytest.raises(Refused, match="لعقد آخر"):
        edits.save_holder("b", None, "tester", number=" ١٢٣٤ ")        # the same number typed differently
    edits.save_holder("a", None, "tester", number="1234")            # its own number again is fine
    edits.save_holder("b", None, "tester", number="1235")


def test_a_transfer_can_change_the_holder(cfg, tmp_path):
    edits = computer(cfg, tmp_path / "one").edits
    edits.save_event("a", dict(MOVE, holder=True), "tester")
    assert edits.all()[1]["a"]["name"] == "الثاني"
    assert [(m["kind"], m["to"], m["by"]) for m in edits.events()["a"]] == [(MOVE["kind"], "الثاني", "tester")]
    edits.undo("tester")                                              # one undo takes both back
    assert edits.events() == {} and edits.all()[1] == {}
    for wrong in (dict(MOVE, kind="x"), dict(MOVE, date=""), dict(MOVE, date="2999-01-01")):
        with pytest.raises(Refused):
            edits.save_event("a", wrong, "tester")
    with pytest.raises(Refused):
        edits.save_event("no such contract", MOVE, "tester")


def test_the_package_brings_the_other_computers_entries(cfg, tmp_path):
    one, two = computer(cfg, tmp_path / "one"), computer(cfg, tmp_path / "two")
    crop = one.data.frame[(one.data.frame.class_code <= 3) & (one.data.frame.is_field == 1)].uid.iloc[0]
    other = one.data.frame[one.data.frame.uid != crop].uid.iloc[0]
    one.edits.save([crop], {"cls": "ANN", "crop": cfg["crops"][0]}, {}, "first")
    one.edits.save_holder("a", "من الأول", "first", number="7")
    one.edits.save_event("a", MOVE, "first")
    added = one.contract_add({"crs": "38", "points": corners(950, 950, 1250, 1250),
                              "attrs": {"name": "عقد جديد", "number": "99"}}, "first")
    two.edits.save([other], {"cls": "NOT"}, {}, "second")

    raw, name = handover.pack(one.edits, one.data, "first")
    assert name.startswith("cropmonitor-entries_") and name.endswith("_first.zip")
    report = handover.take(two, raw, "second")
    assert report["added"] == 4 and report["orphaned"] == 0 and report["missing_runs"] == []
    labels, holders = two.edits.all()
    assert labels[crop]["by"] == "first" and labels[other]["by"] == "second"          # both are there
    assert holders["a"]["name"] == "من الأول" and two.edits.events()["a"][0]["by"] == "first"
    assert [r["contract_uid"] for r in two.contract_rows] == [added]
    assert handover.take(two, raw, "second")["added"] == 0                           # twice adds nothing
    assert list((tmp_path / "two" / "backups").glob("edits_before_import_*.sqlite"))

    two.edits.undo("second")                                          # takes back this computer's own, not the imported
    assert set(two.edits.all()[0]) == {crop}
    one.edits.undo("first", contract=added)                           # removed there: the next package removes it here
    assert handover.take(two, handover.pack(one.edits, one.data, "first")[0], "second")["undone"] == 1
    assert two.contract_rows == []


def test_the_newer_entry_wins_whichever_comes_in_first(cfg, tmp_path, monkeypatch):
    one, two = computer(cfg, tmp_path / "one"), computer(cfg, tmp_path / "two")
    monkeypatch.setattr(Edits, "_now", lambda self: "2026-03-01T10:00:00")
    one.edits.save_holder("a", "أقدم", "first")
    monkeypatch.setattr(Edits, "_now", lambda self: "2026-03-02T10:00:00")
    two.edits.save_holder("a", "أحدث", "second")
    handover.take(two, handover.pack(one.edits, one.data, "first")[0], "second")
    assert two.edits.all()[1]["a"]["name"] == "أحدث"


def test_a_file_that_is_not_a_package_is_refused(cfg, tmp_path):
    two = computer(cfg, tmp_path / "two")
    for raw in (b"not a zip", b"PK\x05\x06" + bytes(18)):
        with pytest.raises(Refused):
            handover.take(two, raw, "second")
