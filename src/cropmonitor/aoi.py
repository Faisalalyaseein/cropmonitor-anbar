"""Area of interest: a unit from a boundary layer (nahia, qadaa, irrigation project, sector...), several units, a rectangle, or a polygon file.

The boundary layer is replaceable (path, layer, name field, optional attribute filter), so an official layer can take the place of the default one.
Everything is returned in the run CRS (default EPSG:32638).
"""
import difflib
import os
from dataclasses import dataclass
from typing import List

import geopandas as gpd
import shapely
from shapely.geometry import box


@dataclass
class AOI:
    name: str
    geometry: object           # shapely geometry in the run CRS
    crs: int
    units: List[str]

    @property
    def area_ha(self) -> float:
        return self.geometry.area / 1e4


def load_boundary(cfg) -> gpd.GeoDataFrame:
    b = cfg["boundary"]
    path = cfg.path(b["path"])
    if not os.path.exists(path):
        raise FileNotFoundError(f"Boundary file not found: {path}")
    gdf = gpd.read_file(path, layer=b.get("layer"))
    for k, v in (b.get("filter") or {}).items():
        gdf = gdf[gdf[k] == v]
    if b["name_field"] not in gdf.columns:
        raise KeyError(f"Boundary layer has no field {b['name_field']!r}. Fields: {list(gdf.columns)}")
    return gdf.to_crs(cfg["crs"])


def list_units(cfg) -> List[str]:
    return sorted(load_boundary(cfg)[cfg["boundary"]["name_field"]].dropna().astype(str).unique())


def load_aoi(cfg) -> AOI:
    a = cfg["aoi"]
    crs = cfg["crs"]
    if "bbox" in a:
        minx, miny, maxx, maxy = a["bbox"]
        g = box(minx, miny, maxx, maxy)
        return AOI(a.get("name", "bbox"), g, crs, [])
    if "polygon_file" in a:
        p = cfg.path(a["polygon_file"])
        gdf = gpd.read_file(p, layer=a.get("layer")).to_crs(crs)
        return AOI(a.get("name", os.path.splitext(os.path.basename(p))[0]), shapely.union_all(list(gdf.geometry.values)), crs, [])
    gdf = load_boundary(cfg)
    field = cfg["boundary"]["name_field"]
    wanted = [a["unit"]] if "unit" in a else list(a["units"])
    names = gdf[field].astype(str)
    missing = [w for w in wanted if w not in set(names)]
    if missing:
        low = {n.lower(): n for n in set(names)}
        hints = {m: [low[k] for k in difflib.get_close_matches(m.lower(), list(low), n=3, cutoff=0.5)] for m in missing}
        raise ValueError(f"Unit(s) not found in field {field!r}: {hints}")
    sel = gdf[names.isin(wanted)]
    return AOI("+".join(wanted), shapely.union_all(list(sel.geometry.values)), crs, wanted)
