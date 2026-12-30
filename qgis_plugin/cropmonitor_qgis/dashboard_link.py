"""The two dashboard buttons of the Results tab: open the web dashboard, and load the corrected layer it made.

The dashboard runs as its own process in the plugin's private Python environment, on this computer only. Its data is in
Documents/CropMonitor/dashboard, so it stays when the plugin is updated.
"""
import datetime as dt
import glob
import json
import os
import urllib.request

from qgis.core import (Qgis, QgsCategorizedSymbolRenderer, QgsDataProvider, QgsFillSymbol, QgsProject, QgsProviderRegistry,
                       QgsRendererCategory, QgsSettings, QgsSingleSymbolRenderer, QgsVectorLayer, QgsWkbTypes)
from qgis.PyQt.QtCore import QObject, QProcess, QUrl
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QLabel, QLineEdit, QMessageBox, QVBoxLayout

from . import paths
from .columns_dialog import ColumnsDialog, ZoneDialog, fields_module
from .env_manager import clean_env, hide_console
from .i18n import lang, t

YES = QMessageBox.StandardButton.Yes


def code_root() -> str:
    """The folder that holds the `dashboard` package: inside the installed plugin, or the project folder when run from source."""
    for root in (os.path.join(paths.PLUGIN_DIR, "dashboard_app"), os.path.dirname(os.path.dirname(paths.PLUGIN_DIR))):
        if os.path.isfile(os.path.join(root, "dashboard", "dashboard.json")):
            return root
    return ""


def data_dir() -> str:
    return os.path.join(os.path.dirname(paths.default_results()), "dashboard")


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def mapping_file(path: str) -> str:
    """The column mapping kept beside a contracts file, so it travels with it (a flash drive, another computer)."""
    return os.path.splitext(path)[0] + ".columns.json"


def saved_mapping(path: str, cfg: dict):
    """The person's columns for this contracts source: {} is "automatic, confirmed"; None is never asked."""
    if path and path != FROM_RUNS:
        beside = _read_json(mapping_file(path))
        if isinstance(beside.get("map"), dict):
            return beside["map"]
    return (cfg.get("column_maps") or {}).get(os.path.normcase(path))


