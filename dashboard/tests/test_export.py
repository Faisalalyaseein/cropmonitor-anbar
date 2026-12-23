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
    assert [name for name, _ in pyogrio.list_layers(out)] == ["fields", "contracts", "about"]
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
    assert contracts.is_sample["a"] == 1 and "(تجريبي)" in contracts.holder_name["a"]     # the rest stay flagged


def test_first_account_from_standard_input(world, monkeypatch):
    args = ["create-superadmin", "boss", "--password-stdin", "--config", str(world / "dashboard.json")]
    monkeypatch.setattr(sys, "stdin", io.StringIO("short\n"))
    with pytest.raises(SystemExit):
        users.main(args)
    monkeypatch.setattr(sys, "stdin", io.StringIO("a long enough one\n"))
    users.main(args)
    assert not Accounts(world / "out" / "users.sqlite").empty()
