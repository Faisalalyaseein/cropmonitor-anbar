"""Loads a finished run into QGIS with styles, and writes the plain-language summary."""
import csv
import html
import json
import os

from qgis.core import (QgsColorRampShader, QgsRasterRange, QgsRasterShader, QgsSingleBandPseudoColorRenderer, QgsCategorizedSymbolRenderer, QgsFillSymbol, QgsPalLayerSettings, QgsPalettedRasterRenderer, QgsProject, QgsRasterLayer,
                       QgsRendererCategory, QgsSingleSymbolRenderer, QgsTextBufferSettings, QgsTextFormat, QgsVectorLayer, QgsVectorLayerSimpleLabeling)
from qgis.PyQt.QtGui import QColor

try:                         # QGIS 3.38+ and QGIS 4
    from qgis.core import Qgis
    INTERPOLATED = Qgis.ShaderInterpolationMethod.Linear
except AttributeError:
    INTERPOLATED = QgsColorRampShader.Interpolated

from . import paths
from .preflight import coverage
from .i18n import lang, t

COLORS = {"pivot": "#1B7F3B", "pivot_probable": "#5DB85C", "field_other": "#B7DD6B", "algae_on_water": "#4F9BD9", "urban_green": "#9AA0A6"}
CODES = {1: "pivot", 2: "pivot_probable", 3: "field_other", 10: "algae_on_water", 11: "urban_green"}


RUN_SCHEMA = 3          # keep equal to cropmonitor.stamp.SCHEMA (a test checks it): a run made with a lower schema can be updated from the cache


def run_status(run_dir: str):
    """('none' | 'current' | 'old' | 'unknown', engine version or None). 'old' and 'unknown' (made before runs were stamped) can be updated."""
    try:
        sm = json.load(open(os.path.join(run_dir, "run_summary.json"), encoding="utf-8"))
    except Exception:
        return "none", None
    if sm.get("schema") is None:
        return "unknown", sm.get("engine_version")
    return ("current" if int(sm["schema"]) >= RUN_SCHEMA else "old"), sm.get("engine_version")


def list_runs(results_dir: str):
    out = []
    if os.path.isdir(results_dir):
        for d in sorted(os.listdir(results_dir)):
            if os.path.exists(os.path.join(results_dir, d, "run_summary.json")):
                out.append((d, os.path.join(results_dir, d)))
    return out


def _read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def numbers(run_dir: str) -> dict:
    A = {r["class"]: r for r in _read_csv(os.path.join(run_dir, "areas.csv"))}
    P = _read_csv(os.path.join(run_dir, "pivots.csv"))
    g = lambda k: _f(A.get(k, {}).get("area_ha"))
    cult = g("CULTIVATED TOTAL (1 to 3)")
    return {"cult": cult, "pivot_ha": g("pivot") + g("pivot_probable"), "field_ha": g("field_other"),
            "n_pivots": int(sum(_f(r["pivots"]) for r in P)),
            "n_conf": int(sum(_f(r["pivots"]) for r in P if r["kind"] == "pivot")), "n_prob": int(sum(_f(r["pivots"]) for r in P if r["kind"] == "pivot_probable")), "algae": g("algae_on_water"), "urban": g("urban_green"),
            "flags": {k: g("of which flagged: " + k) for k in ("near_water_check", "reed_marsh_candidate", "small_wetland", "evergreen_candidate", "wadi_candidate")}}


def coverage_text(seen) -> str:
    """One line about how much of the farm layer a run saw."""
    if not seen["unseen"]:
        return t("cov_ok", n=f"{seen['farms']:,}")
    return t("cov_part", u=f"{seen['unseen']:,}", n=f"{seen['farms']:,}", i=f"{seen['unseen_idle']:,}")


