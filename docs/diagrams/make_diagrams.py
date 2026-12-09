"""Draws the CropMonitor diagrams as HTML (Anbar guide look: Cairo, slate and chapter colours), then Chrome makes the PNG files.

    python make_diagrams.py            writes D1..D6 .html here
    (then) chrome --headless --screenshot ...   see shot.ps1

Boxes are HTML (so Arabic mixed with English terms lays out correctly); the arrows are one SVG under them. Reading direction is right to left.
"""
import html
import os

SLATE, TEAL, PURPLE, BLUE, ORANGE, RED, GREEN = "#37474F", "#00796B", "#6A1B9A", "#1565C0", "#E65100", "#C62828", "#2E7D32"
TINT = {SLATE: "#ECEFF1", TEAL: "#E0F2F1", PURPLE: "#F3E5F5", BLUE: "#E3F2FD", ORANGE: "#FFF3E0", RED: "#FFEBEE", GREEN: "#E8F5E9"}
OUT = os.path.dirname(os.path.abspath(__file__))


class D:
    def __init__(self, fname, title, sub, w, h, accent=SLATE):
        self.fname, self.title, self.sub, self.w, self.h, self.accent = fname, title, sub, w, h, accent
        self.nodes, self.boxes, self.edges, self.lanes, self.notes, self.raws = {}, [], [], [], [], []

    def lane(self, y, h, label, color):
        self.lanes.append((y, h, label, color))

    def box(self, id, x, y, w, h, head, body="", color=SLATE, mono="", kind="step"):
        self.nodes[id] = (x, y, w, h)
        self.boxes.append((id, x, y, w, h, head, body, color, kind, mono))

    def edge(self, a, b, sa="l", sb="r", via=(), label="", dashed=False, color="#546E7A", lp=None):
        self.edges.append((a, b, sa, sb, via, label, dashed, color, lp))

    def raw(self, html_text):
        self.raws.append(html_text)

    def note(self, x, y, w, text, color=SLATE):
        self.notes.append((x, y, w, text, color))

    def _pt(self, id, side):
        x, y, w, h = self.nodes[id]
        return {"l": (x, y + h / 2), "r": (x + w, y + h / 2), "t": (x + w / 2, y), "b": (x + w / 2, y + h)}[side]

    def _path(self, a, b, sa, sb, via):
        p0, p1 = self._pt(a, sa), self._pt(b, sb)
        pts = [p0] + list(via) + [p1]
        if not via:
            if sa in "lr" and sb in "lr":
                mx = (p0[0] + p1[0]) / 2
                pts = [p0, (mx, p0[1]), (mx, p1[1]), p1] if p0[1] != p1[1] else [p0, p1]
            elif sa in "tb" and sb in "tb":
                my = (p0[1] + p1[1]) / 2
                pts = [p0, (p0[0], my), (p1[0], my), p1] if p0[0] != p1[0] else [p0, p1]
            elif sa in "lr":
                pts = [p0, (p1[0], p0[1]), p1]
            else:
                pts = [p0, (p0[0], p1[1]), p1]
        return pts

    def write(self):
        svg = [f'<svg width="{self.w}" height="{self.h}" style="position:absolute;left:0;top:0"><defs>'
               '<marker id="ar" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="#546E7A"/></marker></defs>']
        for y, h, label, color in self.lanes:
            svg.append(f'<rect x="20" y="{y}" width="{self.w - 40}" height="{h}" rx="10" fill="{TINT[color]}" stroke="{color}" stroke-opacity=".35"/>')
        for a, b, sa, sb, via, label, dashed, color, lp in self.edges:
            pts = self._path(a, b, sa, sb, via)
            d = "M" + " L".join(f"{x:.1f} {y:.1f}" for x, y in pts)
            svg.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="2" {"stroke-dasharray=\"7 5\"" if dashed else ""} marker-end="url(#ar)"/>')
        svg.append("</svg>")
        parts = ["".join(svg)]
        for y, h, label, color in self.lanes:
            parts.append(f'<div class="lane" style="top:{y + 8}px;right:34px;color:{color}">{label}</div>')
        for id, x, y, w, h, head, body, color, kind, mono in self.boxes:
            cls = {"step": "step", "data": "data", "out": "out", "dec": "dec"}[kind]
            bg = "#fff" if kind != "data" else TINT[color]
            parts.append(f'<div class="bx {cls}" style="left:{x}px;top:{y}px;width:{w}px;height:{h}px;border-color:{color};background:{bg}"><div class="hd" style="color:{color}">{head}</div>'
                         f'{"<div class=bd>" + body + "</div>" if body else ""}{"<div class=mn>" + html.escape(mono) + "</div>" if mono else ""}</div>')
        for a, b, sa, sb, via, label, dashed, color, lp in self.edges:
            if label:
                pts = self._path(a, b, sa, sb, via)
                if lp:
                    lx, ly = lp
                else:
                    (x0, y0), (x1, y1) = pts[0], pts[1]
                    if abs(y0 - y1) < 1:
                        lx, ly = (x0 + x1) / 2, y0 - 15
                    else:
                        lx, ly = x0 + 16, (y0 + y1) / 2
                parts.append(f'<div class="el" style="left:{lx:.0f}px;top:{ly:.0f}px">{label}</div>')
        parts.extend(self.raws)
        for x, y, w, text, color in self.notes:
            parts.append(f'<div class="nt" style="left:{x}px;top:{y}px;width:{w}px;border-color:{color};color:{color}">{text}</div>')
        page = f"""<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><title>{html.escape(self.title)}</title><style>
*{{box-sizing:border-box}} body{{margin:0;background:#fff;font-family:Cairo,'Segoe UI',sans-serif;color:#263238}}
.cv{{position:relative;width:{self.w}px;height:{self.h}px;overflow:hidden}}
.top{{position:absolute;left:0;top:0;width:{self.w}px;height:92px;background:{self.accent};color:#fff;padding:12px 34px}}
.top h1{{margin:0;font-size:27px;font-weight:800;line-height:1.3}} .top p{{margin:2px 0 0;font-size:15px;opacity:.9;line-height:1.35}}
.bx{{position:absolute;border:2px solid;border-radius:9px;padding:8px 10px;overflow:hidden;text-align:center}} .bx.dec{{padding:14px 22px}} .bx.dec{{border-radius:22px;border-style:dashed}} .bx.out{{border-width:3px}}
.hd{{font-weight:700;font-size:18px;line-height:1.3}} .bd{{font-size:15px;line-height:1.35;margin-top:3px;color:#37474F}} .mn{{font-family:Consolas,monospace;font-size:13.5px;color:#455A64;margin-top:3px;direction:ltr;white-space:pre-line;overflow-wrap:anywhere}}
.lane{{position:absolute;font-weight:800;font-size:18px}} .el{{position:absolute;transform:translate(-50%,-50%);white-space:nowrap;text-align:center;font-size:13px;font-weight:800;color:#37474F;background:#fff;border-radius:4px;line-height:1.2;padding:0 3px}}
.nt{{position:absolute;border:1.5px solid;border-radius:8px;padding:6px 10px;font-size:15px;line-height:1.4;background:#fff}}
</style></head><body><div class="cv"><div class="top"><h1>{self.title}</h1><p>{self.sub}</p></div>{"".join(parts)}</div></body></html>"""
        open(os.path.join(OUT, self.fname), "w", encoding="utf-8").write(page)


