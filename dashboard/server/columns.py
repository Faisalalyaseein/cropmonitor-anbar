"""Changing the contracts column mapping from the page: show the file's columns, save the choice, prepare the data again.

The contracts file itself is never written. The choice goes where the QGIS plugin keeps it: beside the file
(<name>.columns.json) and in the settings file the server was started with."""
import json
import os
import subprocess
import sys
import threading

import pyogrio

from ..prepare import fields as colmap
from ..prepare.build import FROM_RUNS, contract_source, load_config
from .data import Data
from .edits import Edits, Refused
from .shapes import Shapes

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
USES = {"official_id": "البطاقة والبحث والجداول المصدرة", "contract_no": "قائمة العقود والبحث والبطاقة",
        "holder": "القائمة والبحث والبطاقة", "mother_name": "البطاقة والبحث", "farmer_no": "البطاقة والبحث",
        "file_no": "البطاقة والبحث", "ifraz": "بطاقة العقد", "sector_no": "فلتر المقاطعة وتقرير الموسم",
        "sector_name": "اسم المقاطعة يم رقمها", "parcel_no": "البحث والبطاقة", "declared_dunum": "المساحة المسجلة بالبطاقة",
        "division": "البطاقة والخارطة المطبوعة", "contract_type": "البطاقة والخارطة المطبوعة"}


def describe(server):
    """The columns of the contracts layer and what each field takes now."""
    cfg = load_config(server.config_path)
    table, source = contract_source(cfg)
    if table is None:
        raise Refused("ماكو ملف عقود مربوط. أضفه من QGIS، تبويب التشغيل")
    names = [str(c) for c in table.columns]
    spec = cfg["contracts"]
    mapping, configured = spec.get("map") or {}, spec.get("fields") or {}
    seen = {name: colmap.profile(table[name].tolist()) for name in names}
    targets = []
    for key, arabic, _, _ in colmap.TARGETS:
        known = configured.get(key)
        auto = known if known in names else colmap.find(names, key)
        chosen = mapping.get(key, "")
        now = None if chosen == colmap.NONE else chosen if chosen in names else auto
        targets.append({"key": key, "label": arabic, "use": USES.get(key, ""), "auto": auto or "", "chosen": chosen,
                        "warnings": colmap.warnings(key, seen[now]) if now else []})
    return {"source": source, "count": int(len(table)), "columns": names, "targets": targets,
            "info": {n: {"filled": p["filled"], "samples": p["samples"]} for n, p in seen.items()},
            "extras": [{"label": label, "column": col} for _, label, col in colmap.extras(mapping)],
            "max_extra": colmap.MAX_EXTRA, "none": colmap.NONE}


def checked(mapping, names):
    """The mapping as sent by the page, or Refused."""
    if not isinstance(mapping, dict) or len(mapping) > len(colmap.TARGETS) + colmap.MAX_EXTRA:
        raise Refused("طلب غير صحيح")
    targets = {t[0] for t in colmap.TARGETS}
    out = {}
    for key, column in mapping.items():
        if not isinstance(key, str) or not isinstance(column, str):
            raise Refused("طلب غير صحيح")
        own = key.startswith(colmap.EXTRA_PREFIX) and 0 < len(key[len(colmap.EXTRA_PREFIX):].strip()) <= 40
        if not own and key not in targets:
            raise Refused("حقل غير معروف")
        if column not in names and not (column == colmap.NONE and key in targets):
            raise Refused(f"العمود «{column}» مو موجود بملف العقود")
        out[key] = column
    return out


def _write(path, content):
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)


def _read(path):
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as f:
        return f.read()


def save(server, mapping, by):
    """Writes the choice and prepares the data again in the background."""
    with server.building_lock:
        if server.building["running"]:
            raise Refused("البيانات دتتجهز هسه، انتظر")
        cfg = load_config(server.config_path)
        table, _ = contract_source(cfg)
        if table is None:
            raise Refused("ماكو ملف عقود مربوط")
        mapping = checked(mapping, [str(c) for c in table.columns])
        source = cfg["contracts"]["path"]
        before = {server.config_path: _read(server.config_path)}
        raw = json.loads(before[server.config_path])
        raw["contracts"] = dict(raw.get("contracts") or {}, map=mapping)
        saved_as = raw["contracts"].get("path") or ""
        raw["column_maps"] = dict(raw.get("column_maps") or {}, **{os.path.normcase(saved_as): mapping})
        _write(server.config_path, json.dumps(raw, ensure_ascii=False, indent=2))
        if source != FROM_RUNS:
            beside = os.path.splitext(source)[0] + ".columns.json"
            before[beside] = _read(beside)
            try:
                _write(beside, json.dumps({"map": mapping}, ensure_ascii=False, indent=2))
            except OSError:
                pass                                   # a read-only folder: the settings file still remembers it
        server.building.update(running=True, error="")
    threading.Thread(target=_rebuild, args=(server, before, by), daemon=True).start()


def _rebuild(server, before, by):
    try:
        done = subprocess.run([sys.executable, "-X", "utf8", "-m", "dashboard.prepare", server.config_path], cwd=ROOT,
                              capture_output=True, text=True, encoding="utf-8", errors="replace",
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if done.returncode:
            raise RuntimeError(((done.stderr or done.stdout).strip().splitlines() or ["?"])[-1])
        load(server, load_config(server.config_path))
        print(f"columns changed by {by}: the data was prepared again", flush=True)
        server.building.update(running=False, error="")
    except Exception as error:                          # the old data stays on screen, and the old choice comes back
        for path, content in before.items():
            if content is None:
                if os.path.exists(path):
                    os.remove(path)
            else:
                _write(path, content)
        server.building.update(running=False, error=str(error)[:300])


def load(server, cfg):
    """Swaps the freshly prepared data into the running server. The entered data is the same file."""
    data = Data(cfg)
    edits = Edits(server.edits.path, cfg["crops"], data.pieces, data.contract_ids)
    shapes = Shapes(data, edits, data.pivot_sizes, data.manifest["min_field_ha"])
    server.use(data, edits, shapes)
