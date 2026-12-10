"""A printed map of a finished run: the selected area(s) with the crop classes, legend, scale bar, north arrow and the figures of the selected area(s), as an A4 PDF.

Built with a QGIS print layout from the run folder (analysis.gpkg, plugin_meta.json, report_stats.json). Nothing is downloaded and the user's open project is not
touched: the layers made here are removed again after the export. The page is bilingual (English | Arabic) so it can be handed over as it is.
No basemap is drawn (no internet, no licence question). No accuracy figure is printed because none exists.
"""
import json
import os

from qgis.core import (Qgis, QgsCategorizedSymbolRenderer, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeature, QgsFillSymbol, QgsLayoutExporter, QgsLayoutItemAttributeTable, QgsLayoutItemLabel,
                       QgsLayoutItemLegend, QgsLayoutItemMap, QgsLayoutItemPicture, QgsLayoutFrame, QgsLayoutItemScaleBar, QgsLayoutPoint, QgsLayoutSize, QgsLayoutTableColumn, QgsLegendStyle, QgsPrintLayout, QgsProject,
                       QgsRendererCategory, QgsSingleSymbolRenderer, QgsTextFormat, QgsVectorLayer, QgsField, QgsPalLayerSettings, QgsTextBufferSettings, QgsVectorLayerSimpleLabeling)
from qgis.PyQt.QtCore import QMetaType, QVariant
from qgis.PyQt.QtCore import QRectF, Qt
from qgis.PyQt.QtGui import QColor, QFont

from . import paths, results
from .i18n import TEXT

MM = Qgis.LayoutUnit.Millimeters
_LegendStyle = getattr(QgsLegendStyle, "Style", QgsLegendStyle)                           # QGIS 4 needs QgsLegendStyle.Style.Title; QGIS 3 accepts both
_ContentSource = getattr(QgsLayoutItemAttributeTable, "ContentSource", QgsLayoutItemAttributeTable)


def _text_field(name):
    """A text field for the small memory tables: QMetaType (QGIS 3.38+ and 4; QVariant types are gone in QGIS 4), else the old QVariant (QGIS 3.34)."""
    try:
        return QgsField(name, QMetaType.Type.QString)
    except (AttributeError, TypeError):
        return QgsField(name, QVariant.String)
FONT = "Segoe UI"          # has Arabic letters on every Windows computer


def _bi(key, **kw):
    en, ar = TEXT[key]["en"], TEXT[key]["ar"]
    return (en.format(**kw) if kw else en), (ar.format(**kw) if kw else ar)


def _both(key, sep=" | ", **kw):
    en, ar = _bi(key, **kw)
    return f"{en}{sep}{ar}"


def _meta(run_dir):
    try:
        return json.load(open(os.path.join(run_dir, "plugin_meta.json"), encoding="utf-8"))
    except Exception:
        return {}


def stats(run_dir):
    """The figures of the selected area(s): report_stats.json (written by the tool at the end of a run), or the totals from areas.csv for older runs."""
    p = os.path.join(run_dir, "report_stats.json")
    if os.path.exists(p):
        return json.load(open(p, encoding="utf-8"))
    n = results.numbers(run_dir)
    try:
        sm = json.load(open(os.path.join(run_dir, "run_summary.json"), encoding="utf-8"))
    except Exception:
        sm = {}
    row = {"name": sm.get("aoi", os.path.basename(run_dir)), "area_in_run_ha": sm.get("aoi_area_ha"), "observed_pct": None, "cultivated_ha": n["cult"], "cultivated_dunum": n["cult"] * 4,
           "ha_pivot": n["pivot_ha"], "flag_any_ha": sum(n["flags"].values()), "pivots_planted": n["n_pivots"]}
    mw = sm.get("main_window") or {}
    return {"areas": [row], "total": row, "pivots_total": n["n_pivots"], "window": {"start": mw.get("start", ""), "end": mw.get("end", "")}, "aoi": row["name"], "season": _meta(run_dir).get("season", "winter"), "version": ""}


