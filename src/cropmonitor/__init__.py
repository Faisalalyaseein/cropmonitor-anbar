"""CropMonitor: winter-crop mapping from Sentinel-2 for Anbar. Everything runs on the user's computer."""
import os

# Some computers (this one included) have PROJ_LIB / GDAL_DATA pointing at another program's old PROJ database (for example PostgreSQL),
# which breaks rasterio and pyproj. The wheels bring their own data, so we drop those variables unless the user asks to keep them.
if not os.environ.get("CROPMONITOR_KEEP_PROJ"):
    for _k in ("PROJ_LIB", "PROJ_DATA", "GDAL_DATA"):
        os.environ.pop(_k, None)

__version__ = "0.3.1"
