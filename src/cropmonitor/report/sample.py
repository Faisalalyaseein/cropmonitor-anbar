"""Accuracy-sample needs: how many reference points to label, and how precise the overall accuracy will be with them.

Strata are the map classes (with the review flags separating doubtful parts of the fields) plus the unmapped land, so omission is checked too.
Sample size follows Olofsson et al. (2014): n = (sum W_i S_i)^2 / S(O)^2 with S_i = sqrt(U_i (1 - U_i)), W_i the area weight and U_i the expected accuracy.
The expected accuracies are GUESSES (report.params.expected_accuracy), not results: they only decide how many points to label. The accuracy itself comes
from the labelled points, never from this table.
"""
import numpy as np
import pandas as pd
import rasterio
from rasterio.windows import Window

STRATA = ["pivot", "pivot_probable", "field_plain", "field_wadi", "field_evergreen", "field_nearwater", "field_reed_wetland", "algae_on_water", "urban_green",
          "unmapped_green_small", "unmapped_nearmiss", "unmapped_background", "unmapped_assumed_bare"]
NOT_SAMPLED = {"unmapped_assumed_bare": "NDVI under 0.10: taken as bare, not labelled"}


def strata_areas(ctx) -> pd.DataFrame:
    """Hectares of each stratum inside the area of interest, counted on the finished map (flags decide the field strata, NDVI the unmapped ones)."""
    cnt = {s: 0 for s in STRATA}; unobserved = 0
    with rasterio.open(ctx.path("winter_classes.tif")) as rc, rasterio.open(ctx.path("winter_flags.tif")) as rf, rasterio.open(ctx.path("ndvi_peak_10m.tif")) as rn:
        H, W = rc.height, rc.width
        for r0 in range(0, H, 2000):
            h = min(2000, H - r0)
            win = Window(0, r0, W, h)
            wtf = ctx.tf * rasterio.Affine.translation(0, r0)
            m = ctx.aoi_mask((h, W), wtf)
            if not m.any():
                continue
            c = rc.read(1, window=win)[m]; f = rf.read(1, window=win)[m]; nd = rn.read(1, window=win)[m]
            F = (c == 3)
            wadi, ev, nw = (f & 16) > 0, (f & 8) > 0, (f & 1) > 0
            cnt["pivot"] += int((c == 1).sum()); cnt["pivot_probable"] += int((c == 2).sum())
            cnt["field_wadi"] += int((F & wadi).sum())
            cnt["field_evergreen"] += int((F & ev & ~wadi).sum())
            cnt["field_nearwater"] += int((F & nw & ~wadi & ~ev).sum())
            cnt["field_reed_wetland"] += int((F & ((f & 6) > 0) & ~wadi & ~ev & ~nw).sum())
            cnt["field_plain"] += int((F & (f == 0)).sum())
            cnt["algae_on_water"] += int((c == 10).sum()); cnt["urban_green"] += int((c == 11).sum())
            un = (c == 0) & (nd > -5)
            cnt["unmapped_green_small"] += int((un & (nd >= 0.35)).sum())
            cnt["unmapped_nearmiss"] += int((un & (nd >= 0.20) & (nd < 0.35)).sum())
            cnt["unmapped_background"] += int((un & (nd >= 0.10) & (nd < 0.20)).sum())
            cnt["unmapped_assumed_bare"] += int((un & (nd < 0.10)).sum())
            unobserved += int((nd <= -5).sum())
    df = pd.DataFrame({"stratum": STRATA, "area_ha": [cnt[s] * 0.01 for s in STRATA]})
    df.attrs["unobserved_ha"] = unobserved * 0.01
    return df


def sample_needs(strata: pd.DataFrame, p: dict):
    """Returns (table, summary). Per stratum: weight, guessed accuracy, and the number of points to label for the target precision of the overall accuracy."""
    U = p["expected_accuracy"]; target = p["target_se"]; min_n = p["min_per_stratum"]
    d = strata[~strata.stratum.isin(NOT_SAMPLED)].copy()
    tot = strata.area_ha.sum()                       # weights are over everything the map covers, bare land included
    d["weight"] = d.area_ha / tot if tot else 0.0
    d["expected_accuracy_guess"] = d.stratum.map(U)
    d["S"] = np.sqrt(d.expected_accuracy_guess * (1 - d.expected_accuracy_guess))
    n_total = int(np.ceil(((d.weight * d.S).sum() / target) ** 2)) if (d.weight * d.S).sum() > 0 else 0
    share = (d.weight * d.S) / max((d.weight * d.S).sum(), 1e-12)
    d["n_proportional"] = np.ceil(share * n_total).astype(int)
    present = d.area_ha > 0
    d["n_to_label"] = np.where(present, np.maximum(d.n_proportional, min_n), 0).astype(int)
    d["n_to_label"] = np.minimum(d.n_to_label, np.where(present, np.ceil(d.area_ha / 0.09).astype(int), 0))      # cannot label more 30 m squares than fit
    n = d.n_to_label
    se = float(np.sqrt(((d.weight ** 2) * (d.S ** 2) / np.maximum(n, 1)).sum()))
    d.attrs.update(n_total_olofsson=n_total, n_total_planned=int(n.sum()), target_se=target, se_with_plan=se)
    return d[["stratum", "area_ha", "weight", "expected_accuracy_guess", "n_proportional", "n_to_label"]].reset_index(drop=True), dict(d.attrs)
