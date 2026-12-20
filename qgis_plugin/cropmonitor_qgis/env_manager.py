"""The private Python environment: check it, create it, repair it. Runs pip in the background so QGIS does not freeze.

Why it is built this way (every point comes from a real failure on a user's computer):
- QGIS on Windows lives in Program Files, where an ordinary user cannot write. pip must NEVER install into QGIS's own Python,
  so pip only runs with PIP_REQUIRE_VIRTUALENV=1 (it refuses to install outside the private environment).
- `venv` can fail at the `ensurepip` step. Then the environment is made without pip and QGIS's own pip installs into it with `--python`.
- A half-made environment is never reused: it is checked (is it really a venv, does pip work) and rebuilt if not.
- The real error is kept: all output goes to install.log, and a known cause gets a plain hint (permission, network, disk, pip).
"""
import os
import platform
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request

from qgis.PyQt.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, pyqtSignal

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
    ("env_hint_locked", r"WinError 32|WinError 225|being used by another process|contains a virus|potentially unwanted"),
    ("env_hint_ssl", r"CERTIFICATE_VERIFY_FAILED|certificate verify failed|self[- ]signed|SSLCertVerificationError|SSL: "),
    ("env_hint_proxy", r"ProxyError|Proxy Authentication|\b407\b|Tunnel connection failed"),
    ("env_hint_perm", r"Access is denied|WinError 5\b|PermissionError|Errno 13"),
    ("env_hint_disk", r"No space left|not enough space|WinError 112|Errno 28"),
    ("env_hint_dll", r"DLL load failed|The specified module could not be found|ImportError: DLL|WinError 126"),
    ("env_hint_path", r"WinError 206|filename or extension is too long|UnicodeEncodeError|UnicodeDecodeError|codec can't|invalid character"),
    ("env_hint_net", r"Max retries|Connection|timed out|SSL|getaddrinfo|Could not find a version|No matching distribution|Name or service|Temporary failure|\b403\b"),
    ("env_hint_pip", r"ensurepip|No module named pip"),
]


# ------------------------------------------------------------------ progress read from pip's own output
# stage -> percent when it starts. pip prints one "Collecting <name>" per package, so the download stage moves with the count.
STAGE_PCT = {"prep": 2, "env": 6, "pip": 10, "collect": 12, "unpack": 80, "finish": 92, "force": 96, "done": 100}


def packages_expected() -> int:
    """How many packages pip will collect: lines of the tested-versions file (a guess of 64 if there is none for this Python)."""
    f = constraints_file()
    if f:
        try:
            n = sum(1 for ln in open(f, encoding="utf-8") if ln.strip() and not ln.lstrip().startswith("#"))
            if n:
                return n
        except OSError:
            pass
    return 64


def progress_from_output(text: str, state: dict):
    """Reads a piece of pip output and moves `state` (keys: pct, stage, seen, total, last). Returns True when something changed.
    The percent never goes down, so a second try (without the tested versions) does not make the bar jump back."""
    changed = False
    for line in text.splitlines():
        m = re.match(r"\s*Collecting\s+([A-Za-z0-9_.\-]+)", line)
        stage = None
        if m:
            name = m.group(1).lower()
            if name not in state["seen"]:
                state["seen"].add(name)
            state["last"] = name
            stage = "collect"
            pct = STAGE_PCT["collect"] + int(68 * min(len(state["seen"]) / max(state["total"], 1), 1.0))
        elif line.startswith("Installing collected packages"):
            stage, pct = "unpack", STAGE_PCT["unpack"]
        elif line.startswith("Successfully installed"):
            stage, pct = "finish", STAGE_PCT["finish"]
        else:
            continue
        if pct > state["pct"] or stage != state["stage"]:
            state["pct"] = max(state["pct"], pct)
            state["stage"] = stage
            changed = True
    return changed


def new_progress_state() -> dict:
    return {"pct": 0, "stage": "prep", "seen": set(), "total": packages_expected(), "last": ""}


