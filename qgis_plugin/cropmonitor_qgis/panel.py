"""The dock panel: install, choose area and season, check the plan, run, read the results. English and Arabic."""
import datetime as dt
import json
import os
import sys
import tempfile
from html import escape

from qgis.core import Qgis, QgsMapLayerProxyModel, QgsProject, QgsProviderRegistry, QgsSettings, QgsVectorLayer
from qgis.gui import QgsFieldComboBox, QgsMapLayerComboBox
from qgis.PyQt.QtCore import QDate, QEvent, QSize, Qt, QTimer, QUrl, pyqtSignal
from qgis.PyQt.QtGui import QDesktopServices, QGuiApplication
from qgis.PyQt.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDateEdit, QDialog, QDockWidget, QFileDialog, QFrame, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                                 QListWidget, QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QRadioButton, QScrollArea, QSizePolicy, QStackedWidget, QTabWidget,
                                 QTextBrowser, QToolButton, QVBoxLayout, QWidget, QWidgetAction)

from . import env_manager, paths, preflight, results, stages
from .dashboard_link import (FROM_RUNS, DashboardLink, code_root, contract_layers, contracts_spec, find_contracts_layer,
                             link_summary, mapping_file, saved_layer, saved_link, saved_zones)
from .i18n import LANGS, TEXT, lang, set_lang, t
from .runner import EXTRA_GROUPS, Job, build_config, farms_touch_area, safe

MIN_QGIS = 33400
VIEWER_ESRI = "https://livingatlas.arcgis.com/sentinel2explorer/"      # Esri Sentinel-2 Explorer
VIEWER_EO = "https://apps.sentinel-hub.com/eo-browser/"                  # Sentinel Hub EO Browser
FIRST_YEAR = 2017           # the earliest season the year list offers
try:                        # QGIS 3.32+ and QGIS 4
    POLYGON_FILTER = Qgis.LayerFilter.PolygonLayer
except AttributeError:
    POLYGON_FILTER = QgsMapLayerProxyModel.PolygonLayer


class WrapCheck(QWidget):
    """A check box whose text wraps to the next line (a plain QCheckBox cannot, and a long text would make the panel wider than the window)."""
    toggled = pyqtSignal(bool)

    def __init__(self, checked=False):
        super().__init__()
        lay = QHBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(4)
        self.cb = QCheckBox(); self.cb.setChecked(checked); self.lab = QLabel(); self.lab.setWordWrap(True)
        self.lab.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.lab.mousePressEvent = lambda ev: self.cb.toggle() if self.cb.isEnabled() else None
        lay.addWidget(self.cb, 0, Qt.AlignmentFlag.AlignTop); lay.addWidget(self.lab, 1)
        self.cb.toggled.connect(self.toggled.emit)

    def isChecked(self): return self.cb.isChecked()
    def setChecked(self, v): self.cb.setChecked(v)
    def setText(self, t_): self.lab.setText(t_)
    def setEnabled(self, v): self.cb.setEnabled(v); self.lab.setEnabled(v)
    def setStyleSheet(self, *_): pass


class Fold(QWidget):
    """A section that folds: a header with an arrow (right = closed, down = open). Closed by default so the main view stays short. Put the content in body_lay."""
    toggled = pyqtSignal(bool)

    def __init__(self, expanded=False):
        super().__init__()
        lay = QVBoxLayout(self); lay.setContentsMargins(0, 2, 0, 2); lay.setSpacing(2)
        self.head = QToolButton(); self.head.setCheckable(True); self.head.setChecked(expanded); self.head.setAutoRaise(True)
        self.head.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.head.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.head.setStyleSheet("QToolButton{border:none;border-bottom:1px solid palette(mid);font-weight:bold;text-align:left;padding:4px 2px;}")
        lay.addWidget(self.head)
        self.body = QFrame(); self.body_lay = QVBoxLayout(self.body); self.body_lay.setContentsMargins(14, 2, 2, 4); lay.addWidget(self.body)
        self.head.toggled.connect(self._on)
        self._on(expanded)

    def _on(self, v):
        self.head.setArrowType(Qt.ArrowType.DownArrow if v else Qt.ArrowType.RightArrow)
        self.body.setVisible(v); self.toggled.emit(v)

    def setTitle(self, s): self.head.setText(s)
    def setChecked(self, v): self.head.setChecked(v)
    def isChecked(self): return self.head.isChecked()


class AreaPicker(QPushButton):
    """A drop-down with check boxes: choose one or more areas. The popup has a search box. names() returns the chosen English names."""
    changed = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setStyleSheet("QPushButton{text-align:left;padding:5px 8px;}")
        self.menu = QMenu(self); pane = QWidget(); v = QVBoxLayout(pane); v.setContentsMargins(6, 6, 6, 6)
        self.ed = QLineEdit(); self.ed.setClearButtonEnabled(True); self.ed.textChanged.connect(self._filter); v.addWidget(self.ed)
        row = QHBoxLayout(); self.b_all = QPushButton(); self.b_none = QPushButton()
        self.b_all.clicked.connect(self._check_shown); self.b_none.clicked.connect(self.clear_checks)
        row.addWidget(self.b_all); row.addWidget(self.b_none); v.addLayout(row)
        self.lst = QListWidget(); self.lst.setMinimumHeight(190); self.lst.itemChanged.connect(self._update); v.addWidget(self.lst)
        wa = QWidgetAction(self.menu); wa.setDefaultWidget(pane); self.menu.addAction(wa); self.setMenu(self.menu)
        self.menu.aboutToShow.connect(self._about)
        self.pane = pane

    def _about(self):
        self.pane.setMinimumWidth(max(self.width(), 300)); self.ed.setFocus()

    def retext(self):
        self.ed.setPlaceholderText(t("search_ph")); self.b_all.setText(t("sel_all")); self.b_none.setText(t("sel_none")); self._update()

    def set_items(self, items):
        self.lst.blockSignals(True); self.lst.clear(); self.ed.clear()
        for en, label in items:
            it = QListWidgetItem(label); it.setData(Qt.ItemDataRole.UserRole, en)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable); it.setCheckState(Qt.CheckState.Unchecked); self.lst.addItem(it)
        self.lst.blockSignals(False); self._update()

    def names(self):
        return [self.lst.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.lst.count()) if self.lst.item(i).checkState() == Qt.CheckState.Checked]

    def set_checked(self, en_names):
        self.lst.blockSignals(True)
        for i in range(self.lst.count()):
            it = self.lst.item(i); it.setCheckState(Qt.CheckState.Checked if it.data(Qt.ItemDataRole.UserRole) in en_names else Qt.CheckState.Unchecked)
        self.lst.blockSignals(False); self._update()

    def clear_checks(self):
        self.set_checked([])

    def _check_shown(self):
        self.lst.blockSignals(True)
        for i in range(self.lst.count()):
            it = self.lst.item(i)
            if not it.isHidden():
                it.setCheckState(Qt.CheckState.Checked)
        self.lst.blockSignals(False); self._update()

    def _filter(self, text):
        q = text.strip().lower()
        for i in range(self.lst.count()):
            it = self.lst.item(i); it.setHidden(bool(q) and q not in it.text().lower())

    def _update(self, *_):
        n = self.names()
        if not n:
            self.setText(t("choose_area"))
        else:
            self.setText(f"{len(n)}: " + ", ".join(n[:3]) + (" ..." if len(n) > 3 else ""))
        self.changed.emit()


PRIMARY = ("QPushButton{background:#334155;color:white;font-weight:bold;padding:7px 10px;border:none;border-radius:4px;}"
           "QPushButton:hover{background:#475569;} QPushButton:disabled{background:#94A3B8;}")


def has_run(results_dir, names, first):
    """A finished run of the same names whose window starts in `first`'s month."""
    head = f"{safe('+'.join(names))}_{first.year}-{first.month:02d}-"
    try:
        found = os.listdir(results_dir)
    except OSError:
        return False
    return any(n.startswith(head) and os.path.isfile(os.path.join(results_dir, n, "run_summary.json")) for n in found)


class _StopButton(QPushButton):
    """Out of sight until there is something to stop."""
    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.Type.EnabledChange:
            self.setVisible(self.isEnabled())


class _Scroll(QScrollArea):
    """A scroll area that asks for a modest size, so the dock never grows taller than the screen (the content scrolls instead)."""
    def sizeHint(self): return QSize(400, 560)
    def minimumSizeHint(self): return QSize(300, 200)


