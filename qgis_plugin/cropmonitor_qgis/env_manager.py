"""The private Python environment: check it, create it, repair it. Runs pip in the background so QGIS does not freeze."""
import os

from qgis.PyQt.QtCore import QObject, QProcess, QProcessEnvironment, pyqtSignal

from . import paths

DROP = ("PYTHONHOME", "PYTHONPATH", "PROJ_LIB", "PROJ_DATA", "GDAL_DATA", "GDAL_DRIVER_PATH", "QGIS_PREFIX_PATH", "PYTHONSTARTUP")


def clean_env() -> QProcessEnvironment:
    """The environment of QGIS points at QGIS's own Python and PROJ data. A child Python must not inherit that."""
    env = QProcessEnvironment.systemEnvironment()
    for k in DROP:
        env.remove(k)
    qb = paths.qgis_bin()
    if qb:
        env.insert("PATH", qb + os.pathsep + env.value("PATH", ""))
    env.insert("PYTHONNOUSERSITE", "1")
    env.insert("PYTHONIOENCODING", "utf-8")
    return env


def hide_console(proc: QProcess):
    """On Windows a child console program opens a black window; ask for none."""
    try:
        proc.setCreateProcessArgumentsModifier(lambda args: setattr(args, "flags", args.flags | 0x08000000))
    except Exception:
        pass


def installed_version(timeout_ms: int = 60000):
    """Version string of the installed package if the environment can import everything the tool needs, else None."""
    py = paths.env_python()
    if not os.path.exists(py):
        return None
    p = QProcess()
    p.setProcessEnvironment(clean_env())
    hide_console(p)
    p.start(py, ["-c", "import cropmonitor, rasterio, geopandas, pysheds, skimage, planetary_computer; print(cropmonitor.__version__)"])
    if not p.waitForFinished(timeout_ms) or p.exitCode() != 0:
        return None
    return bytes(p.readAllStandardOutput()).decode("utf-8", "replace").strip()


def wheel_files():
    if not os.path.isdir(paths.WHEELS_DIR):
        return []
    return sorted(f for f in os.listdir(paths.WHEELS_DIR) if f.endswith(".whl"))


class Installer(QObject):
    """Creates the environment with QGIS's own Python, then pip installs the tool from the bundled wheel (its libraries come from PyPI)."""
    log = pyqtSignal(str)
    finished = pyqtSignal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.proc = None
        self.steps = []

    def start(self):
        qpy = paths.qgis_python()
        if not qpy:
            self.log.emit("Cannot find the Python that comes with QGIS.")
            self.finished.emit(False)
            return
        os.makedirs(paths.app_dir(), exist_ok=True)
        py = paths.env_python()
        wheels = wheel_files()
        if not wheels:
            self.log.emit("The tool package (wheel) is missing from the plugin folder.")
            self.finished.emit(False)
            return
        cons = os.path.join(paths.PLUGIN_DIR, "constraints.txt")
        install = [py, "-m", "pip", "install", "--find-links", paths.WHEELS_DIR, "--upgrade"]
        if os.path.exists(cons):
            install += ["--constraint", cons]
        install += [os.path.join(paths.WHEELS_DIR, wheels[-1])]
        self.steps = []
        if not os.path.exists(py):
            self.steps.append([qpy, ["-m", "venv", paths.env_dir()]])
            self.steps.append([py, ["-m", "pip", "install", "--upgrade", "pip"]])
        self.steps.append([install[0], install[1:]])
        # same version number but a changed wheel: make sure the bundled copy is the one installed
        self.steps.append([py, ["-m", "pip", "install", "--force-reinstall", "--no-deps", os.path.join(paths.WHEELS_DIR, wheels[-1])]])
        self._next()

    def _next(self):
        if not self.steps:
            self.finished.emit(True)
            return
        exe, args = self.steps.pop(0)
        self.log.emit("> " + " ".join([os.path.basename(exe)] + args))
        self.proc = QProcess(self)
        self.proc.setProcessEnvironment(clean_env())
        hide_console(self.proc)
        self.proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.proc.readyReadStandardOutput.connect(lambda: self.log.emit(bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace").rstrip()))
        self.proc.finished.connect(self._done)
        self.proc.start(exe, args)

    def _done(self, code, _status):
        if code != 0:
            self.log.emit(f"Step failed (exit code {code}).")
            self.finished.emit(False)
            return
        self._next()