C5 = [1210, 920, 630, 340, 50]   # five columns, right to left, width 250, gap 40
BW = 250


def d1():
    d = D("D1_overview.html", "كيف تشتغل الأداة من الضغط على Run إلى الخارطة", "CropMonitor: من QGIS إلى الأداة إلى النتائج. تقرأ من اليمين إلى اليسار", 1500, 900, SLATE)
    d.lane(104, 190, "١. في QGIS (الإضافة)", BLUE)
    d.lane(334, 190, "٢. الأداة (Python، بيئة خاصة بالمستخدم)", TEAL)
    d.lane(564, 190, "٣. وين تنحفظ النتائج", ORANGE)
    H = 140
    ya, yb, yc = 148, 378, 608
    d.box("a1", C5[0], ya, BW, H, "اختر المنطقة والموسم والسنة", "ناحية أو قضاء أو طبقة. السنة من 2017 لليوم، وما تنختار تواريخ بالمستقبل.", BLUE)
    d.box("a2", C5[1], ya, BW, H, "افحص الصور (اختياري)", "Check images online يسأل الكتالوج. Sentinel Explorer تشوف بيه الصور والغيوم.", BLUE)
    d.box("a3", C5[2], ya, BW, H, "Check plan", "شنو موجود على جهازك وشنو ناقص، مع تخمين الحجم والوقت. ما ينزّل شي.", BLUE)
    d.box("a4", C5[3], ya, BW, H, "Run", "يشغّل الخطة والتنزيل والتحليل. تكدر توقف وتكمل بعدين.", BLUE)
    d.box("b1", C5[0], yb, BW, H, "الخطة", "تقسم المنطقة لبلوكات 20 كم (E380N3700) وتفحص الكاش: كل بلوك وفترة موجود أو ناقص.", TEAL)
    d.box("b2", C5[1], yb, BW, H, "تنزيل الناقص بس", "من Planetary Computer: أنظف التواريخ، تُقصّ على البلوك وتتحول لمؤشرات (NDVI, SAVI).", TEAL)
    d.box("b3", C5[2], yb, BW, H, "التحليل: 10 مراحل", "مركّب NDVI، ماء، بقع، محاور، علامات مراجعة، وادي، والفئات النهائية. ينعاد فقط اللي تغيّر.", TEAL)
    d.box("b4", C5[3], yb, BW, H, "التقرير والأرقام", "report.html وأرقام المنطقة المختارة. إذا فشل ما يوقف التحليل.", TEAL)
    d.box("b5", C5[4], yb, BW, H, "المحصلة", "مجلد تشغيل كامل وطبقات جاهزة بالخارطة (مجموعة CropMonitor)", TEAL, kind="out")
    d.box("c0", C5[0], yc, BW, H, "الصور تبقى عندك", "الصور الفضائية ما ترفع لأي سيرفر. إذا قررتم الرفع، المشتقات بس.", SLATE)
    d.box("c1", C5[1], yc, BW, H, "الكاش (مشترك)", "صور البلوكات والمركّبات والطبقات المساعدة. يُستخدم لأي منطقة تحتاج نفس البلوكات والفترة.", ORANGE, "cache/", kind="data")
    d.box("c2", C5[2], yc, BW, H, "مجلد التشغيل", "الفئات، analysis.gpkg، الجداول، report.html، وخارطة PDF.", ORANGE, "results/<run_name>/", kind="data")
    d.box("c3", C5[3], yc, BW, H, "طبقات QGIS", "مجموعة تنفتح تلقائياً وبيها الطبقات منسّقة، وزر Print map لخارطة A4.", ORANGE, "CropMonitor: <run_name>", kind="data")
    d.box("c4", C5[4], yc, BW, H, "GeoNode (يدوي)", "تُرفع يدوياً من مجلد التشغيل: مشتقات مختارة بس، بدون صور.", ORANGE, kind="data")
    for a, b in (("a1", "a2"), ("a2", "a3"), ("a3", "a4"), ("b1", "b2"), ("b2", "b3"), ("b3", "b4"), ("b4", "b5")):
        d.edge(a, b, "l", "r")
    gap = 314
    d.edge("a4", "b1", "b", "r", via=[(C5[3] + BW / 2, gap), (1472, gap), (1472, yb + H / 2)], label="Run", lp=(C5[3] + BW / 2 + 60, gap - 13))
    d.edge("b2", "c1", "b", "t", dashed=True)
    d.edge("b3", "c2", "b", "t", dashed=True)
    d.edge("c2", "c3", "l", "r", dashed=True)
    d.edge("c3", "c4", "l", "r", dashed=True, label="اختياري", lp=((C5[3] + C5[4] + BW) / 2, yc + H / 2 - 15))
    d.note(40, 775, 1420, "<b>ملاحظة:</b> الصور الفضائية نفسها تبقى بالكاش على جهازك ولا ترفع لأي سيرفر. اللي يُرفع (إذا قررتم) هو النتائج المشتقة فقط: خرائط الفئات والمحاور والأرقام.", SLATE)
    d.note(40, 833, 1420, "<b>الأداة مسودة:</b> كل الحدود افتراضات وما انقاست الدقة بعد. استخدم الأرقام لتخطيط الفحص الميداني وليس كإحصائيات نهائية.", RED)
    d.write()