def write_config(results_dir: str, contracts: str = None, mapping: dict = None, chosen: str = None) -> dict:
    """This computer's settings file for the dashboard. Choices already in it are kept; the folders are kept current."""
    path = os.path.join(data_dir(), "dashboard.json")
    template = _read_json(os.path.join(code_root(), "dashboard", "dashboard.json"))
    old = _read_json(path)
    cfg = dict(template, **old)
    cfg.update(results_dir=results_dir, data_dir=data_dir(), admin=paths.ADMIN_GPKG, river=paths.RIVER_GPKG)
    spec = dict(cfg.get("contracts") or {})
    if not old:                               # first time: the template's path only means something in the project folder
        beside = os.path.normpath(os.path.join(code_root(), "dashboard", spec.get("path", "")))
        spec["path"] = beside if os.path.isfile(beside) else ""
    if contracts is not None:                 # "" = the person chose to work without a contracts file
        if chosen is not None or contracts != spec.get("path", ""):
            spec["chosen"] = chosen or ""     # the layer the person picked, for a file without the usual contracts layer
        spec["path"] = contracts
        cfg["no_contracts"] = not contracts
    source = spec.get("path", "")
    if mapping is not None and source:          # asked once: remembered for this source, here and beside the file
        cfg["column_maps"] = dict(cfg.get("column_maps") or {}, **{os.path.normcase(source): mapping})
        if source != FROM_RUNS:
            try:
                with open(mapping_file(source), "w", encoding="utf-8") as f:
                    json.dump({"map": mapping}, f, ensure_ascii=False, indent=2)
            except OSError:
                pass                            # a read-only folder: this computer still remembers it
    known = mapping if mapping is not None else saved_mapping(source, cfg)
    spec["map"] = known or {}
    cfg["contracts"] = spec
    os.makedirs(data_dir(), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    return dict(cfg, _path=path)


FROM_RUNS = "runs"           # the contracts are the farm layers the analyses were run with


def run_farms(results_dir: str) -> bool:
    """True when a finished analysis was given a farm layer (the run keeps its own copy of it)."""
    return any(os.path.isfile(os.path.join(os.path.dirname(p), "farms_in.gpkg"))
               for p in glob.glob(os.path.join(glob.escape(results_dir), "*", "run_summary.json")))


def holds_contracts(columns, spec: dict) -> bool:
    """A layer with a parcel number, a contract number or a holder, or a column the person mapped to a field."""
    colmap = fields_module(code_root())
    chosen = {v for v in (spec.get("map") or {}).values() if v != colmap.NONE}
    return bool(set(columns) & chosen) or any(colmap.find(columns, k) for k in ("parcel_no", "contract_no", "holder"))


def contracts_ok(path: str, spec: dict) -> bool:
    """A GeoPackage of contracts: the cleaned contracts layer, or farm polygons with a parcel number (so that a
    boundaries file picked by mistake is refused)."""
    if not path or not os.path.isfile(path):
        return False
    if chosen_layer(path, spec) is not None:
        return True
    layer = QgsVectorLayer(f"{path}|layername={spec.get('layer', '')}", "contracts", "ogr")
    if layer.isValid():
        names = {f.name() for f in layer.fields()}
        return all(v in names for v in (spec.get("fields") or {}).values() if v)
    whole = QgsVectorLayer(path, "file", "ogr")
    for item in (whole.dataProvider().subLayers() if whole.isValid() else []):
        name = item.split(QgsDataProvider.sublayerSeparator())[1]
        other = QgsVectorLayer(f"{path}|layername={name}", name, "ogr")
        if other.isValid() and other.geometryType() == QgsWkbTypes.GeometryType.PolygonGeometry:
            if holds_contracts([f.name() for f in other.fields()], spec):
                return True
    return False


def _polygons(path: str, name: str):
    layer = QgsVectorLayer(f"{path}|layername={name}", name, "ogr")
    return layer if layer.isValid() and layer.geometryType() == QgsWkbTypes.GeometryType.PolygonGeometry else None


def chosen_layer(path: str, spec: dict):
    """The layer the person linked in this very file, or None."""
    name = spec.get("chosen") or ""
    if not name or os.path.normcase(os.path.normpath(path)) != os.path.normcase(os.path.normpath(spec.get("path") or ".")):
        return None
    return _polygons(path, name)


def saved_link() -> dict:
    """The contracts setting this person saved ({} before anything was saved; the template does not count)."""
    return dict(_read_json(os.path.join(data_dir(), "dashboard.json")).get("contracts") or {})


def saved_layer():
    """The linked contracts layer, ready to be put on the map for an analysis, or None."""
    spec = saved_link()
    path = spec.get("path", "")
    if not path or path == FROM_RUNS or not os.path.isfile(path):
        return None
    return chosen_layer(path, spec) or next(contract_layers(path, spec), None)


def contracts_spec() -> dict:
    """The contracts setting of this computer (file, layer, columns), without writing anything."""
    saved = _read_json(os.path.join(data_dir(), "dashboard.json"))
    template = _read_json(os.path.join(code_root(), "dashboard", "dashboard.json"))
    return dict(saved.get("contracts") or template.get("contracts") or {})


def contract_layers(path: str, spec: dict):
    """The polygon layers of a GeoPackage that hold contracts: the configured one first, then any with a parcel number."""
    if not path or not path.lower().endswith(".gpkg") or not os.path.isfile(path):
        return
    def load(name):
        layer = QgsVectorLayer(f"{path}|layername={name}", "contracts", "ogr")
        return layer if layer.isValid() and layer.geometryType() == QgsWkbTypes.GeometryType.PolygonGeometry else None
    first = spec.get("layer") or ""
    if first and load(first):
        yield load(first)
    picked = chosen_layer(path, spec)
    if picked is not None and spec["chosen"] != first:
        yield picked
    whole = QgsVectorLayer(path, "file", "ogr")
    for item in (whole.dataProvider().subLayers() if whole.isValid() else []):
        name = item.split(QgsDataProvider.sublayerSeparator())[1]
        layer = load(name) if name not in (first, spec.get("chosen") if picked is not None else None) else None
        if layer is not None and holds_contracts([f.name() for f in layer.fields()], spec):
            yield layer


def find_contracts_layer(results_dir: str, fits):
    """The first contracts layer at hand for which fits(layer) is true: the file the dashboard uses, then the contracts file
    in a usual place, then files open in the project (never an analysis output), or None."""
    spec = contracts_spec()
    folders = [QgsSettings().value("cropmonitor/contracts_dir", ""), data_dir(), os.path.dirname(results_dir), os.path.join(code_root(), "db")]
    places = [spec.get("path", "")] + [os.path.join(folder, "agricontract_monitor.gpkg") for folder in folders if folder]
    ours = [os.path.normcase(os.path.abspath(d)) + os.sep for d in (data_dir(), results_dir)]
    for layer in QgsProject.instance().mapLayers().values():
        p = layer.source().split("|")[0]
        if os.path.basename(p) not in ("result.gpkg", "analysis.gpkg") and not any(os.path.normcase(os.path.abspath(p)).startswith(o) for o in ours):
            places.append(p)
    for path in dict.fromkeys(places):
        for layer in contract_layers(path, spec):
            if fits(layer):
                return layer
    return None


def find_contracts(spec: dict, results_dir: str) -> str:
    """A usable contracts file that is already at hand: open in this QGIS project, or in a usual place."""
    ours = os.path.normcase(os.path.abspath(data_dir())) + os.sep              # our own outputs are not the source
    places = [p for p in (layer.source().split("|")[0] for layer in QgsProject.instance().mapLayers().values())
              if not os.path.normcase(os.path.abspath(p)).startswith(ours)]
    folders = [QgsSettings().value("cropmonitor/contracts_dir", ""), data_dir(), os.path.dirname(results_dir),
               os.path.join(code_root(), "db")]
    places += [os.path.join(folder, "agricontract_monitor.gpkg") for folder in folders if folder]
    for path in places:
        if path.lower().endswith(".gpkg") and contracts_ok(path, spec):
            return os.path.normpath(path)
    return ""


def is_stale(results_dir: str) -> bool:
    """True when a run finished after the dashboard data was prepared."""
    manifest = os.path.join(data_dir(), "manifest.json")
    if not os.path.isfile(manifest):
        return True
    made = os.path.getmtime(manifest)
    return any(os.path.getmtime(f) > made for f in glob.glob(os.path.join(results_dir, "*", "run_summary.json")))


def old_data() -> bool:
    """True when the data was prepared by an older version (no true-colour pictures, no names from the register)."""
    manifest = _read_json(os.path.join(data_dir(), "manifest.json"))
    return bool(manifest) and manifest.get("format", 1) < 10


def contracts_changed(contracts: str) -> bool:
    """True when the data was prepared with another contracts file (or without one) than the one chosen now."""
    before = _read_json(os.path.join(data_dir(), "manifest.json")).get("contracts_source")
    return before is not None and os.path.normcase(before) != os.path.normcase(os.path.normpath(contracts) if contracts else "")


def saved_zones() -> dict:
    """{kind: spec} of the extra polygon layers this person linked (irrigation projects, sectors)."""
    return dict(_read_json(os.path.join(data_dir(), "dashboard.json")).get("zones") or {})


def write_zone(results_dir: str, kind: str, spec: dict = None):
    """Links or (with None) removes one extra layer."""
    cfg = write_config(results_dir)
    path = cfg.pop("_path")
    zones = dict(cfg.get("zones") or {})
    zones.pop(kind, None)
    if spec:
        zones[kind] = spec
    cfg["zones"] = zones
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


def link_summary(columns, spec: dict) -> list:
    """[(field name, column or None)] as the preparation will read them, then the person's own fields."""
    colmap = fields_module(code_root())
    mapping, configured = spec.get("map") or {}, spec.get("fields") or {}
    out = []
    for key, arabic, english, _ in colmap.TARGETS:
        known = configured.get(key)
        col = known if key not in mapping and known in columns else colmap.pick(columns, key, mapping)
        out.append((arabic if lang() == "ar" else english, col))
    out += [(label, col if col in columns else None) for _, label, col in colmap.extras(mapping)]
    return out


def settings_changed(spec: dict) -> bool:
    """True when the data was prepared with another contracts file, layer or column mapping than the saved one."""
    manifest = _read_json(os.path.join(data_dir(), "manifest.json"))
    if not manifest:
        return False
    return (contracts_changed(spec.get("path", "")) or manifest.get("contracts_map", {}) != (spec.get("map") or {})
            or manifest.get("zones", {}) != saved_zones()
            or manifest.get("contracts_chosen", spec.get("chosen") or "") != (spec.get("chosen") or ""))


def server_answers(port: int) -> bool:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))         # never through a proxy
        with opener.open(f"http://127.0.0.1:{port}/api/me", timeout=3) as r:
            return "setup" in json.load(r)
    except Exception:
        return False