def summary_html(run_dir: str) -> str:
    n = numbers(run_dir)
    try:
        sm = json.load(open(os.path.join(run_dir, "run_summary.json"), encoding="utf-8"))
    except Exception:
        sm = {}
    ha = t("sum_ha"); du = t("sum_dunum")
    fmt = lambda v: f"{v:,.0f}"
    rows = [(t("sum_cult"), n["cult"]), (t("sum_pivots"), n["pivot_ha"]), (t("sum_fields"), n["field_ha"])]
    body = "".join(f"<tr><td>{html.escape(a)}</td><td align='right'><b>{fmt(v)}</b> {ha}</td><td align='right'>{fmt(v * 4)} {du}</td></tr>" for a, v in rows)
    pv = t("sum_pivots_split", c=n["n_conf"], p=n["n_prob"])
    farms_html = ""
    FR = _read_csv(os.path.join(run_dir, "pivots_per_farm.csv")) if sm.get("farms") else []
    if FR:
        top = sorted(FR, key=lambda r: -(_f(r["pivots_confirmed"]) + _f(r["pivots_probable"])))[:12]
        trs = "".join(f"<tr><td>{html.escape(r['farm'])}</td><td align='right'>{int(_f(r['pivots_confirmed']))}</td><td align='right'>{int(_f(r['pivots_probable']))}</td>"
                      f"<td align='right'>{fmt(_f(r['pivot_ha']))}</td></tr>" for r in top)
        farms_html = (f"<h4>{t('sum_farms_title')}</h4><table cellspacing='6'><tr><th align='left'>{t('sum_farm_col')}</th><th>{t('sum_farm_conf')}</th>"
                      f"<th>{t('sum_farm_prob')}</th><th>{ha}</th></tr>{trs}</table>"
                      f"<p>{t('sum_farm_out', n=sm['farms'].get('pivots_outside_farms', 0))}</p>")
    flags = "".join(f"<li>{t('flag_' + k)}: {fmt(v)} {ha}</li>" for k, v in n["flags"].items() if v > 0)
    rev_total = sum(n["flags"].values())
    pct = f" ({100 * min(rev_total, n['cult']) / n['cult']:.0f}%)" if n["cult"] > 0 else ""
    excl = f"<li>{t('excl_algae')}: {fmt(n['algae'])} {ha}</li><li>{t('excl_urban')}: {fmt(n['urban'])} {ha}</li>"
    jan_note = "" if sm.get("jan_window") else f"<p><i>{t('sum_jan_off')}</i></p>"
    srcs = "".join(f"<li>{html.escape(s)}</li>" for s in sm.get("sources", []))
    d = "rtl" if lang() == "ar" else "ltr"
    seen = coverage(run_dir)
    cover = "" if not seen else f"<p style='color:{'#B91C1C' if seen['unseen'] else '#2E7D32'}'><b>{html.escape(coverage_text(seen))}</b></p>"
    try:
        meta = json.load(open(os.path.join(run_dir, "plugin_meta.json"), encoding="utf-8"))
    except Exception:
        meta = {}
    summer = meta.get("season") == "summer"
    title = t("sum_title_summer" if summer else "sum_title", name=html.escape(sm.get("aoi", os.path.basename(run_dir))))
    summer_note = ""
    if summer:
        ev = n["flags"].get("evergreen_candidate", 0)
        summer_note = f"<p style='color:#B45309'>{t('sum_summer_note', ha=fmt(max(n['cult'] - ev, 0)))}</p>"
    return (f"<div dir='{d}'><h3>{title}</h3>{cover}{summer_note}"
            f"<p>{t('sum_area')}: {fmt(sm.get('aoi_area_ha', 0))} {ha}</p>"
            f"<table cellspacing='6'>{body}</table><p>{pv}</p>{farms_html}"
            f"<p><b>{t('sum_review')}</b>: {fmt(rev_total)} {ha}{pct}</p><ul>{flags or '<li>-</li>'}</ul>"
            f"<p><b>{t('sum_excl')}</b></p><ul>{excl}</ul>{jan_note}"
            f"<h4>{t('sum_howto')}</h4><p>{t('sum_howto_text')}</p>"
            f"<p style='color:#B45309'><b>{t('sum_warn')}</b></p>"
            f"<h4>{t('sum_sources')}</h4><ul>{srcs}</ul></div>")