def d2():
    d = D("D2_stages.html", "مراحل المعالجة العشر وما تحتاجه كل مرحلة", "تنعاد فقط المرحلة التي تغيّرت مدخلاتها أو حدودها والمراحل التي تعتمد عليها. التنزيل ما يتعاد أبداً", 1500, 1130, TEAL)
    rows = [
        ("1", "mosaic", "—", "أعلى NDVI لكل بكسل (10 م) من أنظف التواريخ، وكانون الثاني إذا اخترته.", "ndvi_peak_10m.tif, savi_peak_10m.tif", BLUE),
        ("2", "ancillary", "—", "ماء (JRC)، غطاء أرضي (WorldCover، IO LULC)، وارتفاعات DEM. تنزل مرة وحدة وتنحفظ.", "wet_sources_20m.tif, dem_20m.tif", ORANGE),
        ("3", "patches", "1", "بقع الأخضر المزروعة، بدون الصغيرة جداً.", "planted_patches", TEAL),
        ("4", "pivots", "1", "كشف الدوائر المحورية وقياس خضرتها.", "pivot_segments", TEAL),
        ("5", "water", "2", "ماء وبحيرات وأراضي رطبة (تصويت ثلاثة مصادر).", "water_wetland_20m.tif", ORANGE),
        ("6", "algae", "1، 5", "أخضر على الماء: طحالب أو قصب مرشحة.", "algae_reed_candidates", TEAL),
        ("7", "wetfeat", "2، 3، 4", "لكل بقعة ومحور: قرب الماء، رطوبة، عمران. علامات مراجعة وليست حذف.", "patches_wet, pivot_segments_wet", TEAL),
        ("8", "classes_pre", "1، 6، 7", "الفئات الأولية وعلامات المراجعة (ما عدا الوادي).", "winter_crops_pre", PURPLE),
        ("9", "wadi", "2، 8", "شرائط خضراء على مجرى جاف: علامة وادي من DEM وشكل القطعة.", "wadi_corridor_20m.tif", PURPLE),
        ("10", "classes", "8، 9", "الخريطة النهائية: محوري، محوري محتمل، حقل آخر، طحالب، أخضر حضري، مع علامات المراجعة.", "winter_classes.tif, winter_flags.tif", RED),
        ("+", "farms", "10", "اختياري: إذا حطيت طبقة مزارع يحسب المحاور لكل مزرعة.", "pivots_per_farm.csv", GREEN),
        ("+", "report", "10", "تقرير HTML وأرقام المنطقة المختارة، ومنها الخارطة المطبوعة.", "report.html, report_stats.json, areas.csv", GREEN),
    ]
    x0, w = 40, 1420
    # column widths, right to left: stage, needs, what, outputs
    cw = (270, 130, 600, 420)
    hy = 112
    heads = ("المرحلة", "تعتمد على", "شنو تسوي", "المخرجات (ملفات)")
    cells = []
    for h, wd in zip(heads, cw):
        cells.append(f'<div style="width:{wd}px;padding:0 12px;font-weight:800;color:#455A64;font-size:14px">{h}</div>')
    d.raw(f'<div style="position:absolute;left:{x0}px;top:{hy}px;width:{w}px;height:30px;display:flex;border-bottom:2px solid #90A4AE">{"".join(cells)}</div>')
    y = hy + 40
    rh = 68
    for n, name, need, what, out, color in rows:
        cells = [
            f'<div style="width:{cw[0]}px;padding:0 12px;display:flex;align-items:center;gap:10px"><span style="background:{color};color:#fff;border-radius:50%;width:30px;height:30px;display:inline-flex;align-items:center;justify-content:center;font-weight:800;font-size:15px;flex:none">{n}</span><span style="font-family:Consolas,monospace;font-weight:700;color:{color};font-size:15px;direction:ltr;unicode-bidi:isolate">{name}</span></div>',
            f'<div style="width:{cw[1]}px;padding:0 12px;display:flex;align-items:center;font-weight:700;font-size:15px;color:#455A64">{need}</div>',
            f'<div style="width:{cw[2]}px;padding:0 12px;display:flex;align-items:center;font-size:14px;line-height:1.4;color:#37474F">{what}</div>',
            f'<div style="width:{cw[3]}px;padding:0 12px;display:flex;align-items:center;font-family:Consolas,monospace;font-size:12.5px;color:#455A64;direction:ltr;text-align:left;overflow-wrap:anywhere">{out}</div>',
        ]
        d.raw(f'<div style="position:absolute;left:{x0}px;top:{y}px;width:{w}px;height:{rh - 8}px;display:flex;background:{TINT[color]};border-right:8px solid {color};border-radius:6px">{"".join(cells)}</div>')
        y += rh
    d.note(40, y + 14, 690, "<b>شلون يقرر إن مرحلة تنعاد؟</b> لكل مرحلة بصمة (fingerprint) من حدودها ومداخلها. إذا البصمة نفسها والملف موجود تنتخطى. تغيير حد واحد يعيد مرحلته والمراحل اللي تعتمد عليها بس.", TEAL)
    d.note(770, y + 14, 690, "<b>علامات المراجعة ليست استبعاداً:</b> قرب الماء، قصب، أرض رطبة صغيرة، أخضر طول الشتاء (يحتاج كانون الثاني)، وادي. المساحة تبقى محسوبة مزروعة، والعلامة تقول لشخص يروح يشوفها.", ORANGE)
    d.note(40, y + 124, 1420, "<b>المصادر:</b> Sentinel-2 L2A عبر Microsoft Planetary Computer؛ JRC Global Surface Water؛ ESA WorldCover؛ Impact Observatory / Esri land cover؛ Copernicus DEM GLO-30.", SLATE)
    d.write()


