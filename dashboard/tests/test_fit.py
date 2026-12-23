"""Finding and making round pivots, on invented shapes."""
import math
from collections import defaultdict

import pytest
from shapely.geometry import Point, box

from dashboard.server.edits import Edits
from dashboard.server.shapes import circle, fit, radius_of

SIZES = [50, 60, 80, 100, 120]
CX, CY = 300000.0, 3700000.0


def record(geometry, contract=None):
    return {"geometry": geometry, "class_code": 3, "contract_uid": contract, "run": "r", "reasons": "", "parent_id": None}


def disc(size, dx=0.0, dy=0.0):
    return Point(CX + dx, CY + dy).buffer(radius_of(size), quad_segs=32)


@pytest.mark.parametrize("size", [50, 80, 120])
def test_fit_finds_a_lone_pivot_from_a_click_off_centre(size):
    found, centre, green = fit({"a": record(disc(size))}, (CX + radius_of(size) * .5, CY - 20), SIZES)
    assert found == size and math.dist(centre, (CX, CY)) < 10 and green > 95


@pytest.mark.parametrize("size", [50, 80])
def test_fit_separates_a_pivot_from_the_field_stuck_to_it(size):
    r = radius_of(size)
    blob = disc(size).union(box(CX + r * .6, CY - r, CX + r + 300, CY + r * .4))     # a rectangle grown into its side
    found, centre, _ = fit({"a": record(blob)}, (CX - 30, CY + 30), SIZES)
    assert found == size and math.dist(centre, (CX, CY)) < 25


def test_fit_says_nothing_for_a_strip():
    assert fit({"a": record(box(CX - 400, CY - 40, CX + 400, CY + 40))}, (CX, CY), SIZES) is None


def test_fit_says_nothing_where_everything_is_green():
    assert fit({"a": record(box(CX - 500, CY - 500, CX + 500, CY + 500))}, (CX, CY), SIZES) is None


def test_one_round_field_and_the_neighbour_stays_its_own_field():
    r = radius_of(50)
    blob = disc(50).union(box(CX + r - 5, CY - 100, CX + r + 250, CY + 100))
    removed, added, came_from, pivot = circle({"a": record(blob, "one")}, (CX, CY), 50, 1.0)
    round_one = next(x for x in added if x["parent_id"] == pivot)
    rest = [x for x in added if x["parent_id"] != pivot]
    assert removed == ["a"] and round_one["area_ha"] == pytest.approx(12.5, abs=.05) and round_one["contract_uid"] == "one"
    assert len(rest) == 1 and rest[0]["area_ha"] == pytest.approx(5, abs=.2) and rest[0]["class_code"] == 3


def test_a_circle_over_two_contracts_is_one_field_of_the_larger():
    pieces = {"a": record(box(CX - 250, CY - 250, CX + 100, CY + 250), "big"), "b": record(box(CX + 100, CY - 250, CX + 250, CY + 250), "small")}
    removed, added, _, pivot = circle(pieces, (CX, CY), 50, 1.0)
    round_one = [x for x in added if x["parent_id"] == pivot]
    assert sorted(removed) == ["a", "b"] and len(round_one) == 1 and round_one[0]["contract_uid"] == "big"


def test_what_is_left_outside_the_circle_is_not_called_a_pivot(tmp_path):
    """A field marked pivot by hand, then drawn as a circle: the strip beside it must not stay 'pivot'."""
    edits = Edits(str(tmp_path / "e.sqlite"), ["شعير"], {"a": defaultdict(str)}, set())
    edits.save(["a"], {"cls": "ANN", "crop": "شعير", "irr": "pivot"}, None, by="someone")
    added = [{"uid": "round", "parent_id": "drawn-1"}, {"uid": "strip", "parent_id": "strip", "beside": True}]
    edits.save_shape("circle", ["a"], added, {"id": "drawn-1"}, {"round": ["a"], "strip": ["a"]}, by="someone")
    labels = edits.all()[0]
    assert labels["round"]["crop"] == labels["strip"]["crop"] == "شعير"
    assert not labels["round"]["irr"] and not labels["strip"]["irr"]


def test_a_neighbouring_pivot_that_is_only_grazed_stays_a_pivot():
    r = radius_of(50)
    other = dict(record(disc(80, dx=r + radius_of(80) - 20)), class_code=1, irr_auto="pivot", parent_id="n1")
    removed, added, _, pivot = circle({"a": record(disc(50)), "n": other}, (CX, CY), 50, 1.0)
    rest = [x for x in added if x["parent_id"] != pivot]
    assert sorted(removed) == ["a", "n"] and len(rest) == 1
    assert (rest[0]["class_code"], rest[0]["irr_auto"], rest[0]["parent_id"], rest[0]["beside"]) == (1, "pivot", "n1", False)
