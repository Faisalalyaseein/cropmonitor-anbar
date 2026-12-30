"""The corrected layer for QGIS and ArcGIS: every piece as the dashboard shows it (drawn shapes and entered crops
applied), the contracts and the terms of use. A new GeoPackage each time; nothing is changed.

Contracts are three tables joined by contract_uid: "contracts" (one row and one shape per contract), "contract_seasons"
(one row per contract per year and season) and "contract_events" (its transactions). "contracts_by_season" is a view
that puts a season's figures on the contract's shape, for QGIS.

    python -m dashboard.export --out corrected.gpkg [--config dashboard.json] [--edits-db file]
"""
import argparse
import datetime as dt
import os
import sqlite3
import sys

import geopandas as gpd
import pandas as pd
import pyogrio

from .prepare import zones
from .prepare.season_path import LABELS
from .prepare.build import load_config
from .server.data import Data
from .server.edits import CLASSES, IRRIGATION, Edits
from .server import newcontract
from .server.shapes import CRS, Shapes

GROWN = ("ANN", "PER")          # as in the page (label.js): classes counted as cultivated once a person has chosen them
AUTO = {1: "محور مؤكد (آلي)", 2: "محور محتمل (آلي)", 3: "خضرة أخرى (آلي)", 10: "طحالب على الماء (آلي)", 11: "خضرة حضرية (آلي)", 12: "رسم يدوي"}
TERMS = ("للاستخدام الداخلي: الملف بيه بيانات عقود، فلا ينشر ولا يشارك خارج الجهة المخولة. "
         "المساحات مكشوفة آلياً من صورة Sentinel-2 وقت ذروة الموسم، وعتبات الكشف افتراضات وما أكو رقم دقة بعد، "
         "فلا تعتبر دليلاً قانونياً وتحتاج تحقق ميداني. المحصول ونوع الري المدخلة يدوياً على مسؤولية من أدخلها. "
         "«خارج العقود» يعني خارج طبقة العقود المتوفرة، وممكن تكون الطبقة ناقصة.")


def _field(uid, r, label, min_field_ha):
    """One row. A person's class replaces the automatic one, as on the dashboard."""
    decided = bool(label and label["cls"] and label["cls"] != "UND")
    cls = label["cls"] if label else ""
    planted = cls in GROWN if decided else int(r["class_code"]) <= 3
    shown = (label["crop"] if cls == "ANN" else CLASSES[cls]) if decided else AUTO.get(int(r["class_code"]), "")
    irr = (label and label["irr"]) or r.get("irr_auto") or "unknown"
    if planted and not decided and label and label["irr"] == "pivot":
        shown = "محور (مدخل)"                                     # a person says it is a pivot, the crop is not entered yet
    area = float(r["area_ha"])
    text = lambda v: "" if v is None or (isinstance(v, float) and v != v) else str(v)
    return {"piece_no": uid[-7:].upper(), "uid": uid, "map_class": shown, "class_code": cls, "crop": label["crop"] if label else "",
            "irrigation": IRRIGATION.get(irr, irr), "planted": int(planted), "area_dunum": round(area * 4, 3),
            "is_field": int(planted and area >= min_field_ha) if decided else int(r["is_field"]),
            "review": int(not decided and r["certainty"] == "review"), "entered": int(label is not None),
            "source": label["source"] if label else "", "confidence": label["confidence"] if label else "",
            "observed": label["observed"] if label else "", "note": label["note"] if label else "",
            "entered_by": label["by"] if label else "", "entered_at": label["at"] if label else "",
            "auto_class": AUTO.get(int(r["class_code"]), ""), "inside_contract": int(r["inside"]),
            "contract_uid": text(r["contract_uid"]), "sector_no": text(r.get("sector_no")),
            "sector_name": text(r.get("sector_name")), "parcel_no": text(r.get("parcel_no")),
            "nahia": text(r.get("nahia_ar")), "qadaa": text(r.get("qadaa_ar")),
            "irrigation_project": text(r.get("zone_project")), "sector_layer": text(r.get("zone_sector")),
            "pivot_size_dunum": int(r["pivot_size"]) if r.get("pivot_size") == r.get("pivot_size") and r.get("pivot_size") else 0,
            "green_dunum": round(float(r["green_ha"]) * 4, 1) if r.get("green_ha") == r.get("green_ha") and r.get("green_ha") else None,
            "run": r["run"], "year": int(r["year"]), "season": r["season"], "geometry": r["geometry"]}