def d3():
    d = D("D3_download_cache.html", "التنزيل والكاش: شنو ينزل وشنو ما ينزل", "كل بلوك 20 كم وفترة زمنية يُنزَّل مرة واحدة ويُستخدم لأي منطقة تحتاجه", 1500, 910, BLUE)
    H = 140
    Y = [112, 287, 462, 637]
    d.box("start", C5[0], Y[0], BW, H, "Check plan أو Run", "المنطقة والفترة المختارة", SLATE)
    d.box("blocks", C5[1], Y[0], BW, H, "البلوكات", "المنطقة تتحول لبلوكات 20 كم، مثل E380N3700", BLUE)
    d.box("q1", C5[2], Y[0], BW, H, "البلوك والفترة بالكاش؟", "يطابق الفترة ومستوى المؤشرات", ORANGE, kind="dec")
    d.box("reuse", C5[3], Y[0], BW, H, "نعم: جاهز للتحليل", "ما ينزل شي. هذا أسرع طريق.", GREEN, kind="out")
    d.box("q2", C5[2], Y[1], BW, H, "وضع \"الموجود فقط\"؟", "خيار بلوحة الأداة", PURPLE, kind="dec")
    d.box("skip", C5[3], Y[1], BW, H, "نعم: يُتخطى البلوك", "ما ينزل شي، ويُذكر بالخطة كمتخطّى. يكمل الباقي.", PURPLE)
    d.box("search", C5[2], Y[2], BW, H, "لا: بحث بالكتالوج", "STAC على Planetary Computer: صور الفترة بغيوم أقل من 80%", BLUE)
    d.box("pick", C5[3], Y[2], BW, H, "أنظف التواريخ", "يرتب الأيام حسب الغيوم ويحتفظ بأنظف N تاريخ (quick: 3، عادي: 8)", BLUE)
    d.box("read", C5[4], Y[2], BW, H, "قراءة كل صورة مرة وحدة", "قص على البلوك، قناع غيوم وظل (SCL)، ثم NDVI و SAVI. الباندات الخام ما تنحفظ.", BLUE)
    d.box("scene", C5[4], Y[3], BW, H, "كاش الصور (scenes)", "int16 (القيمة × 10000)", ORANGE, "scenes/<block>/<item>_<level>.tif", kind="data")
    d.box("comp", C5[3], Y[3], BW, H, "المركّب (composite)", "لكل بلوك وفترة: أعلى NDVI وSAVI (basic) أو 9 باندات (full)", ORANGE, "composites/<start>_<end>/<block>_idx8.tif", kind="data")
    d.box("man", C5[2], Y[3], BW, H, "manifest.json", "فهرس: شنو موجود لأي بلوك وفترة وإعدادات", ORANGE, "cache/manifest.json", kind="data")
    d.box("done", C5[1], Y[3], BW, H, "جاهز للتحليل", "الأداة تقرأ من الكاش، مو من الإنترنت.", GREEN, kind="out")
    d.box("anc", C5[0], Y[2], BW, H, "طبقات مساعدة (ancillary)", "ماء و DEM لكل بلوك. تنزل مرة وحدة وتنحفظ.", ORANGE, "ancillary/wet20|dem20/<block>.tif", kind="data")
    d.box("tc", C5[1], Y[2], BW, H, "True colour (اختياري)", "صورة ملونة من أنظف 3 أيام، للعرض فقط.", BLUE, "<block>_tc.tif", kind="data")
    d.note(C5[1], Y[1] + 30, 540, "<b>يُحفظ بالكاش أيضاً:</b> هذه الطبقات تنزل بنفس الطريقة وتنحفظ بجانب المركّب، وما توقف الباقي.", SLATE)
    d.edge("start", "blocks"); d.edge("blocks", "q1"); d.edge("q1", "reuse", label="نعم")
    d.edge("q1", "q2", "b", "t", label="لا")
    d.edge("q2", "skip", "l", "r", label="نعم")
    d.edge("q2", "search", "b", "t", label="لا")
    d.edge("search", "pick"); d.edge("pick", "read")
    d.edge("read", "scene", "b", "t")
    d.edge("scene", "comp", "r", "l"); d.edge("comp", "man", "r", "l"); d.edge("man", "done", "r", "l")
    d.note(40, 830, 700, "<b>ليش النزول أخف من أول مرة؟</b> إذا نفس البلوكات والفترة موجودة، ما ينزل شي. وإذا فترة جديدة، تنزل فقط الصور اللي تحتاجها وبلوكات المنطقة اللي ما بالكاش.", BLUE)
    d.note(780, 830, 680, "<b>تخمين الحجم (تقريبي):</b> basic: مركّب حوالي 28 MB + 10 MB لكل تاريخ. full: 96 MB + 60 MB لكل تاريخ. لكل بلوك. القيم الحقيقية تتغير حسب الغيوم وعدد القطع.", ORANGE)
    d.write()


