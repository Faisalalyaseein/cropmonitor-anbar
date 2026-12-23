"""A light copy of each run's NDVI image for the map: one byte per pixel, in web-map coordinates, with overviews.

The engine's image is large (hundreds of MB) and has no overviews, so drawing it directly would be far too slow.
"""
import os

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.vrt import WarpedVRT
from rasterio.warp import transform_bounds
from rasterio.windows import Window

LOW, HIGH = -0.2, 1.0      # NDVI range kept; byte 0 means "no data", 1..255 covers LOW..HIGH
RES = 12.0                 # web-map metres per pixel (about 10 m on the ground at this latitude)
BLOCK = 512


def to_byte(ndvi, valid):
    out = np.round((np.clip(ndvi, LOW, HIGH) - LOW) / (HIGH - LOW) * 254).astype("uint8") + 1
    out[~valid] = 0
    return out


def make_copy(source, target):
    """Writes `target` from `source` unless it is already newer than the source. Returns True when it was written."""
    if os.path.isfile(target) and os.path.getmtime(target) >= os.path.getmtime(source):
        return False
    tmp = target + ".new"
    with rasterio.open(source) as src, WarpedVRT(src, crs="EPSG:3857", resampling=Resampling.bilinear,
                                                 nodata=src.nodata, src_nodata=src.nodata) as full:
        width = max(1, int(round((full.bounds.right - full.bounds.left) / RES)))
        height = max(1, int(round((full.bounds.top - full.bounds.bottom) / RES)))
        transform = rasterio.transform.from_bounds(*full.bounds, width, height)
        with WarpedVRT(src, crs="EPSG:3857", transform=transform, width=width, height=height,
                       resampling=Resampling.bilinear, nodata=src.nodata, src_nodata=src.nodata) as vrt:
            with rasterio.open(tmp, "w", driver="GTiff", width=width, height=height, count=1, dtype="uint8", nodata=0,
                               crs="EPSG:3857", transform=transform, tiled=True, blockxsize=BLOCK, blockysize=BLOCK,
                               compress="deflate") as dst:
                for y in range(0, height, BLOCK):
                    for x in range(0, width, BLOCK):
                        win = Window(x, y, min(BLOCK, width - x), min(BLOCK, height - y))
                        data = vrt.read(1, window=win)
                        valid = np.isfinite(data) & (data != (src.nodata if src.nodata is not None else np.nan))
                        dst.write(to_byte(data, valid), 1, window=win)
                dst.build_overviews([2, 4, 8, 16, 32, 64], Resampling.nearest)
    os.replace(tmp, target)
    return True


def make_truecolor(sources, like, target):
    """The run's true-colour picture for the map: the engine's blocks (`sources`) put on the grid of the run's NDVI copy
    (`like`), so both pictures cover the same ground. JPEG inside, with a mask for the empty part.
    False when no block touches the run."""
    with rasterio.open(like) as ref:
        crs, transform, width, height, box = ref.crs, ref.transform, ref.width, ref.height, ref.bounds
    touching = []
    for path in sources:
        with rasterio.open(path) as src:
            w, s, e, n = transform_bounds(src.crs, crs, *src.bounds)
        if w < box.right and e > box.left and s < box.top and n > box.bottom:
            touching.append((path, (w, s, e, n)))
    if not touching:
        return False
    if os.path.isfile(target) and os.path.getmtime(target) >= max(os.path.getmtime(p) for p in [like] + [t[0] for t in touching]):
        return True
    tmp = target + ".new"
    opened = [rasterio.open(path) for path, _ in touching]
    views = [WarpedVRT(src, crs=crs, transform=transform, width=width, height=height, resampling=Resampling.bilinear,
                       src_nodata=0, nodata=0) for src in opened]
    try:
        with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True), rasterio.open(like) as ref, rasterio.open(
                tmp, "w", driver="GTiff", width=width, height=height, count=3, dtype="uint8", crs=crs, transform=transform,
                tiled=True, blockxsize=BLOCK, blockysize=BLOCK, compress="jpeg", photometric="ycbcr", jpeg_quality=85) as dst:
            for y in range(0, height, BLOCK):
                for x in range(0, width, BLOCK):
                    win = Window(x, y, min(BLOCK, width - x), min(BLOCK, height - y))
                    inside = ref.read(1, window=win) > 0                       # the run's own ground
                    out = np.zeros((3, int(win.height), int(win.width)), "uint8")
                    if inside.any():
                        left, top = transform * (x, y)
                        right, bottom = transform * (x + win.width, y + win.height)
                        for view, (_, (w, s, e, n)) in zip(views, touching):
                            if w < right and e > left and s < top and n > bottom:
                                part = view.read(window=win)
                                empty = (out == 0).all(axis=0)
                                out[:, empty] = part[:, empty]
                    shown = inside & (out > 0).any(axis=0)
                    out[:, ~shown] = 0
                    dst.write(out, window=win)
                    dst.write_mask(shown, window=win)
            dst.build_overviews([2, 4, 8, 16, 32, 64], Resampling.average)
    finally:
        for item in views + opened:
            item.close()
    os.replace(tmp, target)
    return True
