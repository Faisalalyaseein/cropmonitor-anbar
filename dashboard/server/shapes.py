"""Shapes that a person draws over the detected fields: a pivot circle, a cut along a line, a merge, a new piece.

The prepared fields are never written. An operation says which pieces it takes away and which new ones it puts in their
place; what is shown is the prepared pieces with the saved operations replayed in order. A line only divides the pieces
it meets and a merge is their union, so neither adds nor loses planted ground. A circle makes one field with the standard
round shape, so bare gaps inside it count as part of the pivot (the detected green is kept beside it). All work is in
metres (UTM 38N). Contract boundaries themselves never change.
"""
import json
import math
import os
import threading
import uuid

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from rasterio.features import rasterize
from rasterio.transform import from_origin
from scipy.signal import fftconvolve
from shapely.ops import split

from . import newcontract
from .accounts import Refused
from ..prepare import zones
from .data import FIELD_COLUMNS, features
from .edits import CONFIDENCE, SOURCES

CRS = 32638
DUNUM_M2 = 2500.0
SMALL_M2 = 500.0              # 0.2 dunum: a smaller remainder joins its neighbour instead of becoming a field
MERGE_GAP_M = 20.0            # a path or a canal between two parts of one field
CROP_CLASSES = (1, 2, 3)
DRAWN = 12                    # drawn by a person where nothing was detected: not counted until a class is entered
CUTTABLE = CROP_CLASSES + (DRAWN,)
MAX_DRAW_M2 = 2000 * 10000.0
MAX_DRAW_AWAY_M = 10000.0      # farther than this from every detected piece: outside what was analysed
NEIGHBOUR = 0.25              # a circle covering less of a field than this has only grazed a neighbour
MAX_TARGETS = 500
MAX_LINE_POINTS = 200


MAX_AROUND, MIN_EDGE = 0.45, 0.45


def radius_of(dunum):
    return math.sqrt(dunum * DUNUM_M2 / math.pi)


def polygons(geom):
    """The polygons in a geometry, whatever a cut returned."""
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type == "Polygon":
        return [geom]
    return [p for part in getattr(geom, "geoms", []) for p in polygons(part)]


def joined(parts):
    return parts[0] if len(parts) == 1 else shapely.union_all(parts)


def without_crumbs(parts):
    """Parts under SMALL_M2 go with the largest one, so that no ground is lost and no crumbs become fields."""
    parts = sorted(parts, key=lambda p: p.area, reverse=True)
    big = [p for p in parts[1:] if p.area >= SMALL_M2]
    small = [p for p in parts[1:] if p.area < SMALL_M2]
    return [joined([parts[0], *small]), *big]


def reasons(records, drop=()):
    out = []
    for r in records:
        out += [w for w in str(r.get("reasons") or "").split(",") if w and w not in drop and w not in out]
    return ",".join(out)


def piece(source, geom, min_field_ha, **changes):
    r = dict(source, **changes)
    r["geometry"] = geom
    r["uid"] = "e" + uuid.uuid4().hex[:15]
    r["area_ha"] = round(geom.area / 10000.0, 6)
    r["cultivated"] = int(r["class_code"] in CROP_CLASSES)
    r["is_field"] = int(r["cultivated"] == 1 and r["area_ha"] >= min_field_ha)
    r["certainty"] = "review" if r["reasons"] and r["is_field"] else "auto"
    if not r.get("parent_id"):
        r["parent_id"] = r["uid"]
    return r


# ---------- the three tools: each returns (ids taken away, new pieces, {new id: ids it came from}) ----------

def contract_of(r):
    return r["contract_uid"] if isinstance(r["contract_uid"], str) and r["contract_uid"] else None


