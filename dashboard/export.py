"""The corrected layer for QGIS and ArcGIS: every piece as the dashboard shows it (drawn shapes and entered crops
applied), the contracts and the terms of use. A new GeoPackage each time; nothing is changed.

    python -m dashboard.export --out corrected.gpkg [--config dashboard.json] [--edits-db file]
"""
import argparse
import datetime as dt
import os
import sys

import geopandas as gpd
import pandas as pd
import pyogrio

from .prepare.build import load_config
from .server.data import Data
from .server.edits import CLASSES, IRRIGATION, Edits
from .server.shapes import CRS, Shapes

GROWN = ("ANN", "PER")          # as in the page (label.js): classes counted as cultivated once a person has chosen them
AUTO = {1: "محور مؤكد (آلي)", 2: "محور محتمل (آلي)", 3: "خضرة أخرى (آلي)", 10: "طحالب على الماء (آلي)", 11: "خضرة حضرية (آلي)"}
TERMS = ("للاستخدام الداخلي: الملف بيه بيانات عقود، فلا ينشر ولا يشارك خارج الجهة المخولة. "
         "المساحات مكشوفة آلياً من صورة Sentinel-2 وقت ذروة الموسم، وعتبات الكشف افتراضات وما أكو رقم دقة بعد، "
         "فلا تعتبر دليلاً قانونياً وتحتاج تحقق ميداني. المحصول ونوع الري المدخلة يدوياً على مسؤولية من أدخلها. "
         "أسماء أصحاب العقود المؤشرة is_sample = 1 تجريبية مو حقيقية. "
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
            "pivot_size_dunum": int(r["pivot_size"]) if r.get("pivot_size") == r.get("pivot_size") and r.get("pivot_size") else 0,
            "green_dunum": round(float(r["green_ha"]) * 4, 1) if r.get("green_ha") == r.get("green_ha") and r.get("green_ha") else None,
            "run": r["run"], "year": int(r["year"]), "season": r["season"], "geometry": r["geometry"]}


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
    entered = contracts.contract_uid.map(holders)
    contracts["is_sample"] = contracts.is_sample.where(entered.isna(), 0).astype(int)
    contracts["holder_name"] = entered.where(entered.notna(), contracts.holder_name)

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
    for name, frame in (("fields", fields),) + ((("contracts", contracts),) if len(contracts) else ()):
        frame.to_file(temporary, layer=name, driver="GPKG", engine="pyogrio",
                      geometry_type="MultiPolygon", promote_to_multi=True)
    pyogrio.write_dataframe(pd.DataFrame(about, columns=["key", "value"]), temporary, layer="about", driver="GPKG")
    os.replace(temporary, out)
    result = {"fields": len(fields), "entered": int(fields.entered.sum()), "contracts": len(contracts),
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
