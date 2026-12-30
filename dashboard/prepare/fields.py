"""Which column of a contracts layer holds what. Standard library only: the QGIS plugin loads this file too."""
from collections import Counter

# (key, Arabic label, English label, headings it may go by)
TARGETS = (
    ("official_id", "المعرّف الرسمي للعقد (ID)", "Official contract id", ("المعرف_الرسمي", "معرف_العقد", "contract_id",
                                                                        "official_id", "uid_contract")),
    ("contract_no", "رقم العقد", "Contract number", ("رقم_العقد", "contract_no", "contract_number")),
    ("holder", "اسم المتعاقد", "Contract holder", ("اسم_المتعاقد", "اسم_المزارع", "اسم_الفلاح", "اسم_صاحب_العقد",
                                                  "صاحب_العقد", "الاسم", "holder_name", "farmer_name",
                                                  "contractor_name", "holder")),
    ("mother_name", "اسم الأم", "Mother's name", ("اسم_الام", "اسم_الأم", "mother_name")),
    ("farmer_no", "رقم المزارع", "Farmer number", ("رقم_المزارع", "رقم_الفلاح", "رقم_المتعاقد", "farmer_no",
                                                   "farmer_number")),
    ("file_no", "رقم الإضبارة", "File number", ("رقم_الاضبارة", "الاضبارة", "رقم_الملف", "file_no", "file_number")),
    ("ifraz", "الإفراز", "Subdivision (ifraz)", ("الافراز", "رقم_الافراز", "ifraz", "ifraz_no")),
    ("sector_no", "رقم المقاطعة", "Sector number", ("sector_no", "رقم_المقاطعة", "رقم_المقاطعه")),
    ("sector_name", "اسم المقاطعة", "Sector name", ("sector_name", "اسم_المقاطعة", "اسم_المقاطعه", "شهرتها")),
    ("parcel_no", "رقم القطعة", "Parcel number", ("parcel_no", "رقم_القطعه", "رقم_القطعة")),
    ("declared_dunum", "المساحة المسجلة (دونم)", "Registered area (dunum)", ("area_declared_dunum",
                                                                            "المساحه_بالدونم", "المساحة_بالدونم")),
    ("division", "الشعبة الزراعية", "Agricultural division", ("division_raw", "الشعبة", "الشعبة_الزراعية", "division")),
    ("contract_type", "نوع العقد", "Contract type", ("contract_type_code", "نوع_العقد", "contract_type")),
)
ALIASES = {key: names for key, _, _, names in TARGETS}
NONE = "-"                          # in a saved mapping: this file has no such column, do not guess one
EXTRA_PREFIX = "x:"                 # in a saved mapping: «x:<the name the person gave>» is a column of their own
MAX_EXTRA = 8


def extras(mapping=None):
    """(key, label, column) of the fields the person added themselves. The keys x1.. follow the order of the labels."""
    mine = sorted((str(key)[len(EXTRA_PREFIX):].strip(), col) for key, col in (mapping or {}).items()
                  if str(key).startswith(EXTRA_PREFIX) and col and col != NONE)
    return [(f"x{n}", label, col) for n, (label, col) in enumerate([m for m in mine if m[0]][:MAX_EXTRA], 1)]


# ---------- the other polygon layers a person may link: what each place is called, and its identifier ----------

ZONES = (                                                   # (kind, Arabic, English, headings of the name, of the id)
    ("project", "مشروع الري", "Irrigation project",
     ("اسم_المشروع", "المشروع", "project_name", "project", "name_ar", "name"), ("معرف_المشروع", "project_id", "رقم_المشروع", "id")),
    ("sector", "المقاطعة", "Sector",
     ("اسم_المقاطعة", "اسم_المقاطعه", "المقاطعة", "المقاطعه", "sector_name", "name_ar", "name"),
     ("رقم_المقاطعة", "رقم_المقاطعه", "sector_no", "معرف_المقاطعة", "id")),
)


def zone_guess(columns, kind, part):
    """The column that goes by a usual heading for the name (part "name") or the identifier (part "id") of a zone."""
    have = {heading(c): c for c in columns}
    names = next(z for z in ZONES if z[0] == kind)[3 if part == "name" else 4]
    return next((have[heading(n)] for n in names if heading(n) in have), None)


def heading(name):
    """A column heading without the differences Arabic typing brings: hamza forms, ta marbuta, spaces."""
    return str(name).strip().lower().translate(str.maketrans("أإآةى", "اااهي", "ـ")).replace(" ", "_")


def find(columns, key):
    """The column that goes by one of the known headings of this field, or None."""
    have = {heading(c): c for c in columns}
    return next((have[heading(n)] for n in ALIASES[key] if heading(n) in have), None)


def pick(columns, key, mapping=None):
    """The column for a field: the person's choice when this layer has it, else the known headings."""
    chosen = (mapping or {}).get(key)
    if chosen == NONE:
        return None
    return chosen if chosen in columns else find(columns, key)


def _text(value):
    if value is None:
        return ""
    if isinstance(value, float):
        if value != value:
            return ""
        if value.is_integer():
            value = int(value)
    text = str(value).strip()
    return "" if text in ("NULL", "None", "nan") else text


def profile(values):
    """What a column holds, so that a wrong choice can be seen before it is made."""
    texts = [_text(v) for v in values]
    filled = [t for t in texts if t]
    used = Counter(filled)
    n = len(filled) or 1
    return {"total": len(texts), "filled": len(filled), "distinct": len(used),
            "samples": [t for t, _ in used.most_common(3)],
            "numbers": sum(any(ch.isdigit() for ch in t) for t in filled) / n,
            # three words or more that hardly any other contract has: usually a person's name, not a place
            "names": sum(len(t.split()) >= 3 and used[t] <= 3 and not any(ch.isdigit() for ch in t) for t in filled) / n,
            "repeated": sum(c for c in used.values() if c > 1)}


def warnings(key, p):
    """Codes of what looks wrong about a column chosen for a field."""
    out = []
    if not p["filled"]:
        return ["empty"]
    if key in ("parcel_no", "contract_no", "declared_dunum", "farmer_no") and p["numbers"] < .5:
        out.append("text")
    if key in ("sector_no", "sector_name", "parcel_no") and p["names"] > .02:
        out.append("names")
    if key in ("contract_no", "official_id") and p["repeated"]:
        out.append("repeated")
    return out
