"""Cut the detected polygons at the contract boundaries, mark what needs a look, and work out the state of each contract.

Assumptions (all open to change):
  - a piece smaller than `min_field_ha` keeps its area in the totals but is not counted as a field and is not queued for review
    (the engine's own smallest patch is 1 ha, smaller pieces come from the cut);
  - where two contracts overlap, the shared ground goes to one of them only, so that areas are not counted twice;
  - contract state uses the engine's thresholds (planted >= 50%, partial >= 10%) on the polygons, not on the pixels.
"""
import datetime as dt
import glob
import hashlib
import json
import os
import random

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import shapely

from .ndvi import make_copy, make_truecolor
from .runs import pick_runs
from .seasons import SEEN_MIN, contract_seen, label_pieces, to_review

CRS = 32638
CULTIVATED = (1, 2, 3)
MIN_PART_M2 = 1.0          # geometry noise from the cut
PIXEL_M2 = 100.0           # less than one 10 m pixel inside the run area = the contract is outside the run (as the engine does)
FLAG_REASONS = {
    "near_water_check": "near_water",
    "reed_marsh_candidate": "reed",
    "small_wetland": "wetland",
    "evergreen_candidate": "evergreen",
    "wadi_candidate": "wadi",
}
# invented names, only to show how the screens look until the real holder names arrive
FIRST = ["أحمد", "علي", "حسن", "خالد", "عمر", "سعد", "ماجد", "ياسر", "مصطفى", "كريم", "فاضل", "جاسم", "حميد", "صباح", "نزار"]
SECOND = ["محمود", "إبراهيم", "عبدالله", "صالح", "حسين", "مهدي", "عباس", "رشيد", "سلمان", "طه", "يوسف", "نوري"]


# ---------- reading ----------

def load_config(path):
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    base = os.path.dirname(os.path.abspath(path))

    def full(p):
        p = os.path.expanduser(p)
        return os.path.normpath(p if os.path.isabs(p) else os.path.join(base, p))

    for key in ("results_dir", "data_dir", "admin", "river"):
        cfg[key] = full(cfg[key])
    path = cfg["contracts"].get("path") or ""           # empty = prepare without contracts
    cfg["contracts"]["path"] = path if path == FROM_RUNS else full(path) if path else ""
    cfg.setdefault("crops", ["حنطة", "شعير", "برسيم وجت", "خضروات", "أخرى"])   # offered on the entry card
    cfg.setdefault("pivot_sizes", [50, 60, 80, 100, 120])                             # dunum, the circle tool
    return cfg


def polygons_only(geoms):
    """Valid polygonal part of every geometry (empty when there is none)."""
    out = []
    for g in geoms:
        if g is None or g.is_empty:
            out.append(shapely.Polygon())
            continue
        if not g.is_valid:
            g = shapely.make_valid(g)
        parts = [p for p in shapely.get_parts(g) if p.geom_type in ("Polygon", "MultiPolygon")]
        out.append(shapely.union_all(parts) if parts else shapely.Polygon())
    return out


# contracts.path = FROM_RUNS: use the farm layers the analyses were run with (each run keeps a copy, farms_in.gpkg)
FROM_RUNS = "runs"
# how a column of a farm layer may be called (the cleaned contracts file, and the directorate's own Arabic columns)
ALIASES = {"parcel_no": ("parcel_no", "رقم_القطعه", "رقم_القطعة"),
           "sector_no": ("sector_no", "رقم_المقاطعة", "رقم_المقاطعه"),
           "sector_name": ("sector_name", "شهرتها"),
           "declared_dunum": ("area_declared_dunum", "المساحه_بالدونم", "المساحة_بالدونم")}
