"""Where things live: the private Python environment, bundled data, default folders."""
import os
import sys

PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(PLUGIN_DIR, "data")
WHEELS_DIR = os.path.join(PLUGIN_DIR, "wheels")
ADMIN_GPKG = os.path.join(DATA_DIR, "anbar_admin.gpkg")
ADMIN_LAYERS = {"nahia": ("nahiya_adm3", "adm3_name"), "qadaa": ("qadaa_adm2", "adm2_name")}


def app_dir() -> str:
    return os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "CropMonitor")


def env_root() -> str:
    """The folder that holds the private environment (and the install log)."""
    return app_dir()


def install_log() -> str:
    return os.path.join(app_dir(), "install.log")


def env_dir() -> str:
    """The private environment. QGIS 3 and QGIS 4 may ship different Python versions, and an environment only works with the Python that made it,
    so a second folder (env_py312 and so on) is used when the existing `env` was made by another version."""
    tag = f"{sys.version_info.major}.{sys.version_info.minor}"
    base = os.path.join(app_dir(), "env")
    cfg = os.path.join(base, "pyvenv.cfg")
    if os.path.exists(cfg):
        try:
            for line in open(cfg, encoding="utf-8", errors="replace"):
                k, _, v = line.partition("=")
                if k.strip() in ("version", "version_info") and v.strip().startswith(tag):
                    return base
            return base + "_py" + tag.replace(".", "")
        except OSError:
            return base
    return base


def env_python() -> str:
    return os.path.join(env_dir(), "Scripts" if os.name == "nt" else "bin", "python.exe" if os.name == "nt" else "python")


def qgis_python() -> str:
    """The Python that comes with this QGIS (sys.executable is qgis-bin.exe, not Python). Used once to create the private environment."""
    cands = [os.path.join(sys.base_exec_prefix, "python.exe"), os.path.join(sys.base_prefix, "python.exe"), os.path.join(sys.exec_prefix, "python.exe")]
    for c in cands:
        if os.path.exists(c):
            return c
    return ""


def default_cache() -> str:
    return os.path.join(os.path.expanduser("~"), "Documents", "CropMonitor", "cache")


def default_results() -> str:
    return os.path.join(os.path.expanduser("~"), "Documents", "CropMonitor", "results")


def qgis_bin() -> str:
    """QGIS's own bin folder (sqlite3.dll and other DLLs the base Python needs). A private environment made from QGIS's Python cannot start without it on PATH."""
    for base in (sys.base_prefix, sys.exec_prefix):
        d = os.path.normpath(os.path.join(base, "..", "..", "bin"))
        if os.path.exists(os.path.join(d, "sqlite3.dll")):
            return d
    return ""
