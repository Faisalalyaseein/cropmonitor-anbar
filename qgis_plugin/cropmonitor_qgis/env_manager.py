"""The private Python environment: check it, create it, repair it. Runs pip in the background so QGIS does not freeze.

Why it is built this way (every point comes from a real failure on a user's computer):
- QGIS on Windows lives in Program Files, where an ordinary user cannot write. pip must NEVER install into QGIS's own Python,
  so pip only runs with PIP_REQUIRE_VIRTUALENV=1 (it refuses to install outside the private environment).
- `venv` can fail at the `ensurepip` step. Then the environment is made without pip and QGIS's own pip installs into it with `--python`.
- A half-made environment is never reused: it is checked (is it really a venv, does pip work) and rebuilt if not.
- The real error is kept: all output goes to install.log, and a known cause gets a plain hint (permission, network, disk, pip).
"""
import os
import re
import shutil
import time
import urllib.request

from qgis.PyQt.QtCore import QObject, QProcess, QProcessEnvironment, pyqtSignal

from . import paths

DROP = ("PYTHONHOME", "PYTHONPATH", "PYTHONEXECUTABLE", "__PYVENV_LAUNCHER__", "PROJ_LIB", "PROJ_DATA", "GDAL_DATA", "GDAL_DRIVER_PATH", "QGIS_PREFIX_PATH", "PYTHONSTARTUP",
        "PIP_REQUIRE_VIRTUALENV", "PIP_USER", "PIP_TARGET", "PIP_PREFIX", "PIP_CONFIG_FILE", "PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL")
MIN_FREE_MB = 2500          # a guess: the environment itself is a few hundred MB, pip needs room to unpack
INDEX_URL = "https://pypi.org/simple/"


def _qgis_proxy_env(env: QProcessEnvironment):
    """If the user set a proxy in QGIS (Settings > Options > Network) and none is set for Windows, pip should use it too."""
    try:
        from qgis.core import QgsSettings
        s = QgsSettings()
        if not s.value("proxy/proxyEnabled", False, type=bool):
            return
        if str(s.value("proxy/proxyType", "")) not in ("HttpProxy", "DefaultProxy", ""):
            return
        host, port = str(s.value("proxy/proxyHost", "")), str(s.value("proxy/proxyPort", ""))
        if not host:
            return
        user, pwd = str(s.value("proxy/proxyUser", "")), str(s.value("proxy/proxyPassword", ""))
        auth = f"{user}:{pwd}@" if user else ""
        url = f"http://{auth}{host}" + (f":{port}" if port else "")
        for k in ("HTTP_PROXY", "HTTPS_PROXY"):
            if not env.contains(k):
                env.insert(k, url)
    except Exception:
        pass


def clean_env(pip_in_venv: bool = False, for_install: bool = False) -> QProcessEnvironment:
    """The environment of QGIS points at QGIS's own Python and PROJ data. A child Python must not inherit that."""
    env = QProcessEnvironment.systemEnvironment()
    for k in DROP:
        env.remove(k)
    qb = paths.qgis_bin()
    if qb:
        env.insert("PATH", qb + os.pathsep + env.value("PATH", ""))
    env.insert("PYTHONNOUSERSITE", "1")
    if paths.libs_mode() and not for_install:
        env.insert("PYTHONPATH", paths.libs_dir())
    env.insert("PYTHONIOENCODING", "utf-8")
    env.insert("PIP_DISABLE_PIP_VERSION_CHECK", "1")
    env.insert("PIP_NO_INPUT", "1")
    if pip_in_venv:
        env.insert("PIP_REQUIRE_VIRTUALENV", "1")
    _qgis_proxy_env(env)
    return env


def ensure_dll_pth():
    """QGIS 4 (OSGeo4W): the base Python finds its OpenSSL DLLs only in QGIS's bin folder, and since Python 3.8 a module's DLLs are not searched on PATH.
    Without this, `import ssl` fails in the private environment and pip cannot reach PyPI. A .pth line registers the folder when the environment starts."""
    qb = paths.qgis_bin()
    if os.name != "nt" or not qb:
        return
    sp = os.path.join(paths.env_dir(), "Lib", "site-packages")
    if not os.path.isdir(sp):
        return
    line = f'import os; os.path.isdir(r"{qb}") and hasattr(os, "add_dll_directory") and os.add_dll_directory(r"{qb}")\n'
    f = os.path.join(sp, "cropmonitor_dlls.pth")
    try:
        if not os.path.exists(f) or open(f, encoding="utf-8").read() != line:
            with open(f, "w", encoding="utf-8") as fh:
                fh.write(line)
    except OSError:
        pass


