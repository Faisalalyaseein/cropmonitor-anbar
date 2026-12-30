"""A visit list for the field, and what the field brings back.

The page chooses the places, because it knows the filters. The package is a Mergin Maps project: the form in
field/template.qgz (made once with QGIS, field/build_template.py) beside visits.gpkg written here. The synced
visits.gpkg comes back through `take`. It was filled outside this computer, so every answer is checked against the
lists before it is kept.
"""
import datetime as dt
import io
import math
import os
import re
import tempfile
import uuid
import zipfile

import geopandas as gpd
import pandas as pd
import pyogrio
import shapely

from .accounts import Refused
from .edits import CLASSES, IRRIGATION, SOURCES
from .shapes import follow, is_permanent

CRS = 32638
TEMPLATE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "field", "template.qgz")
PROJECT, GPKG, README = "CropMonitor_Visits.qgz", "visits.gpkg", "README_ar.txt"
MAX_PLACES = 200
MAX_BYTES = 200 * 1024 * 1024                  # a project folder with its photos
MAX_GPKG = 32 * 1024 * 1024
FIELD_VISIT = SOURCES[1]                       # «زيارة ميدانية»
LATE_DAYS = 90                                 # later than this after the images, a yearly crop is not that season's
WHY = {"outside": "مزروع خارج العقود", "notplanted": "عقد ما مزروع", "check": "يحتاج تأكيد", "picked": "اختيار يدوي"}
MONTHS = ("كانون الثاني", "شباط", "آذار", "نيسان", "أيار", "حزيران", "تموز", "آب", "أيلول", "تشرين الأول", "تشرين الثاني", "كانون الأول")
SEASON = {"winter": "شتوي", "summer": "صيفي", **{f"m{i:02d}": "تحليل " + m for i, m in enumerate(MONTHS, 1)},
          **{f"e{i:02d}": "طلوع مبكر " + MONTHS[i - 1] for i in (12, 1, 2, 3)}}
REACHED = {"yes": "وصلت", "seen": "شفتها من بعيد", "no": "ما وصلت"}
ANSWERS = ("reached", "cls", "crop", "irr", "note", "photo", "observer")


def _walk(points):
    """Visiting order: from the west, then always the nearest one left."""
    left = sorted(range(len(points)), key=lambda i: (points[i].x, points[i].y))
    route = [left.pop(0)]
    while left:
        last = points[route[-1]]
        near = min(left, key=lambda i: last.distance(points[i]))
        left.remove(near)
        route.append(near)
    return route


def _text(value):
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return ""
    text = str(value).strip()
    return text[:-2] if re.fullmatch(r"-?\d+\.0", text) else text


