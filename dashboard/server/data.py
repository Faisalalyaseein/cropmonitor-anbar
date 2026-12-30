"""The prepared files turned into what the page asks for: GeoJSON, the list of places, and NDVI tiles."""
import json
import math
import os

import geopandas as gpd
import pandas as pd
import numpy as np
import rasterio
import shapely
from rasterio.enums import Resampling
from rasterio.windows import from_bounds

from ..prepare.ndvi import HIGH, LOW

HALF = 20037508.342789244            # half the width of the web map, metres
SIMPLIFY_M = 4.0                     # less than half a satellite pixel
# the colours of the plugin's ndvi_ramp.qml
RAMP = [(-0.2, "5b4b38"), (0.0, "b9a47a"), (0.1, "e8dfc0"), (0.2, "f6f0a8"), (0.3, "cfe56a"), (0.4, "8fd14f"),
        (0.5, "4fb848"), (0.65, "229a3d"), (0.8, "0c6b2e"), (0.95, "03421d"), (1.0, "03421d")]


# name in the page: name in the prepared table (also used for the drawn pieces, shapes.py)
FIELD_COLUMNS = {"id": "uid", "k": "class_code", "in": "inside", "f": "is_field", "c": "certainty", "r": "reasons",
                 "irr": "irr_auto", "ha": "area_ha", "n": "nahia", "q": "qadaa", "sec": "sector_no", "secn": "sector_name",
                 "par": "parcel_no", "d": "dist_river_m", "run": "run", "cu": "contract_uid", "st": "status",
                 "g": "parent_id", "pin": "parent_inside_pct", "sp": "season_pattern", "pm": "permanent",
                 "nw": "ndvi_winter", "ns": "ndvi_summer", "nj": "ndvi_jan", "zp": "zone_project", "zs": "zone_sector"}


# Sentinel-2's ready-made true colour hits the top of red and green over bright desert, which shows as a flat yellow.
# Blue keeps its detail there, so for display the bright red and green are taken from it, then everything is darkened.
def tone(rgb):
    """(3, rows, cols) true colour as delivered -> what the map shows."""
    r, g, b = rgb.astype("float32")
    w = np.clip((r - 215) / 40, 0, 1)
    r = r * (1 - w) + np.clip(b * 1.30, 215, 255) * w
    w = np.clip((g - 215) / 40, 0, 1)
    g = g * (1 - w) + np.clip(b * 1.16, 202, 250) * w
    out = (np.stack([r, g, b]) / 255) ** 1.35 * np.array([0.90, 0.875, 0.86], "float32")[:, None, None] * 255
    return np.clip(out, 0, 255).astype("uint8")


def colour_table():
    """4 x 256 table: byte value of the NDVI copy -> red, green, blue, alpha."""
    values = LOW + (np.arange(256) - 1) / 254 * (HIGH - LOW)
    stops = [s for s, _ in RAMP]
    lut = np.zeros((4, 256), "uint8")
    for band in range(3):
        lut[band] = np.interp(values, stops, [int(c[band * 2:band * 2 + 2], 16) for _, c in RAMP])
    lut[3, 1:] = 255
    return lut


def features(frame, columns, decimals=2, simplify=SIMPLIFY_M):
    """GeoJSON bytes. `columns` = {name in the page: name in the table}. Coordinates in lon/lat, 5 decimals (about 1 m)."""
    geoms = frame.geometry.simplify(simplify, preserve_topology=True).to_crs(4326).values
    geoms = shapely.transform(geoms, lambda xy: np.round(xy, 5))
    for column in columns.values():                  # data prepared before, or a row added by hand, may lack one
        if column not in frame.columns:
            frame = frame.assign(**{column: None})
    table = frame[list(columns.values())]
    rows = json.loads(table.to_json(orient="values", force_ascii=False, double_precision=decimals))
    keys = list(columns)
    parts = []
    for row, geometry in zip(rows, shapely.to_geojson(geoms)):
        props = json.dumps(dict(zip(keys, row)), ensure_ascii=False, separators=(",", ":"))
        parts.append(f'{{"type":"Feature","properties":{props},"geometry":{geometry}}}')
    return ('{"type":"FeatureCollection","features":[' + ",".join(parts) + "]}").encode("utf-8")


def bounds_latlng(frame):
    """[[south, west], [north, east]] as Leaflet wants it."""
    w, s, e, n = frame.to_crs(4326).total_bounds
    return [[round(float(s), 5), round(float(w), 5)], [round(float(n), 5), round(float(e), 5)]]