# the directorate's own columns for the person and the numbers; the exact heading may differ a little (see _column)
REGISTER = {"holder": ("اسم_المتعاقد", "اسم_المزارع", "اسم_الفلاح", "اسم_صاحب_العقد", "صاحب_العقد", "الاسم",
                       "holder_name", "farmer_name", "contractor_name", "holder"),
            "contract_no": ("رقم_العقد", "contract_no", "contract_number"),
            "farmer_no": ("رقم_المزارع", "رقم_الفلاح", "رقم_المتعاقد", "farmer_no", "farmer_number"),
            "file_no": ("رقم_الاضبارة", "الاضبارة", "رقم_الملف", "file_no", "file_number"),
            "ifraz": ("الافراز", "رقم_الافراز", "ifraz", "ifraz_no")}


def _heading(name):
    """A column heading without the differences Arabic typing brings: hamza forms, ta marbuta, spaces."""
    return str(name).strip().lower().translate(str.maketrans("أإآةى", "اااهي", "ـ")).replace(" ", "_")


# more of what a contracts file may carry about a contract, shown on its printed map when it is there
EXTRA = {"division": ("division_raw", "الشعبة", "الشعبة_الزراعية", "division"),
         "contract_type": ("contract_type_code", "نوع_العقد", "contract_type")}


def _column(frame, names):
    have = {_heading(c): c for c in frame.columns}
    return next((have[_heading(n)] for n in names if _heading(n) in have), None)


def run_farm_layers(results_dir):
    """(farms_in.gpkg, name column) of every finished run that was given a farm layer, newest first."""
    out = []
    done = glob.glob(os.path.join(glob.escape(results_dir), "*", "run_summary.json"))
    for summary in sorted(done, key=os.path.getmtime, reverse=True):
        folder = os.path.dirname(summary)
        path = os.path.join(folder, "farms_in.gpkg")
        if not os.path.isfile(path):
            continue
        try:
            with open(os.path.join(folder, "config.json"), encoding="utf-8") as f:
                name = (json.load(f).get("farms") or {}).get("name_field") or ""
        except (OSError, ValueError):
            name = ""
        out.append((path, name))
    return out


def _text(value):
    """A cell as text (7.0 is "7"); nothing for an empty one."""
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip() or None


def _geom_keys(geoms):
    return [hashlib.sha1(f"{g.centroid.x:.0f}|{g.centroid.y:.0f}|{g.area:.0f}".encode()).hexdigest()[:16] for g in geoms]


def read_farm_layer(path, layer, name_field=""):
    """Any layer of farm polygons in the columns the dashboard uses. A name is taken only from a column that says whose name it is."""
    F = gpd.read_file(path, layer=layer)
    if "class_code" in F.columns or F.crs is None:          # the engine's own output chosen as farm layer by mistake
        return None
    F = F.to_crs(CRS)
    F = F.set_geometry(polygons_only(F.geometry), crs=CRS)
    F = F[~F.geometry.is_empty].reset_index(drop=True)
    out = gpd.GeoDataFrame(geometry=F.geometry.values, crs=CRS)
    for key, names in ALIASES.items():
        col = next((n for n in names if n in F.columns), None)
        if key == "parcel_no" and col is None and name_field in F.columns and name_field != "fid":
            col = name_field
        out[key] = [_text(v) for v in F[col]] if col else None
    out["declared_dunum"] = pd.to_numeric(out.declared_dunum, errors="coerce")
    for key, names in EXTRA.items():
        col = _column(F, names)
        out[key] = [_text(v) for v in F[col]] if col else None
    for key, names in REGISTER.items():
        col = _column(F, names)
        out[key] = [_text(v) for v in F[col]] if col else None
    ids = pd.Series(F["unit_uuid"].astype(str) if "unit_uuid" in F.columns else ["g-" + k for k in _geom_keys(out.geometry)])
    again = ids.groupby(ids).cumcount()
    out["contract_uid"] = np.where(again > 0, ids + "-" + again.astype(str), ids)
    return out


def _farm_layer_of(path):
    """The polygon layer of a GeoPackage that carries parcel numbers: a contracts layer in another form."""
    for name, kind in pyogrio.list_layers(path):
        if "Polygon" in str(kind) and set(pyogrio.read_info(path, layer=name)["fields"]) & set(ALIASES["parcel_no"]):
            return name
    return None


