"""A small invented world used by all the dashboard tests: two contracts, a river, one nahia, hand-made engine results."""
import json
import os
import sys

for _k in ("PROJ_LIB", "PROJ_DATA", "GDAL_DATA"):   # see dashboard/__init__.py; rasterio is imported below
    os.environ.pop(_k, None)

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import LineString, box

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

CRS = 32638
X, Y = 300000.0, 3700000.0


def sq(x0, y0, x1, y1):
    """A rectangle in metres from the world's corner."""
    return box(X + x0, Y + y0, X + x1, Y + y1)


def make_run(results, name, crops, finished, areas_csv=None, unit="Test"):
    folder = results / name
    folder.mkdir(parents=True)
    G = gpd.GeoDataFrame(
        {"comp_id": range(len(crops)), "class_code": [c[0] for c in crops], "class": ["x"] * len(crops),
         "review_flag": [c[1] for c in crops]}, geometry=[c[2] for c in crops], crs=CRS)
    G["area_ha"] = G.area / 10000
    G.to_file(folder / "analysis.gpkg", layer="winter_crops", driver="GPKG")
    (folder / "run_summary.json").write_text(json.dumps({
        "finished": finished, "aoi": unit, "main_window": {"start": "2026-04-15", "end": "2026-05-04"},
        "params": {"report": {"contract_planted_min_pct": 50, "contract_partial_min_pct": 10}}, "sources": ["S2"]}))
    (folder / "config.json").write_text(json.dumps({
        "season": "winter", "aoi": {"unit": unit}, "boundary": {"layer": "nahiya_adm3", "name_field": "adm3_name"}}))
    by_class = areas_csv if areas_csv is not None else G.groupby("class_code").area_ha.sum()
    if areas_csv is None:   # the engine also writes a total row and "of which flagged" rows
        by_class = pd.concat([by_class, pd.Series({0: by_class[by_class.index <= 3].sum(), 101: 1.0})])
    by_class.rename("area_ha").rename_axis("class_code").reset_index().to_csv(folder / "areas.csv", index=False)
    return folder


@pytest.fixture
def world(tmp_path):
    results = tmp_path / "results"
    # contracts A and B overlap between x = 400 and 500
    gpd.GeoDataFrame(
        {"unit_uuid": ["a", "b", "c"], "sector_no": [7, 7, 8], "sector_name": ["s7", "s7", "s8"], "parcel_no": ["1", "2", "3"],
         "area_declared_dunum": [100.0, 40.0, 10.0], "owner": ["اسم حقيقي", None, ""]},
        geometry=[sq(0, 0, 500, 500), sq(400, 0, 600, 500), sq(1500, 1500, 1600, 1600)], crs=CRS,
    ).to_file(tmp_path / "contracts.gpkg", layer="core_contracts", driver="GPKG")
    admin = gpd.GeoDataFrame({"adm3_name": ["Test"], "adm3_name1": ["تجربة"], "adm3_pcode": ["X"],
                              "adm2_name": ["Qtest"], "adm2_name1": ["قضاء تجربة"], "adm1_name": ["A"]},
                             geometry=[sq(-1000, -1000, 3000, 3000)], crs=CRS)
    admin.to_file(tmp_path / "admin.gpkg", layer="nahiya_adm3", driver="GPKG")
    admin[["adm2_name", "adm2_name1", "geometry"]].to_file(tmp_path / "admin.gpkg", layer="qadaa_adm2", driver="GPKG")
    gpd.GeoDataFrame({"name": ["r"]}, geometry=[LineString([(X - 1000, Y - 2000), (X + 3000, Y - 2000)])], crs=CRS
                     ).to_file(tmp_path / "river.gpkg", layer="river", driver="GPKG")
    crops = [
        (3, "", sq(0, 0, 400, 300)),                     # 12 ha, inside A
        (3, "", sq(550, 0, 800, 200)),                   # 5 ha: 1 ha in B, 4 ha outside
        (1, "", sq(1000, 1000, 1200, 1200)),             # 4 ha confirmed pivot outside
        (2, "near_water_check", sq(0, 400, 100, 500)),   # 1 ha probable pivot inside, flagged
        (3, "", sq(2000, 2000, 2050, 2050)),             # 0.25 ha outside: too small to be a field
        (11, "", sq(2100, 2100, 2300, 2300)),            # urban green: not cultivated
    ]
    make_run(results, "Test_old", crops[:1], "2026-05-01T00:00:00")
    make_run(results, "Test_new", crops, "2026-06-01T00:00:00")
    (results / "half_done").mkdir()
    cfg = {"results_dir": "results", "data_dir": "out", "admin": "admin.gpkg", "river": "river.gpkg", "runs": [], "min_field_ha": 1.0,
           "contracts": {"path": "contracts.gpkg", "layer": "core_contracts",
                         "fields": {"id": "unit_uuid", "sector_no": "sector_no", "sector_name": "sector_name",
                                    "parcel_no": "parcel_no", "declared_dunum": "area_declared_dunum", "holder": ""}}}
    (tmp_path / "dashboard.json").write_text(json.dumps(cfg), encoding="utf-8")
    return tmp_path