class AccountDialog(QDialog):
    """The first account. The password goes to the dashboard through standard input, not on the command line."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(t("dash_account_title"))
        lay = QVBoxLayout(self)
        note = QLabel(t("dash_account_note")); note.setWordWrap(True); lay.addWidget(note)
        form = QFormLayout()
        self.name, self.password, self.again = QLineEdit(), QLineEdit(), QLineEdit()
        for w in (self.password, self.again):
            w.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow(t("dash_user"), self.name); form.addRow(t("dash_password"), self.password); form.addRow(t("dash_password2"), self.again)
        lay.addLayout(form)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(self.accept); box.rejected.connect(self.reject); lay.addWidget(box)


class DashboardLink(QObject):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.server = None          # the dashboard process this QGIS started
        self.job = None             # a short step (prepare, account, export)
        self.tail = ""

    # ---------- helpers ----------
    def _process(self):
        p = QProcess(self)
        env = clean_env(); env.insert("PYTHONUNBUFFERED", "1")
        p.setProcessEnvironment(env)
        p.setWorkingDirectory(code_root())
        p.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        hide_console(p)
        return p

    def _step(self, args, done, stdin: str = None):
        """Runs `python -m ...` without freezing QGIS, then calls done(exit code, output)."""
        p, out = self._process(), []
        p.readyReadStandardOutput.connect(lambda: out.append(bytes(p.readAllStandardOutput()).decode("utf-8", "replace")))

        def finished(code, *_):
            self.job = None
            self._busy(False)
            out.append(bytes(p.readAllStandardOutput()).decode("utf-8", "replace"))
            done(code, "".join(out))
        p.finished.connect(finished)
        self.job = p
        self._busy(True)
        p.start(paths.env_python(), ["-m"] + args)
        if stdin is not None:
            p.write(stdin.encode("utf-8"))
            p.closeWriteChannel()

    def _busy(self, on):
        self.panel.btn_dash.setEnabled(not on)
        self.panel.btn_dash_contracts.setEnabled(not on)
        self.panel.btn_dash_cols.setEnabled(not on)
        self.panel.btn_dash_load.setEnabled(not on)
        self.panel.btn_link.setEnabled(not on)
        self.panel.btn_unlink.setEnabled(not on)

    def _say(self, key, **kw):
        self.panel.lbl_dash.setText(t(key, **kw))
        self.panel.lbl_dash.setVisible(True)

    def _fail(self, key, text=""):
        self._say(key)
        lines = [x for x in text.strip().splitlines() if x.strip()]
        QMessageBox.warning(self.panel, t("title"), t(key) + ("\n\n" + "\n".join(lines[-6:]) if lines else ""))

    def _ready(self) -> bool:
        if not getattr(self.panel, "_env_v", None):        # the libraries are needed, not the newest engine
            QMessageBox.information(self.panel, t("title"), t("merge_need_env"))
        elif not code_root():
            QMessageBox.warning(self.panel, t("title"), t("dash_missing"))
        else:
            return self.job is None
        return False

    def _results_dir(self) -> str:
        return self.panel.ed_res.text().strip() or paths.default_results()

    # ---------- the contracts file (optional: without it the dashboard still opens) ----------
    def _pick_file(self, spec) -> str:
        """Asks for the contracts file until a usable one is chosen or the person gives up ("")."""
        while True:
            start = QgsSettings().value("cropmonitor/contracts_dir", "")
            path, _ = QFileDialog.getOpenFileName(self.panel, t("dash_pick_title"), start, "GeoPackage (*.gpkg)")
            if not path:
                return ""
            if contracts_ok(path, spec):
                QgsSettings().setValue("cropmonitor/contracts_dir", os.path.dirname(path))
                return os.path.normpath(path)
            fields = spec.get("fields") or {}
            QMessageBox.warning(self.panel, t("title"), t("dash_wrong_contracts", p=os.path.basename(path),
                                                           layer=spec.get("layer", ""), field=fields.get("id", "")))

    def _contracts(self, cfg, results):
        """The settings with a usable contracts file, or with none; None when the person closed the question."""
        spec = cfg["contracts"]
        path = spec.get("path", "")
        if (path == FROM_RUNS and run_farms(results)) or contracts_ok(path, spec):
            return cfg
        if run_farms(results):                                # the analysis was given the contracts: nothing to ask
            self._say("dash_contracts_from_runs")
            return write_config(results, FROM_RUNS)
        if not path and cfg.get("no_contracts"):
            return cfg                                        # chosen before: not asked again
        found = find_contracts(spec, results)
        if found:
            self._say("dash_using_contracts", p=found)
            return write_config(results, found)
        box = QMessageBox(QMessageBox.Icon.Question, t("title"), t("dash_no_contracts_q"), parent=self.panel)
        choose = box.addButton(t("dash_pick_btn"), QMessageBox.ButtonRole.AcceptRole)
        without = box.addButton(t("dash_without_btn"), QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        if box.clickedButton() is without:
            return write_config(results, "")
        if box.clickedButton() is choose:
            picked = self._pick_file(spec)
            return write_config(results, picked) if picked else None
        return None

    def _columns_source(self, spec, results):
        """(layer, text for the dialog) holding the columns to map: the contracts file, or the newest run's farm layer."""
        path = spec.get("path", "")
        if path == FROM_RUNS:
            farms = [p for p in (os.path.join(os.path.dirname(s), "farms_in.gpkg")
                                 for s in sorted(glob.glob(os.path.join(glob.escape(results), "*", "run_summary.json")),
                                                 key=os.path.getmtime, reverse=True)) if os.path.isfile(p)]
            if not farms:
                return None, ""
            layer = QgsVectorLayer(f"{farms[0]}|layername=farms_in", "farms", "ogr")
            return (layer, os.path.basename(os.path.dirname(farms[0]))) if layer.isValid() else (None, "")
        picked = chosen_layer(path, spec)
        if picked is not None and not (path.lower().endswith(".gpkg") and _polygons(path, spec.get("layer") or "-")):
            return picked, os.path.basename(path)
        for layer in contract_layers(path, spec):
            if holds_contracts([f.name() for f in layer.fields()], spec):
                return layer, os.path.basename(path)
        whole = QgsVectorLayer(path, "file", "ogr")     # nothing recognised: the first polygon layer, to be mapped
        for item in (whole.dataProvider().subLayers() if whole.isValid() else []):
            name = item.split(QgsDataProvider.sublayerSeparator())[1]
            layer = QgsVectorLayer(f"{path}|layername={name}", name, "ogr")
            if layer.isValid() and layer.geometryType() == QgsWkbTypes.GeometryType.PolygonGeometry:
                return layer, os.path.basename(path)
        return None, ""

    def _ask_columns(self, cfg, results):
        """Shows the columns dialog; the settings with the new choices, or None when it was closed."""
        spec = cfg["contracts"]
        layer, source = self._columns_source(spec, results)
        if layer is None:
            QMessageBox.information(self.panel, t("title"), t("cols_no_source"))
            return None
        configured = spec.get("fields") or {}
        dialog = ColumnsDialog(self.panel, fields_module(code_root()), layer, source, spec.get("map") or {}, configured)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return write_config(results, mapping=dialog.mapping())

    def save_link(self, layer) -> bool:
        """"Save and map the columns": the layer on the Run tab becomes the contracts of the dashboard. Cancel changes nothing."""
        parts = QgsProviderRegistry.instance().decodeUri("ogr", layer.source()) if layer.providerType() == "ogr" else {}
        path = os.path.normpath(parts.get("path") or "") if parts.get("path") else ""
        results = self._results_dir()
        ours = tuple(os.path.normcase(os.path.abspath(d)) + os.sep for d in (data_dir(), results))
        if not os.path.isfile(path):
            QMessageBox.warning(self.panel, t("title"), t("link_not_file"))
            return False
        if os.path.basename(path) in ("result.gpkg", "analysis.gpkg") or os.path.normcase(os.path.abspath(path)).startswith(ours):
            QMessageBox.warning(self.panel, t("title"), t("link_is_output"))
            return False
        name = parts.get("layerName") or os.path.splitext(os.path.basename(path))[0]
        cfg = dict(contracts_spec(), path=path, chosen=name)
        known = saved_mapping(path, _read_json(os.path.join(data_dir(), "dashboard.json")))
        cfg["map"] = known or {}
        source, label = self._columns_source(cfg, results)
        if source is None:
            QMessageBox.warning(self.panel, t("title"), t("link_not_file"))
            return False
        dialog = ColumnsDialog(self.panel, fields_module(code_root()), source, label, cfg["map"], cfg.get("fields") or {},
                               save_text=t("cols_save_link"))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        write_config(results, path, dialog.mapping(), chosen=name)
        QgsSettings().setValue("cropmonitor/contracts_dir", os.path.dirname(path))
        self.panel.show_link()
        return True

    def link_zone(self, kind: str) -> bool:
        """An irrigation-projects or sectors layer: chosen once, used by every preparation until it is removed."""
        if not self._ready():
            return False
        dialog = ZoneDialog(self.panel, fields_module(code_root()), kind, saved_zones().get(kind) or {},
                            QgsSettings().value("cropmonitor/contracts_dir", ""))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        value = dialog.value()
        if not os.path.isfile(value["path"]):
            QMessageBox.warning(self.panel, t("title"), t("link_not_file"))
            return False
        write_zone(self._results_dir(), kind, value)
        self.panel.show_link()
        return True

    def forget_zone(self, kind: str):
        if QMessageBox.question(self.panel, t("title"), t("zone_forget_q")) == YES:
            write_zone(self._results_dir(), kind)
            self.panel.show_link()

    def forget_link(self) -> bool:
        if QMessageBox.question(self.panel, t("title"), t("link_forget_q")) != YES:
            return False
        write_config(self._results_dir(), "")
        self.panel.show_link()
        return True

    def map_columns(self):
        """The "Contracts columns" button: say which column is which, then prepare again."""
        if not self._ready():
            return
        results = self._results_dir()
        cfg = write_config(results)
        if not cfg["contracts"].get("path"):
            QMessageBox.information(self.panel, t("title"), t("cols_no_source"))
            return
        cfg = self._ask_columns(cfg, results)
        if cfg is None:
            return
        self.panel.show_link()
        if glob.glob(os.path.join(results, "*", "run_summary.json")):
            self._prepare(cfg)

    def choose_contracts(self):
        """The "Contracts file" button: add or change the file, then prepare again."""
        if not self._ready():
            return
        results = self._results_dir()
        cfg = write_config(results)
        picked = self._pick_file(cfg["contracts"])
        if not picked:
            return
        have = os.path.isfile(os.path.join(data_dir(), "manifest.json"))
        if have and contracts_changed(picked) and QMessageBox.question(self.panel, t("title"), t("dash_contracts_change_q")) != YES:
            return
        self._prepare(write_config(results, picked))           # asks for its columns only the first time
        self.panel.show_link()

    # ---------- open ----------
    def open(self):
        if not self._ready():
            return
        results = self._results_dir()
        have = os.path.isfile(os.path.join(data_dir(), "manifest.json"))
        if not have and not glob.glob(os.path.join(results, "*", "run_summary.json")):
            QMessageBox.information(self.panel, t("title"), t("dash_no_runs", p=results))
            return
        cfg = write_config(results)
        newer = is_stale(results)
        old = old_data()
        if have and not newer and not old and not settings_changed(cfg["contracts"]):
            self._account(cfg)                                # nothing to prepare: the contracts file is not needed
            return
        cfg = self._contracts(cfg, results)
        if cfg is None:
            return
        must = not have or old or settings_changed(cfg["contracts"])
        if must or (newer and QMessageBox.question(self.panel, t("title"), t("dash_update_q")) == YES):
            self._prepare(cfg)
        else:
            self._account(cfg)

    def _prepare(self, cfg):
        results = self._results_dir()
        if cfg["contracts"].get("path") and saved_mapping(cfg["contracts"]["path"], cfg) is None:
            cfg = self._ask_columns(cfg, results) or cfg       # once per contracts file; closing it means "automatic"
        self.stop()                   # the server reads the prepared files when it starts, so it is started again after
        self._say("dash_preparing")

        def done(code, out):
            if code != 0:
                self._fail("dash_prepare_failed", out)
                if os.path.isfile(os.path.join(data_dir(), "manifest.json")):
                    self._account(cfg)                        # the data prepared before is still there: open that
                return
            self._account(cfg)
        self._step(["dashboard.prepare", cfg["_path"]], done)

    def _account(self, cfg):
        """With sign-in on, nobody can sign in to a new dashboard: make the first account here."""
        if not cfg.get("login"):
            self._serve(cfg)
            return
        def listed(code, out):
            if code != 0:
                self._fail("dash_start_failed", out)
            elif "No accounts yet." not in out:
                self._serve(cfg)
            else:
                self._make_account(cfg)
        self._step(["dashboard.users", "list", "--config", cfg["_path"]], listed)

    def _make_account(self, cfg):
        d = AccountDialog(self.panel)
        while d.exec() == QDialog.DialogCode.Accepted:
            if d.password.text() != d.again.text():
                QMessageBox.warning(self.panel, t("title"), t("dash_password_differ"))
                continue

            def made(code, out):
                if code != 0:
                    self._fail("dash_account_failed", out)
                    return
                self._serve(cfg)
            self._step(["dashboard.users", "create-superadmin", d.name.text().strip() or "-", "--password-stdin",
                        "--config", cfg["_path"]], made, stdin=d.password.text() + "\n")
            return

    def _serve(self, cfg):
        port = int(cfg.get("port", 8765))
        if server_answers(port):
            QDesktopServices.openUrl(QUrl(f"http://127.0.0.1:{port}/"))
            self._say("dash_opened", port=port)
            return
        self.tail = ""
        p = self._process()

        def read():
            self.tail = (self.tail + bytes(p.readAllStandardOutput()).decode("utf-8", "replace"))[-4000:]
            if "dashboard: http" in self.tail:
                self._say("dash_opened", port=port)

        def finished(*_):
            if self.server is p:              # it stopped by itself (stop() clears this first)
                self.server = None
                self._fail("dash_start_failed", self.tail)
        p.readyReadStandardOutput.connect(read)
        p.finished.connect(finished)
        self.server = p
        self._say("dash_starting")
        p.start(paths.env_python(), ["-m", "dashboard.server", "--config", cfg["_path"]])      # it opens the browser itself

    def stop(self):
        """Stops the dashboard this QGIS started (when QGIS closes, or before the data is prepared again)."""
        p, self.server = self.server, None
        if p is not None and p.state() != QProcess.ProcessState.NotRunning:
            p.kill()
            p.waitForFinished(3000)

    # ---------- the corrected layer ----------
    def load(self):
        if not self._ready():
            return
        if not os.path.isfile(os.path.join(data_dir(), "manifest.json")):
            QMessageBox.information(self.panel, t("title"), t("dash_no_data"))
            return
        cfg = write_config(self._results_dir())
        stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        out = os.path.join(data_dir(), "exports", f"corrected_{stamp}.gpkg")       # a new file each time: nothing is overwritten
        self._say("dash_exporting")

        def done(code, text):
            if code != 0 or not os.path.isfile(out):
                self._fail("dash_export_failed", text)
                return
            load_corrected(out, self.panel.iface)
            self._say("dash_loaded", p=out)
        self._step(["dashboard.export", "--config", cfg["_path"], "--out", out], done)