def _places(shapes, wanted, year, season):
    """The rows of the visit list, in the order asked."""
    data, edits = shapes.data, shapes.edits
    holders = edits.all()[1]
    nahias = dict(zip(data.nahiyas.adm3_name, data.nahiyas.adm3_name1))
    contracts = data.contracts[(data.contracts.year.astype(str) == str(year)) & (data.contracts.season == season)]
    contracts = contracts.drop_duplicates("contract_uid").set_index("contract_uid", drop=False)
    added = {c["uid"]: c for c in edits.new_contracts()}

    def sector(number, name):
        return " ".join(t for t in (_text(number), _text(name)) if t)

    def of_contract(uid):
        """(geometry or None, number, holder, muqataa, parcel, nahia)"""
        entered = holders.get(uid, {})
        if uid in contracts.index:
            c = contracts.loc[uid]
            real = _text(c.get("is_sample")) in ("", "0", "False")          # a made-up sample name never goes out
            holder = _text(c.get("holder_name")) if real else ""
            return (c.geometry, entered.get("number") or _text(c.get("contract_no")), entered.get("name") or holder,
                    sector(c.get("sector_no"), c.get("sector_name")), _text(c.get("parcel_no")), _text(c.get("nahia")))
        if uid in added:
            c = added[uid]
            return (shapely.from_wkb(c["geom"]), entered.get("number") or c.get("number", ""),
                    entered.get("name") or c.get("name", ""), sector(c.get("sec"), c.get("secn")), c.get("par", ""), "")
        return None, "", "", "", "", ""

    rows = []
    for item in wanted:
        uid, kind, why = item.get("id"), item.get("type"), item.get("why")
        if not isinstance(uid, str) or kind not in ("field", "contract") or why not in WHY:
            raise Refused("طلب غير صحيح")
        row = dict(vid=uuid.uuid4().hex, kind=kind, uid="", contract_uid="", why_ar=WHY[why])
        if kind == "field":
            r = shapes.current.get(uid)
            if r is None or str(r["year"]) != str(year) or r["season"] != season:
                raise Refused("أكو حقل ما موجود بهذا الموسم. حدّث الصفحة")
            geometry, nahia = r["geometry"], _text(r.get("nahia"))
            muqataa, parcel = sector(r.get("sector_no"), r.get("sector_name")), _text(r.get("parcel_no"))
            own = of_contract(r["contract_uid"]) if r.get("contract_uid") else (None, "", "", "", "", "")
            number, holder, area = own[1], own[2], r["area_ha"]
            row.update(uid=uid, contract_uid=_text(r.get("contract_uid")))
        else:
            geometry, number, holder, muqataa, parcel, nahia = of_contract(uid)
            if geometry is None:
                raise Refused("أكو عقد ما موجود بهذا الموسم. حدّث الصفحة")
            area = geometry.area / 10000.0
            row.update(contract_uid=uid)
        row.update(nahia_ar=nahias.get(nahia, nahia), muqataa=muqataa, parcel=parcel, contract_no=number, holder=holder,
                   area_dunum=round(float(area) * 4, 1), season_ar=f"{SEASON.get(season, season)} {year}",
                   season=season, year=int(year), geometry=geometry)
        rows.append(row)
    return rows


def write_gpkg(path, rows, crops):
    """visits.gpkg: a point to walk to with its empty answers, the outline of each place, and the form's lists."""
    frame = gpd.GeoDataFrame(rows, geometry="geometry", crs=CRS)
    points = frame.set_geometry(frame.geometry.representative_point())
    order = _walk(list(points.geometry))
    number = {i: n + 1 for n, i in enumerate(order)}
    points.insert(0, "no", [number[i] for i in range(len(points))])
    for name in ANSWERS:
        points[name] = pd.Series([None] * len(points), index=points.index, dtype=object)
    points["visit_time"] = pd.Series(pd.NaT, index=points.index, dtype="datetime64[ms]")
    points = points.sort_values("no")
    outlines = gpd.GeoDataFrame({"no": points["no"], "vid": points.vid}, geometry=frame.geometry.loc[points.index], crs=CRS)
    pyogrio.write_dataframe(points, path, layer="visits", driver="GPKG", geometry_type="Point")
    pyogrio.write_dataframe(outlines, path, layer="outlines", driver="GPKG", geometry_type="MultiPolygon", promote_to_multi=True)
    pyogrio.write_dataframe(pd.DataFrame({"code": list(CLASSES), "label": list(CLASSES.values())}), path,
                            layer="list_cls", driver="GPKG")
    pyogrio.write_dataframe(pd.DataFrame({"name": list(crops)}), path, layer="list_crop", driver="GPKG")
    return outlines.to_crs(3857).total_bounds


