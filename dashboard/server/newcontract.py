"""A contract that the contracts file does not have, added by hand from the coordinates of its corners.

The contracts file is never written: an added contract lives with the other entries (edits.py). The detected pieces
under it are cut at its boundary and belong to it, so that the same ground is not still counted as outside contracts.
Ground that an existing contract already covers stays with that contract. All work is in metres (UTM 38N).
"""
import hashlib
import json
import math
import uuid

import geopandas as gpd
import shapely

from .accounts import Refused

CRS = 32638
ZONES = {"38": 32638, "37": 32637, "ll": 4326}       # what a person may type: UTM 38N, UTM 37N, latitude and longitude
MAX_POINTS = 200
MIN_M2, MAX_M2 = 2500.0, 2000 * 10000.0              # one dunum to 2000 hectares
TAKEN = 0.8                                          # this much inside existing contracts: it is already registered
NEAR_PIECE_M = 2000.0                                # a run with a detected piece this close has looked at the ground
LAND = ["غير معروف", "صحراوي", "غير صحراوي"]
SOURCES = ["سجل رسمي", "عقد ورقي", "إفادة المتعاقد", "زيارة ميدانية", "غير محدد"]
TEXTS = {"name": 100, "number": 40, "farmer": 40, "file": 40, "ifraz": 40, "sec": 40, "secn": 100, "par": 40, "div": 60, "ct": 20, "law": 20, "note": 500}
COLUMNS = {"id": "contract_uid", "st": "status", "pct": "cultivated_pct", "ha": "area_in_run_ha", "got": "cultivated_ha",
           "a": "run_area", "y": "year", "s": "season", "n": "nahia", "holder": "holder_name", "sample": "is_sample",
           "cn": "contract_no", "fn": "farmer_no", "fno": "file_no", "ifz": "ifraz", "div": "division", "ct": "contract_type", "par": "parcel_no",
           "sec": "sector_no", "secn": "sector_name", "dec": "declared_dunum"}
ADDED = {"new": "added_by_hand", "by": "entered_by", "at": "entered_at", "land": "land", "law": "law", "src": "source",
         "note": "note", "nar": "nahia_ar", "qar": "qadaa_ar"}


def numbers(pair):
    ok = (isinstance(pair, list) and len(pair) == 2
          and all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in pair))
    if not ok:
        raise Refused("الإحداثيات مو أرقام صحيحة")
    return float(pair[0]), float(pair[1])


def to_points(crs, pairs):
    """What was typed -> shapely points in latitude and longitude. UTM pairs are (X, Y); the others (lat, long)."""
    if crs not in ZONES:
        raise Refused("نظام الإحداثيات مو معروف")
    values = [numbers(p) for p in pairs]
    if crs == "ll":
        if any(not (-90 <= a <= 90 and -180 <= b <= 180) for a, b in values):
            raise Refused("خط العرض أو الطول خارج المدى. اكتب خط العرض أولاً")
        return gpd.GeoSeries([shapely.Point(b, a) for a, b in values], crs=4326)
    if any(not (100_000 <= x <= 900_000 and 0 <= y <= 10_000_000) for x, y in values):
        raise Refused("أرقام UTM خارج المدى. اكتب X (6 مراتب) وبعدها Y (7 مراتب)")
    return gpd.GeoSeries([shapely.Point(x, y) for x, y in values], crs=ZONES[crs]).to_crs(4326)


def describe(point, anbar):
    """One place in every form the page shows. `point` is in latitude and longitude."""
    one = gpd.GeoSeries([point], crs=4326)
    out = {"lat": round(point.y, 6), "lng": round(point.x, 6), "zone": "37" if point.x < 42 else "38",
           "in_anbar": bool(anbar.intersects(one.to_crs(CRS).iloc[0]))}
    for zone in ("38", "37"):
        p = one.to_crs(ZONES[zone]).iloc[0]
        out[zone] = [round(p.x, 1), round(p.y, 1)]
    return out