SEASONAL = ["season_path", "path_missing", "run_area", "year", "season", "status", "cultivated_pct", "area_in_run_ha", "cultivated_ha", "ndvi_med", "savi_med"]
ORDER = ["contract_uid", "official_id", "contract_no", "holder_name", "mother_name", "is_sample", "farmer_no", "file_no", "ifraz", "sector_no",
         "sector_name", "parcel_no", "declared_dunum", "division", "contract_type", "nahia", "area_in_map_dunum",
         "added_by_hand"]


IDENTITY = ("official_id", "holder_name", "mother_name", "sector_no", "sector_name", "parcel_no", "zone_project", "zone_sector")   # travel with every season's result


def _status(pct):                               # the shares of build.contract_state, for a contract in two areas
    return "planted" if pct >= 50 else "partial" if pct >= 10 else "not_planted"


def contract_tables(rows, runs, events, changed):
    """(contracts, seasons, transactions) from the page's rows: one per contract, per analysed area, per season.
    `changed` = (contract, year, season) -> dunum the person's crops and drawings added or took away."""
    shapes_, register, seasons = [], [], []
    for uid, group in rows.groupby("contract_uid", sort=True):
        largest = group.loc[group.area_in_run_ha.astype(float).idxmax()]
        whole = group.geometry.union_all()
        register.append(dict(largest.drop(SEASONAL + ["geometry"], errors="ignore"), area_in_map_dunum=round(whole.area / 2500, 1)))
        shapes_.append(whole)
        for (year, season), part in group.groupby(["year", "season"]):
            total, got = float(part.area_in_run_ha.sum()), float(part.cultivated_ha.sum())
            pct = float(part.cultivated_pct.iloc[0]) if len(part) == 1 else round(100 * got / total, 1) if total else 0.0
            index = {name: (part[name].astype(float) * part.area_in_run_ha.astype(float)).sum(min_count=1)
                     / part.area_in_run_ha.astype(float)[part[name].notna()].sum() if name in part and part[name].notna().any()
                     else None for name in ("ndvi_med", "savi_med")}          # two areas: weighted by their size
            seen = [r for r in runs if r["area"] in set(part.run_area) and r["year"] == year and r["season"] == season]
            early = str(season).startswith("e")             # new green since November, not a crop map
            seasons.append({"contract_uid": uid, "contract_no": largest.contract_no,
                            **{k: largest.get(k) for k in IDENTITY}, "year": int(year), "season": season,
                            **{k: None if v is None else round(float(v), 2) for k, v in index.items()},
                            "planted_dunum": round(got * 4, 1), "area_dunum": round(total * 4, 1), "planted_pct": pct,
                            "planted_after_edits_dunum": round(min(total * 4, max(0.0, got * 4 + changed.get((uid, year, season), 0.0))), 1),
                            "status": part.status.iloc[0] if len(part) == 1 else
                            "outside_run" if pct < 10 and (part.status == "outside_run").any() else
                            _status(pct) if not early else "emerged" if pct >= 10 else
                            "green_before" if (part.status == "green_before").any() else "not_yet",
                            "areas": ", ".join(sorted(part.run_area)),
                            "season_path": next((LABELS[v] for v in part.get("season_path", []) if v in LABELS), ""),
                            "image_start": min((r["image_start"] for r in seen), default=""),
                            "image_end": max((r["image_end"] for r in seen), default="")})
    contracts = gpd.GeoDataFrame(register, geometry=shapes_, crs=CRS)
    contracts = contracts[[c for c in ORDER if c in contracts] + [c for c in contracts.columns if c not in ORDER]]
    numbers = dict(zip(contracts.contract_uid, contracts.contract_no))
    moves = [{"contract_uid": uid, "contract_no": numbers.get(uid, ""), "kind": e["kind"], "from_name": e["from"],
              "to_name": e["to"], "date": e["date"], "doc_no": e["doc"], "note": e["note"], "entered_by": e["by"],
              "entered_at": e["at"]} for uid, list_ in sorted(events.items()) for e in list_]
    columns = ["contract_uid", "contract_no", "kind", "from_name", "to_name", "date", "doc_no", "note", "entered_by", "entered_at"]
    return contracts, pd.DataFrame(seasons), pd.DataFrame(moves, columns=columns, dtype=object)