def load_contracts(cfg):
    spec = cfg["contracts"]
    columns = ["contract_uid", "sector_no", "sector_name", "parcel_no", "declared_dunum", *REGISTER, *EXTRA]
    empty = gpd.GeoDataFrame({c: pd.Series(dtype=object) for c in columns}, geometry=[], crs=CRS)
    if not spec["path"]:                                  # no contracts: an empty layer with the same columns
        return empty
    if spec["path"] == FROM_RUNS:
        parts, seen_ids, seen_places = [], set(), set()
        for path, name_field in run_farm_layers(cfg["results_dir"]):
            part = read_farm_layer(path, "farms_in", name_field)
            if part is None or not len(part):
                continue
            keys = _geom_keys(part.geometry)                # the same contract given to two runs is counted once
            new = [u not in seen_ids and k not in seen_places for u, k in zip(part.contract_uid, keys)]
            seen_ids.update(part.contract_uid)
            seen_places.update(keys)
            parts.append(part[new])
        if not parts:
            raise ValueError("No finished analysis carries a farm layer; choose the contracts file instead")
        out = gpd.GeoDataFrame(pd.concat(parts, ignore_index=True), crs=CRS)
        return out[columns + ["geometry"]].sort_values("contract_uid").reset_index(drop=True)
    names = spec["fields"]
    if spec["layer"] not in [name for name, _ in pyogrio.list_layers(spec["path"])]:
        other = _farm_layer_of(spec["path"])
        out = read_farm_layer(spec["path"], other) if other else None
        if out is None:
            raise ValueError(f"'{os.path.basename(spec['path'])}' has no layer of farms with parcel numbers")
        return out[columns + ["geometry"]].sort_values("contract_uid").reset_index(drop=True)
    C = gpd.read_file(spec["path"], layer=spec["layer"]).to_crs(CRS)
    if not names.get("id") or names["id"] not in C.columns:
        raise ValueError(f"The contracts layer has no id column '{names.get('id')}'")
    out = gpd.GeoDataFrame({"contract_uid": C[names["id"]].astype(str)}, geometry=polygons_only(C.geometry), crs=CRS)
    for key in ("sector_no", "sector_name", "parcel_no", "declared_dunum"):
        col = names.get(key)
        if col and col not in C.columns:
            raise ValueError(f"The contracts layer has no column '{col}' ({key}); fix dashboard.json")
        out[key] = C[col] if col else None
    for key, known in REGISTER.items():                   # «holder» named in the settings wins; else by heading
        col = names.get(key)
        if col and col not in C.columns:
            raise ValueError(f"The contracts layer has no column '{col}' ({key}); fix dashboard.json")
        col = col or _column(C, known)
        out[key] = [_text(v) for v in C[col]] if col else None
    for key, known in EXTRA.items():
        col = _column(C, known)
        out[key] = [_text(v) for v in C[col]] if col else None
    out = out[~out.geometry.is_empty]
    return out.sort_values("contract_uid").reset_index(drop=True)


def sample_name(uid):
    rng = random.Random(hashlib.sha1(uid.encode()).digest())
    return f"{rng.choice(FIRST)} {rng.choice(SECOND)} (تجريبي)"


def with_holder_names(C):
    """A file that carries names or contract numbers is a real register: what it lacks stays empty. Only a file with
    neither gets invented names, flagged, so the screens can be tried."""
    C = C.copy()
    text = {key: [_text(v) or "" for v in C[key]] if key in C else [""] * len(C) for key in REGISTER}
    register = any(text["holder"]) or any(text["contract_no"])
    C["is_sample"] = 0 if register else 1
    C["holder_name"] = text["holder"] if register else [sample_name(u) for u in C.contract_uid]
    for key in ("contract_no", "farmer_no", "file_no", "ifraz"):
        C[key] = text[key]
    return C.drop(columns="holder", errors="ignore")


