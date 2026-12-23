"""A light copy of each run's NDVI image for the map: one byte per pixel, in web-map coordinates, with overviews.

The engine's image is large (hundreds of MB) and has no overviews, so drawing it directly would be far too slow.
"""
import os

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.vrt import WarpedVRT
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