def _layers(run_dir, meta):
    """(boundary, [layers top to bottom]) made only for this print."""
    gp = os.path.join(run_dir, "analysis.gpkg")
    out = []
    if meta.get("kind") in ("nahia", "qadaa"):
        names = ",".join("'" + n.replace("'", "''") + "'" for n in meta["names"])
        b = QgsVectorLayer(f"{paths.ADMIN_GPKG}|layername={meta['layer']}", _both("lyr_area"), "ogr")
        b.setSubsetString(f'"{meta["field"]}" IN ({names})')
    else:
        b = QgsVectorLayer(f"{meta.get('file', '')}|layername=aoi", _both("lyr_area"), "ogr")
    if b.isValid():
        b.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple({"color": "0,0,0,0", "outline_color": "#1e293b", "outline_width": "0.5"})))
        out.append(b)
    else:
        b = None
    if meta.get("farms"):
        fl = QgsVectorLayer(f"{gp}|layername=farms", _both("lyr_farms"), "ogr")
        if fl.isValid():
            fl.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple({"color": "0,0,0,0", "outline_color": "#0F172A", "outline_width": "0.2", "outline_style": "dash"})))
            out.append(fl)
    summer = meta.get("season") == "summer"
    cr = QgsVectorLayer(f"{gp}|layername=winter_crops", _both("lyr_crops_summer" if summer else "lyr_crops"), "ogr")
    if cr.isValid():
        cats = [QgsRendererCategory(k, QgsFillSymbol.createSimple({"color": results.COLORS[k], "outline_style": "no"}), _both("cls_" + k)) for k in results.COLORS]
        cr.setRenderer(QgsCategorizedSymbolRenderer("class", cats))
        out.append(cr)
    return b, out, cr.isValid()


def _nice(x):
    for v in (0.5, 1, 2, 5, 10, 20, 25, 50, 100, 200, 500):
        if v >= x:
            return v
    return 1000


def _fmt(size, bold=False):
    f = QgsTextFormat()
    qf = QFont(FONT); qf.setBold(bold)
    f.setFont(qf); f.setSize(size)
    return f


def _label(layout, text, x, y, w, h, size=9, bold=False, align=Qt.AlignmentFlag.AlignLeft, color=None):
    lb = QgsLayoutItemLabel(layout)
    lb.setText(text)
    f = QFont(FONT); f.setPointSizeF(float(size)); f.setBold(bold)
    lb.setFont(f)
    lb.setHAlign(align); lb.setVAlign(Qt.AlignmentFlag.AlignTop)
    lb.attemptMove(QgsLayoutPoint(x, y, MM)); lb.attemptResize(QgsLayoutSize(w, h, MM))
    layout.addLayoutItem(lb)
    return lb