# ---------- cutting ----------

def _parts(geom):
    for p in shapely.get_parts(geom):
        if p.geom_type == "MultiPolygon":
            yield from shapely.get_parts(p)
        elif p.geom_type == "Polygon" and p.area >= MIN_PART_M2:
            yield p


def cut_at_contracts(G, C):
    """One row per single-part piece. `contract_uid` is empty for ground outside every contract."""
    tree = shapely.STRtree(C.geometry.values)
    geoms = C.geometry.values
    rows = []
    for i, g in enumerate(G.geometry.values):
        rest = g
        for j in sorted(tree.query(g, predicate="intersects")):
            part = shapely.intersection(rest, geoms[j])
            if part.area < MIN_PART_M2:
                continue
            rows.extend((i, C.contract_uid.iat[j], p) for p in _parts(part))
            rest = shapely.difference(rest, geoms[j])
        rows.extend((i, "", p) for p in _parts(rest))
    src = [r[0] for r in rows]
    out = G.drop(columns="geometry").iloc[src].reset_index(drop=True)
    out["contract_uid"] = [r[1] for r in rows]
    return gpd.GeoDataFrame(out, geometry=[r[2] for r in rows], crs=G.crs)


def reasons_for(class_code, review_flag, outside):
    out = []
    if class_code == 2:
        out.append("pivot_probable")
    for flag in str(review_flag or "").replace(";", ",").split(","):
        flag = flag.strip()
        if flag and flag != "nan":
            out.append(FLAG_REASONS.get(flag, flag))
    if outside:
        out.append("outside")
    return out


def piece_id(run, contract_uid, point, area):
    """The same input gives the same id, so later labels stay attached after the data is prepared again."""
    text = f"{run['area']}|{run['year']}|{run['season']}|{contract_uid}|{point.x:.0f}|{point.y:.0f}|{area:.0f}"
    return hashlib.sha1(text.encode()).hexdigest()[:16]


def build_fields(run, G, C, min_field_ha, known=True):
    """G: the engine's winter_crops polygons. C: contracts. `known`: False when there is no contracts file at all,
    so that being outside a contract means nothing."""
    G = G[["comp_id", "class_code", "class", "review_flag", "geometry"]].reset_index(drop=True)
    G["parent_id"] = [f"{run['area']}-{run['year']}-{i}" for i in range(len(G))]
    G = G.set_geometry(polygons_only(G.geometry), crs=G.crs)
    P = cut_at_contracts(G, C)
    area_m2 = P.geometry.area
    P["area_ha"] = area_m2 / 10000.0
    inside = area_m2.where(P.contract_uid != "", 0.0)
    P["parent_inside_pct"] = (100 * inside.groupby(P.parent_id).transform("sum") / area_m2.groupby(P.parent_id).transform("sum")).round(1)
    P["inside"] = (P.contract_uid != "").astype(int)
    P["cultivated"] = P.class_code.isin(CULTIVATED).astype(int)
    P["is_field"] = ((P.cultivated == 1) & (P.area_ha >= min_field_ha)).astype(int)
    P["irr_auto"] = np.where(P.class_code.isin((1, 2)), "pivot", "")
    why = [reasons_for(c, f, known and not i) for c, f, i in zip(P.class_code, P.review_flag, P.inside)]
    P["reasons"] = [",".join(w) for w in why]
    P["certainty"] = ["review" if (w and ok) else "auto" for w, ok in zip(why, P.is_field)]
    points = P.geometry.representative_point()
    P["uid"] = [piece_id(run, u, p, a) for u, p, a in zip(P.contract_uid, points, area_m2)]
    for key in ("run", "year", "season", "image_start", "image_end"):
        P[key] = run[key]
    P["run_area"] = run["area"]          # not "area": GeoPandas already uses that name
    return P


