"""Early emergence: ground that turned green after November, from two ordinary analyses."""
import json
import shutil

import geopandas as gpd
import numpy as np
import rasterio
from rasterio.transform import from_origin

from conftest import CRS, X, Y
from dashboard.export import export
from dashboard.prepare.build import load_config, prepare
from dashboard.server.data import Data


def picture(path, base, squares):
    """2 km of 10 m pixels from (X, Y); `squares` are (x0, y0, x1, y1, value) in metres from there."""
    data = np.full((200, 200), base, "float32")
    for x0, y0, x1, y1, value in squares:
        data[200 - y1 // 10:200 - y0 // 10, x0 // 10:x1 // 10] = value
    with rasterio.open(path, "w", driver="GTiff", width=200, height=200, count=1, dtype="float32", nodata=-9999,
                       crs=f"EPSG:{CRS}", transform=from_origin(X, Y + 2000, 10, 10)) as out:
        out.write(data, 1)


def add_run(results, source, name, start, end, savi, ndvi):
    folder = results / name
    shutil.copytree(source, folder)
    summary = json.loads((folder / "run_summary.json").read_text(encoding="utf-8"))
    summary.update(main_window={"start": start, "end": end}, finished=end + "T10:00:00")
    (folder / "run_summary.json").write_text(json.dumps(summary), encoding="utf-8")
    picture(folder / "savi_peak_10m.tif", *savi)
    picture(folder / "ndvi_peak_10m.tif", *ndvi)


def seasons_of(world, with_november):
    results = world / "results"
    april = next(p for p in results.iterdir() if (p / "run_summary.json").is_file())
    old = (1500, 1500, 1600, 1600)                              # contract c: green before and after, no rise
    if with_november:
        add_run(results, april, "Nov", "2026-11-01", "2026-11-28", (0.08, [(*old, 0.30)]), (0.12, [(*old, 0.50)]))
    add_run(results, april, "Dec", "2026-12-01", "2026-12-28",
            (0.09, [(0, 0, 300, 300, 0.25), (*old, 0.31),       # 9 ha of new green inside contract a
                    (1000, 1000, 1050, 1050, 0.40)]),           # a quarter hectare: too small to count
            (0.13, [(0, 0, 300, 300, 0.40), (*old, 0.52)]))
    cfg = load_config(world / "dashboard.json")
    return cfg, prepare(cfg, say=lambda *_: None)


def test_new_green_since_november_is_its_own_period(world):
    cfg, manifest = seasons_of(world, with_november=True)
    assert {r["season"] for r in manifest["runs"]} == {"winter", "m11", "m12", "e12"}
    assert manifest["early"][0]["baseline"] == "Nov"
    data = Data(cfg)
    rows = data.contracts[data.contracts.season == "e12"].set_index("contract_uid")
    assert rows.status.to_dict() == {"a": "emerged", "b": "not_yet", "c": "green_before"}
    assert rows.cultivated_pct["a"] == 36.0 and rows.cultivated_ha["a"] == 9.0
    pieces = gpd.read_file(world / "out" / "fields.gpkg")
    pieces = pieces[pieces.season == "e12"]
    assert round(float(pieces.area_ha.sum()), 2) == 9.0 and (pieces.reasons == "").all()
    april = data.contracts[data.contracts.season == "winter"]
    assert set(april.status) <= {"planted", "partial", "not_planted", "outside_run"}          # April is untouched
    out = world / "corrected.gpkg"
    export(cfg, str(out), edits_db=str(world / "edits.sqlite"), say=lambda *_: None)
    seasons = gpd.read_file(out, layer="contract_seasons")
    assert seasons[seasons.season == "e12"].set_index("contract_uid").status.to_dict() == rows.status.to_dict()


def test_without_a_november_analysis_nothing_is_claimed(world):
    _, manifest = seasons_of(world, with_november=False)
    assert {r["season"] for r in manifest["runs"]} == {"winter", "m12"} and manifest["early"] == []