def circle(pieces, centre, size, min_field_ha, replace=None):
    """A pivot is one field with the standard round shape. The green outside the circle stays as ordinary fields.
    `replace`: a pivot drawn before that this circle corrects."""
    if replace and not (pieces.get(replace) or {}).get("pivot_size"):
        raise Refused("المحور اللي تعدله ما موجود. حدّث الصفحة")
    disc = shapely.Point(centre).buffer(radius_of(size), quad_segs=32)
    full = disc.area
    for uid, r in pieces.items():                              # an earlier drawn pivot keeps its ground
        if uid != replace and r.get("pivot_size") and r["geometry"].intersects(disc):
            disc = disc.difference(r["geometry"])
    if disc.area < 0.9 * full:
        raise Refused("الدائرة تتقاطع هواي ويا محور مرسوم قبل")
    pivot = "drawn-" + uuid.uuid4().hex[:12]
    removed, added, came_from, groups = [], [], {}, {}
    for uid, r in pieces.items():
        if r["class_code"] not in CUTTABLE or (r.get("pivot_size") and uid != replace) or not r["geometry"].intersects(disc):
            continue
        covered = sum(p.area for p in polygons(r["geometry"].intersection(disc)))
        if covered < SMALL_M2:
            continue
        removed.append(uid)
        groups.setdefault((r["run"], contract_of(r)), []).append((uid, r, covered))
        outside = polygons(r["geometry"].difference(disc))
        if sum(p.area for p in outside) >= SMALL_M2:          # what is left is an ordinary field to be classified
            # a field the circle only grazes is a neighbour and stays what it was (it may be a pivot itself);
            # a field that is largely inside was the pivot plus what grew beside it, and that rest is no pivot
            beside = uid == replace or covered >= NEIGHBOUR * r["geometry"].area
            changes = {"class_code": DRAWN if r["class_code"] == DRAWN else 3, "class": "field", "irr_auto": "", "parent_id": None,
                       "reasons": reasons([r], drop=("pivot_probable",))} if beside else \
                      {"parent_id": r["parent_id"] if r["class_code"] in (1, 2) else None}
            for part in without_crumbs(outside):
                if uid == replace:
                    changes.update(pivot_size=None, green_ha=None)
                new = piece(r, part, min_field_ha, beside=bool(beside),
                            parent_inside_pct=100.0 if contract_of(r) else 0.0, **changes)
                added.append(new)
                came_from[new["uid"]] = [uid]
    if replace and replace not in removed:
        raise Refused("الدائرة الجديدة بعيدة عن المحور القديم")
    area = {key: sum(c for _, _, c in items) for key, items in groups.items()}
    green = sum(area.values())
    if green < 0.5 * disc.area:
        raise Refused("أقل من نصف الدائرة خضرة. حرّك المركز أو صغّر الحجم")
    # the pivot is one field: it belongs where most of its green is (contract boundaries themselves never change)
    main = max(area, key=area.get)
    uid, source, _ = max(groups[main], key=lambda i: i[2])
    inside_share = round(100 * sum(a for (_, contract), a in area.items() if contract) / green, 1)
    new = piece(source, disc, min_field_ha, class_code=1, **{"class": "pivot"}, irr_auto="pivot", parent_id=pivot,
                pivot_size=size, green_ha=round(green / 10000.0, 6), parent_inside_pct=inside_share,
                reasons=reasons([r for items in groups.values() for _, r, _ in items], drop=("pivot_probable",)))
    added.append(new)
    came_from[new["uid"]] = [uid]                              # what was entered on its main part stays with it
    return removed, added, came_from, pivot


def fit(pieces, point, sizes):
    """The standard circle that best matches the green around a clicked point: (size, centre, share of it that is green).

    A circle fits when it is mostly green, its rim is green just inside, and there is no green just outside. Green
    stuck to one side (a neighbouring field) only spoils that side of the rim, so the pivot is still found."""
    step = 5.0
    reach = 2 * radius_of(max(sizes)) + 40
    around = shapely.Point(point).buffer(reach)
    green = [r["geometry"] for r in pieces.values()
             if r["class_code"] in CROP_CLASSES and not r.get("pivot_size") and r["geometry"].intersects(around)]
    if not green:
        return None
    n = int(2 * reach / step) + 1
    left, top = point[0] - reach, point[1] + reach
    grid = rasterize(green, out_shape=(n, n), transform=from_origin(left, top, step, step), dtype="uint8").astype("float32")
    rows, cols = np.mgrid[0:n, 0:n]
    away = np.hypot(left + (cols + .5) * step - point[0], top - (rows + .5) * step - point[1])
    found = []
    for size in sizes:
        r = radius_of(size)
        k = int((r + 30) / step) + 1
        y, x = np.mgrid[-k:k + 1, -k:k + 1] * step
        d = np.hypot(x, y)
        share = lambda mask: fftconvolve(grid, mask.astype("float32"), mode="same") / mask.sum()
        cover, inner, outer = share(d <= r), share((d > r - 15) & (d <= r)), share((d > r + 5) & (d <= r + 30))
        score = cover + inner - outer
        # the click must be inside the circle, the circle must be green, and its surroundings clearly less so: in
        # ground that is green everywhere any circle would "fit" (limits chosen on the Anbar 2026 winter fields)
        score[(away > 0.9 * r) | (cover < 0.8) | (outer > MAX_AROUND) | (inner - outer < MIN_EDGE)] = -9
        row, col = np.unravel_index(np.argmax(score), score.shape)
        if score[row, col] > 1.0:
            found.append((float(score[row, col]), size, (left + (col + .5) * step, top - (row + .5) * step), float(cover[row, col])))
    if not found:
        return None
    _, size, centre, cover = max(found)
    return size, centre, round(100 * min(cover, 1.0))