def d4():
    d = D("D4_naming_folders.html", "التسمية والتوزيع: بلوكات، ملفات، مجلدات، وطبقات QGIS", "أين يُحفظ كل شي وشلون يتسمى", 1500, 1100, ORANGE)
    d.lane(104, 190, "البلوكات", BLUE)
    d.lane(314, 215, "الكاش (مجلد واحد مشترك)", ORANGE)
    d.lane(549, 520, "نتائج التشغيل", TEAL)
    X4 = [1140, 790, 440, 90]
    W4 = 320
    d.box("g1", X4[0], 148, W4, 134, "رقم البلوك", "E380N3700 تعني الزاوية السفلية اليسرى: شرق 380 كم، شمال 3700 كم (UTM 38N، EPSG:32638). حجمه 20×20 كم.", BLUE, "E<east_km>N<north_km>")
    d.box("g2", X4[1], 148, W4, 134, "الفترة", "تتسمى start_end بالتاريخ. أي تغيير بالفترة يعني مركّب جديد.", BLUE, "2026-04-01_2026-04-30")
    d.box("g3", X4[2], 148, W4, 134, "مستوى المؤشرات", "basic: NDVI و SAVI فقط. full: 9 باندات تشمل الرطوبة والكلوروفيل. full يغطي basic.", BLUE, "basic | full")
    d.box("c1", X4[0], 358, W4, 150, "scenes/", "صورة واحدة مقصوصة على البلوك، int16 (×10000)، مؤشرات محسوبة فقط.", ORANGE, "scenes/E380N3700/<item>_basic.tif", kind="data")
    d.box("c2", X4[1], 358, W4, 150, "composites/", "مجلد لكل فترة وملف لكل بلوك (ndvi_peak أو idx8 أو tc).", ORANGE, "composites/<start>_<end>/E380N3700_idx8.tif", kind="data")
    d.box("c3", X4[2], 358, W4, 150, "ancillary/", "wet20 (ماء، غطاء) و dem20 (ارتفاعات) لكل بلوك بدقة 20 م.", ORANGE, "ancillary/wet20/E380N3700.tif", kind="data")
    d.box("c4", X4[3], 358, W4, 150, "manifest.json", "الفهرس اللي يقرأه Check plan. إذا انحذف ملف يدوياً، يُعاد تنزيله.", ORANGE, "cache/manifest.json", kind="data")
    d.box("nm", X4[0], 593, W4, 118, "اسم التشغيل", "المناطق المختارة + تاريخ البداية + وسوم الخيارات", TEAL, "Al-Garma_2026-04-01_jan_extra_cached")
    d.box("tg", X4[1], 593, W4, 118, "الوسوم", "_summer صيفي، _jan كانون الثاني، _farms مزارع، _extra رطوبة وكلوروفيل، _cached الموجود فقط", TEAL)
    d.box("r1", X4[0], 741, W4, 140, "ملفات الصور", "NDVI و SAVI والارتفاعات والماء، وكانون الثاني والمؤشرات الإضافية إذا اخترتها", TEAL, "ndvi_peak_10m.tif, savi_peak_10m.tif, jan_10m.tif, dem_20m.tif ...", kind="data")
    d.box("r2", X4[1], 741, W4, 140, "الفئات", "1 محوري، 2 محوري محتمل، 3 حقل آخر، 10 طحالب، 11 أخضر حضري. والعلامات (bits) بملف ثاني.", TEAL, "winter_classes.tif, winter_flags.tif", kind="data")
    d.box("r3", X4[2], 741, W4, 140, "analysis.gpkg", "طبقات: winter_crops، pivots، farms، winter_crops_pre، wadi_candidates، patches_wet وغيرها.", TEAL, "<run>/analysis.gpkg", kind="data")
    d.box("r4", X4[3], 741, W4, 140, "الأرقام والتقارير", "جداول المساحات والمحاور، ملخص التشغيل، التقرير، وخارطة PDF.", TEAL, "areas.csv, pivots.csv, report.html, map_<run>.pdf", kind="data")
    d.box("q1", X4[0], 911, W4, 140, "أسماء الطبقات بـ QGIS", "المجموعة CropMonitor: <اسم التشغيل>. فيها: Winter crops، Needs review، Pivots، Farms، Area boundary، Classes، NDVI peak (وغيرها اختيارية).", PURPLE)
    d.box("q2", X4[1], 911, W4, 140, "لغة الأسماء", "أسماء الطبقات بـ QGIS تتبع لغة اللوحة وقت التحميل. الملفات على القرص تبقى بالإنكليزي.", PURPLE)
    d.note(90, 928, 670, "<b>قاعدة الأسماء:</b> إنكليزي بحروف صغيرة وشرطة سفلية للملفات، بدون مسافات أو حروف عربية، حتى ما تخرب بـ GeoNode أو ArcGIS أو أي أداة.", SLATE)
    d.write()


