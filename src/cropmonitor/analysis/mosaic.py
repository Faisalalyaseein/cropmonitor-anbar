"""Stage `mosaic`: the cached block composites of the main window (and the January window if used) become one raster each over the run's blocks."""
import numpy as np
import rasterio

from ..cache import Manifest
from ..download import block_bounds
from .ctx import RES, Ctx, write_raster

NODATA = -9999.0


def composite_files(ctx: Ctx, window) -> dict:
    man = Manifest(ctx.cfg.path(ctx.cfg["cache_dir"]))
    lvl = ctx.cfg.level(window)
    found, missing = {}, []
    for bid in ctx.plan.blocks:
        it = man.find(bid, window["start"], window["end"], lvl)
        (found.__setitem__(bid, it) if it else missing.append(bid))
    if missing:
        raise ValueError(f"window {window['id']}: {len(missing)} block(s) not downloaded yet ({', '.join(missing[:6])}{' ...' if len(missing) > 6 else ''}). Run `cropmonitor download` first.")
    return found


def signature(ctx: Ctx) -> list:
    """What the stage was built from: file, size and time of every composite used (changes when a composite is rebuilt)."""
    import os
    out = []
    for w in [ctx.main_window] + ([ctx.jan_window] if ctx.jan_window else []):
        for bid, it in sorted(composite_files(ctx, w).items()):
            st = os.stat(it["path"])
            out.append([w["id"], bid, it["path"], st.st_size, int(st.st_mtime)])
    return out


def _fill(ctx: Ctx, files: dict, bands: tuple):
    outs = [np.full((ctx.H, ctx.W), NODATA, np.float32) for _ in bands]
    n = int(round(ctx.block_m / RES))
    for bid, it in files.items():
        b = block_bounds(bid, ctx.block_m)
        c0 = int(round((b[0] - ctx.bounds[0]) / RES)); r0 = int(round((ctx.bounds[3] - b[3]) / RES))
        with rasterio.open(it["path"]) as s:
            if (s.height, s.width) != (n, n):
                raise ValueError(f"{it['path']} is {s.height}x{s.width}, expected {n}x{n}: the block size changed since it was built")
            for o, bd in zip(outs, bands):
                o[r0:r0 + n, c0:c0 + n] = s.read(bd)
    return outs


def _fill_named(ctx: Ctx, files: dict, names: tuple):
    """Like _fill but by band name. A block whose file lacks a band (cached before it existed) stays no-data there. Returns (arrays, how many blocks had all of them)."""
    outs = [np.full((ctx.H, ctx.W), NODATA, np.float32) for _ in names]
    n = int(round(ctx.block_m / RES))
    full = 0
    for bid, it in files.items():
        b = block_bounds(bid, ctx.block_m)
        c0 = int(round((b[0] - ctx.bounds[0]) / RES)); r0 = int(round((ctx.bounds[3] - b[3]) / RES))
        with rasterio.open(it["path"]) as s:
            have = [s.descriptions[i] for i in range(s.count)]
            ok = 0
            for o, nm in zip(outs, names):
                if nm in have:
                    o[r0:r0 + n, c0:c0 + n] = s.read(have.index(nm) + 1)
                    ok += 1
            full += ok == len(names)
    return outs, full


def run(ctx: Ctx):
    files = composite_files(ctx, ctx.main_window)
    (ndvi,) = _fill(ctx, files, (1,))
    write_raster(ctx.path("ndvi_peak_10m.tif"), ndvi, ctx.tf, ctx.crs, "float32", NODATA)
    ctx.say("mosaic", f"April peak NDVI mosaic {ctx.W} x {ctx.H} px, valid {100 * float((ndvi > -5).mean()):.0f}%")
    savi, n_savi = _fill_named(ctx, files, ("savi_max",))           # extra outputs from the same cached composites: nothing is downloaded for them
    if n_savi:
        write_raster(ctx.path("savi_peak_10m.tif"), savi, ctx.tf, ctx.crs, "float32", NODATA)
        ctx.say("mosaic", f"SAVI peak written ({n_savi} of {len(files)} blocks have it; older cached blocks do not)")
    if ctx.cfg.level(ctx.main_window) == "full":
        ex, n_ex = _fill_named(ctx, files, ("ndmi_med", "ndre_med"))
        if n_ex:
            write_raster(ctx.path("extra_indices_10m.tif"), ex, ctx.tf, ctx.crs, "float32", NODATA, ["ndmi_med", "ndre_med"])
            ctx.say("mosaic", f"Moisture (NDMI) and chlorophyll (NDRE) medians written ({n_ex} of {len(files)} blocks)")
    if ctx.jan_window:
        med, mndwi = _fill(ctx, composite_files(ctx, ctx.jan_window), (2, 5))
        write_raster(ctx.path("jan_10m.tif"), [med, mndwi], ctx.tf, ctx.crs, "float32", NODATA, ["ndvi_med", "mndwi_med"])
        ctx.say("mosaic", "January median NDVI and MNDWI mosaic written")
        ok = (ndvi > -5) & (med > -5)
        change = np.where(ok, ndvi - med, NODATA).astype(np.float32)          # main window peak minus January median: new growth (+) versus green all winter (about 0)
        write_raster(ctx.path("ndvi_change_10m.tif"), change, ctx.tf, ctx.crs, "float32", NODATA)
