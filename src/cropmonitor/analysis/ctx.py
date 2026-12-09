"""The working context of one analysis run: area, block grid, grids at 10 m and 20 m, file names."""
import os
import warnings
from dataclasses import dataclass, field
from typing import Callable, List, Optional

import numpy as np
import rasterio
from rasterio import features
from rasterio.transform import from_origin

from .. import aoi as aoi_mod
from ..download import block_bounds
from ..plan import Plan
from . import params as params_mod

warnings.filterwarnings("ignore")
RES = 10.0
ANC = 20.0          # ancillary layers (water, land cover, DEM) are kept at 20 m: 20 km blocks divide into 1000 cells exactly


@dataclass
class Ctx:
    cfg: object
    plan: Plan
    dir: str
    params: dict
    progress: Callable[[dict], None] = lambda e: None
    aoi: object = None
    bounds: tuple = None
    H: int = 0
    W: int = 0
    h_a: int = 0
    w_a: int = 0
    tf: object = None
    tf_a: object = None
    crs: int = 32638
    block_m: int = 20000
    main_window: dict = field(default_factory=dict)
    jan_window: Optional[dict] = None

    @classmethod
    def make(cls, cfg, plan: Plan, progress=None):
        a = (cfg.data.get("analysis") or {})
        p = params_mod.merged(a.get("params"))
        d = os.path.join(cfg.path(cfg["work_dir"]), cfg["name"])
        os.makedirs(d, exist_ok=True)
        c = cls(cfg, plan, d, p, progress or (lambda e: None))
        c.aoi = aoi_mod.load_aoi(cfg)
        c.crs, c.block_m = cfg["crs"], cfg["block_m"]
        bb = [block_bounds(b, c.block_m) for b in plan.blocks]
        c.bounds = (min(b[0] for b in bb), min(b[1] for b in bb), max(b[2] for b in bb), max(b[3] for b in bb))
        c.W = int(round((c.bounds[2] - c.bounds[0]) / RES)); c.H = int(round((c.bounds[3] - c.bounds[1]) / RES))
        c.w_a = int(round((c.bounds[2] - c.bounds[0]) / ANC)); c.h_a = int(round((c.bounds[3] - c.bounds[1]) / ANC))
        c.tf = from_origin(c.bounds[0], c.bounds[3], RES, RES)
        c.tf_a = from_origin(c.bounds[0], c.bounds[3], ANC, ANC)
        wins = {w["id"]: w for w in cfg.windows}
        mid = a.get("main_window") or cfg.windows[0]["id"]
        if mid not in wins:
            raise ValueError(f"analysis.main_window {mid!r} is not one of the windows {sorted(wins)}")
        c.main_window = wins[mid]
        jid = a.get("jan_window")
        if jid:
            if jid not in wins:
                raise ValueError(f"analysis.jan_window {jid!r} is not one of the windows {sorted(wins)}")
            if cfg.level(wins[jid]) != "full":
                raise ValueError(f"window {jid!r} is used for January water and evergreen, so it needs \"indices\": \"full\"")
            c.jan_window = wins[jid]
        return c

    def path(self, name: str) -> str:
        return os.path.join(self.dir, name)

    @property
    def gpkg(self) -> str:
        return self.path("analysis.gpkg")

    def aoi_mask(self, shape, tf) -> np.ndarray:
        return features.rasterize([(self.aoi.geometry, 1)], out_shape=shape, transform=tf, fill=0, dtype="uint8").astype(bool)

    def say(self, stage, msg):
        self.progress({"event": "analysis", "stage": stage, "msg": msg})


def write_raster(path, arrays, tf, crs, dtype, nodata, names=None):
    arrays = [arrays] if isinstance(arrays, np.ndarray) else arrays
    H, W = arrays[0].shape
    prof = dict(driver="GTiff", height=H, width=W, count=len(arrays), dtype=dtype, crs=f"EPSG:{crs}", transform=tf, compress="deflate", nodata=nodata,
                tiled=True, blockxsize=256, blockysize=256)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".part"
    with rasterio.open(tmp, "w", **prof) as d:
        for i, a in enumerate(arrays, 1):
            d.write(a, i)
            if names:
                d.set_band_description(i, names[i - 1])
    os.replace(tmp, path)