NETWORK_KEYS = ("env_hint_net", "env_hint_proxy", "env_hint_ssl")       # another folder or other versions cannot fix these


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
    progress = pyqtSignal(int, str, str)  # percent, stage (prep, env, pip, collect, unpack, finish, force, done), detail (the package now being read)
    stalled = pyqtSignal(int)             # no output from pip for this many seconds: slow or blocked network, the job is still running

    STALL_AFTER = 180                     # seconds of silence before the stalled signal; tests change it

    def __init__(self, parent=None):
        super().__init__(parent)
        self.proc = None
        self.steps = []
        self.text = []
        self.base_pip = False
        self.libs = False             # last resort: pip --target into the libs folder
        self.libs_tried = False
        self.log_path = paths.install_log()
        self.was_cancelled = False
        self._parse_on = False
        self._pstate = new_progress_state()
        self._last_out = time.time()
        self._stall_told = 0
        self._watch = QTimer(self)
        self._watch.setInterval(15000)
        self._watch.timeout.connect(self._check_stall)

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

    def _tell(self, stage, detail=""):
        """Progress for the panel. The percent only goes up."""
        st = self._pstate
        pct = max(st["pct"], STAGE_PCT.get(stage, st["pct"]))
        st["pct"], st["stage"] = pct, stage
        self.progress.emit(pct, stage, detail)

    def _from_pip(self, text):
        self._last_out = time.time()
        if self._stall_told:                       # it speaks again: the panel can drop the slow-network note
            self._stall_told = 0
            self.stalled.emit(0)
        if getattr(self, "_parse_on", False) and progress_from_output(text, self._pstate):
            self.progress.emit(self._pstate["pct"], self._pstate["stage"], self._pstate["last"])

    def _check_stall(self):
        if self.proc is None or self.was_cancelled:
            return
        quiet = int(time.time() - self._last_out)
        if quiet >= self.STALL_AFTER and (not self._stall_told or quiet - self._stall_told >= 120):
            self._stall_told = quiet
            self._say(f"No output from pip for {quiet} seconds (slow or blocked network). It is still running.")
            self.stalled.emit(quiet)

    def cancel(self):
        """The user pressed Cancel: stop the running step and do not try any fallback."""
        if self.was_cancelled:
            return
        self.was_cancelled = True
        self.steps = []
        self._watch.stop()
        self._say("Cancelled by the user.")
        try:
            if self.proc is not None and self.proc.state() != QProcess.ProcessState.NotRunning:
                self.proc.kill()
        except Exception:
            pass
        self.finished.emit(False)

    def _fail(self, key=None):
        self._watch.stop()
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
        self._pstate = new_progress_state()
        self._last_out = time.time(); self._stall_told = 0; self.was_cancelled = False
        self._watch.start()
        self._tell("prep")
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
        if self.was_cancelled:
            return
        if not self.steps:
            self._say("Done.")
            paths.set_libs_mode(self.libs)
            self._watch.stop()
            self._tell("done")
            self.finished.emit(True)
            return
        self.cur = self.steps.pop(0)
        exe = self.cur["exe"]
        self._last_out = time.time()
        self._parse_on = exe in ("pip_install", "libs_install")      # only the main download moves the percent; the pip upgrade and the final step also print "Collecting"
        if exe == "pip_upgrade":
            self._tell("pip")
        elif exe in ("pip_force", "libs_force"):
            self._tell("force")
        elif exe in ("pip_install", "libs_install"):
            self._tell("collect")
        elif isinstance(self.cur.get("args"), list) and "venv" in self.cur["args"]:
            self._tell("env")
        if exe in ("pip_upgrade", "pip_install", "pip_force"):
            ensure_dll_pth()
        if exe == "pip_upgrade":
            if self.base_pip:
                return self._next()                  # nothing to upgrade: the environment has no pip of its own
            exe, args = self._pip_cmd(["install", "--upgrade", "--retries", "2", "--timeout", "20", "pip"])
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
        self.proc.readyReadStandardOutput.connect(self._read_proc)
        self.proc.finished.connect(self._done)
        self.proc.errorOccurred.connect(lambda e: self._say(f"process error {int(e)}") if int(e) == 0 else None)
        self.proc.start(exe, args)

    def _read_proc(self):
        text = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace").rstrip()
        self._say(text)
        self._from_pip(text)

    def _done(self, code, _status):
        if self.was_cancelled:
            return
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
        if step.get("retry_free") and explain("\n".join(self.text[-80:])) not in NETWORK_KEYS:      # the tested versions did not fit this computer: let pip choose (not when the network is the cause: it would only wait twice as long)
            self._say("The tested package versions did not fit this computer. Trying again with the latest versions.")
            self.steps.insert(0, {"exe": "libs_install" if self.libs else "pip_install", "constrained": False})
            return self._next()
        key = explain("\n".join(self.text[-80:]))
        if not self.libs_tried and key not in NETWORK_KEYS + ("env_hint_disk",):    # a network or disk problem is not solved by another folder
            return self._fallback_libs()
        self._fail()


# ------------------------------------------------------------------ "check my computer": one list the user can copy and send
PYPI_HOSTS = (("diag_pypi", "https://pypi.org/simple/"), ("diag_files", "https://files.pythonhosted.org/"))


def _reach(url, timeout=8):
    """(reachable, text). Any answer from the server counts as reachable (the root of files.pythonhosted.org answers 404)."""
    t0 = time.time()
    try:
        urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=timeout).close()
        return True, f"{int((time.time() - t0) * 1000)} ms"
    except urllib.error.HTTPError as e:
        return True, f"answered HTTP {e.code} in {int((time.time() - t0) * 1000)} ms"
    except Exception as e:
        why = getattr(e, "reason", e)
        return False, (type(why).__name__ + ": " + str(why))[:160]


def _plain_env():
    return {k: v for k, v in os.environ.items() if k not in DROP}


def _py_out(exe, args, timeout=60):
    """Runs a short command without a window. Returns (exit code, output). Never raises. Used from a worker thread (QProcess is not)."""
    try:
        flags = 0x08000000 if os.name == "nt" else 0
        r = subprocess.run([exe] + args, capture_output=True, text=True, timeout=timeout, env=_plain_env(), creationflags=flags, errors="replace")
        return r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()
    except Exception as e:
        return -1, f"{type(e).__name__}: {e}"


