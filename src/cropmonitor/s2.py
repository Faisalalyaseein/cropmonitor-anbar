"""Sentinel-2 L2A access (Microsoft Planetary Computer STAC) and the index maths. The network part sits behind a small class so tests can replace it.

Cloud mask: SCL classes 0,1,3,8,9,10,11. Reflectance = (DN + offset) / 10000 with offset -1000 for processing baseline >= 4.0.
Indices: ndvi (B08,B04), ndmi (B08,B11), mndwi (B03,B11), ndre (B08,B05), bsi ((B11+B04)-(B08+B02)) / ((B11+B04)+(B08+B02)).
Level basic reads B04, B08, SCL only. Level full reads also B02, B03, B05, B11 (the 20 m bands are resampled to 10 m, bilinear).
"""
from dataclasses import dataclass, field
from typing import Dict, List

import numpy as np

STAC_URL = "https://planetarycomputer.microsoft.com/api/stac/v1"
SCL_MASKED = (0, 1, 3, 8, 9, 10, 11)
LEVEL_BANDS = {"basic": ("B04", "B08", "SCL"), "full": ("B02", "B03", "B04", "B05", "B08", "B11", "SCL")}
LEVEL_INDICES = {"basic": ("ndvi", "savi"), "full": ("ndvi", "savi", "ndre", "ndmi", "mndwi", "bsi")}
# Extra indices a user can add one group at a time (download.extra_indices in the config lists the index names). Each reads only the bands it needs;
# the composite holds the median over the dates used. The plugin keeps a copy of the groups (a test checks that the two agree).
INDEX_BANDS = {"ndwi": ("B03", "B08"), "mndwi": ("B03", "B11"), "ndmi": ("B08", "B11"), "ndre": ("B05", "B08"),
               "bsi": ("B02", "B04", "B08", "B11"), "evi": ("B02", "B04", "B08")}
EXTRA_GROUPS = {"water": ("ndwi", "mndwi", "ndmi"), "chloro": ("ndre",), "soil": ("bsi",), "evi": ("evi",)}
SAVI_L = 0.5                 # soil brightness factor: SAVI = (1 + L) (NIR - Red) / (NIR + Red + L), needs the same bands as NDVI
BILINEAR = {"B05", "B11"}
PX = 10.0


@dataclass
class ItemInfo:
    id: str
    date: str
    cloud: float
    baseline: float
    raw: object = field(default=None, repr=False)      # STAC item, kept to sign hrefs at read time (tokens expire)


def _nd(a, b):
    den = a + b
    return np.where(den > 0, (a - b) / np.where(den == 0, 1, den), np.nan).astype(np.float32)


def compute_indices(raw: Dict[str, np.ndarray], baseline: float, level: str) -> Dict[str, np.ndarray]:
    """raw: band name -> DN array on the block grid. Returns index name -> float32 with NaN where cloud, shadow, snow or no data."""
    off = -1000.0 if baseline >= 4.0 else 0.0
    r = {k: np.clip((v.astype(np.float32) + off) / 10000.0, 0, 1.5) for k, v in raw.items() if k != "SCL"}
    valid = (raw["B04"] > 0) & (raw["B08"] > 0) & ~np.isin(raw["SCL"], SCL_MASKED)
    out = {"ndvi": _nd(r["B08"], r["B04"]),
           "savi": ((1 + SAVI_L) * (r["B08"] - r["B04"]) / (r["B08"] + r["B04"] + SAVI_L)).astype(np.float32)}
    if level == "full":
        valid &= raw["B11"] > 0
        out.update(ndre=_nd(r["B08"], r["B05"]), ndmi=_nd(r["B08"], r["B11"]), mndwi=_nd(r["B03"], r["B11"]),
                   bsi=_nd(r["B11"] + r["B04"], r["B08"] + r["B02"]))
    for k in out:
        out[k][~valid] = np.nan
    return out


def bands_for(names) -> tuple:
    """The Sentinel-2 bands (plus SCL, the cloud mask) needed to compute these extra indices."""
    return tuple(sorted({b for n in names for b in INDEX_BANDS[n]})) + ("SCL",)


def compute_extra(raw: Dict[str, np.ndarray], baseline: float, names) -> Dict[str, np.ndarray]:
    """Extra indices (float32, NaN where cloud, shadow, snow or a needed band has no data). Same reflectance scaling as compute_indices."""
    off = -1000.0 if baseline >= 4.0 else 0.0
    r = {k: np.clip((v.astype(np.float32) + off) / 10000.0, 0, 1.5) for k, v in raw.items() if k != "SCL"}
    valid = ~np.isin(raw["SCL"], SCL_MASKED)
    for b in {b for n in names for b in INDEX_BANDS[n]}:
        valid &= raw[b] > 0
    f = {"ndwi": lambda: _nd(r["B03"], r["B08"]), "mndwi": lambda: _nd(r["B03"], r["B11"]), "ndmi": lambda: _nd(r["B08"], r["B11"]),
         "ndre": lambda: _nd(r["B08"], r["B05"]),
         "bsi": lambda: _nd(r["B11"] + r["B04"], r["B08"] + r["B02"]),
         "evi": lambda: np.clip(2.5 * (r["B08"] - r["B04"]) / (r["B08"] + 6 * r["B04"] - 7.5 * r["B02"] + 1.0), -1.0, 1.5).astype(np.float32)}
    out = {n: f[n]() for n in names}
    for k in out:
        out[k][~valid] = np.nan
    return out