def outline_of(crs, pairs):
    """The corners -> the polygon in UTM 38N."""
    if not isinstance(pairs, list) or not 3 <= len(pairs) <= MAX_POINTS:
        raise Refused(f"اكتب من 3 إلى {MAX_POINTS} نقطة، كل نقطة بسطر")
    corners = [(p.x, p.y) for p in to_points(crs, pairs).to_crs(CRS)]
    polygon = shapely.Polygon(corners)
    if not polygon.is_valid:
        raise Refused("الأضلاع تعبر بعضها. رتب النقاط بالدوران حول الأرض")
    if polygon.area < MIN_M2:
        raise Refused("المساحة أصغر من دونم واحد. تأكد من الأرقام")
    if polygon.area > MAX_M2:
        raise Refused("المساحة كبيرة هواي. تأكد من الأرقام والزون")
    return polygon


def attributes(value):
    """Only the known keys, each short enough, and at least something that tells the contract apart."""
    if not isinstance(value, dict) or not set(value) <= set(TEXTS) | {"land", "src", "dec"}:
        raise Refused("طلب غير صحيح")
    out = {}
    for key, longest in TEXTS.items():
        text = value.get(key, "")
        if not isinstance(text, str) or len(text.strip()) > longest:
            raise Refused("النص طويل أو غير صحيح")
        out[key] = text.strip()
    for key, allowed in (("land", LAND), ("src", SOURCES)):
        chosen = value.get(key) or allowed[0 if key == "land" else -1]
        if chosen not in allowed:
            raise Refused("اختيار غير معروف")
        out[key] = chosen
    dec = str(value.get("dec", "")).strip()
    try:
        out["dec"] = float(dec) if dec else None
    except ValueError:
        raise Refused("المساحة المسجلة لازم تكون رقم") from None
    if out["dec"] is not None and not (0 < out["dec"] < 1_000_000):
        raise Refused("المساحة المسجلة غير معقولة")
    if not (out["name"] or out["number"] or out["par"]):
        raise Refused("اكتب على الأقل اسم المتعاقد أو رقم العقد أو رقم القطعة")
    return out


def new_id():
    return "new-" + uuid.uuid4().hex[:12]


def place_of(polygon, nahiyas):
    inner = polygon.representative_point()
    hit = nahiyas[nahiyas.intersects(inner)]
    if not len(hit):
        return {"nahia": "", "nahia_ar": "غير معروفة", "qadaa": "", "qadaa_ar": "غير معروف"}
    row = hit.iloc[0]
    return {"nahia": row["adm3_name"], "nahia_ar": row["adm3_name1"], "qadaa": row["adm2_name"], "qadaa_ar": row["adm2_name1"]}


def overlaps(polygon, frames):
    """(share of the polygon that existing contracts cover, the largest of them for the person to check)."""
    found = {}
    for frame in frames:
        if not len(frame):
            continue
        for i in frame.sindex.query(polygon, predicate="intersects"):
            row = frame.iloc[i]
            area = polygon.intersection(row.geometry).area
            if area > 100.0:
                found[row.contract_uid] = (area, row.geometry, row.sector_no, row.parcel_no)
    if not found:
        return 0.0, []
    share = polygon.intersection(shapely.union_all([g for _, g, _, _ in found.values()])).area / polygon.area
    largest = sorted(found.items(), key=lambda item: -item[1][0])[:3]
    return share, [{"id": uid, "sec": str(sec or ""), "par": str(par or ""), "share": round(100 * a / polygon.area)}
                   for uid, (a, _, sec, par) in largest]