# ---------- styles ----------
CLASS_COLOURS = {"محور مؤكد (آلي)": "#1B7F3B", "محور (مدخل)": "#1565C0", "محور محتمل (آلي)": "#5DB85C", "خضرة أخرى (آلي)": "#B7DD6B",
                 "طحالب على الماء (آلي)": "#4F9BD9", "خضرة حضرية (آلي)": "#9AA0A6",
                 "حنطة": "#E6A800", "شعير": "#F2D16B", "برسيم وجت": "#00897B", "خضروات": "#D84315", "أخرى": "#8D6E63",
                 "بستان / أشجار": "#33691E", "قصب / بردي": "#80CBC4", "أدغال / نبت طبيعي": "#AED581", "بور / محروثة": "#BCAAA4",
                 "أرض جرداء": "#D7CCC8", "ماء": "#1E88E5", "مبانٍ": "#616161", "كشف خاطئ": "#E53935"}


def _symbol(fill, outline="#3a3a3a", width=0.1):
    return QgsFillSymbol.createSimple({"color": fill, "outline_color": outline, "outline_width": str(width)})


def load_corrected(path, iface):
    """The file as a group at the top of the layer tree, styled, with the terms of use in each layer's metadata."""
    about = QgsVectorLayer(f"{path}|layername=about", t("dash_lyr_about"), "ogr")
    values = {f["key"]: f["value"] for f in about.getFeatures()} if about.isValid() else {}
    terms = values.get("terms_of_use", "")
    group = QgsProject.instance().layerTreeRoot().insertGroup(0, t("dash_group", d=os.path.basename(path)[10:-5]))
    seasons = sorted({(int(f["year"]), str(f["season"])) for f in QgsVectorLayer(f"{path}|layername=fields", "f", "ogr").getFeatures()},
                     reverse=True) or [(0, "")]
    plan = [(year, season, i == 0, name, title) for i, (year, season) in enumerate(seasons)
            for name, title in (("contracts_by_season", "dash_lyr_contracts"), ("fields", "dash_lyr_fields"))]
    tables = [(0, "", True, "contract_events", "dash_lyr_events"), (0, "", True, "about", "dash_lyr_about")]
    for year, season, newest, name, title in plan + tables:
        label = t(title) + (f" · {t('dash_' + season)} {year}" if season else "")
        layer = QgsVectorLayer(f"{path}|layername={name}", label, "ogr")
        if not layer.isValid():
            continue
        if season:
            layer.setSubsetString(f"\"year\" = {year} AND \"season\" = '{'summer' if season == 'summer' else 'winter'}'")
        if name == "fields":
            present = sorted({str(f["map_class"]) for f in layer.getFeatures()})
            layer.setRenderer(QgsCategorizedSymbolRenderer("map_class", [
                QgsRendererCategory(v, _symbol(CLASS_COLOURS.get(v, "#B39DDB")), v) for v in present]))
        elif name == "contracts_by_season":
            layer.setRenderer(QgsSingleSymbolRenderer(_symbol("0,0,0,0", "#C62828", 0.3)))
        metadata = layer.metadata()
        metadata.setTitle(label)
        metadata.setRights([terms])
        metadata.setAbstract(values.get("title", ""))
        layer.setMetadata(metadata)
        QgsProject.instance().addMapLayer(layer, False)
        node = group.addLayer(layer)
        node.setItemVisibilityChecked(newest)             # older seasons are loaded switched off
    fields = [n.layer() for n in group.findLayers() if n.layer() and "layername=fields" in n.layer().source() and n.isVisible()]
    if fields and iface is not None:
        iface.setActiveLayer(fields[0])
    iface and iface.messageBar().pushMessage(t("title"), t("dash_terms_short"), Qgis.MessageLevel.Info, 10)