def contract_state(run, G, C_run, aoi):
    """Cultivated share of each contract inside the run area (overlapping contracts are each counted on their own)."""
    rep = run["report"]
    planted_min = float(rep.get("contract_planted_min_pct", 50.0))
    partial_min = float(rep.get("contract_partial_min_pct", 10.0))
    crops = polygons_only(G[G.class_code.isin(CULTIVATED)].geometry)
    tree = shapely.STRtree(crops)
    rows = []
    for uid, g in zip(C_run.contract_uid, C_run.geometry.values):
        inside = g if aoi is None else shapely.intersection(g, aoi)
        if inside.area < PIXEL_M2:
            continue
        hit = tree.query(inside, predicate="intersects")
        got = shapely.intersection(inside, shapely.union_all([crops[k] for k in hit])).area if len(hit) else 0.0
        pct = 100.0 * got / inside.area
        state = "planted" if pct >= planted_min else "partial" if pct >= partial_min else "not_planted"
        rows.append((uid, run["area"], run["year"], run["season"], round(got / 10000.0, 2), round(pct, 1), state, round(inside.area / 10000.0, 2)))
    cols = ["contract_uid", "run_area", "year", "season", "cultivated_ha", "cultivated_pct", "status", "area_in_run_ha"]
    return pd.DataFrame(rows, columns=cols)


# ---------- places ----------

def load_admin(cfg, layer):
    return gpd.read_file(cfg["admin"], layer=layer).to_crs(CRS)


def area_shape(cfg, run):
    """Outline of the run's area, or None when the run was not made from an admin unit."""
    if run["layer"] not in ("nahiya_adm3", "qadaa_adm2") or not run["field"]:      # own polygons: no outline here
        return None
    A = load_admin(cfg, run["layer"])
    if run["field"] not in A.columns:
        return None
    A = A[A[run["field"]] == run["area"]]
    return shapely.make_valid(shapely.union_all(A.geometry.values)) if len(A) else None


def place_names(P, nahiyas, nahia_runs):
    """Nahia and qadaa of each piece. A run made for one nahia gives its name to all its pieces (edge pixels may fall
    just across the border); otherwise the nahia is found from a point inside the piece (nearest one on the outer border)."""
    pts = gpd.GeoDataFrame(geometry=P.geometry.representative_point().values, crs=P.crs)
    J = gpd.sjoin_nearest(pts, nahiyas, how="left")
    J = J[~J.index.duplicated()].sort_index()
    named = nahiyas.drop_duplicates("adm3_name").set_index("adm3_name")
    for run, name in nahia_runs.items():
        if name in named.index:
            here = (P["run"] == run).values
            for col in ("adm3_name1", "adm2_name", "adm2_name1"):
                J.loc[here, col] = named.at[name, col]
            J.loc[here, "adm3_name"] = name
    P["nahia"], P["nahia_ar"] = J.adm3_name.values, J.adm3_name1.values
    P["qadaa"], P["qadaa_ar"] = J.adm2_name.values, J.adm2_name1.values
    return P


def river_distance(P, river):
    segments = []
    for line in shapely.get_parts(river.geometry.values):
        xy = shapely.get_coordinates(line)
        segments.extend(shapely.linestrings(np.stack([xy[:-1], xy[1:]], axis=1)))
    tree = shapely.STRtree(segments)
    (idx, _), dist = tree.query_nearest(P.geometry.values, return_distance=True, all_matches=False)
    out = np.full(len(P), np.nan)
    out[idx] = dist
    return np.round(out)


# ---------- check against the engine ----------