def _fill(color, outline="#3a3a3a", w=0.1, alpha=1.0):
    s = QgsFillSymbol.createSimple({"color": color, "outline_color": outline, "outline_width": str(w)})
    s.setOpacity(alpha)
    return s


def _truecolor_layer(run_dir: str, meta: dict):
    """A virtual mosaic of the true-colour block images (they stay in the cache folder; nothing is copied)."""
    try:
        cfg = json.load(open(os.path.join(run_dir, "config.json"), encoding="utf-8"))
        sm = json.load(open(os.path.join(run_dir, "run_summary.json"), encoding="utf-8"))
        w = next((x for x in cfg["windows"] if x["id"] == cfg["analysis"]["main_window"]), cfg["windows"][0])
        files = [os.path.join(cfg["cache_dir"], "composites", f"{w['start']}_{w['end']}", f"{b}_tc.tif") for b in sm["blocks"]]
        files = [f for f in files if os.path.exists(f)]
        if not files:
            return None
        from osgeo import gdal
        vrt = os.path.join(run_dir, "truecolor.vrt")
        gdal.BuildVRT(vrt, files, srcNodata=0, VRTNodata=0).FlushCache()
        rl = QgsRasterLayer(vrt, t("lyr_truecolor"))
        return rl if rl.isValid() else None
    except Exception:
        return None


def _ndvi_layer(run_dir: str):
    p = os.path.join(run_dir, "ndvi_peak_10m.tif")
    if not os.path.exists(p):
        return None
    rl = QgsRasterLayer(p, t("lyr_ndvi"))
    if not rl.isValid():
        return None
    rl.dataProvider().setUserNoDataValue(1, [QgsRasterRange(-10000.0, -5.0)])
    msg, ok = rl.loadNamedStyle(os.path.join(paths.DATA_DIR, "ndvi_ramp.qml"))      # the same fixed ramp (-0.2 to 0.95) for every run
    return rl


def _savi_layer(run_dir: str):
    p = os.path.join(run_dir, "savi_peak_10m.tif")
    if not os.path.exists(p):
        return None
    rl = QgsRasterLayer(p, t("lyr_savi"))
    if not rl.isValid():
        return None
    rl.dataProvider().setUserNoDataValue(1, [QgsRasterRange(-10000.0, -5.0)])
    rl.loadNamedStyle(os.path.join(paths.DATA_DIR, "ndvi_ramp.qml"))        # SAVI reads on the same scale as NDVI, so the same fixed ramp
    return rl


def _ramp_layer(path: str, band: int, title: str, stops):
    """One band of a multi-band result drawn with a fixed colour ramp (stops: [(value, '#hex', label)]) so runs can be compared."""
    if not os.path.exists(path):
        return None
    rl = QgsRasterLayer(path, title)
    if not rl.isValid():
        return None
    rl.dataProvider().setUserNoDataValue(band, [QgsRasterRange(-10000.0, -5.0)])
    shader = QgsColorRampShader(stops[0][0], stops[-1][0])
    shader.setColorRampType(INTERPOLATED)
    shader.setColorRampItemList([QgsColorRampShader.ColorRampItem(v, QColor(c), lab) for v, c, lab in stops])
    rs = QgsRasterShader(); rs.setRasterShaderFunction(shader)
    rl.setRenderer(QgsSingleBandPseudoColorRenderer(rl.dataProvider(), band, rs))
    return rl


def _extra_layers(run_dir: str):
    p = os.path.join(run_dir, "extra_indices_10m.tif")
    ndmi = _ramp_layer(p, 1, t("lyr_ndmi"), [(-0.2, "#8C510A", "-0.2 dry"), (0.1, "#F6E8C3", "0.1"), (0.3, "#80CDC1", "0.3"), (0.6, "#01665E", "0.6 moist")])
    ndre = _ramp_layer(p, 2, t("lyr_ndre"), [(0.0, "#D73027", "0 low"), (0.2, "#FEE08B", "0.2"), (0.4, "#91CF60", "0.4"), (0.6, "#1A9850", "0.6 high")])
    return [x for x in (ndmi, ndre) if x is not None]


