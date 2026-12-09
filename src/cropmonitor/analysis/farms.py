"""Optional last step: pivots per farm. Runs every time (it is cheap) after the stages, only when the config has a `farms` layer.

Each pivot (layer `pivots`) goes to the farm polygon that contains its centre. Adds column `farm` to `pivots`, writes layer `farms`
(farms touching the area, with counts) and pivots_per_farm.csv. Pivots outside every farm keep `farm` empty and are counted apart.
Counts use pivots that are planted (the same ones as the totals in pivots.csv); idle circles (not green enough) are counted separately.
"""
import geopandas as gpd
import numpy as np
import pandas as pd
import shapely


def run(ctx) -> dict:
    spec = ctx.cfg["farms"]
    try:
        P = gpd.read_file(ctx.gpkg, layer="pivots")
    except Exception:
        return {}
    P = P.drop(columns=[c for c in ("farm",) if c in P.columns])
    if not spec:
        P.to_file(ctx.gpkg, layer="pivots", driver="GPKG")
        return {}
    import os
    path = spec["path"] if os.path.isabs(spec["path"]) else os.path.join(ctx.cfg.base_dir, spec["path"])
    F = gpd.read_file(path, layer=spec.get("layer") or None).to_crs(ctx.crs)
    F = F[F.geometry.notna() & ~F.geometry.is_empty].reset_index(drop=True)
    F = F[shapely.intersects(F.geometry.values, ctx.aoi.geometry)].reset_index(drop=True)
    nf = spec.get("name_field")
    F["farm"] = F[nf].astype(str) if nf and nf in F.columns else ["farm_" + str(i + 1) for i in range(len(F))]
    F = F[["farm", "geometry"]]
    pts = gpd.GeoDataFrame({"pivot_id": P.pivot_id.values}, geometry=gpd.points_from_xy(P.center_x, P.center_y), crs=ctx.crs)
    J = gpd.sjoin(pts, F, how="left", predicate="within").drop_duplicates("pivot_id")
    P["farm"] = P.pivot_id.map(J.set_index("pivot_id")["farm"]).fillna("")
    P.to_file(ctx.gpkg, layer="pivots", driver="GPKG")
    P.drop(columns="geometry").to_csv(ctx.path("pivot_list.csv"), index=False, encoding="utf-8-sig")
    inside = P[P.farm != ""]
    rows = []
    for name, g in inside.groupby("farm"):
        pl = g[g.planted == 1]
        rows.append({"farm": name, "pivots_confirmed": int((pl.confidence == "confirmed").sum()), "pivots_probable": int((pl.confidence == "probable").sum()),
                     "pivot_ha": round(float(pl.area_ha.sum()), 1), "idle_circles": int((g.planted == 0).sum())})
    T = pd.DataFrame(rows, columns=["farm", "pivots_confirmed", "pivots_probable", "pivot_ha", "idle_circles"])
    T = F.drop_duplicates("farm")[["farm"]].merge(T, on="farm", how="left").fillna(0)
    for c in ("pivots_confirmed", "pivots_probable", "idle_circles"):
        T[c] = T[c].astype(int)
    T = T.sort_values(["pivots_confirmed", "pivots_probable"], ascending=False)
    T.to_csv(ctx.path("pivots_per_farm.csv"), index=False, encoding="utf-8-sig")
    F.merge(T, on="farm").to_file(ctx.gpkg, layer="farms", driver="GPKG")
    out = P[P.farm == ""]
    info = {"n_farms": int(len(F)), "farms_with_pivots": int((T.pivots_confirmed + T.pivots_probable > 0).sum()),
            "pivots_outside_farms": int(((out.planted == 1)).sum()), "pivots_in_farms": int(((inside.planted == 1)).sum())}
    ctx.say("farms", f"{info['n_farms']} farms touch the area, {info['farms_with_pivots']} have pivots; {info['pivots_outside_farms']} planted pivots are outside every farm")
    return info
