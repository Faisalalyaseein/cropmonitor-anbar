"""«مسار العقد خلال الموسم»: what a contract did over one winter season, from three statuses the dashboard already has:
December's early emergence (e12, the year before), February's or early March's (e02, e03) and April's result (winter).

No new images. «lost» is not proof of a failed crop (weeds ploughed, fodder cut or grazed, an image error): it is a list
for a field visit. «late» may be late sowing or slow emergence; the images cannot tell."""
import pandas as pd

LABELS = {"early_kept": "طلع مبكر وثبت", "late_kept": "طلع متأخر وثبت", "lost": "طلع وما كمل",
          "april_only": "بيّن بنيسان بس", "nothing": "ما طلع بكل الموسم", "green_before": "أخضر من قبل كانون",
          "not_observed": "لم يُرصد"}


def season_path(dec, feb, april):
    """dec, feb: emerged, not_yet, green_before or outside_run. april: planted, partial, not_planted or outside_run."""
    up = april in ("planted", "partial")
    if "outside_run" in (dec, feb) or april == "outside_run":
        return "not_observed"
    if "green_before" in (dec, feb) and "emerged" not in (dec, feb):
        return "green_before"
    if dec == "emerged":
        return "early_kept" if up else "lost"
    if feb == "emerged":
        return "late_kept" if up else "lost"
    return "april_only" if up else "nothing"


def add(S):
    """Adds «season_path» and «path_missing» to the contracts table (one row per contract, area and period). Both are on
    the winter rows of a year that has any early analysis; a contract lacking one of the three gets no class, and
    path_missing says which (e12, e02 standing for February or early March, winter)."""
    S["season_path"], S["path_missing"] = "", ""
    if not len(S):
        return S
    # a contract analysed in two areas: the larger part that was actually seen speaks for it
    order = S.assign(seen=(S.status != "outside_run").astype(int)).sort_values(["seen", "area_in_run_ha"], ascending=False)
    of = order.drop_duplicates(["contract_uid", "year", "season"]).set_index(["contract_uid", "year", "season"]).status
    have = {(int(y), s) for y, s in zip(S.year, S.season)}
    classes, missing = [], []
    for uid, year, season in zip(S.contract_uid, S.year, S.season):
        year = int(year)
        if season != "winter" or not ((year - 1, "e12") in have or (year, "e02") in have or (year, "e03") in have):
            classes.append("")
            missing.append("")
            continue
        dec = of.get((uid, year - 1, "e12"))
        feb = of.get((uid, year, "e02"), of.get((uid, year, "e03")))
        april = of.get((uid, year, "winter"))
        lack = [name for name, v in (("e12", dec), ("e02", feb), ("winter", april)) if v is None or pd.isna(v) or v == "none"]
        classes.append("" if lack else season_path(dec, feb, april))
        missing.append(",".join(lack))
    S["season_path"], S["path_missing"] = classes, missing
    return S