# Colour ramps of the extra indices (fixed, so runs can be compared): (value, colour, label)
XRAMPS = {
    "ndwi": [(-0.6, "#A6611A", "-0.6"), (-0.2, "#F5F5F5", "-0.2"), (0.0, "#C7E9F5", "0"), (0.3, "#2B8CBE", "0.3"), (0.6, "#084081", "0.6 water")],
    "mndwi": [(-0.8, "#A6611A", "-0.8"), (-0.2, "#F5F5F5", "-0.2"), (0.0, "#C7E9F5", "0"), (0.3, "#2B8CBE", "0.3"), (0.6, "#084081", "0.6 water")],
    "ndmi": [(-0.2, "#8C510A", "-0.2 dry"), (0.1, "#F6E8C3", "0.1"), (0.3, "#80CDC1", "0.3"), (0.6, "#01665E", "0.6 moist")],
    "ndre": [(0.0, "#D73027", "0 low"), (0.2, "#FEE08B", "0.2"), (0.4, "#91CF60", "0.4"), (0.6, "#1A9850", "0.6 high")],
    "bsi": [(-0.3, "#1A9850", "-0.3 green"), (0.0, "#F7F7B2", "0"), (0.15, "#D8B365", "0.15"), (0.4, "#8C510A", "0.4 bare")],
    "evi": [(0.0, "#D73027", "0 low"), (0.2, "#FEE08B", "0.2"), (0.45, "#91CF60", "0.45"), (0.8, "#1A9850", "0.8 high")],
}


def _xlayers(run_dir: str):
    """One layer per extra index of the run (bands of extras_10m.tif, named by the index)."""
    p = os.path.join(run_dir, "extras_10m.tif")
    if not os.path.exists(p):
        return []
    try:
        from osgeo import gdal            # band names (descriptions); QGIS ships GDAL
        ds = gdal.Open(p); names = [ds.GetRasterBand(i + 1).GetDescription() for i in range(ds.RasterCount)]; ds = None
    except Exception:
        return []
    out = []
    for i, n in enumerate(names, 1):
        if n in XRAMPS:
            lyr = _ramp_layer(p, i, t("lyr_" + n), XRAMPS[n])
            if lyr is not None:
                out.append(lyr)
    return out


def _change_layer(run_dir: str):
    p = os.path.join(run_dir, "ndvi_change_10m.tif")
    if not os.path.exists(p):
        return None
    rl = QgsRasterLayer(p, t("lyr_change"))
    if not rl.isValid():
        return None
    rl.dataProvider().setUserNoDataValue(1, [QgsRasterRange(-10000.0, -5.0)])
    items = [(-0.4, "#8c510a"), (-0.1, "#d8b365"), (0.0, "#f2f2f2"), (0.2, "#a6dba0"), (0.4, "#4dac26"), (0.7, "#00441b")]
    sh = QgsColorRampShader(-0.4, 0.7); sh.setColorRampType(INTERPOLATED)
    sh.setColorRampItemList([QgsColorRampShader.ColorRampItem(v, QColor(c), f"{v:+.1f}") for v, c in items])
    rs = QgsRasterShader(); rs.setRasterShaderFunction(sh)
    rl.setRenderer(QgsSingleBandPseudoColorRenderer(rl.dataProvider(), 1, rs))
    return rl


FARM_STATUS = (("planted", "#15803D", "1.0", "solid"), ("partial", "#CA8A04", "0.8", "solid"), ("not_planted", "#64748B", "0.4", "dash"), ("outside_run", "#94A3B8", "0.3", "dot"))


def farm_renderer(label=None):
    """Farm outlines by status: planted (green), partial (amber), not planted (grey dashed). Used on the map and in the print (which passes its own two-language label function)."""
    label = label or (lambda k: t("farm_" + k))
    cats = [QgsRendererCategory(k, QgsFillSymbol.createSimple({"color": "0,0,0,0", "outline_color": c, "outline_width": w, "outline_style": st}), label(k)) for k, c, w, st in FARM_STATUS]
    return QgsCategorizedSymbolRenderer("status", cats)