def split(pieces, contract, min_field_ha, piece, polygons, without_crumbs, small_m2, fixed=False):
    """Cut the pieces that belong to no contract at the added contract's boundary.
    `fixed`: ids made from the old id, used when the cut is worked out again after a new engine run."""
    uid, outline = contract["uid"], contract["geometry"]
    removed, added, came_from = [], [], {}
    for old, r in pieces.items():
        if (isinstance(r["contract_uid"], str) and r["contract_uid"]) or not r["geometry"].intersects(outline):
            continue
        inside = [p for p in polygons(r["geometry"].intersection(outline)) if p.area >= small_m2]
        share = sum(p.area for p in inside) / r["geometry"].area
        if not inside:
            continue
        if r.get("pivot_size"):                            # a drawn pivot keeps its round shape
            if share <= 0.5:
                continue
            inside, outside = [r["geometry"]], []
        else:
            outside = [p for p in polygons(r["geometry"].difference(outline))]
            if sum(p.area for p in outside) < small_m2:
                inside, outside = [r["geometry"]], []
        removed.append(old)
        why = ",".join(w for w in str(r.get("reasons") or "").split(",") if w and w != "outside")
        groups = [(without_crumbs(inside) if len(inside) > 1 else inside,
                   {"contract_uid": uid, "inside": 1, "parent_inside_pct": 100.0, "reasons": why,
                    "sector_no": contract["sec"], "sector_name": contract["secn"], "parcel_no": contract["par"]})]
        if outside:
            groups.append((without_crumbs(outside) if len(outside) > 1 else outside, {}))
        for n, (parts, changes) in enumerate(groups):
            for i, part in enumerate(parts):
                new = piece(r, part, min_field_ha, **changes)
                if fixed:
                    new["uid"] = "c" + hashlib.sha1(f"{old}|{uid}|{n}|{i}".encode()).hexdigest()[:15]
                added.append(new)
                came_from[new["uid"]] = [old]
    return removed, added, came_from


def rows(contracts, pieces, runs, nahiyas, crop_classes):
    """The added contracts as the page and the export read contracts: one row per year and season that looked there."""
    out = []
    periods = sorted({(int(r["year"]), r["season"]) for r in runs})
    records = list(pieces.values())
    tree = shapely.STRtree([r["geometry"] for r in records]) if records else None
    for c in contracts:
        g, place = c["geometry"], place_of(c["geometry"], nahiyas)
        near = [records[i] for i in tree.query(g, predicate="dwithin", distance=NEAR_PIECE_M)] if tree is not None else []
        base = {"contract_uid": c["uid"], "nahia": place["nahia"], "nahia_ar": place["nahia_ar"], "qadaa": place["qadaa"],
                "qadaa_ar": place["qadaa_ar"], "holder_name": c["name"], "is_sample": 0, "contract_no": c["number"],
                "farmer_no": c["farmer"], "file_no": c.get("file", ""), "ifraz": c.get("ifraz", ""), "division": c["div"], "contract_type": c["ct"], "parcel_no": c["par"],
                "sector_no": c["sec"], "sector_name": c["secn"], "declared_dunum": c["dec"], "added_by_hand": 1,
                "entered_by": c["by"], "entered_at": c["at"], "land": c["land"], "law": c["law"], "source": c["src"],
                "note": c["note"], "geometry": g}
        looked = []
        for year, season in periods:
            here = [r for r in runs if int(r["year"]) == year and r["season"] == season]
            names = {r["area"] for r in here}
            area = next((n for n in (place["nahia"], place["qadaa"]) if n in names), None)
            if area is None:
                close = [r for r in near if int(r["year"]) == year and r["season"] == season]
                area = close[0]["run_area"] if close else None
            if area is not None:
                looked.append((year, season, area))
        for year, season, area in looked:
            crops = [r["geometry"] for r in near if int(r["year"]) == year and r["season"] == season
                     and r["class_code"] in crop_classes]
            got = g.intersection(shapely.union_all(crops)).area if crops else 0.0
            pct = round(100.0 * got / g.area, 1)
            out.append(dict(base, year=year, season=season, run_area=area, cultivated_ha=round(got / 10000.0, 2),
                            cultivated_pct=pct, area_in_run_ha=round(g.area / 10000.0, 2),
                            status=("emerged" if pct >= 10 else "not_yet") if str(season).startswith("e") else
                                   "planted" if pct >= 50 else "partial" if pct >= 10 else "not_planted"))
        if not looked:                                   # no run looked there: it is listed, with nothing claimed
            year, season = periods[-1]
            out.append(dict(base, year=year, season=season, run_area="", cultivated_ha=0.0, cultivated_pct=0.0,
                            area_in_run_ha=round(g.area / 10000.0, 2), status="none"))
    return out


def frame_of(records):
    return gpd.GeoDataFrame(records, geometry="geometry", crs=CRS)


def stored(contract):
    """(geometry as text, everything else as JSON) for the file of entries."""
    rest = {k: v for k, v in contract.items() if k not in ("uid", "geometry", "by", "at")}
    return shapely.to_wkb(contract["geometry"], hex=True), json.dumps(rest, ensure_ascii=False)
