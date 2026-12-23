"""Builds the run configuration and runs the tool in the private environment, in the background."""
import json
import os
import re

from qgis.core import QgsCoordinateTransform, QgsFeatureRequest, QgsGeometry, QgsProject, QgsVectorFileWriter, QgsVectorLayer
from qgis.PyQt.QtCore import QObject, QProcess, pyqtSignal

from . import paths
from .env_manager import clean_env, hide_console


def safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", s).strip("_")[:40] or "area"


# Extra indices the user can add, by group (a copy of cropmonitor.s2.EXTRA_GROUPS: the plugin cannot import the engine; a test checks the two agree)
EXTRA_GROUPS = {"water": ("ndwi", "mndwi", "ndmi"), "chloro": ("ndre",), "soil": ("bsi",), "evi": ("evi",)}


def extra_names(groups) -> list:
    return sorted({n for g in groups or () for n in EXTRA_GROUPS[g]})


def farms_touch_area(spec: dict) -> bool:
    """False only when no polygon of the farm layer touches the chosen area, which means the wrong layer was chosen (another district)."""
    if spec["kind"] == "layer":
        area = spec["layer"]
        feats = area.selectedFeatures() if spec.get("selected_only") else area.getFeatures()
    else:
        layer, field = paths.ADMIN_LAYERS[spec["kind"]]
        area = QgsVectorLayer(f"{paths.ADMIN_GPKG}|layername={layer}", "area", "ogr")
        feats = [f for f in area.getFeatures() if str(f[field]) in spec["names"]]
    geom = QgsGeometry.unaryUnion([f.geometry() for f in feats])
    farms = spec["farm_layer"]
    if geom.isEmpty() or not area.crs().isValid() or not farms.crs().isValid():
        return True                                   # cannot tell: do not stand in the way
    geom.transform(QgsCoordinateTransform(area.crs(), farms.crs(), QgsProject.instance()))
    engine = QgsGeometry.createGeometryEngine(geom.constGet())
    engine.prepareGeometry()
    request = QgsFeatureRequest().setFilterRect(geom.boundingBox()).setNoAttributes()
    return any(f.hasGeometry() and engine.intersects(f.geometry().constGet()) for f in farms.getFeatures(request))