def hide_console(proc: QProcess):
    """On Windows a child console program opens a black window; ask for none."""
    try:
        proc.setCreateProcessArgumentsModifier(lambda args: setattr(args, "flags", args.flags | 0x08000000))
    except Exception:
        pass


def _run(exe, args, timeout_ms=60000):
    """Runs a short command, returns (exit code, output). Never raises."""
    p = QProcess()
    p.setProcessEnvironment(clean_env())
    hide_console(p)
    p.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
    p.start(exe, args)
    if not p.waitForStarted(15000) or not p.waitForFinished(timeout_ms):
        p.kill()
        return -1, ""
    return p.exitCode(), bytes(p.readAllStandardOutput()).decode("utf-8", "replace").strip()


def installed_version(timeout_ms: int = 60000):
    """Version string of the installed package if the environment can import everything the tool needs, else None."""
    py = paths.env_python()
    if not os.path.exists(py):
        return None
    code, out = _run(py, ["-c", "import cropmonitor, rasterio, geopandas, pysheds, skimage, planetary_computer; print(cropmonitor.__version__)"], timeout_ms)
    return out.splitlines()[-1].strip() if code == 0 and out else None


def env_healthy() -> bool:
    """True only if the folder is a real virtual environment of its own (not QGIS's Python) and pip runs inside it."""
    if paths.libs_mode():
        return False
    py = paths.env_python()
    if not os.path.exists(py):
        return False
    code, out = _run(py, ["-c", "import sys, pip; print(int(sys.prefix != sys.base_prefix))"], 30000)
    return code == 0 and out.splitlines()[-1].strip() == "1"


def bundled_version():
    """Version of the tool package that comes inside this plugin (from the wheel's file name), or None."""
    w = wheel_files()
    m = re.match(r"cropmonitor-([0-9][^-]*)-", w[-1]) if w else None
    return m.group(1) if m else None


def wheel_files():
    if not os.path.isdir(paths.WHEELS_DIR):
        return []
    return sorted(f for f in os.listdir(paths.WHEELS_DIR) if f.endswith(".whl"))


# ------------------------------------------------------------------ checks before installing and hints after a failure
def preflight():
    """Problems that would make the install fail. Returns a list of i18n keys with format arguments: [(key, {..}), ..]. Empty means go."""
    out = []
    if not paths.qgis_python():
        out.append(("pre_no_python", {}))
    root = paths.env_root()
    try:
        os.makedirs(root, exist_ok=True)
        probe = os.path.join(root, ".write_test")
        with open(probe, "w") as f:
            f.write("x")
        os.remove(probe)
    except OSError:
        out.append(("pre_write", {"p": root}))
    try:
        free = shutil.disk_usage(root if os.path.isdir(root) else os.path.dirname(root)).free // (1024 * 1024)
        if free < MIN_FREE_MB:
            out.append(("pre_disk", {"mb": free, "need": MIN_FREE_MB}))
    except OSError:
        pass
    return out


def internet_ok(timeout=8) -> bool:
    """A quick look whether the package index answers. Uses the Windows proxy settings. A failure is a warning, not a stop."""
    try:
        urllib.request.urlopen(urllib.request.Request(INDEX_URL, method="HEAD"), timeout=timeout).close()
        return True
    except Exception:
        return False


HINTS = [
    ("env_hint_perm", r"Access is denied|WinError 5|PermissionError|Errno 13"),
    ("env_hint_disk", r"No space left|not enough space|WinError 112|Errno 28"),
    ("env_hint_net", r"Max retries|Connection|timed out|SSL|getaddrinfo|ProxyError|Could not find a version|No matching distribution|Name or service|Temporary failure|403|407"),
    ("env_hint_pip", r"ensurepip|No module named pip"),
]


def explain(text: str) -> str:
    """i18n key of the most likely cause found in the pip output, or a generic one."""
    for key, pat in HINTS:
        if re.search(pat, text, re.I):
            return key
    return "env_hint_generic"