def _project(target, bounds):
    """The form project, opened on the places of this list. The template carries no map extent of its own."""
    x0, y0, x1, y1 = (float(v) for v in bounds)
    pad = max(x1 - x0, y1 - y0, 500) * 0.08
    x0, y0, x1, y1 = x0 - pad, y0 - pad, x1 + pad, y1 + pad
    with zipfile.ZipFile(TEMPLATE) as z, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as out:
        for member in z.namelist():
            text = z.read(member).decode("utf-8")
            crs = re.search(r"<projectCrs>\s*(<spatialrefsys.*?</spatialrefsys>)\s*</projectCrs>", text, flags=re.S)[1]
            canvas = (f'<mapcanvas name="theMapCanvas" annotationsVisible="1">\n<units>meters</units>\n<extent>'
                      f'<xmin>{x0}</xmin><ymin>{y0}</ymin><xmax>{x1}</xmax><ymax>{y1}</ymax></extent>\n'
                      f'<rotation>0</rotation>\n<destinationsrs>{crs}</destinationsrs>\n</mapcanvas>')
            text = text.replace("</projectCrs>", "</projectCrs>\n" + canvas, 1)
            view = f'<DefaultViewExtent xmin="{x0}" ymin="{y0}" xmax="{x1}" ymax="{y1}">{crs}</DefaultViewExtent>'
            text = re.sub(r"(<ProjectViewSettings [^>]*[^/]>)", lambda m: m[1] + view, text, count=1)
            out.writestr(member, text.encode("utf-8"))


HOWTO = """قائمة زيارة ميدانية: CropMonitor Anbar

1. فك الضغط بمجلد جديد فارغ.
2. بـQGIS، إضافة Mergin Maps: Create new project from a folder، واختار المجلد.
3. بالموبايل (تطبيق Mergin Maps): نزل المشروع. بكل نقطة اضغط Edit وعبّي الاستمارة واحفظ.
4. زامن (Sync) من الموبايل، وبعدها من QGIS.
5. باللوحة: «زيارة» ثم «استورد نتائج الزيارة» واختار visits.gpkg من المجلد.

المشروع بيه بيانات عقود وأسماء، فلا ينشارك خارج الدائرة.
"""


def pack(shapes, wanted, year, season, by):
    """(the Mergin project as a zip, a file name for it)."""
    if not isinstance(wanted, list) or not wanted or len(wanted) > MAX_PLACES or not all(isinstance(w, dict) for w in wanted):
        raise Refused(f"اختار من 1 إلى {MAX_PLACES} مكان")
    if season not in SEASON or not str(year).isdigit():
        raise Refused("طلب غير صحيح")
    seen, unique = set(), []
    for w in wanted:
        key = (w.get("type"), str(w.get("id")))
        if key not in seen:
            seen.add(key)
            unique.append(w)
    with tempfile.TemporaryDirectory() as folder:
        with shapes.lock:
            rows = _places(shapes, unique, year, season)
        gpkg, project = os.path.join(folder, GPKG), os.path.join(folder, PROJECT)
        bounds = write_gpkg(gpkg, rows, shapes.edits.crops)
        _project(project, bounds)
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(gpkg, GPKG)
            z.write(project, PROJECT)
            z.writestr(README, "\ufeff" + HOWTO.replace("\n", "\r\n"))
    return out.getvalue(), f"cropmonitor-visits_{year}-{season}_{dt.datetime.now():%Y%m%d_%H%M}.zip"


def _read(raw, folder):
    """The answers table from a visits.gpkg, or from a zip of the project folder."""
    bad = Refused("هذا مو ملف زيارة: اختار visits.gpkg أو مجلد المشروع مضغوط")
    path = os.path.join(folder, GPKG)
    try:
        if raw[:2] == b"PK":
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                found = [i for i in z.infolist() if i.filename.replace("\\", "/").split("/")[-1] == GPKG]
                if len(found) != 1 or found[0].file_size > MAX_GPKG:
                    raise bad
                raw = z.read(found[0])
        if not raw.startswith(b"SQLite format 3") or len(raw) > MAX_GPKG:
            raise bad
        with open(path, "wb") as f:
            f.write(raw)
        frame = pyogrio.read_dataframe(path, layer="visits", read_geometry=False)
    except Refused:
        raise
    except Exception:
        raise bad from None
    if not {"vid", "kind", "uid", "contract_uid", "year", "season", "visit_time", *ANSWERS} <= set(frame.columns):
        raise bad
    return frame