def print_map(run_dir, out_pdf, size=(210, 297)):
    """Writes the A4 PDF. Returns None when it worked, or a text saying why not."""
    meta = _meta(run_dir)
    S = stats(run_dir)
    b, lyrs, crops_ok = _layers(run_dir, meta)
    if not crops_ok:
        return "no_crops"
    prj = QgsProject.instance()
    for l in lyrs:
        prj.addMapLayer(l, False)
    mem = None
    try:
        W, H = size
        lay = QgsPrintLayout(prj)
        lay.initializeDefaults()
        pg = lay.pageCollection().page(0)
        pg.setPageSize(QgsLayoutSize(W, H, MM))
        crs = QgsCoordinateReferenceSystem("EPSG:32638")
        frame = lyrs[0] if b is None else b
        ext = QgsCoordinateTransform(frame.crs(), crs, prj).transformBoundingBox(frame.extent())
        ext.scale(1.04)
        # title
        sm = S.get("season") == "summer"
        t1 = _both("print_title_summer" if sm else "print_title", sep="  |  ")
        _label(lay, t1, 10, 8, W - 20, 10, 15, True, Qt.AlignmentFlag.AlignHCenter)
        win = S.get("window", {})
        _label(lay, f"{S.get('aoi', '')}   |   {win.get('start', '')}  →  {win.get('end', '')}", 10, 19, W - 20, 7, 10, False, Qt.AlignmentFlag.AlignHCenter)
        # map
        mh = 140
        mp = QgsLayoutItemMap(lay)
        mp.attemptMove(QgsLayoutPoint(10, 30, MM)); mp.attemptResize(QgsLayoutSize(W - 20, mh, MM))
        mp.setCrs(crs); mp.setLayers(lyrs); mp.setKeepLayerSet(True)
        mp.zoomToExtent(ext)
        mp.setFrameEnabled(True)
        lay.addLayoutItem(mp)
        # north arrow, scale bar
        na = QgsLayoutItemPicture(lay)
        na.setPicturePath(":/images/north_arrows/layout_default_north_arrow.svg")
        na.setLinkedMap(mp)
        na.attemptMove(QgsLayoutPoint(W - 28, 33, MM)); na.attemptResize(QgsLayoutSize(14, 14, MM))
        lay.addLayoutItem(na)
        sb = QgsLayoutItemScaleBar(lay)
        sb.setStyle("Single Box"); sb.setLinkedMap(mp); sb.setUnits(Qgis.DistanceUnit.Kilometers)
        sb.setHeight(3); sb.setNumberOfSegments(2); sb.setNumberOfSegmentsLeft(0)
        sb.setUnitsPerSegment(_nice(mp.extent().width() / 1000 / 5)); sb.setUnitLabel("km")
        sb.setTextFormat(_fmt(8))
        sb.attemptMove(QgsLayoutPoint(14, mh + 30 - 11, MM))
        lay.addLayoutItem(sb)
        # legend
        lg = QgsLayoutItemLegend(lay)
        lg.setLinkedMap(mp); lg.setAutoUpdateModel(False)
        root = lg.model().rootGroup(); root.clear()
        for l in lyrs:
            root.addLayer(l)
        lg.setTitle(_both("print_legend"))
        lg.setBackgroundEnabled(False)
        lg.setColumnCount(2); lg.setSplitLayer(True); lg.setEqualColumnWidth(True)
        for sty, size, bold in ((_LegendStyle.Title, 10, True), (_LegendStyle.Group, 8, True), (_LegendStyle.Subgroup, 8, True), (_LegendStyle.SymbolLabel, 8, False)):
            lg.rstyle(sty).setTextFormat(_fmt(size, bold))
        lg.attemptMove(QgsLayoutPoint(10, 174, MM))
        lay.addLayoutItem(lg)
        # figures of the selected area(s)
        mem = QgsVectorLayer("None", "figures", "memory")
        pr = mem.dataProvider()
        pr.addAttributes([_text_field(c) for c in "abcd"])
        mem.updateFields()
        rows = sorted(S.get("areas", []), key=lambda r: -(r.get("cultivated_ha") or 0))
        if len(rows) > 6:               # a page holds about eight rows: the six largest, the rest added together, then the total
            rest = rows[6:]
            pv = [r.get("pivots_planted") for r in rest]
            rows = rows[:6] + [{"name": _both("print_others").replace("{n}", str(len(rest))), "cultivated_ha": sum(r.get("cultivated_ha") or 0 for r in rest), "cultivated_dunum": sum(r.get("cultivated_dunum") or 0 for r in rest),
                                "pivots_planted": None if any(v is None for v in pv) else sum(pv)}]
            rows.append(dict(S.get("total", {}), name=_both("print_total")))
        elif len(rows) > 1:
            rows.append(dict(S.get("total", {}), name=_both("print_total")))
        fs = []
        for r in rows:
            f = QgsFeature(mem.fields())
            n = r.get("pivots_planted")
            if n is None and len(rows) == 1:
                n = S.get("pivots_total")
            f.setAttributes([r.get("name", ""), f"{(r.get('cultivated_ha') or 0):,.0f}", f"{(r.get('cultivated_dunum') or 0):,.0f}", "" if n is None else f"{n:,}"])
            fs.append(f)
        pr.addFeatures(fs)
        prj.addMapLayer(mem, False)
        tb = QgsLayoutItemAttributeTable(lay)
        tb.setSource(_ContentSource.LayerAttributes); tb.setVectorLayer(mem)
        cols = []
        for attr, key, w in (("a", "print_col_area", 64), ("b", "print_col_ha", 38), ("c", "print_col_dunum", 38), ("d", "print_col_pivots", 34)):
            c = QgsLayoutTableColumn(); c.setAttribute(attr); c.setHeading(_both(key, sep="\n")); c.setWidth(w); cols.append(c)
        tb.setColumns(cols)
        tb.setContentTextFormat(_fmt(7.5)); tb.setHeaderTextFormat(_fmt(7.5, True))
        tb.setShowGrid(True); tb.setCellMargin(1.6)
        lay.addMultiFrame(tb)
        fr = QgsLayoutFrame(lay, tb)
        th = 9 + 6 * len(rows)
        fr.attemptSetSceneRect(QRectF(10, 216, W - 20, th))
        tb.addFrame(fr)
        obs = (S.get("total") or {}).get("observed_pct")
        ha_en, ha_ar = _bi("print_ha")
        fl = ((S.get("total") or {}).get("flag_any_ha") or 0)
        obs_s = "-" if obs is None else f"{obs:.0f}%"
        info = [f"{_bi('print_obs')[0]}: {obs_s}      |      {_bi('print_flag')[0]}: {fl:,.0f} {ha_en}",
                f"{_bi('print_obs')[1]}: ‪{obs_s}‬      |      {_bi('print_flag')[1]}: ‪{fl:,.0f}‬ {ha_ar}"]
        _label(lay, "\n".join(info), 10, 216 + th + 3, W - 20, 10, 7.5)
        # footer
        _label(lay, _both("print_caveat", sep="\n") + "\n" + "Sentinel-2 L2A (ESA/Copernicus) via Microsoft Planetary Computer  |  CropMonitor " + str(S.get("version", "")) + "  |  " + str(S.get("made", "")), 10, 288, W - 20, 8, 6)
        ex = QgsLayoutExporter(lay)
        st = QgsLayoutExporter.PdfExportSettings()
        st.dpi = 200
        res = ex.exportToPdf(out_pdf, st)
        return None if res == QgsLayoutExporter.ExportResult.Success else f"export_failed:{res}"
    finally:
        for l in lyrs + ([mem] if mem is not None else []):
            prj.removeMapLayer(l.id())