def check_areas(run, P, tolerance=0.005):
    """Area per class after the cut against the run's own areas.csv."""
    path = os.path.join(run["folder"], "areas.csv")
    if not os.path.isfile(path):
        return [{"run": run["run"], "class_code": None, "engine_ha": None, "dashboard_ha": None, "ok": False, "note": "areas.csv is missing"}]
    engine = pd.read_csv(path, encoding="utf-8-sig").set_index("class_code").area_ha
    engine = engine[engine.index < 100]         # rows 101+ are "of which flagged" summaries, not classes
    ours = P.groupby("class_code").area_ha.sum()
    if 0 in engine.index:                       # row 0 is the engine's cultivated total (classes 1 to 3)
        ours.loc[0] = P[P.class_code.isin(CULTIVATED)].area_ha.sum()
    out = []
    for code in sorted(set(engine.index) | set(ours.index)):
        a, b = float(engine.get(code, 0.0)), float(ours.get(code, 0.0))
        out.append({"run": run["run"], "class_code": int(code), "engine_ha": round(a, 1), "dashboard_ha": round(b, 1),
                    "ok": bool(abs(a - b) <= max(1.0, tolerance * a))})
    return out


# ---------- the whole stage ----------

def _write(frame, data_dir, name, layer):
    tmp = os.path.join(data_dir, "_new_" + name)
    if os.path.exists(tmp):
        os.remove(tmp)
    frame.to_file(tmp, layer=layer, driver="GPKG", engine="pyogrio")
    os.replace(tmp, os.path.join(data_dir, name))


def truecolor_blocks(cfg, run):
    """The true-colour blocks the engine built for the run's date range (in the download cache)."""
    cache = run["cache_dir"]
    if not os.path.isdir(cache):                          # results copied from another computer: this computer's cache
        cache = os.path.join(os.path.dirname(os.path.abspath(cfg["results_dir"])), "cache")
    folder = os.path.join(cache, "composites", f"{run['image_start']}_{run['image_end']}")
    return sorted(glob.glob(os.path.join(glob.escape(folder), "*_tc.tif")))


