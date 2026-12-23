"""CropMonitor dashboard (local web view on the engine results). The engine outputs are only read, never changed."""
import os as _os

# Some computers (this one included) have PROJ_LIB / GDAL_DATA pointing at another program's old PROJ database (for example
# PostgreSQL), which breaks rasterio. Same remedy as the engine: drop them, the bundled data is used. Must run before rasterio.
if not _os.environ.get("CROPMONITOR_KEEP_PROJ"):
    for _k in ("PROJ_LIB", "PROJ_DATA", "GDAL_DATA"):
        _os.environ.pop(_k, None)