# ------------------------------------------------------------------ farms map: the farms in the current QGIS view, with the NDVI, one A4 page
MAX_FARMS = 10
MAX_SCALE = 14555          # the printed farms map is never farther out than 1:14,555 (the scale denominator never above this)


def farms_in_view(run_dir, extent, extent_crs):
    """The farms of the run that touch the given map extent: a list of dicts (attributes of the `farms` layer), largest cultivated area first.
    Returns None when the run has no farms layer or it has no planted-area columns (made before version 0.2.7)."""
    from qgis.core import QgsFeatureRequest, QgsGeometry
    fl = QgsVectorLayer(f"{os.path.join(run_dir, 'analysis.gpkg')}|layername=farms", "farms", "ogr")
    if not fl.isValid() or fl.fields().indexOf("planted") < 0:
        return None
    box = QgsCoordinateTransform(extent_crs, fl.crs(), QgsProject.instance()).transformBoundingBox(extent)
    g = QgsGeometry.fromRect(box)
    rows = []
    for f in fl.getFeatures(QgsFeatureRequest().setFilterRect(box)):
        if f.geometry() is not None and f.geometry().intersects(g):
            rows.append({k: f[k] for k in fl.fields().names() if k != "geometry"})
    rows.sort(key=lambda r: -(r.get("cultivated_ha") or 0))
    return rows


def farms_selected(run_dir):
    """The farms the user selected in the attribute table of this run's `farms` layer (the layer on the QGIS map): a list of dicts like farms_in_view.
    Returns None when the layer is not on the map or nothing is selected."""
    gp = os.path.normcase(os.path.abspath(os.path.join(run_dir, "analysis.gpkg")))
    for lyr in QgsProject.instance().mapLayers().values():
        if not isinstance(lyr, QgsVectorLayer) or "layername=farms" not in lyr.source():
            continue
        if os.path.normcase(os.path.abspath(lyr.source().split("|")[0])) != gp or lyr.selectedFeatureCount() == 0 or lyr.fields().indexOf("planted") < 0:
            continue
        rows = [{k: f[k] for k in lyr.fields().names() if k != "geometry"} for f in lyr.selectedFeatures()]
        rows.sort(key=lambda r: -(r.get("cultivated_ha") or 0))
        return rows
    return None


def _val(v):
    return None if v is None or (isinstance(v, float) and v != v) or str(v) == "NULL" else v


