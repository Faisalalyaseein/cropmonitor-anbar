"""Winter against summer of the same year, from the two runs' own pictures. Adds columns, changes none:

  pieces     ndvi_winter, ndvi_summer, ndvi_jan   the piece's mean NDVI in the two seasons and in January
             season_pattern  'both' (planted in the other season too) | 'one' (this season only)
                             | 'unknown' (the other season was not seen there) | '' (not planted now)
             permanent       1 = green in both seasons, about equally, and green in January too.
                             A candidate for an orchard or another permanent cover, not a finding:
                             alfalfa and reeds look the same.
  contracts  seen_pct        share of the contract that the run's picture saw at all

The thresholds are assumptions; no accuracy has been measured.
"""
import os

import numpy as np
import rasterio
import shapely
from rasterio import features
from rasterio.enums import Resampling
from rasterio.vrt import WarpedVRT
from rasterio.windows import Window, from_bounds, transform as window_transform

SEEN_MIN = 0.8            # less of a piece seen in the other season = unknown
OTHER_MIN = 0.5           # this much of it planted then = planted in both seasons
PERM_MAX_DIFF = 0.15      # NDVI in the two seasons this close
PERM_MIN_JAN = 0.4        # and this green in January
PERM_MIN_SHARE = 0.5      # on this much of the piece
CULTIVATED = (1, 2, 3)    # classes of winter_classes.tif (the engine uses that name in summer as well)
BLOCK = 2048


def _valid(a, nodata):
    ok = np.isfinite(a)
    return ok & (a != nodata) if nodata is not None else ok


def _whole(bounds, src):
    """The pixel window of `src` that holds `bounds`, cut to the picture; None when they do not touch."""
    w = from_bounds(*bounds, transform=src.transform)
    col0, row0 = max(0, int(np.floor(w.col_off))), max(0, int(np.floor(w.row_off)))
    col1 = min(src.width, int(np.ceil(w.col_off + w.width)))
    row1 = min(src.height, int(np.ceil(w.row_off + w.height)))
    return (col0, row0, col1, row1) if col1 > col0 and row1 > row0 else None


def compare(own_pieces, own, other):
    """Per piece, from `other`'s picture: pixels seen, planted, permanent; NDVI sums (own, other, January) and the
    pixels January was seen on. `own` and `other` are runs of the two seasons; `own_pieces`: the planted pieces of
    `own`, any CRS. Also returns the pixel area in m2."""
    n = len(own_pieces)
    got = {k: np.zeros(n) for k in ("seen", "planted", "permanent", "ours", "theirs", "january", "january_seen")}

    def add(key, at, values=None):
        got[key] += np.bincount(ids[at] - 1, weights=None if values is None else values[at], minlength=n)[:n]
    summer = own if own["season"] == "summer" else other
    jan_path = os.path.join(summer["folder"], "jan_10m.tif")
    classes_path = os.path.join(other["folder"], "winter_classes.tif")
    with rasterio.open(other["ndvi"]) as src, rasterio.open(classes_path) as classes, rasterio.open(own["ndvi"]) as mine:
        geoms = own_pieces.to_crs(src.crs.to_wkt()).geometry.values
        box = _whole(shapely.total_bounds(geoms), src)
        if box is None:
            return got, abs(src.res[0] * src.res[1])
        tree = shapely.STRtree(geoms)
        jan = rasterio.open(jan_path) if os.path.isfile(jan_path) else None
        try:
            for row in range(box[1], box[3], BLOCK):
                for col in range(box[0], box[2], BLOCK):
                    win = Window(col, row, min(BLOCK, box[2] - col), min(BLOCK, box[3] - row))
                    tr = window_transform(win, src.transform)
                    shape = (int(win.height), int(win.width))
                    area = shapely.box(*rasterio.windows.bounds(win, src.transform))
                    here = tree.query(area, predicate="intersects")
                    if not len(here):
                        continue
                    ids = features.rasterize(((geoms[i], int(i) + 1) for i in here), out_shape=shape, transform=tr,
                                             fill=0, dtype="int32")
                    inside = ids > 0
                    if not inside.any():
                        continue
                    grid = dict(crs=src.crs, transform=tr, width=shape[1], height=shape[0], resampling=Resampling.nearest)
                    theirs = src.read(1, window=win)
                    with WarpedVRT(mine, nodata=mine.nodata, src_nodata=mine.nodata, **grid) as vrt:
                        ours = vrt.read(1)
                    with WarpedVRT(classes, nodata=classes.nodata, src_nodata=classes.nodata, **grid) as vrt:
                        kind = vrt.read(1)
                    ok = inside & _valid(theirs, src.nodata) & _valid(ours, mine.nodata) & (kind != (classes.nodata or 255))
                    grown = ok & np.isin(kind, CULTIVATED)
                    add("seen", ok)
                    add("planted", grown)
                    add("ours", ok, ours)
                    add("theirs", ok, theirs)
                    if jan is None:
                        continue
                    with WarpedVRT(jan, nodata=jan.nodata, src_nodata=jan.nodata, **grid) as vrt:
                        january = vrt.read(1)
                    winter_seen = ok & _valid(january, jan.nodata)
                    add("january_seen", winter_seen)
                    add("january", winter_seen, january)
                    same = grown & winter_seen & (np.abs(ours - theirs) <= PERM_MAX_DIFF) & (january >= PERM_MIN_JAN)
                    add("permanent", same)
        finally:
            if jan is not None:
                jan.close()
        return got, abs(src.res[0] * src.res[1])