def prepare(cfg, say=print):
    runs = pick_runs(cfg["results_dir"], cfg.get("runs") or None)
    if not runs:
        raise ValueError(f"No finished runs in {cfg['results_dir']}")
    shapes = {r["run"]: area_shape(cfg, r) for r in runs}

    # a run whose area lies inside another run's area (same season) would count the same ground twice
    keep = []
    for r in sorted(runs, key=lambda r: -(shapes[r["run"]].area if shapes[r["run"]] is not None else 0)):
        g = shapes[r["run"]]
        over = next((k["run"] for k in keep
                     if g is not None and shapes[k["run"]] is not None and (k["year"], k["season"]) == (r["year"], r["season"])
                     and shapely.intersection(g, shapes[k["run"]]).area > 0.5 * g.area), None)
        if over:
            say(f"skipped {r['run']}: its area is already inside {over}")
        else:
            keep.append(r)
    runs = sorted(keep, key=lambda r: (r["year"], r["season"], r["area"]))

    known = bool(cfg["contracts"]["path"])
    C = with_holder_names(load_contracts(cfg))
    nahiyas = load_admin(cfg, "nahiya_adm3")[["adm3_name", "adm3_name1", "adm2_name", "adm2_name1", "geometry"]]
    river = gpd.read_file(cfg["river"]).to_crs(CRS)

    fields, states, checks = [], [], []
    for r in runs:
        say(f"{r['run']}: cutting at contracts ...")
        G = gpd.read_file(os.path.join(r["folder"], "analysis.gpkg"), layer="winter_crops").to_crs(CRS)
        aoi = shapes[r["run"]]
        area = aoi if aoi is not None else shapely.box(*G.total_bounds)
        C_run = C.iloc[sorted(C.sindex.query(area, predicate="intersects"))].reset_index(drop=True)
        P = build_fields(r, G, C_run, float(cfg["min_field_ha"]), known)
        checks.extend(check_areas(r, P))
        fields.append(P)
        if known:
            state = contract_state(r, G, C_run, aoi)
            of = C_run.set_index("contract_uid", drop=False)
            state["seen_pct"] = contract_seen(r, of[~of.index.duplicated()].loc[state.contract_uid], aoi)
            never = (state.seen_pct < SEEN_MIN * 100) & (state.status == "not_planted")
            state.loc[never, "status"] = "outside_run"       # ground the run never saw is not "not planted"
            states.append(state)
        say(f"  {len(G)} polygons -> {len(P)} pieces, {len(C_run)} contracts in the area")

    P = gpd.GeoDataFrame(pd.concat(fields, ignore_index=True), crs=CRS)
    P = place_names(P, nahiyas, {r["run"]: r["area"] for r in runs if r["layer"] == "nahiya_adm3"})
    P["dist_river_m"] = river_distance(P, river)
    P = to_review(label_pieces(P, runs, say))
    of_contract = C.set_index("contract_uid")[["sector_no", "sector_name", "parcel_no"]]
    P = P.join(of_contract, on="contract_uid")
    if not P.uid.is_unique:
        P["uid"] = P.uid + np.where(P.uid.duplicated(), "-" + P.groupby("uid").cumcount().astype(str), "")

    os.makedirs(cfg["data_dir"], exist_ok=True)
    _write(P, cfg["data_dir"], "fields.gpkg", "fields")
    contracts_file, sample, n_contracts = "", False, 0
    if known:
        S = pd.concat(states, ignore_index=True)
        CS = gpd.GeoDataFrame(S.merge(C, on="contract_uid", how="left"), geometry="geometry", crs=CRS)
        sample, n_contracts = bool(CS.is_sample.any()), int(len(CS))
        contracts_file = "contracts_sample.gpkg" if sample else "contracts.gpkg"
        _write(place_names(CS, nahiyas, {}), cfg["data_dir"], contracts_file, "contracts")

    images, colour = {}, {}
    for r in runs:
        if not r["ndvi"]:
            continue
        os.makedirs(os.path.join(cfg["data_dir"], "ndvi"), exist_ok=True)
        name = os.path.join("ndvi", r["run"] + ".tif")
        if make_copy(r["ndvi"], os.path.join(cfg["data_dir"], name)):
            say(f"  NDVI copy made for {r['run']}")
        images[r["run"]] = name.replace(os.sep, "/")
        blocks = truecolor_blocks(cfg, r)
        if blocks:
            os.makedirs(os.path.join(cfg["data_dir"], "tc"), exist_ok=True)
            picture = os.path.join("tc", r["run"] + ".tif")
            say(f"{r['run']}: true-colour picture ...")
            if make_truecolor(blocks, os.path.join(cfg["data_dir"], name), os.path.join(cfg["data_dir"], picture)):
                colour[r["run"]] = picture.replace(os.sep, "/")

    manifest = {
        "made": dt.datetime.now().isoformat(timespec="seconds"),
        "format": 7,          # 2: true colour, 3: names and numbers, 4: division and type, 5: file number and ifraz, 6: seasons, 7: NDVI values and review of permanent candidates
        "fields_file": "fields.gpkg",
        "contracts_file": contracts_file,
        "contracts_source": cfg["contracts"]["path"],      # the plugin prepares again when this changes
        "sample_names": sample,
        "min_field_ha": float(cfg["min_field_ha"]),
        "runs": [dict({k: r[k] for k in ("run", "area", "year", "season", "image_start", "image_end", "finished", "farm_blocks_only")},
                      ndvi=images.get(r["run"]), truecolor=colour.get(r["run"])) for r in runs],
        "sources": sorted({s for r in runs for s in r["sources"]}),
        "totals": {
            "pieces": int(len(P)),
            "fields": int(P.is_field.sum()),
            "to_review": int((P.certainty == "review").sum()),
            "cultivated_ha": round(float(P[P.cultivated == 1].area_ha.sum()), 1),
            "cultivated_outside_ha": round(float(P[(P.cultivated == 1) & (P.inside == 0)].area_ha.sum()), 1),
            "contracts": n_contracts,
        },
        "area_check": checks,
    }
    with open(os.path.join(cfg["data_dir"], "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    return manifest