def _hide_secret(u: str) -> str:
    """http://user:password@host:port -> host:port (never show a password in a report)."""
    u = re.sub(r"^[a-z]+://", "", u or "", flags=re.I)
    return u.split("@")[-1]


def diag_context():
    """What only the main thread may read (QGIS settings). Called before the worker thread starts."""
    from qgis.core import Qgis, QgsSettings
    s = QgsSettings()
    proxy = ""
    try:
        if s.value("proxy/proxyEnabled", False, type=bool):
            proxy = f"QGIS proxy: {s.value('proxy/proxyHost', '')}:{s.value('proxy/proxyPort', '')}"
    except Exception:
        pass
    return {"qgis": Qgis.QGIS_VERSION, "qgis_int": Qgis.QGIS_VERSION_INT, "proxy": proxy, "min_int": 33400}


def diagnose(ctx) -> list:
    """[(status, key, detail)], status is ok, warn, fail or info. No change is made to the computer."""
    rows = []
    add = lambda st, key, detail="": rows.append((st, key, detail))
    add("ok" if ctx["qgis_int"] >= ctx["min_int"] else "fail", "diag_qgis", ctx["qgis"] + ("" if ctx["qgis_int"] >= ctx["min_int"] else " (needs 3.34 or newer)"))
    add("ok" if os.name == "nt" else "fail", "diag_os", platform.platform() + ("" if os.name == "nt" else " (the installer works on Windows only)"))
    qpy = paths.qgis_python()
    if qpy:
        code, out = _py_out(qpy, ["--version"], 20)
        add("ok" if code == 0 else "warn", "diag_python", f"{out or '?'}  [{qpy}]")
    else:
        add("fail", "diag_python", "not found")
    root = paths.env_root()
    nonascii = not root.isascii()
    writable = False
    try:
        os.makedirs(root, exist_ok=True)
        probe = os.path.join(root, ".write_test")
        with open(probe, "w") as f:
            f.write("x")
        os.remove(probe)
        writable = True
    except OSError as e:
        why = f"{type(e).__name__}: {e}"
    add("ok" if writable else "fail", "diag_folder", root + ("  (the name has non-English letters)" if nonascii else "") + ("" if writable else "  cannot write: " + why))
    try:
        free = shutil.disk_usage(root if os.path.isdir(root) else os.path.dirname(root)).free // (1024 * 1024)
        add("ok" if free >= MIN_FREE_MB else "fail", "diag_disk", f"{free} MB free, about {MIN_FREE_MB} needed")
    except OSError as e:
        add("warn", "diag_disk", str(e))
    for key, url in PYPI_HOSTS:
        ok, text = _reach(url)
        add("ok" if ok else "fail", key, text)
    prox = [ctx.get("proxy", "")]
    for var in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"):
        if os.environ.get(var):
            prox.append(f"{var}={_hide_secret(os.environ[var])}")
    prox = [p for p in prox if p]
    add("info", "diag_proxy", "; ".join(prox) if prox else "none set")
    py = paths.env_python()
    if paths.libs_mode():
        state = "libs mode (no virtual environment)"
    elif os.path.exists(py):
        state = "environment found"
    else:
        state = "not installed yet"
    ver = None
    if os.path.exists(py):
        code, out = _py_out(py, ["-c", "import cropmonitor, rasterio, geopandas, pysheds, skimage, planetary_computer; print(cropmonitor.__version__)"], 90)
        ver = out.splitlines()[-1].strip() if code == 0 and out else None
        if code != 0 and out:
            state += "; the libraries do not load: " + out.splitlines()[-1][:160]
    b = bundled_version()
    add("ok" if ver and ver == b else ("warn" if ver else "info"), "diag_tool", f"{state}; installed {ver or '-'}, plugin has {b or '-'}")
    return rows


def report_text(rows, ctx, with_log=True) -> str:
    """The text that is copied. English labels (the person who reads it reads English)."""
    from .i18n import TEXT
    mark = {"ok": "[OK]  ", "warn": "[WARN]", "fail": "[FAIL]", "info": "[ ]   "}
    out = ["CropMonitor check of this computer " + time.strftime("%Y-%m-%d %H:%M")]
    for st, key, detail in rows:
        out.append(f"{mark[st]} {TEXT[key]['en']}: {detail}")
    if with_log:
        try:
            lines = open(paths.install_log(), encoding="utf-8", errors="replace").read().splitlines()[-25:]
            if lines:
                out.append("\nLast lines of install.log:")
                out += lines
        except OSError:
            pass
    return "\n".join(out)


class Diagnostics(QObject):
    """Runs diagnose() in a worker thread (the network checks can take a few seconds) and sends the result back to the panel."""
    done = pyqtSignal(list, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.ctx = diag_context()

    def start(self):
        threading.Thread(target=self._work, daemon=True).start()

    def _work(self):
        try:
            rows = diagnose(self.ctx)
        except Exception as e:
            rows = [("fail", "diag_tool", f"the check itself failed: {type(e).__name__}: {e}")]
        self.done.emit(rows, report_text(rows, self.ctx))