class PlanetaryComputer:
    """The real source. Needs internet; imports are lazy so the rest of the package works offline."""

    def __init__(self, epsg: int = 32638):
        self.epsg = epsg
        self._cat = None

    def _catalog(self):
        if self._cat is None:
            import planetary_computer as pc
            import pystac_client
            self._cat = pystac_client.Client.open(STAC_URL, modifier=pc.sign_inplace)
        return self._cat

    def search(self, bbox4326, start: str, end: str, max_cloud: float = 80.0) -> List[ItemInfo]:
        s = self._catalog().search(collections=["sentinel-2-l2a"], bbox=list(bbox4326), datetime=f"{start}/{end}", query={"eo:cloud_cover": {"lt": max_cloud}})
        out = []
        for it in s.items():
            base = float(it.properties.get("s2:processing_baseline", "2.14") or 2.14)
            out.append(ItemInfo(it.id, it.datetime.date().isoformat(), float(it.properties.get("eo:cloud_cover", 100)), base, it))
        return out

    def read_visual(self, info: ItemInfo, bounds, shape):
        """True-colour (TCI, 8 bit RGB) and the SCL of one scene cut to the block: (rgb uint8 [3,H,W], scl uint8 [H,W])."""
        from concurrent.futures import ThreadPoolExecutor

        import planetary_computer as pc
        a = pc.sign(info.raw).assets
        with ThreadPoolExecutor(2) as ex:
            f1 = ex.submit(_read_band, a["visual"].href, bounds, shape, False, self.epsg, [1, 2, 3])
            f2 = ex.submit(_read_band, a["SCL"].href, bounds, shape, False, self.epsg)
            return f1.result(), f2.result()

    def read_bands(self, info: ItemInfo, bounds, shape, level: str) -> Dict[str, np.ndarray]:
        from concurrent.futures import ThreadPoolExecutor

        import planetary_computer as pc
        a = pc.sign(info.raw).assets
        names = LEVEL_BANDS[level]
        with ThreadPoolExecutor(len(names)) as ex:
            futs = {k: ex.submit(_read_band, a[k].href, bounds, shape, k in BILINEAR, self.epsg) for k in names}
            return {k: f.result() for k, f in futs.items()}


    def read_lowres(self, info: ItemInfo, bounds, n: int) -> Dict[str, np.ndarray]:
        """B04, B08 and SCL of one scene over the block as an n x n grid (160 m for a 20 km block). Reads the image overviews, so only a small part of the file is fetched."""
        from concurrent.futures import ThreadPoolExecutor

        import planetary_computer as pc
        a = pc.sign(info.raw).assets
        names = ("B04", "B08", "SCL")
        with ThreadPoolExecutor(3) as ex:
            futs = {k: ex.submit(_read_lowres, a[k].href, bounds, n, self.epsg) for k in names}
            return {k: f.result() for k, f in futs.items()}

    def read_named(self, info: ItemInfo, bounds, shape, names) -> Dict[str, np.ndarray]:
        """Read exactly these bands (names as in bands_for) of one scene cut to the block."""
        from concurrent.futures import ThreadPoolExecutor

        import planetary_computer as pc
        a = pc.sign(info.raw).assets
        with ThreadPoolExecutor(len(names)) as ex:
            futs = {k: ex.submit(_read_band, a[k].href, bounds, shape, k in BILINEAR, self.epsg) for k in names}
            return {k: f.result() for k, f in futs.items()}


def _read_lowres(href, bounds, n, epsg):
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.transform import from_origin
    from rasterio.vrt import WarpedVRT
    from rasterio.windows import from_bounds
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif,.tiff", GDAL_HTTP_MAX_RETRY="4", GDAL_HTTP_RETRY_DELAY="2"):
        with rasterio.open(href) as src:
            if src.crs is None or src.crs.to_epsg() != epsg:
                res = (bounds[2] - bounds[0]) / n
                with WarpedVRT(src, crs=f"EPSG:{epsg}", transform=from_origin(bounds[0], bounds[3], res, res), width=n, height=n, resampling=Resampling.nearest, src_nodata=0, nodata=0) as v:
                    return v.read(1)
            return src.read(1, window=from_bounds(*bounds, transform=src.transform), out_shape=(n, n), boundless=True, fill_value=0, resampling=Resampling.nearest)


def _read_band(href, bounds, shape, bilinear, epsg, indexes=1):
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.transform import from_origin
    from rasterio.vrt import WarpedVRT
    from rasterio.windows import from_bounds
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif,.tiff", GDAL_HTTP_MAX_RETRY="4", GDAL_HTTP_RETRY_DELAY="2"):
        with rasterio.open(href) as src:
            if src.crs is None or src.crs.to_epsg() != epsg:
                # tile in another UTM zone (zone 37 near 42 E): warp straight onto the target 10 m grid
                tf = from_origin(bounds[0], bounds[3], PX, PX)
                with WarpedVRT(src, crs=f"EPSG:{epsg}", transform=tf, width=shape[1], height=shape[0], resampling=Resampling.nearest, src_nodata=0, nodata=0) as v:
                    return v.read(indexes, out_shape=((len(indexes),) + shape) if isinstance(indexes, list) else shape)
            win = from_bounds(*bounds, transform=src.transform)
            rs = Resampling.bilinear if bilinear else Resampling.nearest
            return src.read(indexes, window=win, out_shape=((len(indexes),) + shape) if isinstance(indexes, list) else shape, boundless=True, fill_value=0, resampling=rs)