def season_view(path):
    """A layer in the file that joins each contract's shape to each of its seasons. Nothing is stored twice."""
    db = sqlite3.connect(path)
    try:
        names = [r[1] for r in db.execute("PRAGMA table_info(contracts)") if r[1] not in ("fid", "geom", "contract_no")]
        register = ", ".join(f'c."{n}"' for n in names)
        figures = ", ".join(f"s.{n}" for n in ("contract_no", "year", "season", "planted_dunum", "area_dunum",
                                               "planted_pct", "planted_after_edits_dunum", "status", "ndvi_med", "savi_med",
                                               "image_start", "image_end", "season_path"))
        db.execute(f"CREATE VIEW contracts_by_season AS SELECT s.fid AS fid, c.geom AS geom, {register}, {figures} "
                   f"FROM contract_seasons s JOIN contracts c ON c.contract_uid = s.contract_uid")
        db.execute("INSERT INTO gpkg_contents (table_name, data_type, identifier, min_x, min_y, max_x, max_y, srs_id) "
                   "SELECT 'contracts_by_season', data_type, 'contracts_by_season', min_x, min_y, max_x, max_y, srs_id "
                   "FROM gpkg_contents WHERE table_name = 'contracts'")
        db.execute("INSERT INTO gpkg_geometry_columns SELECT 'contracts_by_season', column_name, geometry_type_name, "
                   "srs_id, z, m FROM gpkg_geometry_columns WHERE table_name = 'contracts'")
        db.commit()
    finally:
        db.close()


