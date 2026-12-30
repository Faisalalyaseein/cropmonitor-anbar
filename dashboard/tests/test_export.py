"""The corrected layer for QGIS, and the first account made from the plugin's window."""
import io
import sys

import pyogrio
import pytest

from dashboard import users
from dashboard.export import TERMS, export
from dashboard.prepare.build import load_config, prepare
from dashboard.server.accounts import Accounts
from dashboard.server.data import Data
from dashboard.server.edits import Edits


def read(path, layer):
    return pyogrio.read_dataframe(path, layer=layer)


@pytest.fixture
def ready(world):
    cfg = load_config(world / "dashboard.json")
    prepare(cfg, say=lambda *_: None)
    return cfg


def test_without_edits_it_is_the_prepared_data(ready, tmp_path):
    out = tmp_path / "exports" / "corrected.gpkg"
    result = export(ready, str(out), say=lambda *_: None)
    fields, data = read(out, "fields"), Data(ready)
    assert len(fields) == len(data.frame) and result["entered"] == 0 and fields.entered.sum() == 0
    assert fields.area_dunum.sum() == pytest.approx(data.frame.area_ha.sum() * 4, abs=0.1)
    assert result["planted_dunum"] == pytest.approx(data.frame[data.frame.cultivated == 1].area_ha.sum() * 4, abs=0.1)
    assert sorted(name for name, _ in pyogrio.list_layers(out)) == sorted(["fields", "contracts", "contract_seasons",
                                                            "contract_events", "about", "contracts_by_season"])
    contracts, seasons = read(out, "contracts"), read(out, "contract_seasons")
    assert contracts.contract_uid.is_unique and result["contracts"] == len(contracts)
    assert not seasons.duplicated(["contract_uid", "year", "season"]).any()
    view = read(out, "contracts_by_season")
    assert len(view) == len(seasons) and view.geometry.notna().all() and str(view.crs.to_epsg()) == "32638"
    assert set(view.columns) >= {"contract_no", "holder_name", "year", "season", "status", "planted_dunum"}
    assert dict(read(out, "about").values)["terms_of_use"] == TERMS
    assert not (tmp_path / "exports" / "corrected.gpkg.part.gpkg").exists()


def test_what_people_entered_is_in_the_file(ready, tmp_path):
    data = Data(ready)
    edits = Edits(tmp_path / "out" / "edits.sqlite", ready["crops"], data.pieces, data.contract_ids)
    crops = data.frame[(data.frame.class_code <= 3) & (data.frame.is_field == 1)]
    wheat, false = crops.uid.iloc[0], crops.uid.iloc[1]
    edits.save([wheat], {"cls": "ANN", "crop": ready["crops"][0], "irr": "pivot"}, {}, "tester")
    edits.save([false], {"cls": "NOT"}, {}, "tester")
    edits.save_holder("b", "اسم أدخله المستخدم", "tester")

    out = tmp_path / "corrected.gpkg"
    result = export(ready, str(out), say=lambda *_: None)
    fields = read(out, "fields").set_index("uid")
    assert result["entered"] == 2
    assert (fields.map_class[wheat], fields.irrigation[wheat], fields.planted[wheat]) == (ready["crops"][0], "محوري", 1)
    assert (fields.map_class[false], fields.planted[false], fields.entered_by[false]) == ("كشف خاطئ", 0, "tester")
    contracts = read(out, "contracts").set_index("contract_uid")
    assert contracts.holder_name["b"] == "اسم أدخله المستخدم" and contracts.is_sample["b"] == 0
    assert contracts.is_sample["a"] == 0 and not str(contracts.holder_name["a"] or "").strip()   # nothing is invented
    seasons = read(out, "contract_seasons")
    assert seasons[seasons.contract_uid == "b"].holder_name.iloc[0] == "اسم أدخله المستخدم"   # the name travels with the result


def test_each_season_has_the_figure_after_the_edits_next_to_the_automatic_one(ready, tmp_path):
    data = Data(ready)
    edits = Edits(tmp_path / "out" / "edits.sqlite", ready["crops"], data.pieces, data.contract_ids)
    inside = data.frame[(data.frame.class_code <= 3) & (data.frame.inside == 1)].iloc[0]
    edits.save([inside.uid], {"cls": "NOT"}, {}, "tester")              # not a crop after all
    edits.save_event("b", {"kind": "تجديد", "date": "2026-01-05", "doc": "12"}, "tester")

    out = tmp_path / "corrected.gpkg"
    export(ready, str(out), say=lambda *_: None)
    seasons = read(out, "contract_seasons")
    mine = seasons[seasons.contract_uid == inside.contract_uid].iloc[0]
    assert mine.planted_after_edits_dunum == pytest.approx(max(0, mine.planted_dunum - inside.area_ha * 4), abs=0.2)
    others = seasons[seasons.contract_uid != inside.contract_uid]
    assert (others.planted_after_edits_dunum == others.planted_dunum).all()
    moves = read(out, "contract_events")
    assert (moves.contract_uid[0], moves.kind[0], moves.entered_by[0], moves.doc_no[0]) == ("b", "تجديد", "tester", "12")


def test_first_account_from_standard_input(world, monkeypatch):
    args = ["create-superadmin", "boss", "--password-stdin", "--config", str(world / "dashboard.json")]
    monkeypatch.setattr(sys, "stdin", io.StringIO("short\n"))
    with pytest.raises(SystemExit):
        users.main(args)
    monkeypatch.setattr(sys, "stdin", io.StringIO("a long enough one\n"))
    users.main(args)
    assert not Accounts(world / "out" / "users.sqlite").empty()
