"""The other polygon layers a person linked (irrigation projects, sectors): which one each piece and contract is in.

A place belongs to the zone that holds a point inside it, so a field on a boundary is counted whole in one zone."""
import os

import geopandas as gpd
import pandas as pd
import shapely

from . import fields as colmap

CRS = "EPSG:32638"
KINDS = tuple(z[0] for z in colmap.ZONES)                    # "project", "sector"
COLUMNS = [f"zone_{kind}{part}" for kind in KINDS for part in ("", "_id")]


def _text(value):
    if value is None or (isinstance(value, float) and value != value):
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).strip()
    return "" if text in ("NULL", "None", "nan") else text


def load(settings, say=print):
    """{kind: frame of name, code, geometry} for the zone layers that can be read. A bad one is reported and left out."""
    out = {}
    for kind in KINDS:
        spec = (settings or {}).get(kind) or {}
        if not spec.get("path"):
            continue
        try:
            Z = gpd.read_file(spec["path"], layer=spec.get("layer") or None)
            if Z.crs is None:
                raise ValueError("the layer has no coordinate system")
            names, codes = spec.get("name"), spec.get("id")
            for column in (names, codes):
                if column and column not in Z.columns:
                    raise ValueError(f"the layer has no column '{column}'")
            if not names:
                raise ValueError("no name column was chosen")
            Z = Z.to_crs(CRS)
            frame = gpd.GeoDataFrame({"name": [_text(v) for v in Z[names]],
                                      "code": [_text(v) for v in Z[codes]] if codes else [""] * len(Z)},
                                     geometry=shapely.make_valid(shapely.force_2d(Z.geometry.values)), crs=CRS)
            frame = frame[~frame.geometry.is_empty & frame.geometry.notna() & (frame["name"] != "")].reset_index(drop=True)
            if not len(frame):
                raise ValueError("no polygon has a name")
            out[kind] = frame
        except Exception as error:                              # an extra layer never stops the dashboard
            say(f"the {kind} layer '{os.path.basename(spec['path'])}' was left out: {error}")
    return out


def assign(frame, zones):
    """The frame with the zone columns, each "" where no linked zone holds the place."""
    for column in COLUMNS:
        frame[column] = ""
    if not len(frame) or not zones:
        return frame
    points = frame.geometry.representative_point().values
    for kind, Z in zones.items():
        hit, zone = shapely.STRtree(Z.geometry.values).query(points, predicate="intersects")
        first = pd.Series(zone, index=hit).groupby(level=0).first()          # overlapping zones: the first one
        for column, source in ((f"zone_{kind}", "name"), (f"zone_{kind}_id", "code")):
            values = frame[column].to_numpy(dtype=object).copy()
            values[first.index.to_numpy()] = Z[source].to_numpy(dtype=object)[first.to_numpy()]
            frame[column] = values
    return frame


def outlines(zones):
    """One frame of all zones, to be drawn on the map."""
    parts = [Z.assign(kind=kind) for kind, Z in zones.items()]
    return gpd.GeoDataFrame(pd.concat(parts, ignore_index=True), crs=CRS) if parts else None
