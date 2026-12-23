"""D7: how the analysis, the dashboard and its outputs fit together. Same look as D1..D6 (make_diagrams.py).

    python make_d7.py      writes D7_architecture.html; Chrome then makes the PNG (see shot.ps1 for the command)
"""
from make_diagrams import BLUE, BW, C5, D, ORANGE, PURPLE, RED, SLATE, TEAL


def d7():
    d = D("D7_architecture.html", "معمارية العمل: من صورة القمر الصناعي إلى خارطة العقد",
          "التحليل مرة لكل منطقة وموسم، واللوحة تقرأ نتائجه من هذا الجهاز. تقرأ من اليمين إلى اليسار", 1500, 860, SLATE)
    d.lane(104, 190, "١. التحليل (الإضافة داخل QGIS)", BLUE)
    d.lane(334, 190, "٢. لوحة المتابعة (على هذا الجهاز، بالمتصفح)", TEAL)
    d.lane(564, 190, "٣. المخرجات", ORANGE)
    H = 140
    ya, yb, yc = 148, 378, 608
    d.box("s2", C5[0], ya, BW, H, "صور Sentinel-2", "مجانية من Planetary Computer. تنزل مرة واحدة لكل بلوك وفترة.", BLUE)
    d.box("cache", C5[1], ya, BW, H, "الكاش", "صور البلوكات المحسوبة، ولا تنزل مرتين.", BLUE, "cache/", kind="data")
    d.box("engine", C5[2], ya, BW, H, "المحرك: 10 مراحل", "يكشف المزروع والمحاور وعلامات المراجعة.", BLUE)
    d.box("results", C5[3], ya, BW, H, "نتائج التشغيل", "مجلد لكل تشغيل. لا يتغير بعد ذلك.", BLUE, "results/<run_name>/", kind="data")
    d.box("contracts", C5[0], yb, BW, H, "ملف العقود", "يُقرأ فقط ولا يُكتب عليه. المعرف unit_uuid.", PURPLE, "contracts.gpkg", kind="data")
    d.box("prepare", C5[1], yb, BW, H, "تجهيز البيانات", "آخر تشغيل لكل منطقة وموسم، مقصوص على حدود العقود.", TEAL)
    d.box("data", C5[2], yb, BW, H, "بيانات اللوحة", "الحقول والعقود وصور العرض. تُبنى من جديد عند تغير النتائج.", TEAL, "dashboard/", kind="data")
    d.box("web", C5[3], yb, BW, H, "السيرفر المحلي والمتصفح", "127.0.0.1 فقط: إحصائيات وخارطة وعقود.", TEAL)
    d.box("edits", C5[4], yb, BW, H, "ملف الإدخالات", "كل ما يكتبه الإنسان، مع من ومتى. لا يُمسح.", RED, "edits.sqlite", kind="data")
    d.box("sheet", C5[2], yc, BW, H, "خارطة العقد", "صفحة A4 للطباعة أو PDF.", ORANGE, kind="out")
    d.box("layer", C5[3], yc, BW, H, "الطبقة المصححة", "ثلاثة جداول للعقود وطبقة الحقول.", ORANGE, "exports/*.gpkg", kind="out")
    d.box("pack", C5[4], yc, BW, H, "حزمة التسليم", "الإدخالات فقط، بالفلاش إلى جهاز آخر.", ORANGE, "cropmonitor-entries_*.zip", kind="out")
    for a, b in (("s2", "cache"), ("cache", "engine"), ("engine", "results"), ("contracts", "prepare"), ("prepare", "data"), ("data", "web")):
        d.edge(a, b, "l", "r")
    gap = 314
    d.edge("results", "prepare", "b", "t", via=[(C5[3] + BW / 2, gap), (C5[1] + BW / 2, gap)])
    d.edge("web", "edits", "l", "r")
    low = 544
    d.edge("web", "layer", "b", "t")
    d.edge("web", "sheet", "b", "t", via=[(C5[3] + BW / 2, low), (C5[2] + BW / 2, low)])
    d.edge("web", "pack", "b", "t", via=[(C5[3] + BW / 2, low), (C5[4] + BW / 2, low)])
    d.note(40, 775, 1420, "<b>قاعدة التصميم:</b> نتائج التحليل وملف العقود لا يُكتب عليها. كل تصحيح أو إضافة يُحفظ في ملف الإدخالات فوقها، فيمكن التراجع عنه، ولا يضيع عند إعادة تجهيز البيانات.", SLATE)
    d.write()


if __name__ == "__main__":
    d7()
    print("written")
