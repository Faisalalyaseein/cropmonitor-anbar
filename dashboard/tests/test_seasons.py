"""Winter against summer: what is called planted in both, permanent, or not seen (synthetic rasters)."""
import geopandas as gpd
import numpy as np
import rasterio
import shapely
from rasterio.transform import from_origin

from dashboard.prepare.seasons import contract_seen, label_pieces, to_review
from dashboard.server.edits import Edits
from dashboard.server.shapes import follow

CRS = "EPSG:32638"
X, Y = 500000.0, 3700000.0


def _tif(path, array, dtype, nodata):
    with rasterio.open(path, "w", driver="GTiff", width=array.shape[1], height=array.shape[0], count=1, dtype=dtype,
                       crs=CRS, transform=from_origin(X, Y, 10, 10), nodata=nodata) as dst:
        dst.write(array.astype(dtype), 1)


def _square(col, row, size=10):                   # `size` pixels of 10 m, from the picture's top left
    return shapely.box(X + col * 10, Y - (row + size) * 10, X + (col + size) * 10, Y - row * 10)


def _world(tmp_path):
    """Four 10x10 pixel fields side by side: permanent, double cropped, winter only, not seen in summer."""
    runs = []
    for season in ("winter", "summer"):
        folder = tmp_path / season
        folder.mkdir()
        ndvi, classes = np.full((10, 40), 0.7), np.full((10, 40), 3)
        if season == "summer":
            ndvi[:, 10:20] = 0.4                    # planted again, but looks different
            ndvi[:, 20:30], classes[:, 20:30] = 0.1, 0
            ndvi[:, 30:40], classes[:, 30:40] = -9999, 255
            january = np.full((10, 40), 0.6)
            january[:, 10:20] = 0.2
            january[:, 30:40] = -9999
            _tif(folder / "jan_10m.tif", january, "float32", -9999)
        _tif(folder / "ndvi_peak_10m.tif", ndvi, "float32", -9999)
        _tif(folder / "winter_classes.tif", classes, "uint8", 255)
        runs.append({"run": season, "folder": str(folder), "year": 2026, "season": season, "ndvi": str(folder / "ndvi_peak_10m.tif")})
    return runs


def _pieces():
    rows = [{"run": "winter", "cultivated": 1, "geometry": _square(c, 0)} for c in (0, 10, 20, 30)]
    rows.append({"run": "winter", "cultivated": 0, "geometry": _square(0, 0, 5)})
    return gpd.GeoDataFrame(rows, geometry="geometry", crs=CRS)


def test_pieces_are_compared_with_the_other_season(tmp_path):
    P = label_pieces(_pieces(), _world(tmp_path), say=lambda *_: None)
    assert list(P.season_pattern) == ["both", "both", "one", "unknown", ""]
    assert list(P.permanent) == [1, 0, 0, 0, 0]


def test_without_the_other_season_nothing_is_claimed(tmp_path):
    P = label_pieces(_pieces(), _world(tmp_path)[:1], say=lambda *_: None)
    assert list(P.season_pattern) == ["unknown"] * 4 + [""]
    assert P.permanent.sum() == 0


def test_how_much_of_a_contract_was_seen(tmp_path):
    summer = _world(tmp_path)[1]
    contracts = gpd.GeoDataFrame(geometry=[_square(0, 0), _square(25, 0), _square(30, 0)], crs=CRS)
    assert contract_seen(summer, contracts, None) == [100.0, 50.0, 0.0]
    assert contract_seen(dict(summer, ndvi=None), contracts, None) == [None, None, None]


def test_the_three_ndvi_values_and_the_review_list(tmp_path):
    P = _pieces().assign(is_field=[1, 1, 1, 1, 0], reasons=["outside", "", "", "", ""], certainty="auto")
    P = to_review(label_pieces(P, _world(tmp_path), say=lambda *_: None))
    assert [P.ndvi_winter[0], P.ndvi_summer[0], P.ndvi_jan[0]] == [0.7, 0.7, 0.6]
    assert np.isnan(P.ndvi_summer[3])                              # not seen in summer: nothing is claimed
    assert list(P.reasons[:2]) == ["outside,allyear", ""]
    assert list(P.certainty[:2]) == ["review", "auto"]


def _two_seasons():
    """A large winter field with a small summer patch in it, and a summer field as large as its winter one."""
    def one(season, geometry, permanent):
        return {"year": 2026, "season": season, "class_code": 3, "permanent": permanent, "geometry": geometry}
    return {"w-big": one("winter", _square(0, 0, 20), 0), "s-patch": one("summer", _square(0, 0, 5), 1),
            "w-same": one("winter", _square(30, 0), 1), "s-same": one("summer", _square(30, 0), 1)}


def test_a_permanent_cover_is_applied_to_both_seasons():
    orchard = {"cls": "PER"}
    assert follow(_two_seasons(), ["s-same"], orchard, {}) == ({"w-same": orchard}, 0)
    # a patch never settles the large field around it
    assert follow(_two_seasons(), ["s-patch"], orchard, {}) == ({}, 1)
    # the large field does settle the patch inside it, when it is itself a candidate
    pieces = _two_seasons()
    pieces["w-big"]["permanent"] = 1
    assert follow(pieces, ["w-big"], orchard, {}) == ({"s-patch": orchard}, 0)
    # a seasonal crop is about one season only
    assert follow(_two_seasons(), ["s-same"], {"cls": "ANN", "crop": "حنطة"}, {}) == ({}, 0)
    assert follow(_two_seasons(), ["s-same"], {"cls": "ANN", "crop": "برسيم وجت"}, {})[0]


def test_what_a_person_said_about_the_other_season_stays():
    wheat = {"w-same": {"cls": "ANN", "crop": "حنطة"}}
    assert follow(_two_seasons(), ["s-same"], {"cls": "PER"}, wheat) == ({}, 0)
    # a correction takes back what followed, and nothing else
    both = {"s-same": {"cls": "PER", "crop": ""}, "w-same": {"cls": "PER", "crop": ""}}
    assert follow(_two_seasons(), ["s-same"], {"cls": "ANN", "crop": "حنطة"}, both) == ({"w-same": {"cls": "UND"}}, 0)
    assert follow(_two_seasons(), ["s-same"], {"cls": "REE"}, both) == ({"w-same": {"cls": "REE"}}, 0)


def test_the_followed_label_is_saved_and_undone_together(tmp_path):
    place = {k: 0 for k in ("run", "run_area", "year", "season", "contract_uid", "x", "y", "area_ha", "image_start")}
    place["image_end"] = "2026-07-31"
    edits = Edits(str(tmp_path / "edits.sqlite"), ["حنطة"], {"a": place, "b": place}, set())
    saved = edits.save(["a"], {"cls": "PER"}, None, "tester", also={"b": {"cls": "PER"}})
    assert saved["a"]["cls"] == saved["b"]["cls"] == "PER" and saved["b"]["note"]
    edits.undo("tester")
    assert edits.all()[0] == {}