DECISIONS = (("kept", "46,125,50,35", "#2E7D32"), ("skipped", "198,40,40,70", "#C62828"), ("would_skip", "239,108,0,70", "#EF6C00"), ("not_scanned", "117,117,117,35", "#757575"))


def decisions_layer(path: str):
    """block_decisions.gpkg of a run that used the smart skipping: every block, green kept, red skipped, orange would be skipped (preview), grey not scanned."""
    if not os.path.exists(path):
        return None
    lyr = QgsVectorLayer(f"{path}|layername=blocks", t("lyr_blocks"), "ogr")
    if not lyr.isValid():
        return None
    cats = [QgsRendererCategory(k, QgsFillSymbol.createSimple({"color": fill, "outline_color": line, "outline_width": "0.5"}), t("blk_" + k)) for k, fill, line in DECISIONS]
    lyr.setRenderer(QgsCategorizedSymbolRenderer("action", cats))
    ls = QgsPalLayerSettings(); ls.fieldName = "\"block\" || ' ' || \"reason\""; ls.isExpression = True
    fmt_ = QgsTextFormat(); fmt_.setSize(8); fmt_.setColor(QColor("#0F172A"))
    buf = QgsTextBufferSettings(); buf.setEnabled(True); buf.setSize(0.7); buf.setColor(QColor("white")); fmt_.setBuffer(buf); ls.setFormat(fmt_)
    lyr.setLabeling(QgsVectorLayerSimpleLabeling(ls)); lyr.setLabelsEnabled(True)
    return lyr


def load_decisions(path: str, iface=None) -> bool:
    """Puts the block decisions on the map (used after a 'show only' run, which has no other results)."""
    lyr = decisions_layer(path)
    if lyr is None:
        return False
    QgsProject.instance().addMapLayer(lyr)
    if iface is not None and not lyr.extent().isEmpty():
        iface.mapCanvas().setExtent(iface.mapCanvas().mapSettings().layerExtentToOutputExtent(lyr, lyr.extent().scaled(1.05)))
        iface.mapCanvas().refresh()
    return True