def build_config(spec: dict) -> str:
    """spec: kind (nahia|qadaa|layer), names, layer, name_field, selected_only, start, end, jan, cache_dir, results_dir. Returns the config file path."""
    kind = spec["kind"]
    start, end = spec["start"], spec["end"]
    if kind == "layer":
        base = safe(spec["layer"].name())
    else:
        base = safe("+".join(spec["names"]))
    name = (f"{base}_{start}" + ("_summer" if spec.get("season") == "summer" else "") + ("_jan" if spec["jan"] else "") + ("_farms" if spec.get("farm_layer") is not None else "")
            + ("_extra" if spec.get("extra") or spec.get("extra_groups") else "") + ("_cached" if spec.get("offline") else "")
            + {"on": "_skip", "preview": "_scan", "farms": "_farmblocks"}.get(spec.get("smart"), ""))
    run_dir = os.path.join(spec["results_dir"], name)
    os.makedirs(run_dir, exist_ok=True)
    cfg = {"name": name, "cache_dir": spec["cache_dir"], "work_dir": spec["results_dir"], "crs": 32638, "block_m": 20000, "indices": "basic",
           "windows": [{"id": "main", "start": start, "end": end}], "clip_to_boundary": True, "analysis": {"main_window": "main"}}
    meta = {"kind": kind, "start": start, "end": end, "jan": bool(spec["jan"])}
    if kind in ("nahia", "qadaa"):
        layer, field = paths.ADMIN_LAYERS[kind]
        cfg["boundary"] = {"path": paths.ADMIN_GPKG, "layer": layer, "name_field": field, "filter": {}}
        cfg["aoi"] = {"unit": spec["names"][0]} if len(spec["names"]) == 1 else {"units": spec["names"]}
        meta.update(layer=layer, field=field, names=spec["names"])
    else:
        out = os.path.join(run_dir, "aoi.gpkg")
        opts = QgsVectorFileWriter.SaveVectorOptions()
        opts.driverName = "GPKG"; opts.fileEncoding = "UTF-8"; opts.layerName = "aoi"
        opts.onlySelectedFeatures = bool(spec.get("selected_only"))
        res = QgsVectorFileWriter.writeAsVectorFormatV3(spec["layer"], out, QgsProject.instance().transformContext(), opts)
        if res[0] != QgsVectorFileWriter.WriterError.NoError:
            raise RuntimeError("Could not copy the polygon layer: " + str(res[1]))
        cfg["boundary"] = {"path": out, "layer": "aoi", "name_field": spec.get("name_field") or "fid", "filter": {}}
        cfg["aoi"] = {"polygon_file": out, "layer": "aoi", "name": base}
        meta.update(layer="aoi", file=out)
    cfg["download"] = {"max_dates": 3 if spec.get("quick", True) else 8, "truecolor": bool(spec.get("truecolor", True)), "offline": bool(spec.get("offline"))}
    if spec.get("extra_groups"):
        cfg["extra_indices"] = extra_names(spec["extra_groups"])          # downloaded and analysed after the main images; only the bands these indices need
    if spec.get("extra"):
        cfg["windows"][0]["indices"] = "full"          # also reads B03, B05, B11 so moisture (NDMI) and chlorophyll (NDRE) can be mapped
    if spec.get("smart") in ("on", "preview"):          # optional: skip blocks with no farming (the river, the farm layer and the blocks already here are always kept)
        cfg["smart_skip"] = {"mode": spec["smart"], "river": {"path": paths.RIVER_GPKG, "layer": "river"}, "river_km": 20}
    if spec.get("smart") == "farms":                     # only the blocks the farm layer touches, without a scan of the rest
        cfg["smart_skip"] = {"mode": "on", "farms_only": True}
    cfg["season"] = spec.get("season", "winter")
    meta.update(season=cfg["season"], quick=bool(spec.get("quick", True)), truecolor=cfg["download"]["truecolor"], extra=bool(spec.get("extra")), extra_indices=cfg.get("extra_indices", []), offline=bool(spec.get("offline")), smart=spec.get("smart") or "off")
    if spec.get("farm_layer") is not None:
        fout = os.path.join(run_dir, "farms_in.gpkg")
        o2 = QgsVectorFileWriter.SaveVectorOptions()
        o2.driverName = "GPKG"; o2.fileEncoding = "UTF-8"; o2.layerName = "farms_in"
        res = QgsVectorFileWriter.writeAsVectorFormatV3(spec["farm_layer"], fout, QgsProject.instance().transformContext(), o2)
        if res[0] != QgsVectorFileWriter.WriterError.NoError:
            raise RuntimeError("Could not copy the farm layer: " + str(res[1]))
        cfg["farms"] = {"path": fout, "layer": "farms_in", "name_field": spec.get("farm_field") or ""}
        meta["farms"] = True
    if spec["jan"]:
        year = start[:4]
        cfg["windows"].append({"id": "jan", "start": f"{year}-01-01", "end": f"{year}-01-31", "indices": "full"})
        cfg["analysis"]["jan_window"] = "jan"
    path = os.path.join(run_dir, "config.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=1)
    with open(os.path.join(run_dir, "plugin_meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=1)
    return path


class Job(QObject):
    """One call of the tool. Emits progress(dict) for every JSON line, log(str) for other text, done(exit_code)."""
    progress = pyqtSignal(dict)
    log = pyqtSignal(str)
    done = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.proc = None
        self._buf = ""
        self._json = True
        self.stdout = ""
        self.stderr_tail = []

    def start(self, args, json_lines=True):
        self._json = json_lines
        self._buf = ""; self.stdout = ""; self.stderr_tail = []
        self.proc = QProcess(self)
        env = clean_env(); env.insert("PYTHONUNBUFFERED", "1")
        self.proc.setProcessEnvironment(env)
        try:
            os.makedirs(paths.app_dir(), exist_ok=True)
        except OSError:
            pass
        self.proc.setWorkingDirectory(paths.app_dir())
        hide_console(self.proc)
        self.proc.readyReadStandardOutput.connect(self._out)
        self.proc.readyReadStandardError.connect(self._err)
        self.proc.finished.connect(lambda code, _s: self._finish(code))
        self.proc.errorOccurred.connect(lambda e: self.log.emit(f"process error {int(e)}") if int(e) == 0 else None)
        self.proc.start(paths.env_python(), ["-m", "cropmonitor"] + args)

    def _out(self):
        text = bytes(self.proc.readAllStandardOutput()).decode("utf-8", "replace")
        self.stdout += text
        self._buf += text
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            self._line(line.strip())

    def _line(self, line):
        if not line:
            return
        if self._json and line.startswith("{"):
            try:
                self.progress.emit(json.loads(line))
                return
            except ValueError:
                pass
        self.log.emit(line)

    def _err(self):
        text = bytes(self.proc.readAllStandardError()).decode("utf-8", "replace").rstrip()
        for ln in text.splitlines():
            self.stderr_tail = (self.stderr_tail + [ln])[-12:]
            self.log.emit(ln)

    def _finish(self, code):
        self._line(self._buf.strip()); self._buf = ""
        self.done.emit(code)

    def stop(self):
        if self.proc and self.proc.state() != QProcess.ProcessState.NotRunning:
            self.proc.kill()

    def running(self) -> bool:
        return bool(self.proc) and self.proc.state() != QProcess.ProcessState.NotRunning