def cut(pieces, line, targets, min_field_ha):
    """`targets`: the chosen pieces, or none for every field the line crosses."""
    line = shapely.LineString(line)
    removed, added, came_from = [], [], {}
    for uid in targets or list(pieces):
        r = pieces[uid]
        if r["class_code"] not in CUTTABLE or not r["geometry"].intersects(line):
            continue
        parts, divided = [], False
        for polygon in polygons(r["geometry"]):
            result = polygons(split(polygon, line))
            divided = divided or len(result) > 1
            parts += result
        parts = without_crumbs(parts) if divided else []
        if len(parts) < 2:
            continue
        removed.append(uid)
        keep_parent = r["class_code"] in (1, 2)               # two crops under one pivot stay one pivot
        for part in parts:
            new = piece(r, part, min_field_ha, parent_id=r["parent_id"] if keep_parent else None)
            added.append(new)
            came_from[new["uid"]] = [uid]
    if not removed:
        raise Refused("الخط ما قسم أي قطعة. لازم يعبر القطعة من طرف لطرف")
    return removed, added, came_from


def merge(pieces, targets, min_field_ha):
    if len(targets) < 2:
        raise Refused("اختار قطعتين أو أكثر")
    records = [pieces[uid] for uid in targets]
    if len({r["run"] for r in records}) > 1:
        raise Refused("القطع من تشغيلين مختلفين")
    if len({r["contract_uid"] for r in records}) > 1:
        raise Refused("ما يندمج: حدود العقود ما تتغير. الدمج داخل نفس العقد أو خارج العقود")
    reached, rest = [records[0]], records[1:]
    while rest:
        near = [r for r in rest if any(r["geometry"].distance(x["geometry"]) <= MERGE_GAP_M for x in reached)]
        if not near:
            raise Refused(f"القطع متباعدة (أكثر من {MERGE_GAP_M:.0f} متر)")
        reached += near
        rest = [r for r in rest if not any(r is x for x in near)]
    largest = max(records, key=lambda r: (r["class_code"] in CROP_CLASSES, r["area_ha"]))      # detected green wins over a drawing
    new = piece(largest, shapely.union_all([r["geometry"] for r in records]), min_field_ha, reasons=reasons(records),
                parent_id=largest["parent_id"] if largest["class_code"] in (1, 2) else None,
                dist_river_m=min(r["dist_river_m"] for r in records))
    return list(targets), [new], {new["uid"]: list(targets)}


def draw(pieces, ring, contracts, nahiyas, river, min_field_ha):
    """A new piece where the detection missed ground. What already belongs to a piece stays with it, so nothing is
    counted twice; the rest is cut at the contract boundaries like the detected fields."""
    outline = shapely.Polygon(ring)
    if not outline.is_valid:
        raise Refused("خطوط الرسم تعبر بعضها. ارسم الحدود بالترتيب حول الأرض")
    if outline.area < SMALL_M2:
        raise Refused("الرسم صغير هواي")
    if outline.area > MAX_DRAW_M2:
        raise Refused("الرسم كبير هواي. قسمه لأكثر من رسم")
    records = list(pieces.values())
    if not records:
        raise Refused("ما أكو نتائج لهاي السنة وهذا الموسم")
    tree = shapely.STRtree([r["geometry"] for r in records])
    if records[tree.nearest(outline)]["geometry"].distance(outline) > MAX_DRAW_AWAY_M:
        raise Refused("المكان برا المناطق المحللة")
    rest = outline
    for i in tree.query(outline, predicate="intersects"):
        rest = rest.difference(records[i]["geometry"])
    free = [p for p in polygons(rest) if p.area >= SMALL_M2]
    if not free:
        raise Refused("المكان مغطى بقطع موجودة. اضغط على القطعة حتى تصنفها، أو قصها إذا تحتاج")
    parts = []                                                 # (contract row or None, polygon)
    for part in free:
        for row in contracts.itertuples():
            if not row.geometry.intersects(part):
                continue
            parts += [(row, p) for p in polygons(part.intersection(row.geometry)) if p.area >= SMALL_M2]
            part = part.difference(row.geometry)
        parts += [(None, p) for p in polygons(part) if p.area >= SMALL_M2]
    added = []
    for row, geom in parts:
        near = records[tree.nearest(geom)]
        inner = geom.representative_point()
        outside = row is None
        changes = {"class_code": DRAWN, "class": "drawn", "irr_auto": "", "parent_id": None, "review_flag": "",
                   "comp_id": None, "pivot_size": None, "green_ha": None, "beside": False,
                   "contract_uid": "" if outside else row.contract_uid, "inside": int(not outside),
                   "parent_inside_pct": 0.0 if outside else 100.0, "status": None if outside else row.status,
                   "sector_no": None if outside else row.sector_no, "sector_name": None if outside else row.sector_name,
                   "parcel_no": None if outside else row.parcel_no,
                   "reasons": "", "season_pattern": "unknown", "permanent": 0,
                   "ndvi_winter": None, "ndvi_summer": None, "ndvi_jan": None,
                   "dist_river_m": round(float(shapely.distance(geom, river)), 1)}
        place = nahiyas[nahiyas.intersects(inner)]
        if len(place):
            found = place.iloc[0]
            changes.update(nahia=found["adm3_name"], nahia_ar=found["adm3_name1"],
                           qadaa=found["adm2_name"], qadaa_ar=found["adm2_name1"])
        added.append(piece(near, geom, min_field_ha, **changes))
    return added