def print_farms(run_dir, out_pdf, rows, size=(210, 297)):
    """A4 PDF: the farms in `rows` (from farms_in_view, at most MAX_FARMS) on the NDVI map, labelled with the farm name, and a table of them.
    Returns None when it worked, or a text saying why not."""
    meta = _meta(run_dir)
    S = stats(run_dir)
    gp = os.path.join(run_dir, "analysis.gpkg")
    nd = results._ndvi_layer(run_dir)
    if nd is None:
        return "no_crops"
    prj = QgsProject.instance()
    names = ",".join("'" + str(r["farm"]).replace("'", "''") + "'" for r in rows)
    fl = QgsVectorLayer(f"{gp}|layername=farms", _both("lyr_farms"), "ogr")
    fl.setSubsetString(f'"farm" IN ({names})')
    fl.setRenderer(results.farm_renderer(lambda k: _both("farm_" + k)))
    nd.setName(_both("farmmap_ndvi"))
    ls = QgsPalLayerSettings(); ls.fieldName = "farm"
    tf = QgsTextFormat(); qf = QFont(FONT); qf.setBold(True); tf.setFont(qf); tf.setSize(9); tf.setColor(QColor("#0F172A"))
    buf = QgsTextBufferSettings(); buf.setEnabled(True); buf.setSize(1.0); buf.setColor(QColor("white")); tf.setBuffer(buf); ls.setFormat(tf)
    fl.setLabeling(QgsVectorLayerSimpleLabeling(ls)); fl.setLabelsEnabled(True)
    lyrs = [fl, nd]
    for l in lyrs:
        prj.addMapLayer(l, False)
    mem = None
    try:
        W, H = size
        lay = QgsPrintLayout(prj)
        lay.initializeDefaults()
        lay.pageCollection().page(0).setPageSize(QgsLayoutSize(W, H, MM))
        crs = QgsCoordinateReferenceSystem("EPSG:32638")
        ext = QgsCoordinateTransform(fl.crs(), crs, prj).transformBoundingBox(fl.extent())
        ext.scale(1.3)                    # a little room around the farms
        win = S.get("window", {})
        _label(lay, _both("farmmap_title", sep="\n"), 10, 6, W - 20, 14, 13, True, Qt.AlignmentFlag.AlignHCenter)
        _label(lay, f"{S.get('aoi', '')}   |   {win.get('start', '')}  →  {win.get('end', '')}", 10, 22, W - 20, 7, 10, False, Qt.AlignmentFlag.AlignHCenter)
        mh = 118
        mp = QgsLayoutItemMap(lay)
        mp.attemptMove(QgsLayoutPoint(10, 30, MM)); mp.attemptResize(QgsLayoutSize(W - 20, mh, MM))
        mp.setCrs(crs); mp.setLayers(lyrs); mp.setKeepLayerSet(True)
        mp.zoomToExtent(ext)
        if mp.scale() > MAX_SCALE:
            return f"too_far:{int(round(mp.scale(), -1))}"
        mp.setFrameEnabled(True)
        lay.addLayoutItem(mp)
        na = QgsLayoutItemPicture(lay)
        na.setPicturePath(":/images/north_arrows/layout_default_north_arrow.svg"); na.setLinkedMap(mp)
        na.attemptMove(QgsLayoutPoint(W - 28, 33, MM)); na.attemptResize(QgsLayoutSize(14, 14, MM))
        lay.addLayoutItem(na)
        sb = QgsLayoutItemScaleBar(lay)
        sb.setStyle("Single Box"); sb.setLinkedMap(mp); sb.setUnits(Qgis.DistanceUnit.Meters)
        sb.setHeight(3); sb.setNumberOfSegments(2); sb.setNumberOfSegmentsLeft(0)
        wm = mp.extent().width()
        sb.setUnitsPerSegment(next((v for v in (50, 100, 200, 250, 500, 1000, 2000, 5000) if v >= wm / 5), 10000)); sb.setUnitLabel("m")
        sb.setTextFormat(_fmt(8))
        sb.attemptMove(QgsLayoutPoint(14, 30 + mh - 11, MM))
        lay.addLayoutItem(sb)
        sc = _label(lay, f"1:{int(round(mp.scale(), -1)):,}", 12, 32, 22, 6, 8, True, Qt.AlignmentFlag.AlignLeft)
        sc.setBackgroundEnabled(True); sc.setBackgroundColor(QColor(255, 255, 255, 215)); sc.setMarginX(1.5)
        lg = QgsLayoutItemLegend(lay)
        lg.setLinkedMap(mp); lg.setAutoUpdateModel(False)
        root = lg.model().rootGroup(); root.clear()
        for l in lyrs:
            node = root.addLayer(l)
            if l is nd:                       # hide the "Band 1 (Gray)" line, keep the colour ramp
                try:
                    from qgis.core import QgsMapLayerLegendUtils
                    QgsMapLayerLegendUtils.setLegendNodeOrder(node, [i for i in range(1, len(lg.model().layerLegendNodes(node)))] or [0])
                    lg.model().refreshLayerLegend(node)
                except Exception:
                    pass
        lg.setTitle(_both("print_legend")); lg.setBackgroundEnabled(False)
        lg.setColumnCount(2); lg.setSplitLayer(True); lg.setEqualColumnWidth(True)
        for sty, size_, bold in ((_LegendStyle.Title, 10, True), (_LegendStyle.Group, 8, True), (_LegendStyle.Subgroup, 8, True), (_LegendStyle.SymbolLabel, 8, False)):
            lg.rstyle(sty).setTextFormat(_fmt(size_, bold))
        lg.attemptMove(QgsLayoutPoint(10, 151, MM))
        lay.addLayoutItem(lg)
        # the table
        mem = QgsVectorLayer("None", "farms_table", "memory")
        pr = mem.dataProvider()
        pr.addAttributes([_text_field(c) for c in "abcdefgh"])
        mem.updateFields()
        fs = []
        for r in rows:
            f = QgsFeature(mem.fields())
            ha, du, pc, nv = (_val(r.get(k)) for k in ("cultivated_ha", "cultivated_dunum", "cultivated_pct", "ndvi_mean_cultivated"))
            dts = _val(r.get("image_dates")) or "-"
            f.setAttributes([str(r["farm"]), str(int(r.get("planted") or 0)), "-" if ha is None else f"{ha:,.1f}", "-" if du is None else f"{du:,.0f}", "-" if pc is None else f"{pc:.0f}%",
                             "-" if nv is None else f"{nv:.2f}", dts, f"{int(r.get('pivots_inside') or 0)} / {int(r.get('pivots_partial') or 0)}"])
            fs.append(f)
        pr.addFeatures(fs)
        prj.addMapLayer(mem, False)
        tb = QgsLayoutItemAttributeTable(lay)
        tb.setSource(_ContentSource.LayerAttributes); tb.setVectorLayer(mem)
        cols = []
        for attr, key, w in (("a", "fm_col_farm", 22), ("b", "fm_col_pl", 14), ("c", "fm_col_ha", 15), ("d", "fm_col_du", 16), ("e", "fm_col_pct", 16), ("f", "fm_col_ndvi", 13), ("g", "fm_col_dates", 50), ("h", "fm_col_piv", 24)):
            c = QgsLayoutTableColumn(); c.setAttribute(attr); c.setHeading(_both(key, sep="\n")); c.setWidth(w); cols.append(c)
        tb.setColumns(cols)
        tb.setContentTextFormat(_fmt(7.5)); tb.setHeaderTextFormat(_fmt(7.5, True))
        tb.setShowGrid(True); tb.setCellMargin(1.4)
        lay.addMultiFrame(tb)
        fr = QgsLayoutFrame(lay, tb)
        th = 10 + 6.2 * len(rows)
        fr.attemptSetSceneRect(QRectF(10, 194, W - 20, th))
        tb.addFrame(fr)
        pmin = float((meta.get("params") or {}).get("contract_partial_min_pct", 10))
        _label(lay, _both("farmmap_note", sep="\n", p=pmin), 10, 194 + th + 3, W - 20, 12, 6.5)
        _label(lay, "Sentinel-2 L2A (ESA/Copernicus) via Microsoft Planetary Computer  |  CropMonitor " + str(S.get("version", "")) + "  |  " + str(S.get("made", "")), 10, 289, W - 20, 5, 6)
        ex = QgsLayoutExporter(lay)
        st = QgsLayoutExporter.PdfExportSettings(); st.dpi = 200
        res = ex.exportToPdf(out_pdf, st)
        return None if res == QgsLayoutExporter.ExportResult.Success else f"export_failed:{res}"
    finally:
        for l in lyrs + ([mem] if mem is not None else []):
            prj.removeMapLayer(l.id())
