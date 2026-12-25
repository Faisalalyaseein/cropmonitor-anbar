"""Makes template.qgz: the form and map of the field visit project (server/visits.py fills in visits.gpkg).

Run with QGIS's Python, only when the form changes:
  python-qgis-ltr.bat build_template.py <a visits.gpkg made by visits.write_gpkg> <where to write template.qgz>
The gpkg must hold the columns the server writes; its rows are not kept in the project.
"""
import os
import re
import shutil
import sys
import tempfile
import zipfile

from qgis.core import (
    Qgis, QgsApplication, QgsAttributeEditorContainer, QgsAttributeEditorField, QgsCoordinateReferenceSystem,
    QgsDefaultValue, QgsEditorWidgetSetup, QgsExpression, QgsFieldConstraints, QgsFillSymbol, QgsMapLayer,
    QgsMarkerSymbol, QgsOptionalExpression, QgsPalLayerSettings, QgsProject, QgsRasterLayer, QgsRuleBasedRenderer,
    QgsSingleSymbolRenderer, QgsTextBufferSettings, QgsTextFormat, QgsVectorLayer, QgsVectorLayerSimpleLabeling)
from qgis.PyQt.QtGui import QColor

REACHED = [("وصلت للمكان", "yes"), ("شفته من بعيد", "seen"), ("ما وصلت", "no")]
IRRIGATION = [("محوري", "pivot"), ("مرشات", "sprinkler"), ("سيحي", "surface"), ("تنقيط", "drip"), ("غير معروف", "unknown")]


def publish(source, target):
    """The template goes out with the plugin: nothing about this computer or its user stays in it."""
    with zipfile.ZipFile(source) as z, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as out:
        for name in z.namelist():
            if not name.endswith(".qgs"):
                continue                                                   # auxiliary storage: not needed
            text = z.read(name).decode("utf-8")
            text = re.sub(r' (saveUser|saveUserFull)="[^"]*"', "", text)
            text = re.sub(r"<author>.*?</author>", "<author></author>", text, flags=re.S)
            text = text.replace(os.path.dirname(source).replace("\\", "/"), ".")
            out.writestr("CropMonitor_Visits.qgs", text)