def constraints_file():
    """The tested package versions for this Python (made from an installation that worked). None if there is none for this Python."""
    import sys
    f = os.path.join(paths.PLUGIN_DIR, f"constraints_py{sys.version_info.major}{sys.version_info.minor}.txt")
    return f if os.path.exists(f) else None


# ------------------------------------------------------------------ the installer
class Installer(QObject):
    """Makes the private environment with QGIS's own Python, then installs the tool from the bundled wheel (its libraries come from PyPI).

    Order: check the computer, throw away a broken environment, make a new one (with pip, or without pip if ensurepip fails),
    install with tested versions (and without them if that fails), put the bundled wheel on top.
    """
    log = pyqtSignal(str)
    finished = pyqtSignal(bool)
    failed_hint = pyqtSignal(str)       # i18n key (plus the log path is in self.log_path)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.proc = None
        self.steps = []
        self.text = []
        self.base_pip = False
        self.libs = False             # last resort: pip --target into the libs folder
        self.libs_tried = False
        self.log_path = paths.install_log()

    # -- helpers
    def _say(self, msg):
        self.text.append(msg)
        self.log.emit(msg)
        try:
            os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(msg + "\n")
        except OSError:
            pass

    def _fail(self, key=None):
        key = key or explain("\n".join(self.text[-80:]))
        self._say(f"FAILED ({key}). Full log: {self.log_path}")
        if key.startswith("env_hint"):          # a preflight problem was already shown with its details
            self.failed_hint.emit(key)
        self.finished.emit(False)

    def _pip_cmd(self, args):
        """pip inside the environment, or (when ensurepip failed) QGIS's own pip pointed at the environment."""
        py = paths.env_python()
        if self.base_pip:
            return [paths.qgis_python(), ["-m", "pip", "--python", py] + args]
        return [py, ["-m", "pip"] + args]

    def _install_args(self, constrained):
        wheel = os.path.join(paths.WHEELS_DIR, self.wheel)
        a = ["install", "--find-links", paths.WHEELS_DIR, "--upgrade", "--retries", "5", "--timeout", "60"]
        cons = constraints_file()
        if constrained and cons:
            a += ["--constraint", cons]
        return a + [wheel]

    # -- run
    def start(self):
        try:                                           # a fresh computer has no CropMonitor folder yet: make it before the log is opened
            os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
            with open(self.log_path, "w", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S") + "  CropMonitor install\n")
        except OSError:
            pass                                       # the log is a help, not a need; preflight below reports a folder that cannot be written
        problems = preflight()
        if problems:
            from .i18n import t
            for key, kw in problems:
                self._say(t(key, **kw))
            return self._fail(problems[0][0])
        wheels = wheel_files()
        if not wheels:
            self._say("The tool package (wheel) is missing from the plugin folder.")
            return self._fail("pre_no_wheel")
        self.wheel = wheels[-1]
        if not internet_ok():
            self._say("Warning: " + INDEX_URL + " did not answer in 8 seconds (no internet, a proxy or a firewall?). Trying anyway.")
        qpy = paths.qgis_python()
        env = paths.env_dir()
        healthy = env_healthy()
        if os.path.exists(env) and not healthy:
            self._say("The existing environment is broken: it is removed and made again.")
            self._remove_env()
        self.steps = []
        if paths.libs_mode():                         # this computer could not make the environment before: do not try again
            self._say("This computer runs the tool from the libs folder (no virtual environment). Updating it there.")
            self.libs = self.libs_tried = True
            self.steps = self._libs_steps()
            return self._next()
        if not healthy:
            self.steps.append({"exe": qpy, "args": ["-m", "venv", env], "on_fail": "no_pip_venv"})
            self.steps.append({"exe": "pip_upgrade"})
        self.steps.append({"exe": "pip_install", "constrained": True})
        self.steps.append({"exe": "pip_force"})
        self._next()

    def _libs_steps(self):
        return [{"exe": "libs_install", "constrained": True}, {"exe": "libs_force"}]

    def _libs_args(self, extra):
        return ["-m", "pip", "install", "--disable-pip-version-check", "--no-warn-script-location", "--target", paths.libs_dir()] + extra

    def _fallback_libs(self):
        """Last resort: no virtual environment. The libraries go into one folder (pip --target) and the tool runs with the Python of QGIS."""
        self._say("The virtual environment could not be made on this computer. Last try: installing the libraries into " + paths.libs_dir() + " with the Python of QGIS.")
        self._remove_env()
        self.libs = self.libs_tried = True
        self.base_pip = False
        self.steps = self._libs_steps()
        self._next()

    def _remove_env(self):
        env = paths.env_dir()
        base = os.path.basename(env)
        if base.startswith("env") and os.path.dirname(env) == paths.env_root():     # never delete anything else
            shutil.rmtree(env, ignore_errors=True)

    def _next(self):
        if not self.steps:
            self._say("Done.")
            paths.set_libs_mode(self.libs)
            self.finished.emit(True)
            return
        self.cur = self.steps.pop(0)
        exe = self.cur["exe"]
        if exe in ("pip_upgrade", "pip_install", "pip_force"):
            ensure_dll_pth()
        if exe == "pip_upgrade":
            if self.base_pip:
                return self._next()                  # nothing to upgrade: the environment has no pip of its own
            exe, args = self._pip_cmd(["install", "--upgrade", "pip"])
            self.cur = {"exe": exe, "args": args, "optional": True}
        elif exe == "pip_install":
            c = self.cur.get("constrained")
            exe, args = self._pip_cmd(self._install_args(c))
            self.cur = {"exe": exe, "args": args, "retry_free": bool(c and constraints_file())}
        elif exe == "libs_install":
            c = self.cur.get("constrained")
            a = ["--find-links", paths.WHEELS_DIR, "--upgrade", "--retries", "5", "--timeout", "60"]
            cons = constraints_file()
            if c and cons:
                a += ["--constraint", cons]
            exe, args = paths.qgis_python(), self._libs_args(a + [os.path.join(paths.WHEELS_DIR, self.wheel)])
            self.cur = {"exe": exe, "args": args, "retry_free": bool(c and cons)}
        elif exe == "libs_force":
            exe, args = paths.qgis_python(), self._libs_args(["--upgrade", "--no-deps", os.path.join(paths.WHEELS_DIR, self.wheel)])
            self.cur = {"exe": exe, "args": args}
        elif exe == "pip_force":
            exe, args = self._pip_cmd(["install", "--force-reinstall", "--no-deps", os.path.join(paths.WHEELS_DIR, self.wheel)])
            self.cur = {"exe": exe, "args": args}
        else:
            args = self.cur["args"]
        self._say("> " + " ".join([os.path.basename(exe)] + args))
        self.proc = QProcess(self)
        self.proc.setProcessEnvironment(clean_env(pip_in_venv=("pip" in args and not self.base_pip and not self.libs), for_install=True))
        hide_console(self.proc)
        self.proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.proc.readyReadStandardOutput.connect(lambda: self._say(bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace").rstrip()))
        self.proc.finished.connect(self._done)
        self.proc.errorOccurred.connect(lambda e: self._say(f"process error {int(e)}") if int(e) == 0 else None)
        self.proc.start(exe, args)

    def _done(self, code, _status):
        if code == 0:
            return self._next()
        step = self.cur
        self._say(f"Step failed (exit code {code}).")
        if step.get("optional"):
            return self._next()
        if step.get("on_fail") == "no_pip_venv":     # ensurepip failed: make the environment without pip and use QGIS's pip for it
            self._say("The environment could not get its own pip. Making it without pip and installing with the pip of QGIS.")
            self._remove_env()
            self.base_pip = True
            self.steps.insert(0, {"exe": paths.qgis_python(), "args": ["-m", "venv", "--without-pip", paths.env_dir()], "on_fail": "stop"})
            return self._next()
        if step.get("retry_free"):                  # the tested versions did not fit this computer: let pip choose
            self._say("The tested package versions did not fit this computer. Trying again with the latest versions.")
            self.steps.insert(0, {"exe": "libs_install" if self.libs else "pip_install", "constrained": False})
            return self._next()
        key = explain("\n".join(self.text[-80:]))
        if not self.libs_tried and key not in ("env_hint_net", "env_hint_disk"):    # a network or disk problem is not solved by another folder
            return self._fallback_libs()
        self._fail()
