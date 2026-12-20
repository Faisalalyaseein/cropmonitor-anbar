"""Where things live: the private Python environment, bundled data, default folders."""
import os
import sys

PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(PLUGIN_DIR, "data")
WHEELS_DIR = os.path.join(PLUGIN_DIR, "wheels")
ADMIN_GPKG = os.path.join(DATA_DIR, "anbar_admin.gpkg")
RIVER_GPKG = os.path.join(DATA_DIR, "euphrates_river.gpkg")      # OpenStreetMap (ODbL), see data/NOTICE_river.txt: blocks near it are always kept by the smart skipping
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


def _tag() -> str:
    return f"py{sys.version_info.major}{sys.version_info.minor}"


def libs_dir() -> str:
    """Last-resort install target: the libraries go into one folder next to the QGIS Python (pip --target), no virtual environment."""
    return os.path.join(app_dir(), "libs_" + _tag())


def _libs_marker() -> str:
    return os.path.join(app_dir(), "libs_mode_" + _tag() + ".txt")


def libs_mode() -> bool:
    """True when the private virtual environment could not be made on this computer and the tool runs from the libs folder instead."""
    return os.path.exists(_libs_marker()) and os.path.isdir(libs_dir())


def set_libs_mode(on: bool):
    try:
        if on:
            with open(_libs_marker(), "w", encoding="utf-8") as f:
                f.write("The tool runs from " + libs_dir() + " with the Python of QGIS (the virtual environment could not be made).\n")
        elif os.path.exists(_libs_marker()):
            os.remove(_libs_marker())
    except OSError:
        pass


def env_python() -> str:
    if libs_mode():
        return qgis_python()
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