# ---------- a permanent cover is the same in both seasons ----------

PERMANENT_CLASSES = ("PER", "REE", "NAT")
PERMANENT_CROPS = ("برسيم وجت",)
MOSTLY = 0.6                              # this much of the other season's piece lies inside the one that was classified


def is_permanent(cls, crop):
    return cls in PERMANENT_CLASSES or (cls == "ANN" and crop in PERMANENT_CROPS)


def twins(pieces, uid):
    """The other season's pieces of the same year on the same ground as `uid`: (those mostly inside it, how many only
    touch it in part). A large field is never settled by a small patch of it."""
    mine = pieces.get(uid)
    if not mine:
        return [], 0
    inside, partly = [], 0
    for other, r in pieces.items():
        if r["year"] != mine["year"] or r["season"] == mine["season"] or r["class_code"] not in CROP_CLASSES:
            continue
        if not r["geometry"].intersects(mine["geometry"]):
            continue
        shared = r["geometry"].intersection(mine["geometry"]).area
        if shared >= MOSTLY * r["geometry"].area:
            inside.append(other)
        elif shared >= MOSTLY * mine["geometry"].area:
            partly += 1
    return inside, partly


def follow(pieces, uids, change, before):
    """What a classification does to the other season. `before`: the labels as they were.
    Returns ({uid: change to apply to it}, how many candidates had only a larger piece in the other season)."""
    if "cls" not in change:
        return {}, 0
    now = (change["cls"], change.get("crop", ""))
    out, larger = {}, 0
    for uid in uids:
        mine = pieces.get(uid)
        old = before.get(uid) or {}
        was = (old.get("cls", ""), old.get("crop", ""))
        settles = bool(mine) and mine.get("permanent") == 1 and is_permanent(*now)
        if not settles and not is_permanent(*was):
            continue
        inside, partly = twins(pieces, uid)
        for other in inside:
            theirs = before.get(other) or {}
            label = (theirs.get("cls", ""), theirs.get("crop", ""))
            followed = is_permanent(*was) and label == was          # it got its label from this piece last time
            if other in uids or not (followed or (settles and label[0] in ("", "UND"))):
                continue                                             # what a person said about it stays
            out[other] = change if is_permanent(*now) else {"cls": "UND"}
        if settles and not inside and partly:
            larger += 1
    return out, larger


# ---------- the saved operations ----------

def stored(record):
    """A piece as it is written in the file."""
    out = {}
    for key, value in record.items():
        if key == "geometry":
            out[key] = shapely.to_wkb(value, hex=True)
        elif hasattr(value, "item"):                          # a numpy number
            out[key] = value.item()
        else:
            out[key] = value
        if isinstance(out[key], float) and math.isnan(out[key]):
            out[key] = None
    return out


def loaded(record):
    return dict(record, geometry=shapely.from_wkb(record["geometry"]))