def build(gpkg_source, target):
    folder = tempfile.mkdtemp()
    gpkg = os.path.join(folder, "visits.gpkg")
    shutil.copy2(gpkg_source, gpkg)
    project = QgsProject.instance()
    project.clear()
    project.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
    project.setFileName(os.path.join(folder, "CropMonitor_Visits.qgz"))
    project.setTitle("قائمة زيارة ميدانية")

    def table(name, title):
        layer = QgsVectorLayer(f"{gpkg}|layername={name}", title, "ogr")
        if not layer.isValid():
            sys.exit("missing layer " + name)
        return layer

    points, outlines = table("visits", "أماكن الزيارة"), table("outlines", "حدود الأماكن")
    classes, crops = table("list_cls", "list_cls"), table("list_crop", "list_crop")
    osm = QgsRasterLayer("type=xyz&url=https://tile.openstreetmap.org/%7Bz%7D/%7Bx%7D/%7By%7D.png&zmax=19&zmin=0",
                         "خارطة الطرق (تحتاج إنترنت)", "wms")
    esri = QgsRasterLayer("type=xyz&url=https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/"
                          "tile/%7Bz%7D/%7By%7D/%7Bx%7D&zmax=19&zmin=0", "صورة جوية (تحتاج إنترنت)", "wms")
    root = project.layerTreeRoot()
    for layer in (points, outlines, esri, osm, classes, crops):       # top to bottom
        project.addMapLayer(layer, False)
        root.addLayer(layer)
    root.findLayer(osm.id()).setItemVisibilityChecked(False)
    for layer in (outlines, esri, osm, classes, crops):
        layer.setFlags(QgsMapLayer.LayerFlag(int(layer.flags()) & ~int(QgsMapLayer.LayerFlag.Identifiable)))
        if isinstance(layer, QgsVectorLayer):
            layer.setReadOnly(True)

    def marker(fill):
        return QgsMarkerSymbol.createSimple({"name": "circle", "color": fill, "outline_color": "255,255,255",
                                             "outline_width": "0.7", "size": "6"})

    base = QgsRuleBasedRenderer.Rule(None)
    for label, expr, colour in [("بعده ما انزار", "\"reached\" IS NULL", "230,81,0"),
                                ("انزار", "\"reached\" IN ('yes','seen')", "21,101,192"),
                                ("ما وصلوا إله", "\"reached\" = 'no'", "97,97,97")]:
        rule = QgsRuleBasedRenderer.Rule(marker(colour))
        rule.setLabel(label)
        rule.setFilterExpression(expr)
        base.appendChild(rule)
    points.setRenderer(QgsRuleBasedRenderer(base))
    outlines.setRenderer(QgsSingleSymbolRenderer(QgsFillSymbol.createSimple(
        {"style": "no", "outline_color": "255,214,0", "outline_width": "0.8"})))

    fmt = QgsTextFormat()
    fmt.setSize(12)
    fmt.setColor(QColor("#111111"))
    halo = QgsTextBufferSettings()
    halo.setEnabled(True)
    halo.setSize(1.4)
    halo.setColor(QColor("#ffffff"))
    fmt.setBuffer(halo)
    labels = QgsPalLayerSettings()
    labels.fieldName = '"no"'
    labels.isExpression = True
    labels.setFormat(fmt)
    labels.placement = Qgis.LabelPlacement.OrderedPositionsAroundPoint
    labels.dist = 2.5
    points.setLabeling(QgsVectorLayerSimpleLabeling(labels))
    points.setLabelsEnabled(True)
    points.setDisplayExpression("\"no\" || '. ' || coalesce(\"why_ar\", '')")

    idx = points.fields().indexOf

    def widget(name, kind, config):
        points.setEditorWidgetSetup(idx(name), QgsEditorWidgetSetup(kind, config))

    text = {"IsMultiline": False, "UseHtml": False}
    for name in ("why_ar", "season_ar", "nahia_ar", "muqataa", "parcel", "contract_no", "holder", "observer"):
        widget(name, "TextEdit", text)
    for name in ("fid", "vid", "kind", "uid", "contract_uid", "season", "year"):
        widget(name, "Hidden", {})
    widget("reached", "ValueMap", {"map": [{label: code} for label, code in REACHED]})
    widget("irr", "ValueMap", {"map": [{label: code} for label, code in IRRIGATION]})
    for name, layer, key, value in (("cls", classes, "code", "label"), ("crop", crops, "name", "name")):
        widget(name, "ValueRelation", {"Layer": layer.id(), "LayerName": layer.name(), "LayerSource": "./visits.gpkg|layername=" + layer.name(),
                                       "LayerProviderName": "ogr", "Key": key, "Value": value, "AllowNull": True,
                                       "OrderByValue": False, "AllowMulti": False, "NofColumns": 1,
                                       "UseCompleter": False, "FilterExpression": ""})
    widget("photo", "ExternalResource", {"DocumentViewer": 1, "DocumentViewerHeight": 0, "DocumentViewerWidth": 0,
                                         "FileWidget": True, "FileWidgetButton": True, "FileWidgetFilter": "",
                                         "RelativeStorage": 1, "StorageAuthConfigId": "", "StorageMode": 0,
                                         "StorageType": ""})
    widget("note", "TextEdit", {"IsMultiline": True, "UseHtml": False})
    widget("visit_time", "DateTime", {"allow_null": True, "calendar_popup": True, "display_format": "yyyy-MM-dd HH:mm",
                                      "field_format": "yyyy-MM-dd HH:mm:ss", "field_format_overwrite": True,
                                      "field_iso_format": False})

    aliases = {"no": "الرقم", "why_ar": "سبب الزيارة", "season_ar": "الموسم", "nahia_ar": "الناحية", "muqataa": "المقاطعة",
               "parcel": "القطعة", "contract_no": "رقم العقد", "holder": "اسم المتعاقد", "area_dunum": "المساحة (دونم)",
               "reached": "وصلت للمكان؟", "cls": "شنو موجود بالأرض؟", "crop": "المحصول", "irr": "طريقة الري",
               "photo": "صورة", "note": "ملاحظة", "observer": "اسم الزائر", "visit_time": "وقت الزيارة (تلقائي)"}
    for name, alias in aliases.items():
        points.setFieldAlias(idx(name), alias)

    config = points.editFormConfig()
    for name in ("no", "why_ar", "season_ar", "nahia_ar", "muqataa", "parcel", "contract_no", "holder", "area_dunum",
                 "visit_time"):
        config.setReadOnly(idx(name), True)
    config.setLayout(Qgis.AttributeFormLayout.DragAndDrop)
    config.clearTabs()
    top = config.invisibleRootContainer()

    def field(parent, name):
        parent.addChildElement(QgsAttributeEditorField(name, idx(name), parent))

    def group(title, visible_when=None, show_label=True, parent=None):
        parent = parent or top
        box = QgsAttributeEditorContainer(title, parent)
        box.setType(Qgis.AttributeEditorContainerType.GroupBox)
        box.setShowLabel(show_label)
        if visible_when:
            box.setVisibilityExpression(QgsOptionalExpression(QgsExpression(visible_when), True))
        parent.addChildElement(box)
        return box

    for name in ("no", "why_ar", "reached"):
        field(top, name)
    answer = group("شنو شفت؟", "\"reached\" IN ('yes','seen')")
    field(answer, "cls")
    field(group("المحصول", "\"cls\" = 'ANN'", False, answer), "crop")
    field(answer, "irr")
    field(answer, "photo")
    field(top, "note")
    place = group("المكان")
    for name in ("season_ar", "area_dunum", "nahia_ar", "muqataa", "parcel", "contract_no", "holder", "observer",
                 "visit_time"):
        field(place, name)
    points.setEditFormConfig(config)

    points.setDefaultValueDefinition(idx("visit_time"), QgsDefaultValue('coalesce("visit_time", now())', True))
    points.setDefaultValueDefinition(idx("observer"),
                                     QgsDefaultValue("coalesce(\"observer\", @mergin_username)", True))

    soft = QgsFieldConstraints.ConstraintStrength.ConstraintStrengthSoft
    hard = QgsFieldConstraints.ConstraintStrength.ConstraintStrengthHard
    points.setFieldConstraint(idx("vid"), QgsFieldConstraints.Constraint.ConstraintNotNull, hard)   # no new points
    for name, expr, message in [
            ("reached", "\"reached\" IS NOT NULL", "اختار: وصلت لو لا"),
            ("cls", "coalesce(\"reached\",'') NOT IN ('yes','seen') OR \"cls\" IS NOT NULL", "اختار شنو موجود بالأرض"),
            ("crop", "coalesce(\"cls\",'') <> 'ANN' OR \"crop\" IS NOT NULL", "اختار المحصول")]:
        points.setConstraintExpression(idx(name), expr, message)
        points.setFieldConstraint(idx(name), QgsFieldConstraints.Constraint.ConstraintExpression, soft)

    project.writeEntry("Paths", "/Absolute", False)
    project.writeEntry("Mergin", "PhotoQuality", 2)
    if not project.write():
        sys.exit("could not write the project")
    publish(project.fileName(), target)
    print("written", target)


if __name__ == "__main__":
    app = QgsApplication([], False)
    app.initQgis()
    build(sys.argv[1], sys.argv[2])
    app.exitQgis()
