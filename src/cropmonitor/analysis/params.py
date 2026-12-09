"""All analysis thresholds in one place. They are assumptions, not validated; change them in the config under "analysis" -> "params"
and run `cropmonitor analyse` again: only the stages that depend on a changed value are repeated, nothing is downloaded.
Distances are in metres and areas in hectares so the values do not depend on the grid used inside the code.
"""
import copy

DEFAULTS = {
    "green_min": 0.35,                   # April peak NDVI at or above this counts as green / planted
    "patches": {"min_patch_px": 100, "hole_px": 100, "simplify_m": 3.0},        # 1 ha at 10 m; holes up to 1 ha are filled (cloud residue, bare spots)
    "water": {"jrc_min": 50, "min_votes": 2, "lake_min_km2": 5.0, "open_m": 240.0, "regrow_m": 300.0, "margin_m": 300.0, "min_lake_polygon_km2": 1.0},
    "pivots": {"ndvi_min": 0.25, "min_component_px": 300, "min_radius_m": 100.0, "h_px": 2.0, "smooth_px": 1.5, "pivot_ha": [3.0, 150.0],
               "fill_min": 0.80, "ring_min": 0.75, "fill_prob": 0.70, "ring_prob": 0.70, "ring_tol": 0.12},
    "algae": {"zone_margin_m": 300.0, "tex_win": 21, "tex_max": 0.03, "min_ha": 1.0},
    "wet": {"jrc_min": 10, "water_years_min": 2, "near_m": 90.0, "wet_pct_flag": 10.0, "near_pct_flag": 30.0, "solidity_max": 0.85, "reed_max_ha": 100.0, "water_now_pct": 50.0},
    "wadi": {"min_area_km2": 2.0, "corridor_m": 120.0, "corridor_pct": 50.0, "river_clear_m": 600.0, "jrc_water_min": 25,
             "elong_min": 5.0, "width_max_m": 90.0, "rect_fill_max": 0.6, "min_ha": 2.0},
    "classes": {"jan_mndwi_water": 0.10, "jan_ndvi_evergreen": 0.50, "apr_ndvi_evergreen": 0.60, "min_blob_px": 100, "built_pct_urban": 50.0,
                "pivot_green_min": 50.0, "simplify_m": 3.0},
    # report only (changing these does not repeat any analysis stage)
    "report": {"contract_planted_min_pct": 50.0, "contract_partial_min_pct": 10.0, "min_observed_pct": 70.0, "target_se": 0.02, "min_per_stratum": 20,
               "expected_accuracy": {"pivot": 0.90, "pivot_probable": 0.75, "field_plain": 0.85, "field_wadi": 0.50, "field_evergreen": 0.60, "field_nearwater": 0.65,
                                      "field_reed_wetland": 0.50, "algae_on_water": 0.70, "urban_green": 0.70, "unmapped_green_small": 0.60,
                                      "unmapped_nearmiss": 0.85, "unmapped_background": 0.95}},
}


def merged(user: dict | None) -> dict:
    out = copy.deepcopy(DEFAULTS)
    for k, v in (user or {}).items():
        if k not in out:
            raise KeyError(f"unknown analysis parameter {k!r}; known: {sorted(out)}")
        if isinstance(out[k], dict):
            bad = set(v) - set(out[k])
            if bad:
                raise KeyError(f"unknown parameter(s) {sorted(bad)} in analysis.params.{k}; known: {sorted(out[k])}")
            out[k].update(v)
        else:
            out[k] = v
    return out
