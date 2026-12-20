"""A computer that never had the tool has no %LOCALAPPDATA%\\CropMonitor folder. The installer must make it before it opens its log (0.5.1 crashed here)."""
import importlib.util
import os
import re

PLUG = os.path.join(os.path.dirname(__file__), "..", "qgis_plugin", "cropmonitor_qgis")


def _src(name):
    return open(os.path.join(PLUG, name), encoding="utf-8").read()


def test_start_makes_the_folder_before_the_log_is_opened():
    s = _src("env_manager.py")
    body = s[s.index("    def start(self):"):]
    body = body[:body.index("problems = preflight()")]
    assert "os.makedirs(os.path.dirname(self.log_path)" in body
    assert body.index("os.makedirs") < body.index('open(self.log_path, "w"')
    assert "except OSError" in body                  # a log that cannot be written must not stop the install


def test_panel_shows_a_failure_of_start_instead_of_spinning():
    s = _src("panel.py")
    i = s.index("self.installer.start()")
    block = s[i - 20:i + 400]
    assert "try:" in s[i - 60:i] and "except Exception" in block and "self._installed(False)" in block


def test_paths_work_when_the_folder_does_not_exist(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "never_made"))
    spec = importlib.util.spec_from_file_location("cm_paths", os.path.join(PLUG, "paths.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    assert not os.path.exists(m.app_dir())
    assert m.install_log().startswith(m.app_dir())
    assert m.libs_mode() is False                    # no marker, no folder: asking is safe
    os.makedirs(os.path.dirname(m.install_log()), exist_ok=True)
    open(m.install_log(), "w").close()               # what the installer now does first
    assert os.path.exists(m.install_log())