def load_run(run_dir: str, iface=None) -> str:
    """Adds the layers of a run to the project in one group. Returns the group name."""
    meta = {}
    try:
        meta = json.load(open(os.path.join(run_dir, "plugin_meta.json"), encoding="utf-8"))
    except Exception:
        pass
    name = os.path.basename(run_dir)
    root = QgsProject.instance().layerTreeRoot()
    gname = t("grp_loaded", name=name)
    old = root.findGroup(gname)
    if old:
        for ch in list(old.children()):
            QgsProject.instance().removeMapLayer(ch.layerId()) if hasattr(ch, "layerId") else None
        root.removeChildNode(old)
    grp = root.insertGroup(0, gname)
    gp = os.path.join(run_dir, "analysis.gpkg")
    layers = []
    # boundary
    if meta.get("kind") in ("nahia", "qadaa"):
        names = ",".join("'" + n.replace("'", "''") + "'" for n in meta["names"])
        b = QgsVectorLayer(f"{paths.ADMIN_GPKG}|layername={meta['layer']}", t("lyr_area"), "ogr")
        b.setSubsetString(f'"{meta["field"]}" IN ({names})')
    else:
        b = QgsVectorLayer(f"{meta.get('file', '')}|layername=aoi", t("lyr_area"), "ogr")
    if b.isValid():
        b.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple({"color": "0,0,0,0", "outline_color": "#1e293b", "outline_width": "0.7"})))
        layers.append(b)
    dl = decisions_layer(os.path.join(run_dir, "block_decisions.gpkg"))
    if dl is not None:
        layers.append(dl)
    # farms and pivots
    if meta.get("farms"):
        fl = QgsVectorLayer(f"{gp}|layername=farms", t("lyr_farms"), "ogr")
        if fl.isValid():
            new_table = fl.fields().indexOf("planted") >= 0          # runs made with 0.2.7 or later carry the planted flag and the cultivated area per farm
            if new_table:
                fl.setRenderer(farm_renderer())
            else:
                fl.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple({"color": "0,0,0,0", "outline_color": "#0F172A", "outline_width": "0.5", "outline_style": "dash"})))
            ls = QgsPalLayerSettings(); ls.fieldName = "\"farm\"" if new_table else "\"farm\" || ' (' || (\"pivots_confirmed\" + \"pivots_probable\") || ')'"; ls.isExpression = True
            fmt_ = QgsTextFormat(); fmt_.setSize(9); fmt_.setColor(QColor("#0F172A"))
            buf = QgsTextBufferSettings(); buf.setEnabled(True); buf.setSize(0.8); buf.setColor(QColor("white")); fmt_.setBuffer(buf); ls.setFormat(fmt_)
            fl.setLabeling(QgsVectorLayerSimpleLabeling(ls)); fl.setLabelsEnabled(True)
            layers.append(fl)
    pl = QgsVectorLayer(f"{gp}|layername=pivots", t("lyr_pivots"), "ogr")
    if pl.isValid():
        sy_c = QgsFillSymbol.createSimple({"color": "0,0,0,0", "outline_color": "#6A1B9A", "outline_width": "0.6"})
        sy_p = QgsFillSymbol.createSimple({"color": "0,0,0,0", "outline_color": "#AB47BC", "outline_width": "0.5", "outline_style": "dash"})
        pl.setRenderer(QgsCategorizedSymbolRenderer("confidence", [QgsRendererCategory("confirmed", sy_c, t("conf_confirmed")), QgsRendererCategory("probable", sy_p, t("conf_probable"))]))
        layers.append(pl)
    # review layer
    rv = QgsVectorLayer(f"{gp}|layername=winter_crops", t("lyr_review"), "ogr")
    if rv.isValid():
        rv.setSubsetString('"review_flag" <> \'\' AND "class_code" IN (1,2,3)')
        rv.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple({"color": "0,0,0,0", "outline_color": "#E8710A", "outline_width": "0.5"})))
        layers.append(rv)
    # crops
    summer = meta.get("season") == "summer"
    cr = QgsVectorLayer(f"{gp}|layername=winter_crops", t("lyr_crops_summer") if summer else t("lyr_crops"), "ogr")
    if cr.isValid():
        cats = [QgsRendererCategory(k, _fill(COLORS[k]), t("cls_" + k)) for k in COLORS]
        cr.setRenderer(QgsCategorizedSymbolRenderer("class", cats))
        cr.setOpacity(0.7)
        layers.append(cr)
    # raster (hidden by default)
    rp = os.path.join(run_dir, "winter_classes.tif")
    if os.path.exists(rp):
        rl = QgsRasterLayer(rp, t("lyr_raster"))
        if rl.isValid():
            ent = [QgsPalettedRasterRenderer.Class(c, QColor(COLORS[k]), t("cls_" + k)) for c, k in CODES.items()]
            rl.setRenderer(QgsPalettedRasterRenderer(rl.dataProvider(), 1, ent))
            layers.append(rl)
    hidden = {t("lyr_raster"), t("lyr_change"), t("lyr_savi"), t("lyr_ndmi"), t("lyr_ndre")} | {t("lyr_" + n) for n in XRAMPS}
    for extra in (_change_layer(run_dir), *_extra_layers(run_dir), *_xlayers(run_dir), _savi_layer(run_dir), _ndvi_layer(run_dir), _truecolor_layer(run_dir, meta)):      # bottom of the group: the NDVI map above the true-colour picture
        if extra is not None:
            layers.append(extra)
    for lyr in layers:
        QgsProject.instance().addMapLayer(lyr, False)
        node = grp.addLayer(lyr)
        if lyr.name() in hidden:
            node.setItemVisibilityChecked(False)
    if iface is not None and layers and layers[0].isValid():
        ext = layers[0].extent()
        if not ext.isEmpty():
            iface.mapCanvas().setExtent(iface.mapCanvas().mapSettings().layerExtentToOutputExtent(layers[0], ext.scaled(1.05)))
            iface.mapCanvas().refresh()
    return gname