class Panel(QDockWidget):
    def __init__(self, iface):
        super().__init__("CropMonitor", iface.mainWindow())
        self.iface = iface
        self.setObjectName("CropMonitorPanel")
        self.job = None
        self.installer = None
        self.n_total = 1
        self._status_fn = None; self._now_fn = None; self._stopped = False
        self._env_v = None; self._env_old = False
        self._build()
        self._load_settings()
        self.retranslate()
        self.refresh_env()
        self.refresh_runs()

    # ------------------------------------------------------------ building
    def _build(self):
        root = QWidget(); lay = QVBoxLayout(root)
        top = QHBoxLayout(); self.lbl_lang = QLabel(); self.cmb_lang = QComboBox()
        self.cmb_lang.addItem("English", "en"); self.cmb_lang.addItem("العربية", "ar")
        self.cmb_lang.currentIndexChanged.connect(self._lang_changed)
        self.btn_env = QPushButton(); self.btn_env.clicked.connect(self.install)
        self.btn_diag = QPushButton(); self.btn_diag.clicked.connect(self.diagnose)
        self.btn_maint = QToolButton(); self.btn_maint.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        mm = QMenu(self.btn_maint); self.btn_maint.setMenu(mm)
        self.act_diag = mm.addAction(""); self.act_diag.triggered.connect(self.diagnose)
        self.act_env = mm.addAction(""); self.act_env.triggered.connect(self.install)
        mm.aboutToShow.connect(lambda: self.act_env.setEnabled(self.btn_env.isEnabled()))
        top.addWidget(self.lbl_lang); top.addWidget(self.cmb_lang, 1); top.addWidget(self.btn_env); top.addWidget(self.btn_maint); lay.addLayout(top)
        self.btn_diag.hide()
        self.lbl_env = QLabel(); self.lbl_env.setStyleSheet("color:gray;"); self.lbl_env.setWordWrap(True); lay.addWidget(self.lbl_env)
        row = QHBoxLayout(); self.lbl_inst = QLabel(); self.lbl_inst.setWordWrap(True); self.lbl_inst.setVisible(False)
        self.btn_inst_cancel = QPushButton(); self.btn_inst_cancel.setVisible(False); self.btn_inst_cancel.clicked.connect(self._cancel_install)
        row.addWidget(self.lbl_inst, 1); row.addWidget(self.btn_inst_cancel); lay.addLayout(row)
        self.lbl_stall = QLabel(); self.lbl_stall.setWordWrap(True); self.lbl_stall.setStyleSheet("color:#B45309;"); self.lbl_stall.setVisible(False); lay.addWidget(self.lbl_stall)
        self._offered = False; self._inst_stage = ("", "")
        self.tabs = QTabWidget(); lay.addWidget(self.tabs, 1)
        self._pages = [self._run_tab(), self._results_tab(), self._help_tab()]
        for pg in self._pages:
            self.tabs.addTab(pg, "")
        self.tabs.currentChanged.connect(self._fit_tabs); self._fit_tabs()
        sc = _Scroll(); sc.setWidgetResizable(True); sc.setFrameShape(QFrame.Shape.NoFrame)          # the panel scrolls when the window is short
        sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded); sc.setWidget(root)
        # the action bar stays at the bottom, outside the scroll area, so Check plan / Run / Stop and the progress are always in view
        self.bottom = QWidget(); bl = QVBoxLayout(self.bottom); bl.setContentsMargins(6, 4, 6, 2)
        self.lbl_will = QLabel(); self.lbl_will.setWordWrap(True); bl.addWidget(self.lbl_will)
        b = QHBoxLayout(); self.btn_plan = QPushButton(); self.btn_run = QPushButton(); self.btn_stop = _StopButton()
        self.btn_run.setStyleSheet(PRIMARY)
        self.btn_plan.clicked.connect(self.check_plan); self.btn_run.clicked.connect(self.run); self.btn_stop.clicked.connect(self.stop)
        self.btn_stop.setEnabled(False); self.btn_stop.hide()
        b.addWidget(self.btn_run, 3); b.addWidget(self.btn_plan, 1); b.addWidget(self.btn_stop, 1)
        bl.addLayout(b)
        self.bar = QProgressBar(); self.bar.setValue(0); self.bar.setMaximumHeight(16); bl.addWidget(self.bar)
        self.lbl_now = QLabel(); self.lbl_now.setStyleSheet("color:gray;"); self.lbl_now.setWordWrap(True); self.lbl_now.hide(); bl.addWidget(self.lbl_now)
        self.lbl_status = QLabel(); self.lbl_status.setWordWrap(True); self.lbl_status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_status.setStyleSheet("QLabel{background:palette(base);border:1px solid palette(mid);border-radius:4px;padding:6px;}"); self.lbl_status.hide(); bl.addWidget(self.lbl_status)
        foot = QWidget(); fl = QVBoxLayout(foot); fl.setContentsMargins(6, 0, 6, 4)
        self.lbl_draft = QLabel(); self.lbl_draft.setWordWrap(True); self.lbl_draft.setStyleSheet("color:#B45309;"); fl.addWidget(self.lbl_draft)
        box = QWidget(); cl = QVBoxLayout(box); cl.setContentsMargins(0, 0, 0, 0); cl.setSpacing(0)
        cl.addWidget(sc, 1); cl.addWidget(self.bottom); cl.addWidget(foot)
        self.tabs.currentChanged.connect(lambda i: self.bottom.setVisible(i == 0))
        self.setWidget(box)
        self._start_contracts()
        self.setLayoutDirection(Qt.LayoutDirection.LeftToRight)          # the layout never flips: switching language changes the text only

    def _fit_tabs(self, *_):
        """A tab widget is as tall as its tallest page; let only the page in view count, so the panel is not taller than it needs to be."""
        cur = self.tabs.currentIndex()
        for i, pg in enumerate(self._pages):
            pg.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred if i == cur else QSizePolicy.Policy.Ignored)
        self.tabs.updateGeometry()

    def _run_tab(self):
        w = QWidget(); lay = QVBoxLayout(w)
        self.g_area = QGroupBox(); a = QVBoxLayout(self.g_area)
        r = QHBoxLayout(); self.rb = {k: QRadioButton() for k in ("nahia", "qadaa", "layer")}
        for k, b in self.rb.items():
            r.addWidget(b)
        self.rb["nahia"].setChecked(True); a.addLayout(r)
        self.lbl_hint_area = QLabel(); self.lbl_hint_area.setStyleSheet("color:gray;"); a.addWidget(self.lbl_hint_area)
        self.stack = QStackedWidget(); a.addWidget(self.stack)
        self.picker = AreaPicker(); self.stack.addWidget(self.picker)
        lw = QWidget(); ll = QVBoxLayout(lw); ll.setContentsMargins(0, 0, 0, 0)
        self.cmb_layer = QgsMapLayerComboBox(); self.cmb_layer.setFilters(POLYGON_FILTER)
        self.cmb_field = QgsFieldComboBox(); self.cmb_layer.layerChanged.connect(self.cmb_field.setLayer)
        self.chk_sel = QCheckBox(); self.lbl_field = QLabel()
        ll.addWidget(self.cmb_layer); ll.addWidget(self.lbl_field); ll.addWidget(self.cmb_field); ll.addWidget(self.chk_sel)
        self.stack.addWidget(lw); lay.addWidget(self.g_area)
        self.stack.currentChanged.connect(self._fit_stack); self._fit_stack()
        self._custom_dates = False; self._applying = False      # True when the user typed dates by hand (then a refresh keeps them)
        self.g_season = QGroupBox(); s = QVBoxLayout(self.g_season)
        sr = QHBoxLayout(); sv = QVBoxLayout(); yv = QVBoxLayout()
        self.lbl_season_type = QLabel(); self.cmb_season = QComboBox(); self.cmb_season.addItem("", "winter"); self.cmb_season.addItem("", "summer")
        self.lbl_year = QLabel(); self.cmb_year = QComboBox()
        sv.addWidget(self.lbl_season_type); sv.addWidget(self.cmb_season); yv.addWidget(self.lbl_year); yv.addWidget(self.cmb_year)
        sr.addLayout(sv, 3); sr.addLayout(yv, 1); s.addLayout(sr)
        self.bg_stage = QButtonGroup(self); self.rb_stage = {k: QRadioButton() for k in stages.ORDER["winter"]}
        for b in self.rb_stage.values():
            s.addWidget(b); self.bg_stage.addButton(b)
        self.rb_stage["final"].setChecked(True)
        self.lbl_season_hint = QLabel(); self.lbl_season_hint.setStyleSheet("color:gray;"); self.lbl_season_hint.setWordWrap(True); s.addWidget(self.lbl_season_hint)
        self.w_base = QWidget(); wb = QHBoxLayout(self.w_base); wb.setContentsMargins(0, 0, 0, 0)
        self.lbl_base = QLabel(); self.lbl_base.setWordWrap(True); self.btn_base = QPushButton(); self.btn_base.clicked.connect(lambda: self.rb_stage["base"].setChecked(True))
        wb.addWidget(self.lbl_base, 1); wb.addWidget(self.btn_base); s.addWidget(self.w_base); self.w_base.hide()
        d = QHBoxLayout(); self.lbl_from = QLabel(); self.lbl_to = QLabel()
        self.de_start = QDateEdit(); self.de_end = QDateEdit()
        for de in (self.de_start, self.de_end):
            de.setCalendarPopup(True); de.setDisplayFormat("yyyy-MM-dd"); de.setDateRange(QDate(FIRST_YEAR, 1, 1), self._qtoday())      # no future, nothing before 2017
        d.addWidget(self.lbl_from); d.addWidget(self.de_start); d.addWidget(self.lbl_to); d.addWidget(self.de_end); s.addLayout(d)
        vr = QHBoxLayout()
        self.btn_avail = QPushButton(); self.btn_avail.clicked.connect(self.check_availability)
        self.btn_viewer = QToolButton(); self.btn_viewer.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup); self.btn_viewer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.mn_viewer = QMenu(self.btn_viewer); self.btn_viewer.setMenu(self.mn_viewer)
        self.act_esri = self.mn_viewer.addAction(""); self.act_esri.triggered.connect(lambda: self._open_viewer(VIEWER_ESRI))
        self.act_eo = self.mn_viewer.addAction(""); self.act_eo.triggered.connect(lambda: self._open_viewer(VIEWER_EO))
        vr.addWidget(self.btn_avail, 1); vr.addWidget(self.btn_viewer, 1); s.addLayout(vr)
        self.chk_jan = WrapCheck(); lay.addWidget(self.g_season)
        self.g_farms = QGroupBox(); box = QVBoxLayout(self.g_farms)
        self.chk_contracts = QCheckBox(); box.addWidget(self.chk_contracts)
        self.w_contracts = QWidget(); fm = QVBoxLayout(self.w_contracts); fm.setContentsMargins(0, 0, 0, 0); box.addWidget(self.w_contracts)
        self.lbl_farms_hint = QLabel(); self.lbl_farms_hint.setStyleSheet("color:gray;"); self.lbl_farms_hint.setWordWrap(True); fm.addWidget(self.lbl_farms_hint)
        self.lbl_farm_layer = QLabel(); fm.addWidget(self.lbl_farm_layer)
        fr = QHBoxLayout(); self.cmb_farms = QgsMapLayerComboBox(); self.cmb_farms.setFilters(POLYGON_FILTER); self.cmb_farms.setAllowEmptyLayer(True)
        self.cmb_farms.setCurrentIndex(0)
        self.btn_farm_file = QPushButton(); self.btn_farm_file.clicked.connect(self.add_farm_file)
        fr.addWidget(self.cmb_farms, 1); fr.addWidget(self.btn_farm_file); fm.addLayout(fr)
        self.lbl_farm_field = QLabel(); self.cmb_farm_field = QgsFieldComboBox(); self.cmb_farm_field.setAllowEmptyFieldName(True)
        self.cmb_farms.layerChanged.connect(self.cmb_farm_field.setLayer)
        fm.addWidget(self.lbl_farm_field); fm.addWidget(self.cmb_farm_field)
        lr = QHBoxLayout(); self.btn_link = QPushButton(); self.btn_unlink = QPushButton()
        self.btn_link.clicked.connect(self.save_contracts); self.btn_unlink.clicked.connect(self.forget_contracts)
        lr.addWidget(self.btn_link, 1); lr.addWidget(self.btn_unlink); fm.addLayout(lr)
        self.lbl_link = QLabel(); self.lbl_link.setWordWrap(True); fm.addWidget(self.lbl_link)
        self.lbl_map = QLabel(); self.lbl_map.setWordWrap(True); self.lbl_map.setTextFormat(Qt.TextFormat.RichText); fm.addWidget(self.lbl_map)
        self.cmb_farms.layerChanged.connect(lambda *_: self.show_link())
        self.cmb_farms.activated.connect(lambda _i: QTimer.singleShot(0, self._link_if_new))   # picked by hand
        self.g_zones = Fold(); zb = self.g_zones.body_lay; self.zone_rows = {}
        for kind in ("project", "sector"):
            row = QHBoxLayout(); label = QLabel(); label.setWordWrap(True)
            choose, drop = QPushButton(), QPushButton()
            choose.clicked.connect(lambda _c, k=kind: self.dashboard.link_zone(k))
            drop.clicked.connect(lambda _c, k=kind: self.dashboard.forget_zone(k))
            row.addWidget(label, 1); row.addWidget(choose); row.addWidget(drop); zb.addLayout(row)
            self.zone_rows[kind] = (label, choose, drop)
        box.addWidget(self.g_zones)
        lay.addWidget(self.g_farms)
        self._fill_years()
        self.cmb_season.currentIndexChanged.connect(self._season_changed); self.cmb_year.currentIndexChanged.connect(self._year_changed)
        for k, b in self.rb_stage.items():
            b.toggled.connect(lambda on, k=k: on and self._stage_changed())
        self.de_start.dateChanged.connect(self._dates_edited); self.de_end.dateChanged.connect(self._dates_edited)
        self.g_opts = Fold(); op = self.g_opts.body_lay
        self.chk_quick = WrapCheck(True); self.chk_tc = WrapCheck(True)
        self.lbl_x = QLabel(); self.lbl_x.setWordWrap(True)
        self.chk_x = {g: WrapCheck() for g in EXTRA_GROUPS}
        self.chk_offline = WrapCheck()
        for c in (self.chk_quick, self.chk_tc):
            op.addWidget(c); c.toggled.connect(self._opts_title)
        op.addWidget(self.chk_jan)
        op.addWidget(self.lbl_x)
        for c in self.chk_x.values():
            op.addWidget(c); c.toggled.connect(self._opts_title)
        op.addWidget(self.chk_offline); self.chk_offline.toggled.connect(self._opts_title)
        self.lbl_smart = QLabel(); self.lbl_smart.setWordWrap(True); self.cmb_smart = QComboBox()
        for k in ("off", "preview", "on", "farms"):
            self.cmb_smart.addItem("", k)
        op.addWidget(self.lbl_smart); op.addWidget(self.cmb_smart); self.cmb_smart.currentIndexChanged.connect(self._opts_title)
        lay.addWidget(self.g_opts)
        self.g_fold = Fold(); f = self.g_fold.body_lay
        self.lbl_hint_fold = QLabel(); self.lbl_hint_fold.setStyleSheet("color:gray;"); self.lbl_hint_fold.setWordWrap(True); f.addWidget(self.lbl_hint_fold)
        self.lbl_cache = QLabel(); self.ed_cache = QLineEdit(); self.btn_cache = QPushButton(); self.btn_cache_def = QPushButton()
        self.lbl_res = QLabel(); self.ed_res = QLineEdit(); self.btn_res = QPushButton(); self.btn_res_def = QPushButton()
        for lbl, ed, btn, bd in ((self.lbl_cache, self.ed_cache, self.btn_cache, self.btn_cache_def), (self.lbl_res, self.ed_res, self.btn_res, self.btn_res_def)):
            f.addWidget(lbl); rr = QHBoxLayout(); rr.addWidget(ed, 1); rr.addWidget(btn); rr.addWidget(bd); f.addLayout(rr)
        self.btn_cache.clicked.connect(lambda: self._browse(self.ed_cache)); self.btn_res.clicked.connect(lambda: self._browse(self.ed_res))
        self.btn_cache_def.clicked.connect(lambda: self.ed_cache.setText(paths.default_cache())); self.btn_res_def.clicked.connect(lambda: self.ed_res.setText(paths.default_results()))
        self.btn_merge = QPushButton(); self.btn_merge.clicked.connect(self.merge_cache); f.addWidget(self.btn_merge)
        lay.addWidget(self.g_fold)
        self.g_log = Fold()
        self.log = QPlainTextEdit(); self.log.setReadOnly(True); self.log.setMaximumBlockCount(2000); self.log.setLayoutDirection(Qt.LayoutDirection.LeftToRight); self.log.setMinimumHeight(140)
        self.g_log.body_lay.addWidget(self.log); lay.addWidget(self.g_log)
        lay.addStretch(1)
        self._fill_names()
        for b in self.rb.values():
            b.toggled.connect(self._area_kind_changed)
        self.picker.changed.connect(self._area_changed); self.chk_contracts.toggled.connect(self._show_will)
        self.cmb_farms.layerChanged.connect(lambda *_: self._show_will()); self.cmb_layer.layerChanged.connect(lambda *_: self._area_changed())
        self.ed_res.textChanged.connect(lambda *_: self._area_changed())
        return w

    def _fit_stack(self, *_):
        """The stacked pages are as tall as the tallest one; make the hidden page not count, so the area box has no dead space."""
        for i in range(self.stack.count()):
            wd = self.stack.widget(i)
            wd.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred if i == self.stack.currentIndex() else QSizePolicy.Policy.Ignored)
        self.stack.updateGeometry()

    def _opts_title(self, *_):
        parts = [t(k) for c, k in ((self.chk_quick, "s_quick"), (self.chk_tc, "s_tc"), (self.chk_offline, "s_offline")) if c.isChecked()]
        if any(c.isChecked() for c in self.chk_x.values()):
            parts.insert(2 if len(parts) >= 2 else len(parts), t("s_extra"))
        sm = self.cmb_smart.currentData() if hasattr(self, "cmb_smart") else "off"
        if sm in ("on", "preview", "farms"):
            parts.append(t({"on": "s_smart", "preview": "s_smart_preview", "farms": "s_smart_farms"}[sm]))
        self.g_opts.setTitle(t("grp_options") + (": " + ", ".join(parts) if parts else ""))

    def _results_tab(self):
        w = QWidget(); lay = QVBoxLayout(w)
        self.lbl_pick = QLabel(); lay.addWidget(self.lbl_pick)
        r = QHBoxLayout()
        self.cmb_runs = QComboBox(); self.cmb_runs.currentIndexChanged.connect(self._show_summary)
        self.btn_refresh = QToolButton(); self.btn_refresh.setText("\u21bb"); self.btn_refresh.clicked.connect(self.refresh_runs)
        r.addWidget(self.cmb_runs, 1); r.addWidget(self.btn_refresh); lay.addLayout(r)
        self.g_dash = QGroupBox(); d = QVBoxLayout(self.g_dash)
        self.dashboard = DashboardLink(self)
        self.btn_dash = QPushButton(); self.btn_dash.setStyleSheet(PRIMARY); self.btn_dash.clicked.connect(self.dashboard.open); d.addWidget(self.btn_dash)
        self.lbl_dash = QLabel(); self.lbl_dash.setWordWrap(True); self.lbl_dash.setStyleSheet("color:gray;")
        self.lbl_dash.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse); self.lbl_dash.hide(); d.addWidget(self.lbl_dash)
        lay.addWidget(self.g_dash)
        self._hidden = QWidget(w); self._hidden.hide()          # the buttons behind the menu keep their state and their handlers
        made = {}
        for name, call in (("open", self.open_folder), ("report", self.open_report), ("print", self.print_map), ("farmmap", self.print_farms),
                           ("dash_load", self.dashboard.load), ("dash_contracts", self.dashboard.choose_contracts), ("dash_cols", self.dashboard.map_columns)):
            made[name] = QPushButton(self._hidden); made[name].clicked.connect(call); setattr(self, "btn_" + name, made[name])
        r2 = QHBoxLayout(); self.btn_load = QPushButton(); self.btn_load.clicked.connect(self.load_selected)
        self.btn_more = QToolButton(); self.btn_more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup); self.btn_more.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        menu = QMenu(self.btn_more); menu.setToolTipsVisible(True); self.btn_more.setMenu(menu); self._more = []
        for name in ("report", "print", "farmmap", None, "dash_load", "dash_contracts", "dash_cols", None, "open"):
            if name is None:
                menu.addSeparator(); continue
            act = menu.addAction(""); act.triggered.connect(made[name].click); self._more.append((act, made[name]))
        menu.aboutToShow.connect(self._sync_menu)
        r2.addWidget(self.btn_load, 1); r2.addWidget(self.btn_more, 1); lay.addLayout(r2)
        self.lbl_stale = QLabel(); self.lbl_stale.setWordWrap(True); self.lbl_stale.setStyleSheet("background:#FFF4D6;border:1px solid #E0B94A;padding:6px;"); self.lbl_stale.hide(); lay.addWidget(self.lbl_stale)
        self.btn_update_run = QPushButton(); self.btn_update_run.clicked.connect(self.update_run); self.btn_update_run.hide(); lay.addWidget(self.btn_update_run)
        self.txt = QTextBrowser(); self.txt.setOpenExternalLinks(True); self.txt.setMinimumHeight(220); lay.addWidget(self.txt, 1)
        return w

    def _sync_menu(self):
        for act, button in self._more:
            act.setText(button.text()); act.setToolTip(button.toolTip()); act.setEnabled(button.isEnabled())

    def _help_tab(self):
        w = QWidget(); lay = QVBoxLayout(w); self.txt_help = QTextBrowser(); self.txt_help.setMinimumHeight(220); lay.addWidget(self.txt_help); return w

    # ------------------------------------------------------------ text and language
    @staticmethod
    def _tip(key):
        """Tooltips always carry both languages (English first, then a simple Arabic description), whatever the panel language is."""
        return TEXT[key]["en"] + "\n\n" + TEXT[key]["ar"]

    def retranslate(self):
        """Changes TEXT ONLY: no list is refilled, no selection, status, progress or running job is touched, and the layout does not flip."""
        ar = lang() == "ar"
        self.setWindowTitle(t("title"))
        self.lbl_lang.setText(t("language"))
        self.btn_diag.setText(t("diag_btn")); self.act_diag.setText(t("diag_btn")); self.btn_maint.setText(t("maint_btn")); self.btn_more.setText(t("more_btn")); self.btn_inst_cancel.setText(t("inst_cancel"))
        if getattr(self, "installer", None) is not None and self.lbl_inst.isVisible():
            self._show_stage(*self._inst_stage)
        self.cmb_lang.blockSignals(True); self.cmb_lang.setCurrentIndex(LANGS.index(lang())); self.cmb_lang.blockSignals(False)
        for i, k in enumerate(("tab_run", "tab_results", "tab_help")):
            self.tabs.setTabText(i, t(k))
        self.g_area.setTitle(t("grp_area")); self.g_season.setTitle(t("grp_season")); self.g_fold.setTitle(t("grp_folders")); self.g_log.setTitle(t("grp_details"))
        self.rb["nahia"].setText(t("area_nahia")); self.rb["qadaa"].setText(t("area_qadaa")); self.rb["layer"].setText(t("area_layer"))
        self.lbl_field.setText(t("area_layer_field")); self.chk_sel.setText(t("area_layer_sel"))
        self.picker.retext(); self.lbl_year.setText(t("season_year"))
        self.lbl_from.setText(t("season_start")); self.lbl_to.setText(t("season_end")); self._update_hint()
        self.btn_avail.setText(t("btn_avail")); self.btn_avail.setToolTip(self._tip("tip_avail"))
        self.btn_viewer.setText(t("btn_viewer")); self.btn_viewer.setToolTip(self._tip("tip_viewer")); self.act_esri.setText(t("viewer_esri")); self.act_eo.setText(t("viewer_eo"))
        self.lbl_cache.setText(t("cache_folder")); self.lbl_res.setText(t("result_folder")); self.btn_cache.setText(t("browse")); self.btn_res.setText(t("browse"))
        self.lbl_season_type.setText(t("season_type")); self.chk_quick.setText(t("opt_quick")); self.chk_tc.setText(t("opt_tc"))
        self.lbl_x.setText(t("x_title"))
        for g, c in self.chk_x.items():
            c.setText(t("x_" + g)); c.setToolTip(self._tip("tipx_" + g))
        self.chk_offline.setText(t("opt_offline"))
        self.lbl_smart.setText(t("opt_smart"))
        for i, k in enumerate(("smart_off", "smart_preview", "smart_on", "smart_farms")):
            self.cmb_smart.setItemText(i, t(k))
        self.lbl_smart.setToolTip(self._tip("tip_smart")); self.cmb_smart.setToolTip(self._tip("tip_smart"))
        self._opts_title(); self.btn_base.setText(t("base_pick"))
        self.cmb_season.blockSignals(True); self.cmb_season.setItemText(0, t("kind_winter")); self.cmb_season.setItemText(1, t("kind_summer")); self.cmb_season.blockSignals(False)
        self.chk_jan.setText(t("use_jan_summer") if self.cmb_season.currentData() == "summer" else t("use_jan"))
        self.g_farms.setTitle(t("grp_farms")); self.lbl_farms_hint.setText(t("farms_hint")); self.lbl_farm_layer.setText(t("farms_layer"))
        self.g_zones.setTitle(t("grp_zones"))
        self._show_stages()
        for _, choose, drop in self.zone_rows.values():
            choose.setText(t("zone_choose")); drop.setText(t("zone_drop"))
        self.chk_contracts.setText(t("link_have")); self.btn_unlink.setText(t("link_forget")); self.show_link()
        self.lbl_farm_field.setText(t("farms_field")); self.btn_farm_file.setText(t("farms_add")); self.lbl_hint_area.setText(t("hint_area")); self.lbl_hint_fold.setText(t("hint_folders"))
        self.btn_cache_def.setText(t("btn_default")); self.btn_res_def.setText(t("btn_default")); self.btn_merge.setText(t("btn_merge")); self.btn_merge.setToolTip(self._tip("tip_merge"))
        for w, k in ((self.cmb_season, "tip_season"), (self.lbl_season_type, "tip_season"), (self.chk_quick, "tip_quick"), (self.chk_tc, "tip_tc"), (self.lbl_x, "tip_extra"),
                     (self.chk_offline, "tip_offline"), (self.g_area, "tip_area"), (self.picker, "tip_list"), (self.cmb_year, "tip_year"), (self.lbl_year, "tip_year"), (self.de_start, "tip_dates"), (self.de_end, "tip_dates"),
                     (self.chk_jan, "tip_jan"), (self.ed_cache, "tip_cache"), (self.lbl_cache, "tip_cache"), (self.ed_res, "tip_results"), (self.lbl_res, "tip_results"),
                     (self.btn_cache_def, "tip_default"), (self.btn_res_def, "tip_default"), (self.btn_plan, "tip_plan"), (self.btn_run, "tip_run"), (self.btn_stop, "tip_stop"),
                     (self.btn_env, "tip_env"), (self.g_farms, "tip_farms"), (self.cmb_farms, "tip_farms"), (self.cmb_lang, "tip_lang")):
            w.setToolTip(self._tip(k))
        self.btn_plan.setText(t("btn_plan")); self.btn_run.setText(t("btn_run")); self.btn_stop.setText(t("btn_stop"))
        self.lbl_pick.setText(t("res_pick")); self.btn_load.setText(t("res_load")); self.btn_open.setText(t("res_open")); self.btn_refresh.setText(t("res_refresh")); self.btn_report.setText(t("res_report")); self.btn_report.setToolTip(self._tip("tip_report")); self.btn_print.setText(t("res_print")); self.btn_print.setToolTip(self._tip("tip_print")); self.btn_farmmap.setText(t("res_farmmap")); self.btn_farmmap.setToolTip(self._tip("tip_farmmap")); self.btn_update_run.setText(t("btn_update_run")); self.btn_update_run.setToolTip(self._tip("tip_update_run")); self._show_stale()
        self.g_dash.setTitle(t("dash_title")); self.btn_dash.setText(t("dash_open")); self.btn_dash.setToolTip(self._tip("tip_dash_open")); self.btn_dash_load.setText(t("dash_load")); self.btn_dash_load.setToolTip(self._tip("tip_dash_load"))
        self.btn_dash_contracts.setText(t("dash_contracts")); self.btn_dash_contracts.setToolTip(self._tip("tip_dash_contracts"))
        self.btn_dash_cols.setText(t("cols_btn")); self.btn_dash_cols.setToolTip(self._tip("tip_cols"))
        self.lbl_draft.setText(t("draft_banner")); self.txt_help.setHtml(f"<div dir='{'rtl' if ar else 'ltr'}'>{t('help_text')}</div>")
        self._env_text(); self._show_summary(); self._show_base(); self._show_will()
        if self._status_fn:                    # the status and the current-action lines are re-written in the new language
            self.lbl_status.setText(self._status_fn())
        if self._now_fn:
            self.lbl_now.setText(self._now_fn())

    def _status(self, fn):
        """Shows a status text kept as a function, so a language switch can write it again in the other language."""
        self._status_fn = fn
        txt = fn() if fn else ""
        self.lbl_status.setText(txt); self.lbl_status.setVisible(bool(txt))

    def _now(self, fn):
        self._now_fn = fn
        txt = fn() if fn else ""
        self.lbl_now.setText(txt); self.lbl_now.setVisible(bool(txt))

    def _lang_changed(self):
        set_lang(self.cmb_lang.currentData()); self.retranslate()

    # ------------------------------------------------------------ settings
    def _load_settings(self):
        s = QgsSettings()
        self.ed_cache.setText(s.value("cropmonitor/cache", paths.default_cache()))
        self.ed_res.setText(s.value("cropmonitor/results", paths.default_results()))
        best = stages.newest("winter", self._today())          # the panel opens on the newest stage that has started
        if best:
            self._fill_years(); self.cmb_year.setCurrentIndex(max(self.cmb_year.findData(best[0]), 0)); self._set_stage(best[1])
        self._apply_dates()
        self.chk_jan.setChecked(False)

    def _save_settings(self):
        s = QgsSettings()
        s.setValue("cropmonitor/cache", self.ed_cache.text()); s.setValue("cropmonitor/results", self.ed_res.text())
        s.setValue("cropmonitor/start", self.de_start.date().toString("yyyy-MM-dd")); s.setValue("cropmonitor/end", self.de_end.date().toString("yyyy-MM-dd"))

    def _browse(self, edit):
        d = QFileDialog.getExistingDirectory(self, "", edit.text() or os.path.expanduser("~"))
        if d:
            edit.setText(d)

    def _today(self):
        return dt.date.today()

    def _qtoday(self):
        d = self._today()
        return QDate(d.year, d.month, d.day)

    def refresh_today(self):
        """Re-read today's date (QGIS may stay open for days or across New Year): date limits, the year list and the dates follow it. Years are never fixed, so 2027, 2028 and so on appear by themselves."""
        for de in (self.de_start, self.de_end):
            de.setDateRange(QDate(FIRST_YEAR, 1, 1), self._qtoday())
        self._fill_years()
        if not self._custom_dates:
            self._apply_dates()
        self._show_stages()

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh_today()
        QTimer.singleShot(0, self._show_saved_layer)
        if not self._offered:
            QTimer.singleShot(1500, self.offer_install)       # after the panel is on screen, so the question does not hide behind it

    def _season(self):
        return "summer" if self.cmb_season.currentData() == "summer" else "winter"

    def _stage(self):
        return next((k for k, b in self.rb_stage.items() if b.isChecked()), "final")

    def _set_stage(self, stage):
        button = self.rb_stage[stage]
        button.blockSignals(True); button.setChecked(True); button.blockSignals(False)

    def _update_hint(self):
        """One line on what the chosen stage gives, and a note when its images are not all there yet."""
        season, stage, y = self._season(), self._stage(), self.cmb_year.currentData()
        txt = t("hint_" + ("summer" if season == "summer" and stage == "final" else stage))
        if y and stage != "custom" and stages.window(season, stage, y)[1] > self._today():
            txt += "\n" + t("season_partial", d=self._qtoday().toString("yyyy-MM-dd"))
        self.lbl_season_hint.setText(txt)

    def _show_stages(self):
        """The stages of the chosen season and year; one that has not started yet says from when it can be run."""
        season, y = self._season(), self.cmb_year.currentData()
        if not y:
            return
        for k, b in self.rb_stage.items():
            offered = k in stages.ORDER[season]
            b.setVisible(offered)
            if not offered:
                continue
            key = "stage_" + ("summer" if season == "summer" and k == "final" else k)
            a = None if k == "custom" else stages.window(season, k, y)[0]
            text = t(key, y=a.year) if a else t(key)
            ok = stages.available(season, k, y, self._today())
            b.setText(text if ok else text + t("stage_later", d=a.isoformat())); b.setEnabled(ok)
        self._update_hint()

    def _show_base(self):
        """December and February are read against November of the same place: say whether that analysis is there."""
        y, stage = self.cmb_year.currentData(), self._stage()
        need = bool(y) and self._season() == "winter" and stage in stages.NEEDS_BASE and self._kind() != "layer" and bool(self.picker.names())
        self.w_base.setVisible(need)
        if not need:
            return
        first = stages.window("winter", "base", y)[0]
        found = has_run(self.ed_res.text().strip(), self.picker.names(), first)
        self.lbl_base.setText(t("base_ok") if found else t("base_missing", y=first.year))
        self.lbl_base.setStyleSheet("color:#15803D;" if found else "color:#B45309;")
        self.btn_base.setVisible(not found)

    def _show_will(self, *_):
        """What pressing Run will do, in one line, and a warning when the contracts layer lies somewhere else."""
        if not hasattr(self, "lbl_will"):
            return
        kind = self._kind()
        names = [self.cmb_layer.currentLayer().name()] if kind == "layer" and self.cmb_layer.currentLayer() else (self.picker.names() if kind != "layer" else [])
        if not names:
            self.lbl_will.setStyleSheet("color:#B45309;"); self.lbl_will.setText(t("will_no_area")); return
        fl = self.cmb_farms.currentLayer() if self.chk_contracts.isChecked() else None
        outside = False
        if fl is not None and kind != "layer":
            try:
                outside = not farms_touch_area({"kind": kind, "names": names, "farm_layer": fl})
            except Exception:                        # a broken layer is reported when the run is checked
                outside = False
        text = t("will", area=", ".join(names[:2]) + (" ..." if len(names) > 2 else ""), a=self.de_start.date().toString("yyyy-MM-dd"),
                 b=self.de_end.date().toString("yyyy-MM-dd"), c=t("will_contracts" if fl is not None else "will_no_contracts"))
        if outside:
            text += "\n" + t("will_outside")
        self.lbl_will.setStyleSheet("color:#B45309;" if outside else "color:#334155;"); self.lbl_will.setText(text)

    def _area_changed(self, *_):
        self._show_base(); self._show_will()

    def _stage_changed(self):
        if self._stage() != "custom":
            self._apply_dates()
        else:
            self._custom_dates = True
        self._update_hint(); self._show_base(); self._show_will()

    def _year_changed(self, *_):
        y = self.cmb_year.currentData()
        if y and self._stage() != "custom" and not stages.available(self._season(), self._stage(), y, self._today()):
            best = stages.newest(self._season(), self._today(), y)
            if best:
                self._set_stage(best[1])
        self._apply_dates(); self._show_stages(); self._show_base(); self._show_will()

    def _fill_years(self):
        """Harvest years with something to analyse, back to 2017. A year appears in November, when its season opens."""
        today, season = self._today(), self._season()
        cur = self.cmb_year.currentData()
        self.cmb_year.blockSignals(True); self.cmb_year.clear()
        for y in stages.years(season, today, FIRST_YEAR):
            self.cmb_year.addItem(str(y), y)
        best = stages.newest(season, today)
        self.cmb_year.setCurrentIndex(max(self.cmb_year.findData(cur if cur else (best[0] if best else None)), 0))
        self.cmb_year.blockSignals(False)

    def _apply_dates(self, *_):
        stage, y = self._stage(), self.cmb_year.currentData()
        if stage != "custom" and y:
            a, b = stages.window(self._season(), stage, y)
            end = min(b, self._today())
            self._applying = True
            try:
                self.de_start.setDate(QDate(a.year, a.month, a.day)); self.de_end.setDate(QDate(end.year, end.month, end.day))
            finally:
                self._applying = False
            self._custom_dates = False
        self._update_hint()

    def _dates_edited(self, *_):
        if not self._applying:
            self._custom_dates = True
            self._set_stage("custom")
            self._update_hint(); self._show_base()
        self._show_will()

    def _season_changed(self, *_):
        summer = self._season() == "summer"
        self._fill_years()
        best = stages.newest(self._season(), self._today(), self.cmb_year.currentData())
        self._set_stage(best[1] if best else "final")
        self._apply_dates(); self._show_stages(); self._show_base(); self._show_will()
        self.chk_jan.setChecked(summer); self.chk_jan.setEnabled(not summer)
        self.chk_jan.setText(t("use_jan_summer") if summer else t("use_jan"))

    # ------------------------------------------------------------ area
    def _kind(self):
        return next(k for k, b in self.rb.items() if b.isChecked())

    def _area_kind_changed(self, *_):
        k = self._kind()
        self.stack.setCurrentIndex(1 if k == "layer" else 0)
        if k != "layer":
            self._fill_names()
        self._area_changed()

    def _fill_names(self):
        k = self._kind() if hasattr(self, "rb") else "nahia"
        if k == "layer":
            return
        layer, field = paths.ADMIN_LAYERS[k]
        vl = QgsVectorLayer(f"{paths.ADMIN_GPKG}|layername={layer}", "x", "ogr")
        ar_field = field + "1"
        items = []
        if vl.isValid():
            idx_ar = vl.fields().indexOf(ar_field)
            for f in vl.getFeatures():
                en = f[field]
                ar = f[ar_field] if idx_ar >= 0 else None
                items.append((str(en), f"{en}  |  {ar}" if ar and str(ar) != "NULL" else str(en)))
        items.sort()
        self.picker.set_items(items); self.picker.retext()

    def _use_farm_layer(self, layer):
        """Puts the layer on the map (once) and selects it, with the contract id as the farm name."""
        same = next((x for x in QgsProject.instance().mapLayers().values() if x.source() == layer.source()), None)
        if same is None:
            layer.setName(t("farms_contracts_name"))
            QgsProject.instance().addMapLayer(layer)
        layer = same or layer
        self.cmb_farms.setLayer(layer)
        self.chk_contracts.setChecked(True)
        if layer.fields().indexOf("unit_uuid") >= 0:
            self.cmb_farm_field.setField("unit_uuid")
        return layer

    def _load_contracts(self, spec, old):
        """The contracts layer that covers the chosen area, selected in place of `old`; None when no contracts file is at hand."""
        found = find_contracts_layer(spec["results_dir"], lambda layer: farms_touch_area(dict(spec, farm_layer=layer)))
        if found is None:
            return None
        source = os.path.basename(found.source().split("|")[0])
        layer = self._use_farm_layer(found)
        self._farm_note = t("farms_switched" if old is not None else "farms_loaded", old=old.name() if old is not None else "", p=source)
        self.log.appendPlainText(self._farm_note)
        return layer

    # ------------------------------------------------------------ the linked contracts
    def _start_contracts(self):
        """Ticked when a contracts file is already saved, or as the person left it last time."""
        path = saved_link().get("path", "")
        linked = bool(path) and os.path.isfile(path)
        self.chk_contracts.setChecked(QgsSettings().value("cropmonitor/use_contracts", linked, type=bool))
        self.w_contracts.setVisible(self.chk_contracts.isChecked())
        self.chk_contracts.toggled.connect(self._contracts_toggled)
        self.show_link()

    def _contracts_toggled(self, on):
        QgsSettings().setValue("cropmonitor/use_contracts", on)
        self.w_contracts.setVisible(on)
        if on:
            self._show_saved_layer()

    def _show_saved_layer(self):
        """The saved contracts layer on the map and in the list, when nothing else is chosen."""
        if self.chk_contracts.isChecked() and self.cmb_farms.currentLayer() is None:
            layer = saved_layer()
            if layer is not None:
                self._use_farm_layer(layer)
        self.show_link()

    def show_link(self):
        """One line that says what is saved for the dashboard."""
        spec = saved_link()
        path = spec.get("path", "")
        now = self.cmb_farms.currentLayer()
        self.btn_unlink.setVisible(bool(path) and path != FROM_RUNS)
        if not path:
            text = t("link_none")
        elif path == FROM_RUNS:
            text = t("link_runs")
        elif not os.path.isfile(path):
            text = t("link_missing", p=path)
        else:
            known = spec.get("map")
            beside = os.path.isfile(mapping_file(path)) or bool(known)
            how = t("link_unmapped") if not beside else t("link_mapped", n=len(known)) if known else t("link_auto")
            text = t("link_saved", p=os.path.basename(path), how=how)
            if now is not None and os.path.normcase(os.path.normpath(now.source().split("|")[0])) != os.path.normcase(os.path.normpath(path)):
                text += "\n" + t("link_differs")
        fine = bool(path) and path != FROM_RUNS and os.path.isfile(path) and "\n" not in text     # green: saved and in use
        self.lbl_link.setStyleSheet("color:#15803D;" if fine else "color:#B45309;")
        self.lbl_link.setText(text)
        self.btn_link.setText(t("link_edit") if fine else t("link_save"))
        self._show_map(spec if fine and now is not None else None, now)
        self._show_zones()

    def _show_map(self, spec, layer):
        """Which column of the saved file means what, so a wrong choice is seen here, before any analysis."""
        self.lbl_map.setVisible(spec is not None and bool(code_root()))
        if not self.lbl_map.isVisibleTo(self.w_contracts):
            return
        rows = link_summary([f.name() for f in layer.fields()], spec)
        have = "".join(f"<tr><td>{escape(n)}&nbsp;&nbsp;</td><td><b>{escape(c)}</b></td></tr>" for n, c in rows if c)
        lack = "، ".join(n for n, c in rows if not c) if lang() == "ar" else ", ".join(n for n, c in rows if not c)
        self.lbl_map.setText(f"<table>{have}</table>" + (f"<p style='color:#B45309'>{t('link_lacks')}: {escape(lack)}</p>" if lack else ""))

    def _show_zones(self):
        zones = saved_zones()
        for kind, (label, _, drop) in self.zone_rows.items():
            spec = zones.get(kind) or {}
            found = bool(spec) and os.path.isfile(spec.get("path", ""))
            text = t("zone_" + kind) + ": " + (t("zone_saved", p=os.path.basename(spec["path"]), c=spec.get("name", ""))
                                               if found else t("link_missing", p=spec["path"]) if spec else t("zone_none"))
            label.setText(text)
            label.setStyleSheet("color:#15803D;" if found else "color:#B45309;" if spec else "color:gray;")
            drop.setVisible(bool(spec))

    def _link_if_new(self):
        """Choosing a layer that is not the saved one opens the column mapping at once."""
        layer = self.cmb_farms.currentLayer()
        if layer is None or not self.chk_contracts.isChecked() or not code_root():
            return
        spec = saved_link()
        parts = QgsProviderRegistry.instance().decodeUri("ogr", layer.source()) if layer.providerType() == "ogr" else {}
        same = parts.get("path") and spec.get("path") and spec.get("path") != FROM_RUNS and \
            os.path.normcase(os.path.normpath(parts["path"])) == os.path.normcase(os.path.normpath(spec["path"]))
        if not same:
            self.save_contracts()

    def save_contracts(self):
        layer = self.cmb_farms.currentLayer()
        if layer is None:
            QMessageBox.information(self, t("title"), t("link_pick_first"))
        elif not code_root():
            QMessageBox.warning(self, t("title"), t("dash_missing"))
        else:
            self.dashboard.save_link(layer)

    def forget_contracts(self):
        if self.dashboard.forget_link():
            self.cmb_farms.setLayer(None)
            self.chk_contracts.setChecked(False)

    def add_farm_file(self):
        fn, _ = QFileDialog.getOpenFileName(self, "", os.path.expanduser("~"), "Vector (*.gpkg *.shp *.geojson *.json *.kml);;All (*.*)")
        if not fn:
            return
        contracts = next(contract_layers(fn, contracts_spec()), None)          # a contracts file holds several layers: take the right one
        if contracts is not None:
            QgsSettings().setValue("cropmonitor/contracts_dir", os.path.dirname(fn))
            self._use_farm_layer(contracts)
            QTimer.singleShot(0, self._link_if_new)
            return
        vl = QgsVectorLayer(fn, os.path.splitext(os.path.basename(fn))[0], "ogr")
        if not vl.isValid() or vl.geometryType() != 2:
            QMessageBox.warning(self, t("title"), t("farms_bad")); return
        QgsProject.instance().addMapLayer(vl)
        self.cmb_farms.setLayer(vl)
        QTimer.singleShot(0, self._link_if_new)

    # ------------------------------------------------------------ environment
    def refresh_env(self):
        """Looks at the installed components. Only called at start and after an install; a language switch uses _env_text()."""
        if Qgis.QGIS_VERSION_INT < MIN_QGIS:
            self._env_old = True; self.btn_env.setEnabled(False); self.env_ok = False
        else:
            self._env_old = False
            self._env_v = env_manager.installed_version()
            b = env_manager.bundled_version()
            self._env_stale = bool(self._env_v and b and self._env_v != b)       # the plugin was updated but the installed tool package is older
            self._env_b = b
            self.env_ok = bool(self._env_v) and not self._env_stale
            self.btn_env.setEnabled(True)
        self._env_text()

    def _env_text(self):
        if not hasattr(self, "env_ok"):
            return
        if self._env_old:
            self.lbl_env.setText(t("env_old_qgis", v=Qgis.QGIS_VERSION)); self.lbl_env.show(); self.btn_env.hide(); return
        stale = getattr(self, "_env_stale", False)
        self.lbl_env.setText(t("env_stale", v=self._env_v, b=self._env_b) if stale else (t("env_ok", v=self._env_v) if self._env_v else t("env_missing")))
        self.lbl_env.setStyleSheet("color:gray;" if (self._env_v and not stale) else "color:#B91C1C;font-weight:bold;")
        self.btn_env.setText(t("env_update") if stale else (t("env_repair") if self._env_v else t("env_install")))
        self.act_env.setText(self.btn_env.text())
        needed = stale or not self._env_v
        self.btn_env.setVisible(needed); self.lbl_env.setVisible(needed)
        self.btn_maint.setToolTip(self.lbl_env.text())

    def install(self):
        self.log.appendPlainText(t("env_installing"))
        self.btn_env.setEnabled(False); self.bar.setRange(0, 100); self.bar.setValue(0); self._status(lambda: t("env_installing"))
        self.lbl_stall.setVisible(False); self.btn_inst_cancel.setVisible(True); self.btn_inst_cancel.setEnabled(True)
        self.installer = env_manager.Installer(self)
        self.installer.log.connect(self.log.appendPlainText)
        self.installer.finished.connect(self._installed)
        self.installer.progress.connect(self._inst_progress)
        self.installer.stalled.connect(self._inst_stalled)
        self.installer.failed_hint.connect(lambda key: self.log.appendPlainText(t(key)))
        try:
            self.installer.start()
        except Exception as e:                         # never leave the bar spinning with no word: say what happened and let the user try again
            self.log.appendPlainText(f"{type(e).__name__}: {e}")
            self._installed(False)

    def _show_stage(self, stage, detail):
        self._inst_stage = (stage, detail)
        self.lbl_inst.setText(t("inst_s_" + stage, d=detail) if ("inst_s_" + stage) in TEXT else stage)
        self.lbl_inst.setVisible(True)

    def _inst_progress(self, pct, stage, detail):
        self.bar.setValue(pct)
        self._show_stage(stage, detail)

    def _inst_stalled(self, secs):
        if secs <= 0:
            self.lbl_stall.setVisible(False)
        else:
            self.lbl_stall.setText(t("inst_stalled", m=max(secs // 60, 1))); self.lbl_stall.setVisible(True)

    def _cancel_install(self):
        inst = getattr(self, "installer", None)
        if inst is not None:
            self.btn_inst_cancel.setEnabled(False)
            inst.cancel()

    def _installed(self, ok):
        cancelled = bool(getattr(getattr(self, "installer", None), "was_cancelled", False))
        self.bar.setRange(0, 100); self.bar.setValue(100 if ok else 0)
        self._status(lambda: t("env_done") if ok else (t("env_cancelled") if cancelled else t("env_failed")))
        self.lbl_inst.setVisible(False); self.lbl_stall.setVisible(False); self.btn_inst_cancel.setVisible(False)
        self.refresh_env()

    # ------------------------------------------------------------ ask before the download, and "check this computer"
    def offer_install(self):
        """Once per QGIS session, when the components are missing or older than the plugin: say what will be downloaded and ask. Never installs by itself."""
        if self._offered or getattr(self, "_env_old", False) or getattr(self, "env_ok", True) or os.environ.get("CROPMONITOR_NO_PROMPT"):
            return
        self._offered = True
        problems = env_manager.preflight()
        box = QMessageBox(self); box.setWindowTitle(t("offer_title")); box.setIcon(QMessageBox.Icon.Information)
        if problems:
            box.setText(t("offer_blocked") + "\n\n" + "\n".join(t(k, **kw) for k, kw in problems))
            box.setStandardButtons(QMessageBox.StandardButton.Ok); box.exec()
            return
        if getattr(self, "_env_stale", False):
            box.setText(t("offer_update", v=self._env_v, b=self._env_b))
        else:
            box.setText(t("offer_text", p=paths.app_dir()))
        yes = box.addButton(t("offer_yes"), QMessageBox.ButtonRole.AcceptRole); box.addButton(t("offer_later"), QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is yes:
            self.install()

    def diagnose(self):
        """Opens a window with the check of this computer; the checks run in a thread and the result can be copied."""
        dlg = QDialog(self); dlg.setWindowTitle(t("diag_title")); dlg.resize(560, 420)
        lay = QVBoxLayout(dlg)
        box = QPlainTextEdit(); box.setReadOnly(True); box.setPlainText(t("diag_wait")); lay.addWidget(box)
        note = QLabel(""); note.setWordWrap(True); lay.addWidget(note)
        row = QHBoxLayout(); b_copy = QPushButton(t("diag_copy")); b_copy.setEnabled(False); b_close = QPushButton(t("diag_close"))
        row.addWidget(b_copy); row.addStretch(1); row.addWidget(b_close); lay.addLayout(row)
        b_close.clicked.connect(dlg.accept)
        self._diag_text = ""
        self._diag_box, self._diag_copy, self._diag_note = box, b_copy, note
        b_copy.clicked.connect(self._diag_do_copy)
        self._diag = env_manager.Diagnostics(self)
        self._diag.done.connect(self._diag_done)           # a bound method of a widget: the result comes back on the main thread
        self._diag.start()
        dlg.exec()

    def _diag_done(self, rows, text):
        mark = {"ok": "[OK]  ", "warn": "[!]   ", "fail": "[FAIL]", "info": "[ ]   "}
        self._diag_text = text
        try:
            self._diag_box.setPlainText("\n".join(f"{mark[st]} {t(key)}: {detail}" for st, key, detail in rows))
            self._diag_copy.setEnabled(True)
        except RuntimeError:
            pass                                           # the window was closed before the check ended

    def _diag_do_copy(self):
        QGuiApplication.clipboard().setText(self._diag_text)
        where = os.path.join(tempfile.gettempdir(), "CropMonitor_check.txt")          # a second way out if the clipboard does not work on this computer
        try:
            with open(where, "w", encoding="utf-8") as f:
                f.write(self._diag_text)
        except OSError:
            where = "-"
        self._diag_note.setText(t("diag_copied", p=where))

    # ------------------------------------------------------------ run
    def _spec(self):
        k = self._kind()
        self.refresh_today()
        if self.de_end.date() <= self.de_start.date():
            raise ValueError(t("bad_dates"))
        summer = self.cmb_season.currentData() == "summer"
        spec = {"season": "summer" if summer else "winter", "quick": self.chk_quick.isChecked(), "truecolor": self.chk_tc.isChecked(), "extra_groups": [g for g, c in self.chk_x.items() if c.isChecked()], "offline": self.chk_offline.isChecked(), "smart": self.cmb_smart.currentData(), "kind": k, "start": self.de_start.date().toString("yyyy-MM-dd"), "end": self.de_end.date().toString("yyyy-MM-dd"), "jan": summer or (self.chk_jan.isChecked() and self._stage() in ("final", "custom")),
                "cache_dir": self.ed_cache.text().strip(), "results_dir": self.ed_res.text().strip()}
        if k == "layer":
            lyr = self.cmb_layer.currentLayer()
            if lyr is None:
                raise ValueError(t("no_layer"))
            spec.update(layer=lyr, name_field=self.cmb_field.currentField(), selected_only=self.chk_sel.isChecked())
        else:
            names = self.picker.names()
            if not names:
                raise ValueError(t("need_area"))
            spec["names"] = names
        use = self.chk_contracts.isChecked()
        if use:
            self._show_saved_layer()
        fl = self.cmb_farms.currentLayer() if use else None
        self._farm_note = ""
        wrong = fl is not None and not farms_touch_area(dict(spec, farm_layer=fl))
        if wrong or (fl is None and spec["smart"] == "farms"):          # a wrong or missing farm layer: take the contracts file ourselves
            fl = self._load_contracts(spec, fl) or fl
        if fl is not None:
            spec.update(farm_layer=fl, farm_field=self.cmb_farm_field.currentField())
            if not farms_touch_area(spec):
                raise ValueError(t("farms_outside", name=fl.name()))
        elif spec["smart"] == "farms":
            raise ValueError(t("farms_only_needs_layer"))
        elif use:
            raise ValueError(t("link_ticked_empty"))
        os.makedirs(spec["cache_dir"], exist_ok=True); os.makedirs(spec["results_dir"], exist_ok=True)
        self._last_spec = spec
        return spec

    def _ready(self):
        if not self.env_ok:
            QMessageBox.information(self, t("title"), t("need_env")); return None
        try:
            spec = self._spec()
            self._save_settings()
            return build_config(spec)
        except Exception as e:
            QMessageBox.warning(self, t("title"), str(e)); return None

    def _open_viewer(self, url):
        from qgis.PyQt.QtCore import QUrl
        from qgis.PyQt.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl(url))

    def check_availability(self):
        """Ask the online Sentinel-2 catalogue what exists for this area and these dates (no imagery is downloaded)."""
        cfg = self._ready()
        if not cfg:
            return
        self._status(lambda: t("avail_wait")); self._now(None)
        self.job = Job(self); self.job.start(["availability", "--config", cfg], json_lines=False)
        self.job.done.connect(lambda code, j=self.job: self._avail_done(code, j))

    def _avail_done(self, code, job):
        try:
            r = json.loads(job.stdout)
        except ValueError:
            m = job.stderr_tail[-1] if job.stderr_tail else job.stdout[-200:]
            self._status(lambda: t("avail_error", m=m)); return
        self._status(lambda: self._avail_text(r))

    def _avail_text(self, r):
        L = []
        for w in r["windows"]:
            if not w["n_images"]:
                L.append(t("avail_none", a=w["start"], b=w["end"])); continue
            L.append(t("avail_text", a=w["start"], b=w["end"], d=w["n_days"], i=w["n_images"], c=w["n_clear_days"], last=w["last"], cl=w["min_cloud"]))
            if w["requested_end"] > w["end"]:
                L.append(t("avail_future", d=r["today"]))
        L.append(t("avail_note"))
        return "\n".join(L)

    def check_plan(self):
        cfg = self._ready()
        if not cfg:
            return
        self.log.clear(); self._farm_note and self.log.appendPlainText(self._farm_note); self._status(lambda: "..."); self._now(None)
        self.job = Job(self); self.job.start(["plan", "--config", cfg, "--json"], json_lines=False)
        self.job.done.connect(lambda code, j=self.job: self._plan_done(code, j))

    def _plan_done(self, code, job):
        try:
            p = json.loads(job.stdout)
        except ValueError:
            m = job.stderr_tail[-1] if job.stderr_tail else job.stdout[-200:]
            self._status(lambda: t("error", m=self._friendly(m))); return
        self._status(lambda: self._plan_text(p))

    @staticmethod
    def _friendly(msg: str) -> str:
        """The tool writes its errors in English; the ones a user can act on are shown in the panel language."""
        for needle, key in (("Nothing for this area", "err_offline_empty"), ("not downloaded yet", "err_not_downloaded"), ("download incomplete", "err_download_incomplete")):
            if needle in msg:
                return t(key)
        return msg

    def _plan_text(self, p):
        cached = sum(w["cached"] for w in p["windows"]); n = p["n_blocks"] * len(p["windows"])
        if p.get("offline"):         # nothing is downloaded: report how much of the area is available
            have, sk = p["n_blocks"], p.get("n_skipped", 0)
            tot = have + sk
            if not sk:
                return t("plan_offline_all", n=tot, m=max(2, have))
            return t("plan_offline", have=have, n=tot, skipped=sk) + "\n" + ", ".join(p["skipped"])
        L = [t("plan_text", ha=f"{p['aoi_area_ha']:,.0f}", n=p["n_blocks"], cached=cached, missing=p["n_missing"])]
        if p["n_missing"] or p.get("n_extra_missing"):
            e = p["estimate"]
            gb = f" ({e['mb'][0] / 1000:.1f} - {e['mb'][1] / 1000:.1f} GB)" if e["mb"][1] >= 1000 else ""
            L.append(t("plan_est" if p["n_missing"] else "plan_est_x", i1=e["images"][0], i2=e["images"][1], m1=f"{e['mb'][0]:,}", m2=f"{e['mb'][1]:,}", gb=gb, min=e["minutes"]))
        else:
            L.append(t("plan_nothing", m=max(2, p["n_blocks"])))
        sm = p.get("smart")
        if sm and sm.get("farms_only"):
            L.append(t("plan_farms_only", kept=sm["n_blocks"] - sm["n_skipped"], n=sm["n_blocks"]))
            sm = None
        if sm:
            L.append(t("plan_smart", prot=sm["n_protected"], kept=sm["n_scan_kept"], skipped=sm["n_skipped"], verb=t("plan_smart_skipped" if sm["mode"] == "on" else "plan_smart_would"),
                       toscan=sm["n_to_scan"], min=max(1, round(sm["n_to_scan"] * 0.25))))
            for x in sm["skipped"]:
                L.append(t("plan_smart_item", block=x["block"], why=t("why_" + x["reason"])))
        if p.get("n_truecolor_missing"):
            L.append(t("plan_tc", n=p["n_truecolor_missing"]))
        if p.get("n_extra_missing"):
            L.append(t("plan_extra", n=p["n_extra_missing"], names=", ".join(p.get("extra_indices", []))))
        return "\n".join(L)

    # ------------------------------------------------------------ check, then run
    def run(self):
        """One click: check the images, blocks and disk first; start at once when nothing is wrong."""
        cfg = self._ready()
        if not cfg:
            return
        self._stopped = False
        self.log.clear(); self._farm_note and self.log.appendPlainText(self._farm_note)
        self.bar.setRange(0, 0); self._status(lambda: t("pf_wait")); self._now(None)
        self.btn_run.setEnabled(False); self.btn_plan.setEnabled(False); self.btn_stop.setEnabled(True)
        spec = dict(self._last_spec)
        if spec.get("offline"):
            return self._check_blocks(cfg, spec, None)
        self.job = Job(self); self.job.start(["availability", "--config", cfg], json_lines=False)
        self.job.done.connect(lambda code, j=self.job: self._check_blocks(cfg, spec, j))

    def _check_blocks(self, cfg, spec, asked):
        if self._stopped:
            return self._check_over()
        try:
            found = json.loads(asked.stdout) if asked is not None else None
        except ValueError:
            found = None
        self.job = Job(self); self.job.start(["plan", "--config", cfg, "--json"], json_lines=False)
        self.job.done.connect(lambda code, j=self.job: self._checked(cfg, spec, found, j))

    def _check_over(self):
        self.btn_run.setEnabled(True); self.btn_plan.setEnabled(True); self.btn_stop.setEnabled(False)
        self.bar.setRange(0, 1); self.bar.setValue(0)

    def _checked(self, cfg, spec, found, job):
        if self._stopped:
            return self._check_over()
        try:
            plan = json.loads(job.stdout)
        except ValueError:
            m = job.stderr_tail[-1] if job.stderr_tail else job.stdout[-200:]
            self._check_over(); self._status(lambda: t("error", m=self._friendly(m))); return
        issues = self._issues(spec, plan, found)
        self.log.appendPlainText(self._issue_text(issues))
        if any(level != "note" for level, _, _ in issues):
            answer = self._ask_run(spec, issues)
            if answer == "fix":
                self._check_over()
                self.cmb_smart.setCurrentIndex(self.cmb_smart.findData("farms"))
                return self.run()
            if answer != "go":
                self._check_over(); self._status(lambda: self._issue_text(issues)); return
        self._start_run(cfg)

    def _issues(self, spec, plan, found):
        about = {"smart": spec.get("smart"), "has_farms": spec.get("farm_layer") is not None}
        return preflight.checks(about, plan, found, preflight.free_mb(spec["cache_dir"]))

    @staticmethod
    def _issue_text(issues):
        if not any(level != "note" for level, _, _ in issues):
            lines = [t("pf_ok")]
        else:
            lines = [t("pf_block_head" if any(level == "block" for level, _, _ in issues) else "pf_warn_head")]
        mark = {"block": "✗", "warn": "⚠", "note": "•"}
        lines += [f"{mark[level]} {t(key, **values)}" for level, key, values in sorted(issues, key=lambda i: list(mark).index(i[0]))]
        return "\n".join(lines)

    def _ask_run(self, spec, issues):
        """'go', 'fix' (switch to the farm blocks only) or None. A blocking problem leaves only Cancel and a fix."""
        blocked = any(level == "block" for level, _, _ in issues)
        box = QMessageBox(QMessageBox.Icon.Critical if blocked else QMessageBox.Icon.Warning, t("pf_title"), self._issue_text(issues), parent=self)
        box.setLayoutDirection(Qt.LayoutDirection.RightToLeft if lang() == "ar" else Qt.LayoutDirection.LeftToRight)
        buttons = {}
        if any(key == "pf_scan_farms" for _, key, _ in issues):
            buttons[box.addButton(t("pf_fix_farms"), QMessageBox.ButtonRole.AcceptRole)] = "fix"
        if not blocked:
            buttons[box.addButton(t("pf_go"), QMessageBox.ButtonRole.AcceptRole)] = "go"
        box.addButton(t("pf_cancel"), QMessageBox.ButtonRole.RejectRole)
        box.exec()
        return buttons.get(box.clickedButton())

    def _start_run(self, cfg):
        self.cfg_path = cfg
        self.n_total = 1; self.n_done = 0
        self.bar.setRange(0, 0); self._status(lambda: t("running")); self._now(None); self._stopped = False
        self.btn_run.setEnabled(False); self.btn_plan.setEnabled(False); self.btn_stop.setEnabled(True)
        self.job = Job(self)
        self.job.progress.connect(self._event); self.job.log.connect(self.log.appendPlainText); self.job.done.connect(self._finished)
        self.job.start(["run", "--config", cfg, "--json-lines", "--lang", lang()])
        self._last_error = None; self._finished_dir = None; self._smart_preview = None

    def stop(self):
        if self.job:
            self._stopped = True; self.job.stop(); self._status(lambda: t("stopped")); self._now(None)

    def _event(self, e):
        ev = e.get("event")
        if ev == "plan":
            self.n_total = max(1, e["n_missing"]) + e.get("n_truecolor_missing", 0) + e.get("n_extra_missing", 0) + 10
            self.bar.setRange(0, self.n_total)
            self._status(lambda: self._plan_text(e))
            self.log.appendPlainText(self._plan_text(e))
        elif ev == "prescan_start":
            self.n_total = max(1, int(e["n"])); self.n_done = 0; self.bar.setRange(0, self.n_total)
            self.log.appendPlainText(f"pre-scan of {e['n']} block(s), about {e['minutes']} minutes (small reads, no full download)")
        elif ev == "prescan_block":
            self.n_done += 1; self.bar.setValue(min(self.n_done, self.n_total))
            self._now(lambda: t("now_prescan", n=e.get("n"), of=e.get("of")))
            self.log.appendPlainText(f"[pre-scan {e.get('n')}/{e.get('of')}] {e.get('block')}: " + (f"error, the block is kept ({e.get('error')})" if e.get("error") else f"{e.get('status')}, compact green cells {e.get('c22')}"))
        elif ev == "smart":
            self.log.appendPlainText(f"smart skipping: {e.get('n_skipped')} skipped, {e.get('n_protected')} protected, {e.get('n_scan_kept')} kept by the scan")
        elif ev == "smart_preview":
            self._smart_preview = e
        elif ev == "block_start":
            self._now(lambda: t("now_block", n=e.get("n"), of=e.get("of")))
        elif ev == "block_done":
            self.n_done += 1; self.bar.setValue(self.n_done)
            self.log.appendPlainText(f"[{e.get('n')}/{e.get('of')}] {e.get('block')} done")
        elif ev in ("extras_start", "extras_done"):
            if ev == "extras_done":
                self.n_done += 1; self.bar.setValue(min(self.n_done, self.n_total))
                self.log.appendPlainText(f"[extra indices {e.get('n')}/{e.get('of')}] {e.get('block')} {'ok' if e.get('ok') else 'not built'}")
            else:
                self._now(lambda: t("now_extra", n=e.get("n"), of=e.get("of")))
        elif ev == "truecolor_done":
            self.n_done += 1; self.bar.setValue(min(self.n_done, self.n_total))
            self._now(lambda: t("now_tc", n=e.get("n"), of=e.get("of")))
            self.log.appendPlainText(f"[true colour {e.get('n')}/{e.get('of')}] {e.get('block')} {'ok' if e.get('ok') else 'not built'}")
        elif ev == "log":
            self.log.appendPlainText(str(e.get("message", "")))
        elif ev == "block_failed":
            self.log.appendPlainText(f"block {e.get('block')} failed: {e.get('error')}")
        elif ev == "analysis":
            msg = e.get("msg", "")
            self.log.appendPlainText(f"[{e.get('stage')}] {msg}")
            if msg == "start":
                self._now(lambda: t("now_stage", stage=e.get("stage")))
            if msg == "start" or msg.startswith("unchanged"):
                self.n_done += 1; self.bar.setValue(min(self.n_done, self.n_total))
        elif ev == "report":
            self.log.appendPlainText("report: " + str(e.get("path", "")))
        elif ev == "error":
            self._last_error = e.get("message")
        elif ev == "finished":
            self._finished_dir = e.get("results")

    def _finished(self, code):
        self.btn_run.setEnabled(True); self.btn_plan.setEnabled(True); self.btn_stop.setEnabled(False)
        if code == 0 and self._finished_dir:
            self.bar.setRange(0, 1); self.bar.setValue(1)
            seen = preflight.coverage(self._finished_dir)
            self._status(lambda: t("finished") + ("\n" + results.coverage_text(seen) if seen else "")); self._now(None)
            if seen:
                self.log.appendPlainText(results.coverage_text(seen))
            self.refresh_runs(select=os.path.basename(self._finished_dir))
            self.load_selected(); self.tabs.setCurrentIndex(1)
        elif code == 0 and getattr(self, "_smart_preview", None):          # 'show only': the list is the result, nothing else was made
            e = self._smart_preview
            self.bar.setRange(0, 1); self.bar.setValue(1); self._now(None)
            msg = t("smart_preview_done", skipped=e.get("n_skipped"), n=e.get("n_blocks"), prot=e.get("n_protected"), kept=e.get("n_scan_kept"))
            self._status(lambda: msg)
            results.load_decisions(e.get("layer", ""), self.iface)
        else:
            self.bar.setRange(0, 1); self.bar.setValue(0)
            self._now(None)
            if self._last_error:
                err = self._last_error
                self._status(lambda: t("error", m=self._friendly(err)))
            elif not self._stopped:
                err = self.job.stderr_tail[-1] if self.job.stderr_tail else str(code)
                self._status(lambda: t("error", m=err))

    # ------------------------------------------------------------ results
    def refresh_runs(self, select=None):
        if not hasattr(self, "cmb_runs"):
            return
        cur = select or self.cmb_runs.currentData()
        self.cmb_runs.blockSignals(True); self.cmb_runs.clear()
        for name, path in results.list_runs(self.ed_res.text().strip()):
            self.cmb_runs.addItem(name, path)
        i = self.cmb_runs.findData(next((p for n, p in results.list_runs(self.ed_res.text().strip()) if n == cur), cur))
        if i >= 0:
            self.cmb_runs.setCurrentIndex(i)
        self.cmb_runs.blockSignals(False)
        self._show_summary()

    def _show_summary(self, *_):
        p = self.cmb_runs.currentData()
        self.txt.setHtml(results.summary_html(p) if p else f"<p>{t('res_none')}</p>")
        self._show_stale()

    def _show_stale(self):
        """A run made by an older version can be brought up to date from the cache (no download): show the note and the button only then."""
        if not hasattr(self, "lbl_stale"):
            return
        p = self.cmb_runs.currentData() if hasattr(self, "cmb_runs") else None
        st, ver = results.run_status(p) if p else ("none", None)
        stale = st in ("old", "unknown")
        self.lbl_stale.setVisible(stale); self.btn_update_run.setVisible(stale)
        if stale:
            self.lbl_stale.setText(t("res_stale", v=ver or t("res_unknown_ver")))

    # ------------------------------------------------------------ update an older run from the cache
    def update_run(self):
        p = self.cmb_runs.currentData()
        if not p:
            return
        if not getattr(self, "env_ok", False):
            QMessageBox.information(self, t("title"), t("merge_need_env")); return
        cfgp = os.path.join(p, "config.json")
        if not os.path.exists(cfgp):
            QMessageBox.warning(self, t("title"), t("upd_no_cfg")); return
        if QMessageBox.question(self, t("title"), t("upd_confirm")) != QMessageBox.StandardButton.Yes:
            return
        args = ["update", "--config", cfgp, "--json-lines", "--lang", lang(), "--cache", self.ed_cache.text().strip(), "--boundary", os.path.join(paths.DATA_DIR, "anbar_admin.gpkg")]
        self._upd = {"dir": p, "error": None, "archived": None}
        self.btn_update_run.setEnabled(False); self.bar.setRange(0, 0); self._status(lambda: t("upd_running"))
        self.log.appendPlainText("> " + " ".join(args))
        self.job = Job(self)
        self.job.progress.connect(self._upd_event); self.job.log.connect(self.log.appendPlainText); self.job.done.connect(self._upd_done)
        self.job.start(args)

    def _upd_event(self, e):
        ev = e.get("event")
        if ev == "error":
            self._upd["error"] = e.get("message")
        elif ev == "log":
            self.log.appendPlainText(str(e.get("message", "")))
            if "copied to" in str(e.get("message", "")):
                self._upd["archived"] = str(e["message"]).split("copied to", 1)[1].strip()
        elif ev == "analysis":
            self.log.appendPlainText(f"[{e.get('stage')}] {e.get('msg', '')}")
        elif ev == "report":
            self.log.appendPlainText("report: " + str(e.get("path", "")))

    def _upd_done(self, code):
        self.btn_update_run.setEnabled(True); self.bar.setRange(0, 1); self.bar.setValue(1 if code == 0 else 0)
        if code != 0:
            self._status(lambda: t("upd_failed_status"))
            QMessageBox.warning(self, t("title"), t("upd_failed", m=self._upd.get("error") or "\n".join(self.job.stderr_tail[-3:]))); return
        self._status(lambda: t("upd_done"))
        self.refresh_runs(select=os.path.basename(self._upd["dir"]))
        QMessageBox.information(self, t("title"), t("upd_done_msg", p=self._upd.get("archived") or ""))

    def load_selected(self):
        p = self.cmb_runs.currentData()
        if p:
            results.load_run(p, self.iface)

    def print_map(self):
        """A4 PDF map of the selected run: the area, crop classes, legend, scale, north arrow and the figures."""
        p = self.cmb_runs.currentData()
        if not p:
            return
        from . import printmap
        default = os.path.join(p, "map_" + os.path.basename(p) + ".pdf")
        f, _ = QFileDialog.getSaveFileName(self, t("res_print"), default, "PDF (*.pdf)")
        if not f:
            return
        try:
            why = printmap.print_map(p, f)
        except Exception as e:
            why = str(e)
        if why is None:
            self._status(lambda: t("print_saved", p=f)); QDesktopServices.openUrl(QUrl.fromLocalFile(f))
        else:
            QMessageBox.warning(self, t("title"), t("print_no_crops") if why == "no_crops" else t("print_failed", m=why))

    # ------------------------------------------------------------ cache sharing
    def merge_cache(self):
        """Adds the cache folder of another person to ours: asks which folder and what to copy, counts first, copies after a yes."""
        if not getattr(self, "env_ok", False):
            QMessageBox.information(self, t("title"), t("merge_need_env")); return
        dst = self.ed_cache.text().strip()
        if not dst:
            return
        src = QFileDialog.getExistingDirectory(self, t("merge_pick"), os.path.expanduser("~"))
        if not src:
            return
        if os.path.normcase(os.path.abspath(src)) == os.path.normcase(os.path.abspath(dst)) or not os.path.exists(os.path.join(src, "manifest.json")):
            QMessageBox.warning(self, t("title"), t("merge_bad_src")); return
        box = QMessageBox(self); box.setWindowTitle(t("title")); box.setText(t("merge_which"))
        b_comp = box.addButton(t("merge_comp"), QMessageBox.ButtonRole.AcceptRole); b_all = box.addButton(t("merge_all"), QMessageBox.ButtonRole.AcceptRole); box.addButton(t("cancel"), QMessageBox.ButtonRole.RejectRole)
        box.exec_() if hasattr(box, "exec_") else box.exec()
        if box.clickedButton() not in (b_comp, b_all):
            return
        self._merge = {"src": src, "dst": dst, "scenes": box.clickedButton() is b_all}
        self._merge_run(dry=True)

    def _merge_run(self, dry):
        m = self._merge
        args = ["cache-merge", "--cache", m["dst"], "--from", m["src"]] + ([] if m["scenes"] else ["--no-scenes"]) + (["--dry-run"] if dry else [])
        self.btn_merge.setEnabled(False)
        self.log.appendPlainText("> " + " ".join(args))
        self.job = Job(self)
        self.job.log.connect(self.log.appendPlainText)
        self.job.done.connect(lambda code, d=dry: self._merge_done(code, d))
        self.job.start(args, json_lines=False)

    def _merge_done(self, code, dry):
        self.btn_merge.setEnabled(True)
        out = (self.job.stdout or "").strip().splitlines()
        line = out[-1] if out else ""
        if code != 0:
            QMessageBox.warning(self, t("title"), t("merge_failed", m=line or "\n".join(self.job.stderr_tail[-3:]))); return
        if dry:
            if QMessageBox.question(self, t("title"), t("merge_confirm", m=line)) == QMessageBox.StandardButton.Yes:
                self._merge_run(dry=False)
        else:
            self._status(lambda: t("merge_done")); self.refresh_env()
            QMessageBox.information(self, t("title"), t("merge_done_msg", m=line))

    def print_farms(self):
        """A4 PDF of the farms: the ones selected in the attribute table of the run's farms layer, or else the ones in the current QGIS map view
        (at most 10 farms, and the map is never farther out than 1:14,555): NDVI map, farm numbers, table."""
        p = self.cmb_runs.currentData()
        if not p:
            return
        from . import printmap
        cv = self.iface.mapCanvas()
        try:
            rows = printmap.farms_selected(p)
            from_sel = rows is not None
            if not from_sel:
                if cv.scale() > printmap.MAX_SCALE:                       # zoomed out too far: ask to zoom in before anything else
                    QMessageBox.information(self, t("title"), t("farmmap_far", s=int(round(cv.scale(), -1)), m=printmap.MAX_SCALE)); return
                rows = printmap.farms_in_view(p, cv.extent(), cv.mapSettings().destinationCrs())
        except Exception as e:
            QMessageBox.warning(self, t("title"), t("print_failed", m=str(e))); return
        if rows is None:
            QMessageBox.information(self, t("title"), t("farmmap_no_farms")); return
        if not rows:
            QMessageBox.information(self, t("title"), t("farmmap_none")); return
        if len(rows) > printmap.MAX_FARMS:
            QMessageBox.information(self, t("title"), t("farmmap_many_sel" if from_sel else "farmmap_many", n=len(rows), m=printmap.MAX_FARMS)); return
        default = os.path.join(p, "farms_map_" + os.path.basename(p) + ".pdf")
        f, _ = QFileDialog.getSaveFileName(self, t("res_farmmap"), default, "PDF (*.pdf)")
        if not f:
            return
        try:
            why = printmap.print_farms(p, f, rows)
        except Exception as e:
            why = str(e)
        if why is None:
            self._status(lambda: t("print_saved", p=f)); QDesktopServices.openUrl(QUrl.fromLocalFile(f))
        elif str(why).startswith("too_far:"):
            QMessageBox.information(self, t("title"), t("farmmap_far_sel", s=str(why).split(":")[1], m=printmap.MAX_SCALE))
        else:
            QMessageBox.warning(self, t("title"), t("print_no_crops") if why == "no_crops" else t("print_failed", m=why))

    def open_report(self):
        """The HTML report of the selected run (made at the end of every run from 0.2.6). Older runs have none."""
        p = self.cmb_runs.currentData()
        f = os.path.join(p, "report.html") if p else ""
        if os.path.exists(f):
            QDesktopServices.openUrl(QUrl.fromLocalFile(f))
        else:
            QMessageBox.information(self, t("title"), t("res_no_report"))

    def open_folder(self):
        p = self.cmb_runs.currentData() or self.ed_res.text().strip()
        if p and os.path.isdir(p):
            QDesktopServices.openUrl(QUrl.fromLocalFile(p))
