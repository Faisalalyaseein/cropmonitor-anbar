"""Which column of a contracts layer is which: by heading, or as the person says."""
import geopandas as gpd
from shapely.geometry import box

from dashboard.prepare import build, fields

SQUARE = [box(0, 0, 100, 100), box(200, 0, 300, 100), box(400, 0, 500, 100)]


def layer(tmp_path, **columns):
    path = str(tmp_path / "farms.gpkg")
    gpd.GeoDataFrame(columns, geometry=SQUARE, crs=32638).to_file(path, layer="farms_in")
    return path


def test_headings_are_found_without_hamza_or_spaces():
    assert fields.find(["اسم الأم", "رقم_العقد"], "mother_name") == "اسم الأم"
    assert fields.find(["اسم_الام"], "mother_name") == "اسم_الام"
    assert fields.pick(["شهرتها"], "sector_name", {"sector_name": fields.NONE}) is None
    assert fields.pick(["شهرتها"], "sector_name", {"sector_name": "gone"}) == "شهرتها"   # a column this file lacks


def test_a_name_column_is_not_taken_for_the_parcel_number(tmp_path):
    path = layer(tmp_path, مالك=["علي حسن كاظم", "سعد محمد جاسم", "نور ستار كريم"])
    F = build.read_farm_layer(path, "farms_in", "مالك")
    assert F.parcel_no.isna().all()
    path = layer(tmp_path, label=["12", "13", "14"])
    assert list(build.read_farm_layer(path, "farms_in", "label").parcel_no) == ["12", "13", "14"]


def test_the_person_s_mapping_wins_over_the_headings(tmp_path):
    path = layer(tmp_path, رقم_القطعه=["علي حسن كاظم"] * 3, A=["7", "8", "9"], B=["ام واحد", "ام اثنين", "ام ثلاثة"])
    F = build.read_farm_layer(path, "farms_in", mapping={"parcel_no": "A", "mother_name": "B"})
    assert list(F.parcel_no) == ["7", "8", "9"] and list(F.mother_name) == ["ام واحد", "ام اثنين", "ام ثلاثة"]
    F = build.read_farm_layer(path, "farms_in", mapping={"parcel_no": fields.NONE})
    assert F.parcel_no.isna().all()


def test_a_file_with_only_mapped_headings_is_accepted(tmp_path):
    path = layer(tmp_path, X=["1", "2", "3"])
    assert build._farm_layer_of(path) is None
    assert build._farm_layer_of(path, {"parcel_no": "X"}) == "farms_in"
    cfg = {"contracts": {"path": path, "layer": "core_contracts", "fields": {}, "map": {"parcel_no": "X"}}}
    assert sorted(build.load_contracts(cfg).parcel_no) == ["1", "2", "3"]


def test_what_looks_wrong_is_said(tmp_path):
    names = [f"علي حسن {i}سعد" for i in range(3)] + ["محمد عبد الله", "ستار جبار كريم"]
    assert "names" in fields.warnings("sector_no", fields.profile(names))
    places = ["جزيرة الكرمة الغربية"] * 40
    assert fields.warnings("sector_name", fields.profile(places)) == []
    assert "text" in fields.warnings("parcel_no", fields.profile(["علي", "سعد"]))
    assert "repeated" in fields.warnings("contract_no", fields.profile(["5", "5", "6"]))
    assert fields.warnings("holder", fields.profile([None, float("nan"), "NULL"])) == ["empty"]


def test_the_mapping_is_kept_beside_the_contracts_file(tmp_path):
    """The plugin's two helpers, read without QGIS: asked once, kept with the file, carried to another computer."""
    import ast
    import json
    import os
    source = open(os.path.join(os.path.dirname(__file__), "..", "..", "qgis_plugin", "cropmonitor_qgis",
                               "dashboard_link.py"), encoding="utf-8").read()
    wanted = {"mapping_file", "saved_mapping", "_read_json"}
    body = [n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name in wanted]
    space = {"os": os, "json": json, "FROM_RUNS": "runs"}
    exec(compile(ast.Module(body=body, type_ignores=[]), "link", "exec"), space)
    path = str(tmp_path / "contracts.gpkg")
    assert space["saved_mapping"](path, {}) is None                                    # never asked
    (tmp_path / "contracts.columns.json").write_text(json.dumps({"map": {"holder": "الاسم الكامل"}}), encoding="utf-8")
    assert space["saved_mapping"](path, {}) == {"holder": "الاسم الكامل"}
    assert space["saved_mapping"]("runs", {"column_maps": {os.path.normcase("runs"): {}}}) == {}   # asked, automatic


def test_the_linked_layer_is_read_when_the_file_has_several(tmp_path):
    path = str(tmp_path / "directorate.gpkg")
    for name, number in (("old_farms", "1"), ("contracts_2026", "9")):
        gpd.GeoDataFrame({"رقم_القطعه": [number] * 3}, geometry=SQUARE, crs=32638).to_file(path, layer=name)
    cfg = {"contracts": {"path": path, "layer": "core_contracts", "fields": {}}}
    assert set(build.load_contracts(cfg).parcel_no) == {"1"}                          # nothing linked: the first that fits
    cfg["contracts"]["chosen"] = "contracts_2026"
    assert set(build.load_contracts(cfg).parcel_no) == {"9"}
    cfg["contracts"]["chosen"] = "no longer there"
    assert set(build.load_contracts(cfg).parcel_no) == {"1"}