class Shapes:
    def __init__(self, data, edits, sizes, min_field_ha):
        self.data, self.edits, self.sizes, self.min_field_ha = data, edits, list(sizes), min_field_ha
        self.base = {r["uid"]: r for r in data.frame.to_dict("records")}
        self.runs = {r["run"]: r for r in data.manifest["runs"]}
        self.folder = os.path.dirname(os.path.abspath(edits.path))
        self.anbar = shapely.union_all(data.nahiyas.geometry.values).buffer(500)
        edits.source_numbers = {uid: str(number) for uid, number in zip(data.contracts.contract_uid, data.contracts.contract_no)
                                if isinstance(number, str) and number}
        self.lock = threading.Lock()                          # one drawing operation at a time
        self.refresh()

    def _place(self, r):
        point = r["geometry"].representative_point()
        run = self.runs[r["run"]]
        return {"run": r["run"], "run_area": r["run_area"], "year": int(r["year"]), "season": r["season"],
                "contract_uid": r["contract_uid"], "x": round(point.x, 1), "y": round(point.y, 1),
                "area_ha": round(float(r["area_ha"]), 4), "image_start": run["image_start"], "image_end": run["image_end"]}

    def refresh(self):
        """Replay the saved operations over the prepared pieces."""
        current, pivots, orphaned = dict(self.base), {}, 0
        how = {}                                              # drawn piece -> the operation that made it
        ever = {}
        contracts = {c["batch"]: dict(c, geometry=shapely.from_wkb(c["geom"])) for c in self.edits.new_contracts()}
        for op in self.edits.shape_ops():
            for r in op["added"]:
                ever[r["uid"]] = r
            if not all(uid in current for uid in op["removed"]) or not all(r["run"] in self.runs for r in op["added"]):
                if op["tool"] == "contract" and op["batch"] in contracts:     # new engine results: cut them again
                    removed, added, _ = newcontract.split(current, contracts[op["batch"]], self.min_field_ha, piece, polygons,
                                                          without_crumbs, SMALL_M2, fixed=True)
                    for uid in removed:
                        del current[uid]
                    current.update({r["uid"]: r for r in added})
                    ever.update({r["uid"]: r for r in added})
                    how.update({r["uid"]: {"ed": "contract", "at": op["at"], "who": op["by"], "src": ""} for r in added})
                    continue
                orphaned += 1                                 # a new engine run no longer has what this was drawn on
                continue
            for uid in op["removed"]:
                del current[uid]
            current.update({r["uid"]: loaded(r) for r in op["added"]})
            for r in op["added"]:
                disc = op["pivot"] if op["pivot"] and r["parent_id"] == op["pivot"]["id"] else {}
                how[r["uid"]] = {"ed": op["tool"], "at": op["at"], "who": op["by"], "src": disc.get("source", "")}
            if op["pivot"]:
                pivots[op["pivot"]["id"]] = dict(op["pivot"], by=op["by"], at=op["at"])
        alive = {r["parent_id"] for r in current.values()}
        self.current, self.how = current, how
        self.added = {uid: r for uid, r in current.items() if uid not in self.base}
        self.pivots = [p for key, p in pivots.items() if key in alive]
        self.orphaned = orphaned
        self.contracts = list(contracts.values())
        self.contract_rows = newcontract.rows(self.contracts, current, self.data.manifest["runs"], self.data.nahiyas,
                                              CROP_CLASSES)
        status = {(r["contract_uid"], r["run_area"], r["year"], r["season"]): r["status"] for r in self.contract_rows}
        for r in current.values():                            # the pieces under an added contract carry its state
            if isinstance(r["contract_uid"], str) and r["contract_uid"].startswith("new-"):
                r["status"] = status.get((r["contract_uid"], r["run_area"], int(r["year"]), r["season"]))
        self.edits.contracts = set(self.data.contract_ids) | {c["uid"] for c in self.contracts}
        places = {uid: place for uid, place in self.data.pieces.items() if uid in current}
        places.update({uid: self._place(r) for uid, r in self.added.items()})
        self.edits.pieces = places
        self.edits.known = set(self.base) | set(ever)

    def _geojson(self, records):
        """Drawn pieces in the shape the page reads fields in."""
        if not records:
            return {"type": "FeatureCollection", "features": []}
        frame = gpd.GeoDataFrame(list(records), geometry="geometry", crs=CRS)
        for column in ("pivot_size", "green_ha", "season_pattern", "permanent", "ndvi_winter", "ndvi_summer",
                       "ndvi_jan"):                                          # not every piece carries them
            if column not in frame.columns:
                frame[column] = None
        frame = zones.assign(frame, self.data.zone_layers)       # a drawn or cut piece is placed by its own shape
        made = [self.how.get(r["uid"], {}) for r in records]
        for column in ("ed", "at", "who", "src"):
            frame[column] = [m.get(column) for m in made]
        columns = dict(FIELD_COLUMNS, pv="pivot_size", green="green_ha", ed="ed", at="at", who="who", src="src")
        return json.loads(features(frame, columns, decimals=4, simplify=0.5))

    def state(self):
        """What the page needs to show the drawn shapes over the prepared ones."""
        return {"removed": [uid for uid in self.base if uid not in self.current],
                "added": self._geojson(list(self.added.values())), "pivots": self.pivots, "orphaned": self.orphaned,
                "contracts": self._contracts_geojson()}

    def _contracts_geojson(self):
        if not self.contract_rows:
            return {"type": "FeatureCollection", "features": []}
        columns = dict(newcontract.COLUMNS, **newcontract.ADDED)
        frame = zones.assign(newcontract.frame_of(self.contract_rows), self.data.zone_layers)
        columns.update(zp="zone_project", zs="zone_sector")
        return json.loads(features(frame, columns, simplify=0.0))

    # ---------- a contract added by hand ----------
    def locate(self, body):
        """A place typed as coordinates, or clicked on the map, in every form."""
        if "lat" in body:
            point = newcontract.to_points("ll", [[body.get("lat"), body.get("lng")]]).iloc[0]
        else:
            point = newcontract.to_points(body.get("crs"), [[body.get("x"), body.get("y")]]).iloc[0]
        return newcontract.describe(point, self.anbar)

    def _contract_plan(self, body):
        """The outline and what is around it. Nothing is saved, and no details are needed yet."""
        if not len(self.data.contracts):
            raise Refused("أضف ملف العقود أولاً (زر «ملف العقود» بـ QGIS)")
        outline = newcontract.outline_of(body.get("crs"), body.get("points"))
        if not self.anbar.intersects(outline.representative_point()):
            raise Refused("المكان برا الأنبار. تأكد من الزون (38N أو 37N) ومن ترتيب X و Y")
        frames = [self.data.contracts.drop_duplicates("contract_uid")]
        if self.contracts:
            frames.append(newcontract.frame_of([{"contract_uid": c["uid"], "sector_no": c["sec"], "parcel_no": c["par"],
                                                 "geometry": c["geometry"]} for c in self.contracts]))
        share, others = newcontract.overlaps(outline, frames)
        if share > newcontract.TAKEN:
            o = others[0]
            raise Refused(f"هذا المكان مسجل أصلاً بعقد (مقاطعة {o['sec'] or 'غير مسجلة'}، قطعة {o['par'] or 'غير مسجلة'})")
        return outline, share, others

    def contract_preview(self, body):
        with self.lock:
            outline, share, others = self._contract_plan(body)
            place = newcontract.place_of(outline, self.data.nahiyas)
            warnings = []
            if share > 0.05:
                who = "، ".join(f"قطعة {o['par'] or '؟'} ({o['share']}%)" for o in others)
                warnings.append(f"{share:.0%} من المساحة فوق عقود موجودة: {who}. الأرض المشتركة تبقى للعقد القديم")
            attrs = body.get("attrs") if isinstance(body.get("attrs"), dict) else {}
            par, sec = str(attrs.get("par") or "").strip(), str(attrs.get("sec") or "").strip()
            if par:
                C = self.data.contracts
                same = C[(C.parcel_no.astype(str).str.replace(r"\.0$", "", regex=True) == par) & (C.nahia == place["nahia"])]
                if sec:
                    same = same[same.sector_no.astype(str).str.split(" ").str[0].str.replace(r"\.0$", "", regex=True) == sec]
                if len(same):
                    warnings.append(f"أكو {same.contract_uid.nunique()} عقد بنفس رقم القطعة"
                                    + (" والمقاطعة" if sec else "") + " بهاي الناحية. تأكد إنه مو مسجل")
            corners = gpd.GeoSeries([outline], crs=CRS).to_crs(4326).iloc[0]
            return {"geometry": json.loads(shapely.to_geojson(corners)), "dunum": round(outline.area / DUNUM_M2, 1),
                    "nahia_ar": place["nahia_ar"], "qadaa_ar": place["qadaa_ar"], "warnings": warnings}

    def contract_add(self, body, by):
        with self.lock:
            outline, _, _ = self._contract_plan(body)
            contract = dict(newcontract.attributes(body.get("attrs")), uid=newcontract.new_id(), geometry=outline)
            if self.edits.number_owner(contract["number"]):
                raise Refused(f"رقم العقد {contract['number']} مسجل لعقد آخر. الرقم الرسمي ما يتكرر")
            removed, added, came_from = newcontract.split(self.current, contract, self.min_field_ha, piece, polygons,
                                                          without_crumbs, SMALL_M2)
            geom, attrs = newcontract.stored(contract)
            self.edits.save_shape("contract", removed, [stored(r) for r in added], None, came_from, by,
                                  contract=(contract["uid"], geom, attrs))
            self.refresh()
            self.export()
            return contract["uid"]

    def contract_remove(self, uid, by):
        with self.lock:
            if not isinstance(uid, str):
                raise Refused("طلب غير صحيح")
            self.edits.undo(by, contract=uid)
            self.refresh()
            self.export()

    def shown(self, body):
        """The pieces of the year and season the page is looking at."""
        return {uid: r for uid, r in self.current.items()
                if str(r["year"]) == str(body.get("year")) and r["season"] == body.get("season")}

    def suggest(self, body):
        """The pivot circle that fits around a clicked point, for the page to show before anything is saved."""
        point = self._points([body.get("centre")], 1, 1)[0]
        with self.lock:
            found = fit(self.shown(body), point, self.sizes)
        if not found:
            raise Refused("ما لكيت دائرة واضحة هنا. اختار الحجم واسحب المركز على المحور")
        size, centre, green = found
        back = gpd.GeoSeries([shapely.Point(centre)], crs=CRS).to_crs(4326).iloc[0]
        return {"size": size, "lat": round(back.y, 6), "lng": round(back.x, 6), "green": green}

    # ---------- an operation asked for by the page ----------
    @staticmethod
    def _points(value, least, most):
        """[[lat, lng], ...] from the page, as UTM coordinates."""
        ok = (isinstance(value, list) and least <= len(value) <= most
              and all(isinstance(p, list) and len(p) == 2 and all(isinstance(v, (int, float)) and math.isfinite(v) for v in p)
                      and -90 <= p[0] <= 90 and -180 <= p[1] <= 180 for p in value))
        if not ok:
            raise Refused("النقاط غير صحيحة")
        points = gpd.GeoSeries([shapely.Point(lng, lat) for lat, lng in value], crs=4326).to_crs(CRS)
        return [(p.x, p.y) for p in points]

    def _targets(self, value):
        if value is None:
            return []
        if not isinstance(value, list) or len(value) > MAX_TARGETS or not all(isinstance(u, str) for u in value):
            raise Refused(f"اختار لحد {MAX_TARGETS} قطعة")
        if any(u not in self.current for u in value):
            raise Refused("أكو قطعة ما موجودة. حدّث الصفحة")
        return list(dict.fromkeys(value))

    def _plan(self, body):
        """Work one drawing operation out, saving nothing: (tool, pieces before, removed, added, came_from, pivot)."""
        tool = body.get("tool")
        shown = self.shown(body)
        pivot = None
        if tool == "circle":
            size = body.get("size")
            if size not in self.sizes:
                raise Refused("حجم المحور مو بالقائمة")
            centre = self._points([body.get("centre")], 1, 1)[0]
            replace = body.get("replace") or None
            if replace is not None and not isinstance(replace, str):
                raise Refused("طلب غير صحيح")
            removed, added, came_from, key = circle(shown, centre, size, self.min_field_ha, replace)
            lat, lng = body["centre"]
            pivot = {"id": key, "size": size, "lat": lat, "lng": lng, "radius": round(radius_of(size), 1),
                     "year": int(body["year"]), "season": body["season"], "x": round(centre[0], 1), "y": round(centre[1], 1)}
        elif tool == "cut":
            line = self._points(body.get("line"), 2, MAX_LINE_POINTS)
            targets = self._targets(body.get("uids"))
            shown = self.current if targets else shown
            removed, added, came_from = cut(shown, line, targets, self.min_field_ha)
        elif tool == "merge":
            shown = self.current
            removed, added, came_from = merge(shown, self._targets(body.get("uids")), self.min_field_ha)
        elif tool == "add":
            ring = self._points(body.get("ring"), 3, MAX_LINE_POINTS)
            contracts = self.data.contracts
            contracts = contracts[(contracts.year.astype(str) == str(body.get("year"))) & (contracts.season == body.get("season"))]
            mine = [r for r in self.contract_rows if str(r["year"]) == str(body.get("year")) and r["season"] == body.get("season")]
            if mine:
                contracts = gpd.GeoDataFrame(pd.concat([contracts, newcontract.frame_of(mine)], ignore_index=True), crs=CRS)
            added = draw(shown, ring, contracts, self.data.nahiyas, self.data.river, self.min_field_ha)
            removed, came_from = [], {}
        else:
            raise Refused("طلب غير صحيح")
        return tool, shown, removed, added, came_from, pivot

    def _warnings(self, tool, body, sources, added, pivot):
        """What a person should look at again before saving."""
        out, small = [], round(self.min_field_ha * 4, 1)
        if tool == "circle":
            disc = next(x for x in added if x["parent_id"] == pivot["id"])
            share = disc["green_ha"] / disc["area_ha"]
            if share < 0.8:
                out.append(f"بس {share:.0%} من الدائرة خضرة بالكشف الآلي")
            if not any(r.get("pivot_size") or r["class_code"] in (1, 2) for r in sources):
                out.append("الكشف الآلي ما شاف محور هنا، لا مؤكد ولا محتمل")
            elif not any(r.get("pivot_size") or r["class_code"] == 1 for r in sources):
                out.append("هنا محور محتمل بس، مو مؤكد")
            if len({contract_of(r) for r in sources}) > 1:
                out.append("الدائرة تعبر حدود عقد، وتنحسب للجزء الأكبر")
        if tool == "cut":
            tiny = sum(1 for x in added if x["area_ha"] < self.min_field_ha)
            if tiny:
                out.append(f"{tiny} جزء أصغر من {small:g} دونم وما ينعد حقل")
            if not body.get("uids") and len(sources) > 1:
                out.append(f"الخط يقص {len(sources)} قطع مرة وحدة")
        if tool == "add":
            drawn = shapely.Polygon(self._points(body.get("ring"), 3, MAX_LINE_POINTS)).area
            share = sum(x["area_ha"] for x in added) * 10000.0 / drawn
            if share < 0.9:
                out.append(f"{1 - share:.0%} من رسمك فوق قطع موجودة، فانشال منه")
            if len(added) > 1:
                out.append(f"يصير {len(added)} قطع، لأن حدود العقود أو القطع الموجودة تقسمه")
        if tool == "merge":
            labels = self.edits.all()[0]
            entered = [labels.get(u) for u in body.get("uids")]
            if any(entered) and (not all(entered) or len({(r["cls"], r["crop"], r["irr"]) for r in entered}) > 1):
                out.append("المدخلات على القطع مختلفة، فالقطعة الجديدة ترجع غير مصنفة")
            pivots = sum(1 for r in sources if r.get("pivot_size") or r["class_code"] == 1)
            if pivots:
                out.append("تدمج محور ويا غيره" if pivots < len(sources) else "تدمج أكثر من محور بقطعة وحدة")
        return out

    def preview(self, body):
        """What saving would do, for the person to confirm. Nothing is saved."""
        with self.lock:
            tool, shown, removed, added, _, pivot = self._plan(body)
            sources = [shown[uid] for uid in removed]
            return {"tool": tool, "removed": [{"id": uid, "ha": round(float(shown[uid]["area_ha"]), 4)} for uid in removed],
                    "added": self._geojson(added), "warnings": self._warnings(tool, body, sources, added, pivot)}

    def apply(self, body, by):
        """One drawing operation, saved. Returns what it did: {tool, removed, added}."""
        with self.lock:
            tool, _, removed, added, came_from, pivot = self._plan(body)
            if pivot:                                        # how the person knew it is a pivot
                pivot.update({k: body[k] for k, allowed in (("source", SOURCES), ("confidence", CONFIDENCE))
                              if body.get(k) in allowed})
            self.edits.save_shape(tool, removed, [stored(r) for r in added], pivot, came_from, by)
            self.refresh()
            self.export()
            return {"tool": tool, "removed": len(removed), "added": [r["uid"] for r in added]}

    def undo(self, by):
        with self.lock:
            records, holders, was_shape = self.edits.undo(by)
            if was_shape:
                self.refresh()
            self.export()
            return records, holders, was_shape

    # ---------- the GeoPackage copy, for QGIS and ArcGIS ----------
    def export(self):
        """The drawn shapes with what was entered on them. Rewritten after each change."""
        path = os.path.join(self.folder, "edits.gpkg")
        if not self.added and not os.path.exists(path):
            return
        labels = self.edits.all()[0]
        fields = [{"uid": uid, "run": r["run"], "nahia": r["nahia"], "contract_uid": r["contract_uid"],
                   "area_dunum": round(r["area_ha"] * 4, 1), "class_code": int(r["class_code"]),
                   "pivot_size": int(r["pivot_size"]) if r.get("pivot_size") else 0,
                   **{k: (labels.get(uid) or {}).get(k, "") for k in ("cls", "crop", "irr", "by", "at")},
                   "geometry": r["geometry"]} for uid, r in self.added.items()]
        temporary = os.path.join(self.folder, "_new_edits.gpkg")
        try:
            if os.path.exists(temporary):
                os.remove(temporary)
            columns = ["uid", "run", "nahia", "contract_uid", "area_dunum", "class_code", "pivot_size", "cls", "crop", "irr", "by", "at"]
            frame = gpd.GeoDataFrame(fields or None, columns=columns + ["geometry"], geometry="geometry", crs=CRS)
            frame.to_file(temporary, layer="edited_fields", driver="GPKG", engine="pyogrio",
                          geometry_type="MultiPolygon", promote_to_multi=True)
            os.replace(temporary, path)
        except OSError as error:                              # open in another program: the data itself is saved
            print(f"edits.gpkg was not updated: {error}")
