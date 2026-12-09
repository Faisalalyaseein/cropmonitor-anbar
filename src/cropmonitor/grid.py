"""Fixed block grid: square blocks aligned to multiples of `block_m` in the run CRS, so any area reuses the same blocks."""
import math
from typing import List, Tuple

from shapely.geometry import box

Block = Tuple[float, float, float, float]


def block_id(b: Block, block_m: int = 20000) -> str:
    """E240N3660 = lower-left corner (240000, 3660000) in kilometres."""
    return f"E{int(round(b[0] / 1000))}N{int(round(b[1] / 1000))}"


def blocks_for(geom, block_m: int = 20000) -> List[Block]:
    """Blocks that overlap the geometry (touching an edge only does not count)."""
    minx, miny, maxx, maxy = geom.bounds
    x0 = math.floor(minx / block_m) * block_m
    y0 = math.floor(miny / block_m) * block_m
    out = []
    x = x0
    while x < maxx:
        y = y0
        while y < maxy:
            b = box(x, y, x + block_m, y + block_m)
            if b.intersection(geom).area > 0:
                out.append((float(x), float(y), float(x + block_m), float(y + block_m)))
            y += block_m
        x += block_m
    return sorted(out)