def d5():
    d = D("D5_geonode.html", "اقتراح: ماذا نرفع على GeoNode وكيف نسميه", "اقتراح للمراجعة. ما رُفع شي لـ GeoNode. القرار النهائي لكم ولمدير المجموعة", 1500, 960, PURPLE)
    d.box("run", 1190, 130, 270, 150, "نتائج تشغيل مكتمل", "مجلد التشغيل على جهازك", SLATE, kind="data")
    d.box("pub", 780, 112, 360, 186, "طبقات للنشر (مقترح)", "<b>1. المحاصيل</b> (Polygon) من winter_crops<br><b>2. المحاور</b> (Polygon) من pivots<br><b>3. الفئات</b> (Raster) من winter_classes.tif<br><b>4. تقرير PDF</b> كوثيقة (Document)", GREEN)
    d.box("int", 370, 112, 360, 186, "داخلي (مجموعة الزراعة فقط)", "<b>المزارع والعقود</b> (بيانات أشخاص وعقود)<br><b>علامات المراجعة</b> (تفاصيل للفحص)<br><b>pivots_per_farm.csv</b>", ORANGE)
    d.box("no", 60, 112, 270, 186, "لا ترفع", "<b>صور NDVI و true colour والكاش</b> (مشتقة من الصور الفضائية)<br><b>analysis.gpkg كله</b> (مراحل وسيطة)", RED)
    d.edge("run", "pub", "l", "r"); d.edge("pub", "int", "l", "r", dashed=True); d.edge("int", "no", "l", "r", dashed=True)
    d.box("n1", 1030, 360, 430, 160, "نمط الاسم (name): تقني", "حروف صغيرة وأرقام وشرطة سفلية فقط، بدون عربي ومسافات. بدون حقل اسمه id.", BLUE, "crop_<season><year>_<area>_<product>")
    d.box("n2", 540, 360, 430, 160, "العنوان (Title): للقارئ", "إنكليزي + عربي، يذكر المنتج والمنطقة والموسم والسنة والإصدار. مثال عربي: المحاصيل الشتوية 2026 - الرمادي", BLUE, "Winter crops 2026 - Ramadi")
    d.box("n3", 60, 360, 430, 160, "أمثلة على الأسماء", "ثلاث طبقات لموسم واحد ومنطقة واحدة", BLUE, "crop_w2026_ramadi_crops\ncrop_w2026_ramadi_pivots\ncrop_w2026_ramadi_classes")
    d.box("m1", 1030, 575, 430, 160, "البيانات الوصفية", "Abstract: ماذا تمثل الطبقة والفترة. Category: زراعة. Keywords: crop, pivot, sentinel-2. Attribution: Sentinel-2 L2A (ESA/Copernicus). تنبيه: مسودة بدون دقة.", PURPLE)
    d.box("m2", 540, 575, 430, 160, "الصلاحيات (حسب مسار المجموعة)", "العضو يرفع لمجموعة الزراعة، مدير المجموعة يراجع (البيانات الوصفية) ثم يشارك من Share. الأدمن ليس خطوة بالمسار.", PURPLE)
    d.box("m3", 60, 575, 430, 160, "قبل الرفع", "جرّب طبقة صغيرة أولاً. رفع GeoPackage فشل سابقاً لأسباب غير معروفة بمنصتكم. اختبر الصيغة (GeoPackage أو Shapefile مضغوط) قبل الدفعة الكاملة.", RED)
    d.edge("pub", "n1", "b", "t", via=[(960, 330), (1245, 330), (1245, 360)], dashed=True)
    d.note(60, 790, 1400, "<b>أسئلة ما انحسمت:</b> هل خريطة المحاصيل عامة أو لمسجلي الدخول فقط؟ أي ترخيص (License) تضعون؟ هل تُرفع نسخة بحدود المناطق فقط (بدون حدود المزارع)؟ أي صيغة رفع تعمل عندكم؟", RED)
    d.note(60, 865, 1400, "الأسماء أعلاه اقتراح. أنظمة الأنبار الأخرى تستخدم بادئات مثل ws_ لطبقات الماء، فالبادئة crop_ تتناسب مع النمط، بس تأكدوا من النمط المعتمد عندكم.", SLATE)
    d.write()


