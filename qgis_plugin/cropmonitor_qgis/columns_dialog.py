"""«Contracts columns»: the person says which column of their contracts layer is which. A directorate's file may call a
column anything, or keep something else under a heading we would guess from."""
import importlib.util
import os

from qgis.core import QgsFeatureRequest, QgsMapLayerProxyModel, QgsProject, QgsProviderRegistry, QgsVectorLayer
from qgis.gui import QgsMapLayerComboBox
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QHeaderView,
                                 QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .i18n import lang, t


def fields_module(root: str):
    """The dashboard's own list of fields (plain Python), so the plugin and the preparation never disagree."""
    spec = importlib.util.spec_from_file_location("cm_dashboard_fields", os.path.join(root, "dashboard", "prepare", "fields.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_values(layer) -> dict:
    """Every attribute of the layer, column by column (no geometry)."""
    names = [f.name() for f in layer.fields()]
    values = {n: [] for n in names}
    for feature in layer.getFeatures(QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry)):
        for name, value in zip(names, feature.attributes()):
            values[name].append(None if value is None or str(value) == "NULL" else value)
    return values


class ColumnsDialog(QDialog):
    def __init__(self, parent, colmap, layer, source: str, mapping: dict, configured: dict, save_text: str = ""):
        super().__init__(parent)
        self.colmap, self.values = colmap, read_values(layer)
        self.columns = list(self.values)
        self.setWindowTitle(t("cols_title"))
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft if lang() == "ar" else Qt.LayoutDirection.LeftToRight)
        box = QVBoxLayout(self)
        head = QLabel(t("cols_head", f=source, n=layer.featureCount())); head.setWordWrap(True); box.addWidget(head)
        self.table = QTableWidget(len(colmap.TARGETS), 5)
        self.table.setHorizontalHeaderLabels([t("cols_field"), t("cols_use"), t("cols_column"), t("cols_sample"), t("cols_note")])
        self.table.verticalHeader().setVisible(False)
        self.combos = {}
        for row, (key, ar, en, _) in enumerate(colmap.TARGETS):
            self.table.setItem(row, 0, self._cell(ar if lang() == "ar" else en))
            self.table.setItem(row, 1, self._cell(t("cols_use_" + key)))
            combo = QComboBox()
            known = configured.get(key)
            auto = known if known in self.columns else colmap.find(self.columns, key)
            combo.addItem(t("cols_auto", c=auto) if auto else t("cols_auto_none"), "")
            combo.addItem(t("cols_none"), colmap.NONE)
            for name in self.columns:
                combo.addItem(name, name)
            combo.setCurrentIndex(max(0, combo.findData(mapping.get(key, ""))))
            combo.currentIndexChanged.connect(lambda _i, r=row, k=key, a=auto: self._show(r, k, a))
            self.combos[key] = combo
            self.table.setCellWidget(row, 2, combo)
            self._show(row, key, auto)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        box.addWidget(self.table)
        extra = QLabel(t("cols_extra_head")); extra.setWordWrap(True); box.addWidget(extra)
        self.extra_box = QVBoxLayout(); box.addLayout(self.extra_box)
        self.extra_rows = []
        add = QPushButton(t("cols_extra_add")); add.clicked.connect(lambda: self.add_extra())
        line = QHBoxLayout(); line.addWidget(add); line.addStretch(1); box.addLayout(line)
        for key, column in mapping.items():
            if key.startswith(colmap.EXTRA_PREFIX):
                self.add_extra(key[len(colmap.EXTRA_PREFIX):], column)
        note = QLabel(t("cols_once") + " " + t("cols_mixed")); note.setWordWrap(True); note.setStyleSheet("color:gray;"); box.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(save_text or t("cols_save"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(t("cols_cancel"))
        reset = buttons.addButton(t("cols_reset"), QDialogButtonBox.ButtonRole.ResetRole)
        reset.clicked.connect(lambda: [c.setCurrentIndex(0) for c in self.combos.values()])   # forget my choices
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject)
        box.addWidget(buttons)
        self.resize(1160, 620)

    @staticmethod
    def _cell(text):
        item = QTableWidgetItem(text)
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        item.setToolTip(text)
        return item

    def _show(self, row, key, auto):
        """The examples and the warnings of the column now chosen on a row."""
        chosen = self.combos[key].currentData()
        column = None if chosen == self.colmap.NONE else chosen or auto
        samples, note = "", ""
        if column:
            p = self.colmap.profile(self.values[column])
            samples = "  |  ".join(p["samples"])
            note = t("cols_filled", n=p["filled"], total=p["total"])
            for code in self.colmap.warnings(key, p):
                note += " · " + t("cols_warn_" + code, count=round(p["names"] * p["filled"]), n=p["repeated"])
        self.table.setItem(row, 3, self._cell(samples))
        self.table.setItem(row, 4, self._cell(note))

    def add_extra(self, label: str = "", column: str = ""):
        """A field of the person's own: a column of the file, and the name it should go by on the dashboard."""
        if len(self.extra_rows) >= self.colmap.MAX_EXTRA:
            return
        row = QWidget(); line = QHBoxLayout(row); line.setContentsMargins(0, 0, 0, 0)
        combo = QComboBox()
        combo.addItem(t("cols_extra_pick"), "")
        for name in self.columns:
            combo.addItem(name, name)
        name_edit = QLineEdit(); name_edit.setPlaceholderText(t("cols_extra_name"))
        if column:
            combo.setCurrentIndex(max(0, combo.findData(column)))
        name_edit.setText(label or "")
        if not label:                                     # until a name is typed, the column's own heading is offered
            combo.currentIndexChanged.connect(lambda _i: name_edit.setText(combo.currentData()) if not name_edit.isModified() else None)
        sample = QLabel(); sample.setStyleSheet("color:gray;")
        show = lambda _i=0: sample.setText("  |  ".join(self.colmap.profile(self.values[combo.currentData()])["samples"])[:70]
                                           if combo.currentData() else "")
        combo.currentIndexChanged.connect(show); show()
        drop = QPushButton("✕"); drop.setFixedWidth(32)
        for widget, stretch in ((combo, 2), (name_edit, 2), (sample, 3), (drop, 0)):
            line.addWidget(widget, stretch)
        entry = (row, combo, name_edit)
        drop.clicked.connect(lambda: (self.extra_rows.remove(entry), row.setParent(None), row.deleteLater()))
        self.extra_rows.append(entry); self.extra_box.addWidget(row)

    def mapping(self) -> dict:
        """Only what the person set; «automatic» rows are left out. Own fields are kept as «x:<name>»."""
        out = {key: combo.currentData() for key, combo in self.combos.items() if combo.currentData()}
        for _, combo, name_edit in self.extra_rows:
            if name_edit.text().strip() and combo.currentData():
                out[self.colmap.EXTRA_PREFIX + name_edit.text().strip()] = combo.currentData()
        return out


class ZoneDialog(QDialog):
    """A layer of irrigation projects or sectors: which layer, and which columns hold the name and the identifier."""

    def __init__(self, parent, colmap, kind: str, saved: dict, start_dir: str = ""):
        super().__init__(parent)
        self.colmap, self.kind, self.start_dir, self.saved = colmap, kind, start_dir, saved
        self.setWindowTitle(t("zone_title_" + kind))
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft if lang() == "ar" else Qt.LayoutDirection.LeftToRight)
        box = QVBoxLayout(self)
        head = QLabel(t("zone_head")); head.setWordWrap(True); box.addWidget(head)
        form = QFormLayout()
        line = QHBoxLayout()
        self.cmb_layer = QgsMapLayerComboBox(); self.cmb_layer.setFilters(QgsMapLayerProxyModel.Filter.PolygonLayer)
        self.cmb_layer.setAllowEmptyLayer(True); self.cmb_layer.setCurrentIndex(0)
        pick = QPushButton(t("farms_add")); pick.clicked.connect(self.from_file)
        line.addWidget(self.cmb_layer, 1); line.addWidget(pick)
        form.addRow(t("zone_layer"), line)
        self.cmb_name, self.cmb_id = QComboBox(), QComboBox()
        form.addRow(t("zone_name"), self.cmb_name); form.addRow(t("zone_id"), self.cmb_id)
        box.addLayout(form)
        self.lbl = QLabel(); self.lbl.setWordWrap(True); self.lbl.setStyleSheet("color:gray;"); box.addWidget(self.lbl)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.ok = buttons.button(QDialogButtonBox.StandardButton.Ok); self.ok.setText(t("cols_save_link"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(t("cols_cancel"))
        buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject)
        box.addWidget(buttons)
        self.cmb_layer.layerChanged.connect(lambda _l: self.layer_changed())
        self.cmb_name.currentIndexChanged.connect(lambda _i: self.show_samples())
        if saved.get("path") and os.path.isfile(saved["path"]):
            layer = QgsVectorLayer(f"{saved['path']}|layername={saved.get('layer')}", saved.get("layer") or "zones", "ogr")
            if layer.isValid():
                self.cmb_layer.setLayer(self.on_map(layer))
        self.layer_changed()
        self.resize(560, 260)

    @staticmethod
    def on_map(layer):
        same = next((x for x in QgsProject.instance().mapLayers().values() if x.source() == layer.source()), None)
        if same is None:
            QgsProject.instance().addMapLayer(layer)
        return same or layer

    def from_file(self):
        fn, _ = QFileDialog.getOpenFileName(self, "", self.start_dir or os.path.expanduser("~"),
                                            "Vector (*.gpkg *.shp *.geojson *.json *.kml);;All (*.*)")
        if not fn:
            return
        layer = QgsVectorLayer(fn, os.path.splitext(os.path.basename(fn))[0], "ogr")
        if layer.isValid() and layer.geometryType() == 2:
            self.cmb_layer.setLayer(self.on_map(layer))
        else:
            self.lbl.setText(t("farms_bad"))

    def layer_changed(self):
        layer = self.cmb_layer.currentLayer()
        columns = [f.name() for f in layer.fields()] if layer is not None else []
        same = layer is not None and self.source()[0] == os.path.normcase(os.path.normpath(self.saved.get("path") or "."))
        for combo, part in ((self.cmb_name, "name"), (self.cmb_id, "id")):
            combo.blockSignals(True); combo.clear()
            if part == "id":
                combo.addItem(t("cols_none"), "")
            for name in columns:
                combo.addItem(name, name)
            want = (self.saved.get(part) if same else None) or self.colmap.zone_guess(columns, self.kind, part) or ""
            combo.setCurrentIndex(max(0, combo.findData(want)))
            combo.blockSignals(False)
        self.ok.setEnabled(layer is not None)
        self.show_samples()

    def show_samples(self):
        layer, column = self.cmb_layer.currentLayer(), self.cmb_name.currentData()
        if layer is None or not column:
            self.lbl.setText("")
            return
        p = self.colmap.profile(read_values(layer)[column])
        self.lbl.setText(t("zone_samples", n=layer.featureCount(), s="  |  ".join(p["samples"])))

    def source(self):
        """(normalised file path, layer name) of the chosen layer; ("", "") when it is not a file."""
        layer = self.cmb_layer.currentLayer()
        if layer is None or layer.providerType() != "ogr":
            return "", ""
        parts = QgsProviderRegistry.instance().decodeUri("ogr", layer.source())
        path = parts.get("path") or ""
        name = parts.get("layerName") or os.path.splitext(os.path.basename(path))[0]
        return (os.path.normcase(os.path.normpath(path)) if path else ""), name

    def value(self) -> dict:
        layer = self.cmb_layer.currentLayer()
        parts = QgsProviderRegistry.instance().decodeUri("ogr", layer.source())
        return {"path": os.path.normpath(parts.get("path") or ""), "layer": self.source()[1],
                "name": self.cmb_name.currentData() or "", "id": self.cmb_id.currentData() or ""}