def label_pieces(P, runs, say=print):
    """Adds season_pattern, permanent and the three NDVI values to the pieces."""
    pattern = np.where(P.cultivated.values == 1, "unknown", "").astype(object)
    permanent = np.zeros(len(P), "int64")
    ndvi = {k: np.full(len(P), np.nan) for k in ("ndvi_winter", "ndvi_summer", "ndvi_jan")}
    by_name = {r["run"]: r for r in runs}
    for name, r in by_name.items():
        if r["season"] not in ("winter", "summer"):          # an analysis of other dates is not one of the two seasons
            continue
        others = [o for o in runs if o["year"] == r["year"] and o["season"] in ({"winter", "summer"} - {r["season"]}) and o["ndvi"]]
        at = np.flatnonzero((P.run.values == name) & (P.cultivated.values == 1))
        if not others or not r["ndvi"] or not len(at):
            continue
        say(f"{name}: compared with the other season ...")
        mine = P.iloc[at]
        area = mine.geometry.area.values
        best_seen, share_planted, share_perm = np.zeros(len(at)), np.zeros(len(at)), np.zeros(len(at))
        mine_ndvi, their_ndvi, january = (np.full(len(at), np.nan) for _ in range(3))
        for other in others:                       # a piece is judged by the run that saw most of it
            got, pixel = compare(mine, r, other)
            seen = got["seen"]
            covered = np.minimum(1.0, seen * pixel / np.maximum(area, 1.0))
            better = covered > best_seen
            best_seen[better] = covered[better]
            share_planted[better] = got["planted"][better] / seen[better]
            share_perm[better] = got["permanent"][better] / seen[better]
            mine_ndvi[better] = got["ours"][better] / seen[better]
            their_ndvi[better] = got["theirs"][better] / seen[better]
            had = better & (got["january_seen"] > 0)
            january[had] = got["january"][had] / got["january_seen"][had]
        known = best_seen >= SEEN_MIN
        pattern[at[known]] = np.where(share_planted[known] >= OTHER_MIN, "both", "one")
        permanent[at[known]] = (share_perm[known] >= PERM_MIN_SHARE).astype(int)
        own_key, other_key = ("ndvi_winter", "ndvi_summer") if r["season"] == "winter" else ("ndvi_summer", "ndvi_winter")
        for key, values in ((own_key, mine_ndvi), (other_key, their_ndvi), ("ndvi_jan", january)):
            ndvi[key][at[known]] = np.round(values[known], 2)
    P["season_pattern"] = pattern
    P["permanent"] = permanent
    for key, values in ndvi.items():
        P[key] = values
    return P


def to_review(P):
    """A permanent candidate is for a person to settle: it goes to the review list."""
    for i in np.flatnonzero((P.permanent.values == 1) & (P.is_field.values == 1)):
        label = P.index[i]
        why = [w for w in str(P.at[label, "reasons"] or "").split(",") if w]
        P.at[label, "reasons"] = ",".join(why + ["allyear"])
        P.at[label, "certainty"] = "review"
    return P


def contract_medians(path, contracts, aoi):
    """Per contract, the median of an index picture (NDVI, SAVI) over its part inside the run area. None where the
    run has no such picture or saw none of the contract. It lets one contract be compared between analyses."""
    if not os.path.isfile(path):
        return [None] * len(contracts)
    out = []
    with rasterio.open(path) as src:
        shapes = contracts.geometry if aoi is None else contracts.geometry.intersection(aoi)
        for g in shapes.to_crs(src.crs.to_wkt()).values:
            if g is None or g.is_empty:
                out.append(None)
                continue
            w = from_bounds(*g.bounds, transform=src.transform)
            win = Window(int(np.floor(w.col_off)), int(np.floor(w.row_off)),
                         max(1, int(np.ceil(w.col_off + w.width)) - int(np.floor(w.col_off))),
                         max(1, int(np.ceil(w.row_off + w.height)) - int(np.floor(w.row_off))))
            data = src.read(1, window=win, boundless=True, fill_value=src.nodata)
            inside = features.geometry_mask([g], out_shape=data.shape, transform=window_transform(win, src.transform), invert=True)
            values = data[inside & _valid(data, src.nodata)]
            out.append(round(float(np.median(values)), 2) if values.size else None)
    return out


def contract_seen(run, contracts, aoi):
    """Per contract of `contracts`, the percentage (of its part inside the run area) that the run's picture saw.
    None when the run has no picture."""
    if not run["ndvi"]:
        return [None] * len(contracts)
    out = []
    with rasterio.open(run["ndvi"]) as src:
        crs = src.crs.to_wkt()
        shapes = contracts.geometry if aoi is None else contracts.geometry.intersection(aoi)
        for g in shapes.to_crs(crs).values:
            if g is None or g.is_empty:
                out.append(None)
                continue
            w = from_bounds(*g.bounds, transform=src.transform)
            win = Window(int(np.floor(w.col_off)), int(np.floor(w.row_off)),
                         max(1, int(np.ceil(w.col_off + w.width)) - int(np.floor(w.col_off))),
                         max(1, int(np.ceil(w.row_off + w.height)) - int(np.floor(w.row_off))))
            data = src.read(1, window=win, boundless=True, fill_value=src.nodata)
            inside = features.geometry_mask([g], out_shape=data.shape, transform=window_transform(win, src.transform), invert=True)
            if not inside.any():                   # thinner than a pixel: take every pixel it touches
                inside = features.geometry_mask([g], out_shape=data.shape, transform=window_transform(win, src.transform),
                                                invert=True, all_touched=True)
            total = int(inside.sum())
            out.append(round(100.0 * int((_valid(data, src.nodata) & inside).sum()) / total, 1) if total else None)
    return out