def d6():
    d = D("D6_sentinel_explorer.html", "كيف يساعد Sentinel Explorer بتحديد الفترة وتقليل التنزيل", "قبل Run: شوف الصور بنفسك، ضيّق الفترة، وبعدين اضغط Check plan", 1500, 780, GREEN)
    Y = [112, 312]
    d.box("s1", C5[0], Y[0], BW, 170, "1. Check images online", "من اللوحة: عدد الصور والأيام وأفضل يوم وآخر صورة للمنطقة والفترة. يسأل الكتالوج بس.", BLUE)
    d.box("s2", C5[1], Y[0], BW, 170, "2. View in Sentinel Explorer", "يفتح الموقع. Find a Scene: تقويم بالصور المتاحة مع فلتر التاريخ ونسبة الغيوم.", GREEN)
    d.box("s3", C5[2], Y[0], BW, 170, "فيه أيام صافية فوق منطقتك؟", "افتح كل يوم: شوف الغيوم والغبار فوق الحقول، مو بس نسبة الصورة كلها.", ORANGE, kind="dec")
    d.box("s4", C5[3], Y[0], BW, 170, "نعم: ضيّق الفترة", "اختر مدى أقصر حول أفضل الأيام (مثلاً أسبوعين حول ذروة نيسان) بدل الشهر كله.", GREEN)
    d.box("s5", C5[2], Y[1], BW, 170, "لا: غيّر الموسم أو انتظر", "إذا الفترة كلها غيوم أو غبار، لا تنزل. جرّب فترة ثانية أو انتظر صور جديدة.", RED)
    d.box("s6", C5[3], Y[1], BW, 170, "3. Check plan", "يبيّن عدد التواريخ والحجم المتوقع بعد التضييق. قارنه بالفترة الأطول.", BLUE)
    d.box("s7", C5[4], Y[1], BW, 170, "4. Run", "ينزل فقط الناقص. وضع Quick يستخدم 3 تواريخ بدل 8.", SLATE)
    d.box("t1", C5[0], Y[1], BW, 190, "كم يوفّر التضييق؟", "التواريخ لكل بلوك = الأقل من 8 ومن (أيام الفترة × 0.4). فترة 30 يوم: 8، و14 يوم: 6، و10 أيام: 4، و7 أيام: 3. هذا تقدير الأداة، والحقيقي يختلف.", SLATE, kind="data")
    d.edge("s1", "s2"); d.edge("s2", "s3"); d.edge("s3", "s4", label="نعم")
    d.edge("s3", "s5", "b", "t", label="لا")
    d.edge("s4", "s6", "b", "t"); d.edge("s6", "s7", "l", "r")
    d.note(40, 560, 700, "<b>أين التوفير الحقيقي؟</b> بالتواريخ المستخدمة (حوالي 10 MB لكل تاريخ بالمستوى basic) وبوضع Quick. المركّب نفسه (حوالي 28 MB لكل بلوك) ما يتغير بتضييق الفترة.", GREEN)
    d.note(780, 560, 680, "<b>تحذير (تخمين):</b> المحاصيل الشتوية تبلغ ذروتها بنيسان. تضييق الفترة كثير ممكن يفوّت الذروة ويقلل المزروع. لا تضيّق أقل من أسبوعين حول منتصف نيسان إلا بعد تجربة.", ORANGE)
    d.note(40, 690, 1420, "Sentinel-2 Explorer من Esri: وضع \"Find a Scene\" يعرض تقويم بالصور المتاحة مع فلتر التاريخ والغيوم، ويمكن النقر على أي نقطة لمعرفة التاريخ وقيم NDVI. نسبة الغيوم (بالأداة وبالموقع) للصورة كلها وليست لمنطقتك فقط.", SLATE)
    d.write()


if __name__ == "__main__":
    for f in (d1, d2, d3, d4, d5, d6):
        f()
    print("written")