def export(cfg, out, edits_db=None, say=print):
    """Writes the GeoPackage and returns what is in it."""
    data = Data(cfg)
    edits = Edits(edits_db or os.path.join(cfg["data_dir"], "edits.sqlite"), cfg["crops"], data.pieces, data.contract_ids)
    shapes = Shapes(data, edits, data.pivot_sizes, data.manifest["min_field_ha"])
    labels, holders = edits.all()
    smallest = data.manifest["min_field_ha"]
    fields = gpd.GeoDataFrame([_field(uid, r, labels.get(uid), smallest) for uid, r in shapes.current.items()],
                              geometry="geometry", crs=CRS)

    contracts = data.contracts.copy()
    entered = contracts.contract_uid.map({uid: e["name"] for uid, e in holders.items() if e["name"]})
    register = (("farmer_no", "farmer"), ("contract_no", "number"), ("file_no", "file"), ("ifraz", "ifraz"))
    for column, key in register:
        typed = contracts.contract_uid.map({uid: e[key] for uid, e in holders.items() if e.get(key)})
        source = contracts[column] if column in contracts else ""          # data prepared before has no such column
        contracts[column] = typed.where(typed.notna(), source).fillna("")
    contracts["is_sample"] = contracts.is_sample.where(entered.isna(), 0).astype(int)
    contracts["holder_name"] = entered.where(entered.notna(), contracts.holder_name)
    if shapes.contract_rows:                               # contracts added by hand, marked as such
        mine = newcontract.frame_of(shapes.contract_rows)
        for column, key in (("holder_name", "name"), *register):
            typed = mine.contract_uid.map({uid: e[key] for uid, e in holders.items() if e.get(key)})
            mine[column] = typed.where(typed.notna(), mine[column])
        contracts = gpd.GeoDataFrame(pd.concat([contracts.assign(added_by_hand=0), mine], ignore_index=True), crs=CRS)

    about = [("title", "الواقع الزراعي في الأنبار: الطبقة المصححة"),
             ("made", dt.datetime.now().isoformat(timespec="seconds")),
             ("data_prepared", data.manifest["made"]),
             ("terms_of_use", TERMS)]
    about += [("images " + r["run"], f"{r['image_start']} .. {r['image_end']}") for r in data.manifest["runs"]]
    if shapes.orphaned:
        about.append(("skipped_drawings", f"{shapes.orphaned} (رسم على قطع ما موجودة بالبيانات الحالية)"))

    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    temporary = out + ".part.gpkg"
    if os.path.exists(temporary):
        os.remove(temporary)
    def shaped(name, frame):
        frame.to_file(temporary, layer=name, driver="GPKG", engine="pyogrio", geometry_type="MultiPolygon", promote_to_multi=True)

    if shapes.current:                                     # zones by each shape as it is now, drawn ones included
        frame = zones.assign(gpd.GeoDataFrame(geometry=fields.geometry.values, crs=CRS), data.zone_layers)
        fields["irrigation_project"], fields["sector_layer"] = frame.zone_project.values, frame.zone_sector.values
    shaped("fields", fields)
    count = 0
    if len(contracts):
        changed = {}                       # what people changed inside each contract, against the automatic detection
        for uid, r in shapes.current.items():
            if r["contract_uid"] and isinstance(r["contract_uid"], str):
                delta = (_field(uid, r, labels.get(uid), smallest)["planted"] - (int(r["class_code"]) <= 3)) * float(r["area_ha"]) * 4
                key = (r["contract_uid"], int(r["year"]), r["season"])
                changed[key] = changed.get(key, 0.0) + delta
        if "added_by_hand" in contracts:                   # contracts drawn by hand get their zones too
            contracts = zones.assign(contracts, data.zone_layers)
        one, seasons, moves = contract_tables(contracts, data.manifest["runs"], edits.events(), changed)
        count = len(one)
        own = {}                                           # the person's own fields go out under the names they gave
        for e in data.extra:
            name = e["label"] if e["label"] not in one.columns and e["label"] not in own.values() else f"{e['label']} ({e['key']})"
            own[e["key"]] = name
        one = one.rename(columns=own)
        shaped("contracts", one)
        pyogrio.write_dataframe(seasons, temporary, layer="contract_seasons", driver="GPKG")
        pyogrio.write_dataframe(moves, temporary, layer="contract_events", driver="GPKG")
        season_view(temporary)
        about.append(("tables", "contracts: صف لكل عقد. contract_seasons: صف لكل عقد بكل سنة وموسم. contract_events: "
                                "المعاملات. contracts_by_season: عرض يجمع حدود العقد وية موسمه. الربط بحقل contract_uid."))
    pyogrio.write_dataframe(pd.DataFrame(about, columns=["key", "value"]), temporary, layer="about", driver="GPKG")
    os.replace(temporary, out)
    result = {"fields": len(fields), "entered": int(fields.entered.sum()), "contracts": count,
              "planted_dunum": round(float(fields[fields.planted == 1].area_dunum.sum()), 1)}
    say(f"written {out}: {result}")
    return result


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    default = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dashboard.json")
    p = argparse.ArgumentParser(prog="python -m dashboard.export")
    p.add_argument("--config", default=default)
    p.add_argument("--out", required=True)
    p.add_argument("--edits-db", help="file of entered crops, instead of edits.sqlite in the data folder")
    a = p.parse_args(argv)
    try:
        export(load_config(a.config), a.out, a.edits_db)
    except FileNotFoundError as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
