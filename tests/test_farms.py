import geopandas as gpd
import numpy as np
from shapely.geometry import Point, box

from cropmonitor.analysis.farms import SCENE_DATE, _labels, _unique, pivot_counts


def test_labels_whole_numbers_and_empty():
    import pandas as pd
    assert _labels(pd.Series([1.0, 83.0, None, "12/A"])) == ["1", "83", "farm_3", "12/A"]


def test_unique_names():
    assert _unique(["83", "83", "5", "83"]) == ["83", "83 (2)", "5", "83 (3)"]


def test_scene_date_from_id():
    assert SCENE_DATE.search("S2B_MSIL2A_20260430T074609_R135_T38SLB_20260430T094650").groups() == ("2026", "04", "30")


def test_pivot_counts_inside_and_partial():
    F = gpd.GeoDataFrame({"farm": ["a", "b"]}, geometry=[box(0, 0, 100, 100), box(100, 0, 200, 100)], crs=32638)
    c_in = Point(50, 50).buffer(20)              # fully in farm a
    c_cut = Point(100, 50).buffer(20)            # half in a, half in b
    c_sliver = Point(120, 50).buffer(20).intersection(box(0, 0, 200, 100))    # all in b
    P = gpd.GeoDataFrame({"pivot_id": [1, 2, 3], "planted": [1, 1, 0]}, geometry=[c_in, c_cut, c_sliver], crs=32638)
    pc = pivot_counts(P, F)
    assert pc.pivots_inside.tolist() == [1, 0]          # pivot 3 is not planted
    assert pc.pivots_partial.tolist() == [1, 1]         # the cut circle counts for both farms