class Data:
    def __init__(self, cfg):
        self.dir = cfg["data_dir"]
        path = os.path.join(self.dir, "manifest.json")
        if not os.path.isfile(path):
            raise FileNotFoundError(f"No prepared data in {self.dir}. Run first:  python -m dashboard.prepare")
        with open(path, encoding="utf-8") as f:
            self.manifest = json.load(f)
        fields = gpd.read_file(os.path.join(self.dir, self.manifest["fields_file"]))
        if self.manifest["contracts_file"]:
            contracts = gpd.read_file(os.path.join(self.dir, self.manifest["contracts_file"]))
        else:                                                        # prepared without a contracts file
            columns = ("contract_uid", "status", "cultivated_pct", "area_in_run_ha", "cultivated_ha", "run_area", "year",
                       "season", "nahia", "holder_name", "is_sample", "parcel_no", "sector_no", "sector_name", "declared_dunum",
                       "contract_no", "farmer_no", "division", "contract_type",
                       "file_no", "ifraz", "mother_name")
            contracts = gpd.GeoDataFrame({c: pd.Series(dtype=object) for c in columns}, geometry=[], crs=32638)
        nahiyas = gpd.read_file(cfg["admin"], layer="nahiya_adm3")
        qadaas = gpd.read_file(cfg["admin"], layer="qadaa_adm2")
        river = gpd.read_file(cfg["river"])
        for column in ("season_pattern", "permanent", "ndvi_winter", "ndvi_summer", "ndvi_jan"):     # older data
            if column not in fields:
                fields[column] = None
        for column in ("seen_pct", "ndvi_med", "savi_med", "season_path", "path_missing"):
            if column not in contracts:
                contracts[column] = None
        if self.manifest["contracts_file"]:
            fields = self._with_contract_status(fields, contracts)
        else:
            fields = fields.assign(status=None)
        self.pieces = self._places(fields, self.manifest["runs"])     # what a label is saved with
        self.contract_ids = set(contracts.contract_uid)
        self.frame = fields
        self.contracts = contracts                                   # as prepared, for the export
        self.nahiyas = nahiyas.to_crs(32638)                         # a drawn piece is placed with these
        self.river = shapely.union_all(river.to_crs(32638).geometry.values)
        self.pivot_sizes = cfg["pivot_sizes"]                        # dunum, offered by the circle tool
        self.lut = colour_table()
        self.images = {}                                              # (kind, year, season) -> its pictures
        for run in self.manifest["runs"]:
            for kind, key in (("ndvi", "ndvi"), ("tc", "truecolor")):
                tif = os.path.join(self.dir, run[key]) if run.get(key) else ""
                if os.path.isfile(tif):
                    with rasterio.open(tif) as src:
                        self.images.setdefault((kind, run["year"], run["season"]), []).append((tif, tuple(src.bounds)))
        self.zone_layers = {}                                        # outlines and names of the linked zone layers
        outlines = os.path.join(self.dir, "zones.gpkg")
        if os.path.isfile(outlines):
            Z = gpd.read_file(outlines).to_crs(32638)
            self.zone_layers = {kind: part.reset_index(drop=True) for kind, part in Z.groupby("kind")}
        self.extra = self.manifest.get("contract_extra") or []
        for column in ("zone_project", "zone_project_id", "zone_sector", "zone_sector_id"):
            for frame in (fields, contracts):
                if column not in frame:
                    frame[column] = ""
        for column in ("contract_no", "farmer_no", "division", "contract_type", "file_no", "ifraz", "mother_name", "official_id",
                       *[e["key"] for e in self.extra]):     # older data
            if column not in contracts:
                contracts[column] = ""
        Z_all = gpd.GeoDataFrame(pd.concat(list(self.zone_layers.values()), ignore_index=True), crs=32638) if self.zone_layers else []
        self.json = {
            "meta": json.dumps(self._meta(fields), ensure_ascii=False).encode("utf-8"),
            "fields": features(fields, FIELD_COLUMNS, decimals=4),            # 2 decimals would lose about 10 ha in total
            "contracts": features(contracts, {
                "id": "contract_uid", "st": "status", "pct": "cultivated_pct", "ha": "area_in_run_ha", "got": "cultivated_ha",
                "a": "run_area", "y": "year", "s": "season", "seen": "seen_pct", "nv": "ndvi_med", "sv": "savi_med", "n": "nahia", "holder": "holder_name", "sample": "is_sample", "cn": "contract_no", "fn": "farmer_no", "fno": "file_no", "ifz": "ifraz", "div": "division", "ct": "contract_type", "mom": "mother_name", "par": "parcel_no", "sec": "sector_no", "secn": "sector_name", "dec": "declared_dunum",
                "oid": "official_id", "pth": "season_path", "pmiss": "path_missing", "zp": "zone_project", "zs": "zone_sector", **{e["key"]: e["key"] for e in self.extra}}),
            "zones": features(Z_all, {"name": "name", "code": "code", "kind": "kind"}) if len(Z_all) else b'{"type":"FeatureCollection","features":[]}',
            "nahiyas": features(nahiyas.to_crs(32638), {"name": "adm3_name", "ar": "adm3_name1", "q": "adm2_name"}),
            "qadaas": features(qadaas.to_crs(32638), {"name": "adm2_name", "ar": "adm2_name1"}),
            "river": features(river.to_crs(32638), {"name": "name"}),
        }

    @staticmethod
    def _places(fields, runs):
        dates = {r["run"]: (r["image_start"], r["image_end"]) for r in runs}
        points = fields.geometry.representative_point()
        return {uid: {"run": run, "run_area": area, "year": int(year), "season": season, "contract_uid": contract,
                      "x": round(float(p.x), 1), "y": round(float(p.y), 1), "area_ha": round(float(ha), 4),
                      "image_start": dates[run][0], "image_end": dates[run][1]}
                for uid, run, area, year, season, contract, p, ha in zip(fields.uid, fields.run, fields.run_area, fields.year,
                                                                        fields.season, fields.contract_uid, points, fields.area_ha)}

    @staticmethod
    def _with_contract_status(fields, contracts):
        """The status of the contract each inside piece belongs to, taken from the same area, year and season."""
        keys = ["contract_uid", "run_area", "year", "season"]
        status = contracts[keys + ["status"]].drop_duplicates(keys)
        return gpd.GeoDataFrame(fields.merge(status, on=keys, how="left"), geometry="geometry", crs=fields.crs)

    def _meta(self, fields):
        places = []
        for name, group in fields.groupby("nahia"):
            q = group.qadaa.iloc[0]
            periods = sorted({f"{int(y)}|{s}" for y, s in zip(group.year, group.season)})   # when this place was analysed
            places.append({"nahia": name, "nahia_ar": group.nahia_ar.iloc[0], "qadaa": q, "qadaa_ar": group.qadaa_ar.iloc[0],
                           "bounds": bounds_latlng(group), "periods": periods})
        return {
            "made": self.manifest["made"],
            "sample_names": self.manifest["sample_names"],
            "has_contracts": bool(self.manifest["contracts_file"]),
            "extra": self.extra,
            "zones": {kind: sorted(set(part["name"])) for kind, part in self.zone_layers.items()},
            "min_field_ha": self.manifest["min_field_ha"],
            "runs": [self._run_meta(r, fields[fields.run == r["run"]]) for r in self.manifest["runs"]],
            "places": sorted(places, key=lambda p: (p["qadaa_ar"], p["nahia_ar"])),
            "bounds": bounds_latlng(fields),
        }

    def _run_meta(self, run, group):
        """What the page says about a run's pictures: where it is, its dates, and which pictures there are."""
        out = {k: run[k] for k in ("run", "area", "year", "season", "image_start", "image_end")}
        out["partial"] = bool(run.get("farm_blocks_only"))          # ground away from the contracts was not analysed
        one = len(group) and group.nahia.nunique() == 1
        out["name"] = (group.nahia_ar.iloc[0] if one else group.qadaa_ar.mode().iloc[0]) if len(group) else run["area"]
        out["bounds"] = bounds_latlng(group) if len(group) else None
        out["ndvi"] = bool(run.get("ndvi") and os.path.isfile(os.path.join(self.dir, run["ndvi"])))
        out["truecolor"] = bool(run.get("truecolor") and os.path.isfile(os.path.join(self.dir, run["truecolor"])))
        return out

    def tile(self, kind, year, season, z, x, y):
        """PNG of one map tile of that year's and season's picture (kind: ndvi or tc), or None when none covers it."""
        if not (0 <= z <= 19 and 0 <= x < 2 ** z and 0 <= y < 2 ** z):
            return None
        size = 2 * HALF / 2 ** z
        left, top = -HALF + x * size, HALF - y * size
        right, bottom = left + size, top - size
        colour = kind == "tc"
        out = np.zeros((3 if colour else 1, 256, 256), "uint8")
        seen = np.zeros((256, 256), bool)
        for tif, (w, s, e, n) in self.images.get((kind, year, season), ()):
            if right <= w or left >= e or top <= s or bottom >= n:
                continue
            # the part of the tile this image covers, in tile pixels
            col0 = max(0, math.floor((w - left) / size * 256))
            col1 = min(256, math.ceil((e - left) / size * 256))
            row0 = max(0, math.floor((top - n) / size * 256))
            row1 = min(256, math.ceil((top - s) / size * 256))
            if col1 <= col0 or row1 <= row0:
                continue
            step = size / 256
            with rasterio.open(tif) as src:
                window = from_bounds(left + col0 * step, top - row1 * step, left + col1 * step, top - row0 * step, src.transform)
                shape = (row1 - row0, col1 - col0)
                part = src.read(window=window, out_shape=(src.count, *shape), boundless=True, fill_value=0,
                                resampling=Resampling.bilinear if colour else Resampling.nearest)
                there = (src.read_masks(1, window=window, out_shape=shape, boundless=True, resampling=Resampling.nearest) > 0
                         if colour else part[0] > 0)
            take = there & ~seen[row0:row1, col0:col1]
            out[:, row0:row1, col0:col1][:, take] = part[:, take]
            seen[row0:row1, col0:col1] |= take
        if not seen.any():
            return None
        rgba = np.concatenate([tone(out), (seen * 255).astype("uint8")[None]]) if colour else self.lut[:, out[0]]
        with rasterio.io.MemoryFile() as memory:
            with memory.open(driver="PNG", width=256, height=256, count=4, dtype="uint8") as png:
                png.write(rgba)
            return memory.read()
