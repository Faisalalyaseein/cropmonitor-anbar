"""The parts of the installer that need no QGIS: the plain-language cause of a failure and the progress read from pip's output.
env_manager imports Qt, so a small stand-in is put in place before it is loaded."""
import importlib.util
import os
import sys
import types

PLUG = os.path.join(os.path.dirname(__file__), "..", "qgis_plugin", "cropmonitor_qgis")


def _load():
    for name in ("qgis", "qgis.PyQt", "qgis.PyQt.QtCore", "qgis.core"):
        sys.modules.setdefault(name, types.ModuleType(name))
    qc = sys.modules["qgis.PyQt.QtCore"]
    for n in ("QObject", "QProcess", "QProcessEnvironment", "QTimer"):
        if not hasattr(qc, n):
            setattr(qc, n, type(n, (), {}))
    if not hasattr(qc, "pyqtSignal"):
        qc.pyqtSignal = lambda *a, **k: None
    pkg = types.ModuleType("cm_pkg"); pkg.__path__ = [PLUG]
    sys.modules["cm_pkg"] = pkg
    mods = {}
    for name in ("paths", "env_manager"):
        spec = importlib.util.spec_from_file_location(f"cm_pkg.{name}", os.path.join(PLUG, name + ".py"))
        m = importlib.util.module_from_spec(spec); sys.modules[f"cm_pkg.{name}"] = m
        setattr(pkg, name, m); spec.loader.exec_module(m); mods[name] = m
    return mods["env_manager"]


em = _load()


def test_known_causes_get_their_own_hint():
    cases = {
        "env_hint_locked": "PermissionError: [WinError 32] The process cannot access the file because it is being used by another process",
        "env_hint_ssl": "SSLError(SSLCertVerificationError(1, '[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: self-signed certificate",
        "env_hint_proxy": "ProxyError('Cannot connect to proxy.', OSError('Tunnel connection failed: 407 Proxy Authentication Required'))",
        "env_hint_perm": "PermissionError: [WinError 5] Access is denied: 'C:\\\\x'",
        "env_hint_disk": "OSError: [Errno 28] No space left on device",
        "env_hint_dll": "ImportError: DLL load failed while importing _imaging: The specified module could not be found.",
        "env_hint_path": "OSError: [WinError 206] The filename or extension is too long",
        "env_hint_net": "WARNING: Retrying ... Max retries exceeded with url: /simple/numpy/ Failed to establish a new connection",
        "env_hint_pip": "No module named pip",
        "env_hint_generic": "something nobody has seen before",
    }
    for key, text in cases.items():
        assert em.explain(text) == key, (key, em.explain(text))


def test_an_ssl_problem_is_not_called_a_network_problem():
    assert em.explain("SSL: CERTIFICATE_VERIFY_FAILED") == "env_hint_ssl"
    assert em.explain("SSLError: EOF occurred in violation of protocol") == "env_hint_net"      # a plain SSL break is a network problem


def test_every_hint_has_a_text_in_both_languages():
    src = open(os.path.join(PLUG, "i18n.py"), encoding="utf-8").read()
    for key, _pat in em.HINTS:
        assert f'"{key}"' in src, key
    for key in ("diag_btn", "diag_qgis", "diag_os", "diag_python", "diag_folder", "diag_disk", "diag_pypi", "diag_files", "diag_proxy", "diag_tool",
                "inst_s_prep", "inst_s_env", "inst_s_pip", "inst_s_collect", "inst_s_unpack", "inst_s_finish", "inst_s_force", "inst_s_done",
                "inst_stalled", "inst_cancel", "env_cancelled", "offer_title", "offer_text", "offer_update", "offer_yes", "offer_later", "offer_blocked"):
        assert f'"{key}"' in src, key


def test_progress_moves_with_the_packages_and_never_goes_back():
    st = em.new_progress_state(); st["total"] = 10
    seen = []
    for i in range(10):
        em.progress_from_output(f"Collecting pkg{i}\n  Downloading pkg{i}.whl (1 MB)", st)
        seen.append(st["pct"])
    assert seen == sorted(seen) and seen[0] >= 12 and seen[-1] <= 80
    em.progress_from_output("Installing collected packages: a, b, c", st)
    assert st["stage"] == "unpack" and st["pct"] == 80
    em.progress_from_output("Successfully installed a-1 b-2", st)
    assert st["stage"] == "finish" and st["pct"] == 92
    before = st["pct"]
    em.progress_from_output("Collecting pkg0", st)               # the second try (without the tested versions) starts over: the bar must not
    assert st["pct"] >= before


def test_progress_ignores_other_lines():
    st = em.new_progress_state()
    assert em.progress_from_output("Using cached numpy-1.whl\nRequirement already satisfied: x", st) is False
    assert st["pct"] == 0