def _answer(row, crops):
    """One row of the file, or None when nothing was filled in. Raises ValueError for what is not on the lists."""
    v = {k: _text(row.get(k)) for k in ("vid", "kind", "uid", "contract_uid", "season") + ANSWERS}
    if not (v["reached"] or v["cls"]):
        return None
    when = row.get("visit_time")
    v["visited_at"] = "" if when is None or pd.isna(when) else pd.Timestamp(when).strftime("%Y-%m-%d %H:%M")
    v["year"] = int(float(_text(row.get("year"))))
    v["photo"] = v["photo"].replace("\\", "/").split("/")[-1][:200]
    v["note"], v["observer"] = v["note"][:500], v["observer"][:60]
    v["reached"] = v["reached"] or "yes"
    if not re.fullmatch(r"[0-9a-f]{32}", v["vid"]) or v["kind"] not in ("field", "contract") or v["reached"] not in REACHED:
        raise ValueError
    if (v["cls"] and v["cls"] not in CLASSES) or (v["irr"] and v["irr"] not in IRRIGATION):
        raise ValueError
    if v["cls"] != "ANN":
        v["crop"] = ""
    elif v["crop"] and v["crop"] not in crops:
        raise ValueError
    return v


def take(shapes, raw, by, force=False):
    """Keeps the answers that are new, and sets the classification of the fields they settle. One save, one undo."""
    edits = shapes.edits
    with tempfile.TemporaryDirectory() as folder:
        rows = _read(raw, folder).to_dict("records")
    if len(rows) > MAX_PLACES * 5:
        raise Refused("الملف أكبر من قائمة زيارة")
    report = dict(rows=len(rows), added=0, known=0, wrong=0, empty=0, labelled=0, followed=0, late=0, nocrop=0, gone=0, away=0)
    with shapes.lock:
        have = edits.known_visits()
        before = edits.all()[0]
        visits, labels = [], {}
        for row in rows:
            try:
                v = _answer(row, edits.crops)
            except (ValueError, TypeError, OverflowError):
                report["wrong"] += 1
                continue
            if v is None:
                report["empty"] += 1
                continue
            same = tuple(v[k] for k in ("vid", "reached", "cls", "crop", "irr", "note", "photo", "visited_at"))
            if same in have:
                report["known"] += 1
                continue
            have.add(same)
            visits.append(v)
            report["added"] += 1
            if v["reached"] == "no":
                report["away"] += 1
                continue
            if v["kind"] != "field" or not v["cls"]:
                continue
            piece = shapes.current.get(v["uid"])
            if piece is None or v["uid"] not in edits.pieces:
                report["gone"] += 1
                continue
            if v["cls"] == "ANN" and not v["crop"]:
                report["nocrop"] += 1
                continue
            seen_on = v["visited_at"][:10] or dt.date.today().isoformat()
            seen_on = min(seen_on, dt.date.today().isoformat())
            days = (dt.date.fromisoformat(seen_on) - dt.date.fromisoformat(edits.pieces[v["uid"]]["image_end"][:10])).days
            if days > LATE_DAYS and not force and not is_permanent(v["cls"], v["crop"]):
                report["late"] += 1
                continue
            change = {"cls": v["cls"], "crop": v["crop"]}
            if v["irr"]:
                change["irr"] = v["irr"]
            entry = {"source": FIELD_VISIT, "confidence": "أكيد" if v["reached"] == "yes" else "مرجّح", "observed": seen_on}
            if v["note"]:
                change["note"] = v["note"]
            labels[v["uid"]] = (change, entry)
        if labels:
            settled = set(labels)
            for uid, (change, entry) in list(labels.items()):
                also, _ = follow(shapes.current, [uid], {k: change[k] for k in ("cls", "crop")}, before)
                for other, what in also.items():
                    if other not in settled and other not in labels and other in edits.pieces:
                        extra = {"cls": what["cls"], "crop": what.get("crop", ""), "note": "من زيارة القطعة بالموسم الثاني"}
                        labels[other] = (extra, entry)
                        report["followed"] += 1
            report["labelled"] = len(settled)
        if visits:
            edits.save_visits(visits, [(uid, c, e) for uid, (c, e) in labels.items()], by)
            shapes.export()
    return report
