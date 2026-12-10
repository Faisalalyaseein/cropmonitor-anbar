"""One self-contained HTML report for a finished run: per-area figures, review flags, a small overview map, and what is (not) known about accuracy.

No imagery is read from the internet and nothing is uploaded: the page is built from the run folder (winter_classes.tif, winter_flags.tif, ndvi_peak_10m.tif, analysis.gpkg).
It carries both languages (Arabic and English) with a switch; `lang` only decides which one opens first. The accuracy section never states an accuracy
number: none exists until reference points have been labelled and assessed. It shows how many points to label instead (sample.py).
"""
import base64
import html as H
import io
import json
import os
import time

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio

from .. import __version__
from .. import aoi as aoi_mod
from ..analysis import extras as extras_mod
from ..analysis.classes import FLAGS, NAMES
from .sample import sample_needs, strata_areas
from .zonal import zonal

COLORS = {"pivot": "#1B7F3B", "pivot_probable": "#5DB85C", "field_other": "#B7DD6B", "algae_on_water": "#4F9BD9", "urban_green": "#9AA0A6"}
MAX_FARM_ROWS = 100
MAX_PAIRS = 8          # sentences about repeating indices in the report

T = {
    "title": ("Winter crop monitoring report", "تقرير مراقبة المحاصيل الشتوية"),
    "title_summer": ("Summer crop monitoring report (experimental)", "تقرير مراقبة المحاصيل الصيفية (تجريبي)"),
    "summer_note": ("Summer mode is experimental: thresholds were set for April. Land that is also green in January (palms, orchards, alfalfa, reeds) is only marked, not removed.", "الوضع الصيفي تجريبي: الحدود انضبطت لشهر نيسان. الأرض الخضراء بكانون الثاني أيضاً (نخيل، بساتين، جت، قصب) تنعلّم بس ما تنشال."),
    "area": ("Area", "المنطقة"), "season": ("Window", "الفترة"), "made": ("Made", "تاريخ الإنشاء"), "version": ("Tool version", "إصدار الأداة"),
    "blocks": ("20 km blocks", "بلوك (20 كم)"),
    "sum": ("Summary", "الخلاصة"),
    "k_cult": ("Cultivated (classes 1 to 3)", "المزروع (الفئات 1 إلى 3)"),
    "k_pivot": ("Planted pivots", "المحاور المزروعة"),
    "k_obs": ("Area with a valid observation", "نسبة المساحة المرصودة"),
    "k_flag": ("Cultivated area marked for review", "المزروع المعلّم للمراجعة"),
    "ha": ("ha", "هكتار"), "dunum": ("dunum", "دونم"),
    "areas": ("Figures per area", "الأرقام لكل منطقة"),
    "col_unit": ("Area", "المنطقة"), "col_in": ("Area in run (ha)", "المساحة بالتحليل (هكتار)"), "col_obs": ("Observed %", "مرصود %"),
    "col_cult": ("Cultivated (ha)", "المزروع (هكتار)"), "col_dun": ("Cultivated (dunum)", "المزروع (دونم)"), "col_pct": ("% of area", "% من المساحة"),
    "col_piv": ("Pivot (ha)", "محوري (هكتار)"), "col_prob": ("Probable pivot (ha)", "محوري محتمل (هكتار)"), "col_oth": ("Other fields (ha)", "حقول أخرى (هكتار)"),
    "col_excl": ("Not counted: algae + urban green (ha)", "غير محسوب: طحالب + أخضر حضري (هكتار)"),
    "total": ("Total", "المجموع"),
    "flags": ("Cultivated area marked for review (ha)", "المزروع المعلّم للمراجعة (هكتار)"),
    "flags_note": ("A mark is not an exclusion: the area is still counted as cultivated. It says a person should look at it.", "العلامة مو استبعاد: المساحة تبقى محسوبة مزروعة. هي تعني إن شخص لازم يشوفها."),
    "fl_near_water_check": ("near water", "قرب الماء"), "fl_reed_marsh_candidate": ("reed or marsh", "قصب أو أهوار"), "fl_small_wetland": ("small wetland", "أرض رطبة صغيرة"),
    "fl_evergreen_candidate": ("green all winter", "أخضر طول الشتاء"), "fl_wadi_candidate": ("wadi", "وادي"), "fl_any": ("any mark", "أي علامة"),
    "farms": ("Farms (largest cultivated area first)", "المزارع (الأكبر مزروعاً أولاً)"),
    "fc_farm": ("Farm", "القطعة"), "fc_planted": ("Planted (1/0)", "مزروعة (1/0)"), "fc_ha": ("Cultivated (ha)", "المزروع (هكتار)"), "fc_dunum": ("Cultivated (dunum)", "المزروع (دونم)"),
    "fc_pct": ("% of farm", "% من القطعة"), "fc_ndvi": ("NDVI of cultivated", "NDVI المزروع"), "fc_dates": ("Image dates", "تواريخ الصور"),
    "fc_pivots": ("Pivots inside / partly", "محاور داخلاً / جزئياً"), "farms_note": ("Planted = cultivated land (pivots and ordinary fields) is at least {p:.0f}% of the farm. NDVI is the April peak. Images: the Sentinel-2 dates the composites were built from.", "مزروعة = الأرض المزروعة (محاور وحقول عادية) لا تقل عن {p:.0f}% من القطعة. NDVI هو ذروة نيسان. الصور: تواريخ Sentinel-2 التي بُني منها المركّب."),
    "farms_cut": ("Only the first {n} of {m} farms are shown here; all of them are in pivots_per_farm.csv.", "تظهر هنا أول {n} من {m} مزرعة؛ كلها بملف pivots_per_farm.csv."),
    "xi": ("Extra indices", "المؤشرات الإضافية"),
    "xi_intro": ("These indices were added to the run on request. They describe the cultivated land (classes 1 to 3) from the median of the same Sentinel-2 dates as the main image. They do not change the cultivated area; they describe its condition.",
                 "هذي المؤشرات انضافت للتشغيل بطلب. تصف الأرض المزروعة (الفئات 1 إلى 3) من وسيط نفس تواريخ الصورة الأساسية. ما تغيّر المساحة المزروعة؛ تصف حالتها."),
    "xi_idx": ("Index", "المؤشر"), "xi_mean": ("Mean", "المتوسط"), "xi_p10": ("10% of pixels below", "10% من البكسلات أقل من"), "xi_p90": ("90% of pixels below", "90% من البكسلات أقل من"),
    "xi_what": ("What it measures", "شنو يقيس"), "xi_when": ("When it helps", "متى يفيد"), "xi_read": ("How to read it", "شلون تقرأه"),
    "xi_ndwi": ("NDWI", "NDWI"), "xi_mndwi": ("MNDWI", "MNDWI"), "xi_ndmi": ("NDMI", "NDMI"), "xi_ndre": ("NDRE", "NDRE"), "xi_bsi": ("BSI", "BSI"), "xi_evi": ("EVI", "EVI"),
    "xw_ndvi": ("Green cover (red vs near infrared). The base of the whole report: highest value of the dates used", "الغطاء الأخضر (أحمر مقابل تحت أحمر قريب). أساس التقرير كله: أعلى قيمة بين التواريخ المستعملة"),
    "xn_ndvi": ("Every month of the crop season: is there a crop, how much of the field is green. It levels off when the canopy is dense.", "كل أشهر الموسم: هل في محصول وكم من الحقل أخضر. يتسطّح لما الغطاء يصير كثيف."),
    "xw_ndwi": ("Open water (green vs near infrared)", "الماء المكشوف (أخضر مقابل تحت أحمر قريب)"),
    "xw_mndwi": ("Water (green vs shortwave infrared); cleaner than NDWI near buildings and bare soil", "الماء (أخضر مقابل تحت أحمر قصير)؛ أنظف من NDWI قرب العمران والتربة العارية"),
    "xw_ndmi": ("Water content of the leaves (near vs shortwave infrared)", "رطوبة الأوراق (تحت أحمر قريب مقابل قصير)"),
    "xw_ndre": ("Chlorophyll (red edge): keeps changing when NDVI is already high", "الكلوروفيل (red edge): يستمر يتغير حتى لما NDVI يكون عالي"),
    "xw_bsi": ("Bare soil: high where the ground shows, low under a green crop", "التربة العارية: عالي حيث تبين الأرض، واطي تحت محصول أخضر"),
    "xw_evi": ("Vigour of dense green cover; saturates later than NDVI", "حيوية الغطاء الأخضر الكثيف؛ يشبع أبعد من NDVI"),
    "xn_ndwi": ("Winter and early season: flooded or irrigated fields at sowing, canals, ponds, fish lakes. On a green crop it is negative.", "الشتاء وأول الموسم: حقول مغمورة أو مروية وقت الزراعة، القنوات، البرك، بحيرات الأسماك. على محصول أخضر يكون سالب."),
    "xn_mndwi": ("Same uses as NDWI. Prefer it for water near towns or bare ground. A positive value over a field means standing water or very wet soil.", "نفس استعمالات NDWI. فضّله للماء قرب المدن أو الأرض العارية. قيمة موجبة فوق حقل تعني ماء واقف أو تربة مبللة كلش."),
    "xn_ndmi": ("Mid and late season (stem growth to grain filling) and summer crops: dry or water-stressed patches, uneven irrigation, a basis to compare water use between farms. Low = dry.", "منتصف وآخر الموسم (استطالة الساق إلى امتلاء الحبوب) والمحاصيل الصيفية: بقع جافة أو مجهدة مائياً، ري غير متساوٍ، وأساس لمقارنة استهلاك الماء بين المزارع. الواطئ = جاف."),
    "xn_ndre": ("Dense canopy, late in the season: differences inside a field or between fields that NDVI no longer shows (nutrient or health problems). Not useful on young or sparse crops.", "غطاء كثيف، آخر الموسم: فروقات داخل الحقل أو بين الحقول ما يبيّنها NDVI بعد (مشاكل تغذية أو صحة). ما يفيد على محاصيل صغيرة أو متفرقة."),
    "xn_bsi": ("Before and at emergence (Nov to Dec) and on fallow or summer-idle land: tells land that is ready but not planted from a planted field. Falls as the crop covers the soil.", "قبل وعند الإنبات (تشرين الثاني إلى كانون الأول) وعلى الأرض البور أو المتروكة صيفاً: يفرّق الأرض الجاهزة غير المزروعة عن الحقل المزروع. ينزل لما المحصول يغطي التربة."),
    "xn_evi": ("Peak season on dense crops (pivots), when NDVI is high and flat. Use it to rank farms or fields by vigour, not to give a yield figure.", "ذروة الموسم على المحاصيل الكثيفة (المحاور)، لما NDVI يكون عالي ومسطّح. استعمله لترتيب المزارع أو الحقول حسب الحيوية، مو لإعطاء رقم إنتاج."),
    "xo_title": ("Do these indices say the same thing?", "هل هذي المؤشرات تقول نفس الشي؟"),
    "xo_intro": ("Pearson correlation between the pixel values of two indices over the cultivated land of this run ({n:,} pixels sampled). Close to +1 or -1 = the two repeat each other, so one of them is enough. Near 0 = they add different information.",
                 "ارتباط Pearson بين قيم البكسلات لمؤشرين على الأرض المزروعة بهذا التشغيل (عينة {n:,} بكسل). قريب من +1 أو -1 = المؤشران يكرران بعض، فيكفي واحد منهم. قريب من 0 = كل واحد يضيف معلومة مختلفة."),
    "xo_same": ("{a} and {b}: r = {r}. They repeat each other; keep one.", "{a} و{b}: r = {r}. يكرران بعض؛ احتفظ بواحد."),
    "xo_close": ("{a} and {b}: r = {r}. Close; the second adds little.", "{a} و{b}: r = {r}. قريبان؛ الثاني يضيف قليل."),
    "xo_diff": ("{a} and {b}: r = {r}. They carry different information.", "{a} و{b}: r = {r}. يحملان معلومات مختلفة."),
    "xo_none": ("No two of the chosen indices repeat each other strongly in this run.", "ماكو مؤشران من المختارة يكرران بعض بقوة بهذا التشغيل."),
    "xo_more": ("{n} more pairs between 0.85 and 0.95 or above are in the table; the strongest are listed first.", "{n} زوج إضافي بين 0.85 وما فوق بالجدول؛ الأقوى مذكورة أولاً."),
    "xo_note": ("One run, one period: the relation between indices changes with the crop stage, so check it again for other months. NDVI comes from the main image (highest of the dates) and the others from the median of the dates, so a part of their difference is only this.",
                "تشغيل وفترة وحدة: العلاقة بين المؤشرات تتغير مع مرحلة المحصول، فتأكد منها لأشهر ثانية. NDVI من الصورة الأساسية (الأعلى بين التواريخ) والباقي من وسيط التواريخ، فجزء من الفرق بينهم هو هذا فقط."),
    "map": ("Overview map", "خريطة عامة"),
    "map_note": ("Reduced picture of winter_classes.tif. Small fields can vanish in it; use the QGIS layers for detail.", "صورة مصغّرة من winter_classes.tif. الحقول الصغيرة ممكن تختفي بيها؛ للتفاصيل استخدم طبقات QGIS."),
    "legend": ("Classes", "الفئات"),
    "cl_pivot": ("Pivot", "محوري"), "cl_pivot_probable": ("Probable pivot", "محوري محتمل"), "cl_field_other": ("Other field", "حقل آخر"),
    "cl_algae_on_water": ("Algae on water (not counted)", "طحالب على الماء (غير محسوب)"), "cl_urban_green": ("Urban green (not counted)", "أخضر حضري (غير محسوب)"),
    "acc": ("Accuracy", "الدقة"),
    "acc_none": ("No accuracy figure exists yet. The thresholds are assumptions, not validated. An accuracy figure needs reference points labelled by a person on high-resolution images or in the field, then counted against this map.",
                 "ماكو رقم دقة للحين. الحدود المستخدمة افتراضات وما تم التحقق منها. رقم الدقة يحتاج نقاط مرجعية يصنّفها شخص على صور عالية الدقة أو بالميدان، وبعدين تنقارن بهذي الخريطة."),
    "acc_plan": ("Points to label for the target precision (a plan, not a result)", "عدد النقاط المطلوب تصنيفها للدقة المستهدفة (خطة، مو نتيجة)"),
    "acc_guess": ("The expected accuracies in this table are guesses used only to decide how many points to label.", "الدقة المتوقعة بهذا الجدول تخمين يستخدم فقط لتحديد عدد النقاط."),
    "st": ("Class or stratum", "الفئة أو الطبقة"), "st_area": ("Area (ha)", "المساحة (هكتار)"), "st_w": ("Weight", "الوزن"), "st_u": ("Expected accuracy (guess)", "الدقة المتوقعة (تخمين)"), "st_n": ("Points to label", "نقاط للتصنيف"),
    "acc_total": ("Planned total: {n} points; the standard error of overall accuracy with this plan would be about {se:.1%} if the guesses hold.", "المجموع المخطط: {n} نقطة؛ الخطأ المعياري للدقة الكلية بهذي الخطة حوالي {se:.1%} إذا التخمينات صحيحة."),
    "unobs": ("Area with no valid observation (cloud or no data): {ha} ha.", "المساحة بدون رصد صالح (غيوم أو لا بيانات): {ha} هكتار."),
    "method": ("How to read this", "شلون تقرأ هذا التقرير"),
    "method_items": (
        ["Winter crops are mapped from a Sentinel-2 composite: for each pixel the highest NDVI of the clearest dates in the window.",
         "Classes: pivot, probable pivot and other field count as cultivated. Algae on water and urban green are shown but not counted.",
         "A pivot counts as planted only when enough of its pixels are green.",
         "Numbers cover only the part of each area inside the run; areas are counted on 10 m pixels (0.01 ha each).",
         "Cloud: where a pixel never had a clear view it is unobserved, so a low 'observed %' means the cultivated figure may be too low."],
        ["المحاصيل الشتوية تنرسم من صورة Sentinel-2 مركّبة: لكل بكسل أعلى NDVI من أنظف التواريخ بالفترة.",
         "الفئات: محوري ومحوري محتمل وحقل آخر تنحسب مزروعة. الطحالب على الماء والأخضر الحضري تظهر بس ما تنحسب.",
         "المحوري ينحسب مزروع فقط إذا نسبة كافية من بكسلاته خضراء.",
         "الأرقام تغطي فقط الجزء من كل منطقة داخل التحليل؛ المساحات تنحسب على بكسلات 10 م (0.01 هكتار للبكسل).",
         "الغيوم: البكسل اللي ما شاف سماء صافية أبداً يصير غير مرصود، فنسبة 'مرصود %' واطئة تعني إن رقم المزروع ممكن يكون أقل من الحقيقة."]),
    "sources": ("Sources", "المصادر"),
    "caveat": ("Draft. All thresholds are assumptions, not validated, and no accuracy figure exists. Use the numbers to plan field checks, not as final statistics.",
               "مسودة. كل الحدود افتراضات وما تم التحقق منها، وماكو رقم دقة. استخدم الأرقام لتخطيط الفحص الميداني، مو كإحصائيات نهائية."),
    "lang_switch": ("العربية", "English"),
}


def _t(k, i):
    return T[k][i]


def _bi(k, **kw):
    """The two language versions of a text as spans; the page switches between them."""
    en, ar = T[k]
    return f'<span class="en">{H.escape(en.format(**kw) if kw else en)}</span><span class="ar">{H.escape(ar.format(**kw) if kw else ar)}</span>'


def _num(v, d=0):
    return "" if v is None or (isinstance(v, float) and np.isnan(v)) else f"{v:,.{d}f}"


def zones_for(ctx):
    """(name, geometry) of every reporting area: the selected units of the boundary layer, or the whole area when it is a drawn area or a file."""
    a = ctx.aoi
    if a.units:
        b = aoi_mod.load_boundary(ctx.cfg)
        f = ctx.cfg["boundary"]["name_field"]
        out = []
        for u in a.units:
            g = b[b[f].astype(str) == u].geometry
            if len(g):
                out.append((u, g.union_all()))
        if out:
            return out
    return [(a.name, a.geometry)]


def _farm_zones(ctx):
    spec = ctx.cfg["farms"]
    if not spec:
        return None
    p = spec["path"] if os.path.isabs(spec["path"]) else os.path.join(ctx.cfg.base_dir, spec["path"])
    F = gpd.read_file(p, layer=spec.get("layer") or None).to_crs(ctx.crs)
    F = F[F.geometry.notna() & ~F.geometry.is_empty].reset_index(drop=True)
    F = F[F.intersects(ctx.aoi.geometry)].reset_index(drop=True)
    nf = spec.get("name_field")
    F["name"] = F[nf].astype(str) if nf and nf in F.columns else ["farm_" + str(i + 1) for i in range(len(F))]
    return F[["name", "geometry"]]


def _ltr(x):
    """Keep a Latin name or a signed number in one piece inside an Arabic sentence (a minus sign would otherwise jump to the wrong side)."""
    return "\u2066" + str(x) + "\u2069"


def _extras_html(ctx):
    """Section for the extra indices of the run (empty when it has none): a table with the values on cultivated land, how to use each, and which ones repeat each other."""
    try:
        sm = extras_mod.summary(ctx)
    except Exception:
        return ""
    if not sm:
        return ""
    names = sm["names"]
    head = "".join(f"<th>{_bi(k)}</th>" for k in ("xi_idx", "xi_what", "xi_when", "xi_mean", "xi_p10", "xi_p90"))
    rows = ""
    for k in names:
        st = sm["stats"][k]
        what = _bi("xw_" + k) if ("xw_" + k) in T else ""
        when = _bi("xn_" + k) if ("xn_" + k) in T else ""
        rows += f"<tr><th>{k.upper()}</th><td class='tl'>{what}</td><td class='tl'>{when}</td><td>{st['mean']:.2f}</td><td>{st['p10']:.2f}</td><td>{st['p90']:.2f}</td></tr>"
    out = f"<h2>{_bi('xi')}</h2><p>{_bi('xi_intro')}</p><div class='scroll'><table><tr>{head}</tr>{rows}</table></div>"
    # overlap with NDVI first, when the run has its raster
    labels, C = list(names), sm["corr"]
    if len(labels) > 1:
        def cellc(r):
            if r is None:
                return "<td>-</td>"
            a = min(abs(r), 1.0)
            bg = f"rgba(0,121,107,{0.12 + 0.55 * a:.2f})" if a >= 0.8 else f"rgba(96,125,139,{0.05 + 0.2 * a:.2f})"
            return f"<td style='background:{bg}'>{r:.2f}</td>"
        mh = "<th></th>" + "".join(f"<th>{k.upper()}</th>" for k in labels)
        mr = "".join(f"<tr><th>{k.upper()}</th>{''.join(cellc(C[i][j]) for j in range(len(labels)))}</tr>" for i, k in enumerate(labels))
        pairs = sorted(((abs(C[i][j]), i, j) for i in range(len(labels)) for j in range(i + 1, len(labels)) if C[i][j] is not None and abs(C[i][j]) >= 0.85), reverse=True)
        notes = [f"<li>{_bi('xo_same' if a >= 0.95 else 'xo_close', a=_ltr(labels[i].upper()), b=_ltr(labels[j].upper()), r=_ltr(f'{C[i][j]:.2f}'))}</li>" for a, i, j in pairs[:MAX_PAIRS]]
        if len(pairs) > MAX_PAIRS:
            notes.append(f"<li>{_bi('xo_more', n=len(pairs) - MAX_PAIRS)}</li>")
        nl = f"<ul>{''.join(notes)}</ul>" if notes else f"<p>{_bi('xo_none')}</p>"
        out += (f"<h3>{_bi('xo_title')}</h3><p>{_bi('xo_intro', n=sm['n'])}</p><div class='scroll'><table class='corr'><tr>{mh}</tr>{mr}</table></div>{nl}<p class='note'>{_bi('xo_note')}</p>")
    return out


def _planted_pivots(ctx, geoms):
    """Planted pivots (confirmed + probable) whose centre lies in each area."""
    try:
        P = gpd.read_file(ctx.gpkg, layer="pivots")
    except Exception:
        return [None] * len(geoms)
    P = P[P.planted == 1]
    pts = gpd.GeoSeries(gpd.points_from_xy(P.center_x, P.center_y), crs=ctx.crs)
    return [int(pts.within(g).sum()) for g in geoms]


def overview_png(ctx, max_w=900):
    """The class map as a small transparent PNG (base64) and its bounds, or None if PIL is missing."""
    try:
        from PIL import Image
    except Exception:
        return None
    with rasterio.open(ctx.path("winter_classes.tif")) as r:
        s = max(1, int(np.ceil(r.width / max_w)))
        arr = r.read(1, out_shape=(max(1, r.height // s), max(1, r.width // s)), resampling=rasterio.enums.Resampling.nearest)
    img = np.zeros(arr.shape + (4,), np.uint8)
    for code, name in NAMES.items():
        c = COLORS.get(name)
        if c:
            img[arr == code] = (int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16), 255)
    b = io.BytesIO()
    Image.fromarray(img, "RGBA").save(b, "PNG", optimize=True)
    return base64.b64encode(b.getvalue()).decode(), arr.shape


def build(ctx, lang="ar", data=None) -> str:
    """`data` (a dict, optional) is filled with the figures of the page so a print layout can reuse them (report_stats.json)."""
    zones = zones_for(ctx)
    names = [n for n, _ in zones]
    Z = gpd.GeoDataFrame({"name": names}, geometry=[g for _, g in zones], crs=ctx.crs)
    stats = zonal(ctx, Z)
    stats.insert(0, "name", names)
    stats["pivots_planted"] = _planted_pivots(ctx, [g for _, g in zones])
    allz = len(zones) > 1
    tot = None
    if allz:
        tot = zonal(ctx, gpd.GeoDataFrame({"name": ["total"]}, geometry=[ctx.aoi.geometry], crs=ctx.crs))
        tot.insert(0, "name", ["total"]); tot["pivots_planted"] = _planted_pivots(ctx, [ctx.aoi.geometry])
    top = tot if allz else stats
    cult, area = float(top.cultivated_ha.sum()), float(top.area_in_run_ha.sum())
    obs = float((top.observed_pct * top.area_in_run_ha).sum() / area) if area else float("nan")
    flag = float(top.flag_any_ha.sum())
    npiv = top.pivots_planted.iloc[0] if top.pivots_planted.iloc[0] is not None else None
    if npiv is None and os.path.exists(ctx.path("pivots.csv")):          # runs made before the `pivots` layer existed: the totals file still has the count
        npiv = int(pd.read_csv(ctx.path("pivots.csv"), encoding="utf-8-sig")["pivots"].sum())

    def row(r, bold=False):
        cells = [r["name"] if r["name"] != "total" else None, r.area_in_run_ha, r.observed_pct, r.cultivated_ha, r.cultivated_dunum, r.cultivated_pct, r.ha_pivot, r.ha_pivot_probable, r.ha_field_other, r.ha_algae_on_water + r.ha_urban_green]
        out = []
        for i, c in enumerate(cells):
            if i == 0:
                out.append(f"<th>{H.escape(c) if c else _bi('total')}</th>")
            else:
                out.append(f"<td>{_num(c, 0 if i in (1, 3, 4) else 1)}</td>")
        return f"<tr class='{'tot' if bold else ''}'>{''.join(out)}</tr>"

    rows = "".join(row(r) for _, r in stats.iterrows()) + (row(tot.iloc[0], True) if allz else "")
    head = "".join(f"<th>{_bi(k)}</th>" for k in ("col_unit", "col_in", "col_obs", "col_cult", "col_dun", "col_pct", "col_piv", "col_prob", "col_oth", "col_excl"))
    # bars: cultivated composition per area
    mx = max(float(stats.cultivated_ha.max()), 1e-9)
    bars = ""
    for _, r in stats.iterrows():
        parts, x = [], 0.0
        for col, nm in (("ha_pivot", "pivot"), ("ha_pivot_probable", "pivot_probable"), ("ha_field_other", "field_other")):
            w = 100 * r[col] / mx
            parts.append(f'<div style="width:{w:.2f}%;background:{COLORS[nm]}" title="{nm}: {r[col]:,.0f} ha"></div>')
        bars += f'<div class="barrow"><div class="barname">{H.escape(r["name"])}</div><div class="bar">{"".join(parts)}</div><div class="barval">{r.cultivated_ha:,.0f} {_bi("ha")}</div></div>'
    legend = "".join(f'<span class="lg"><i style="background:{COLORS[n]}"></i>{_bi("cl_" + n)}</span>' for n in COLORS)
    fkeys = list(FLAGS.values())
    fhead = "".join(f"<th>{_bi('col_unit')}</th>") + "".join(f"<th>{_bi('fl_' + k)}</th>" for k in fkeys) + f"<th>{_bi('fl_any')}</th>"
    frows = "".join("<tr><th>" + (H.escape(r["name"]) if r["name"] != "total" else _bi("total")) + "</th>" + "".join(f"<td>{_num(r['flag_' + k + '_ha'], 1)}</td>" for k in fkeys) + f"<td>{_num(r.flag_any_ha, 1)}</td></tr>"
                    for _, r in pd.concat([stats, tot]).iterrows()) if allz else "".join("<tr><th>" + H.escape(r["name"]) + "</th>" + "".join(f"<td>{_num(r['flag_' + k + '_ha'], 1)}</td>" for k in fkeys) + f"<td>{_num(r.flag_any_ha, 1)}</td></tr>" for _, r in stats.iterrows())
    # farms
    farm_html = ""
    fpath = ctx.path("pivots_per_farm.csv")
    if ctx.cfg["farms"] and os.path.exists(fpath):
        fz = pd.read_csv(fpath).sort_values("cultivated_ha", ascending=False)
        shown = fz.head(MAX_FARM_ROWS)
        xcols = [c[:-len("_mean_cultivated")] for c in fz.columns if c.endswith("_mean_cultivated") and c != "ndvi_mean_cultivated"]
        cell = lambda v, d=1: "-" if v != v else _num(v, d)
        fr = "".join(f"<tr><th>{H.escape(str(r.farm))}</th><td>{int(r.planted)}</td><td>{cell(r.cultivated_ha, 1)}</td><td>{cell(r.cultivated_dunum, 0)}</td><td>{cell(r.cultivated_pct, 0)}</td>"
                     f"<td>{'-' if r.ndvi_mean_cultivated != r.ndvi_mean_cultivated else format(r.ndvi_mean_cultivated, '.2f')}</td><td>{H.escape('' if r.image_dates != r.image_dates else str(r.image_dates))}</td>"
                     f"<td>{int(r.pivots_inside)} / {int(r.pivots_partial)}</td>" + "".join(f"<td>{cell(getattr(r, k + '_mean_cultivated'), 2)}</td>" for k in xcols) + "</tr>" for r in shown.itertuples())
        cut = f"<p class='note'>{_bi('farms_cut', n=len(shown), m=len(fz))}</p>" if len(fz) > len(shown) else ""
        hd = "".join(f"<th>{_bi(k)}</th>" for k in ("fc_farm", "fc_planted", "fc_ha", "fc_dunum", "fc_pct", "fc_ndvi", "fc_dates", "fc_pivots")) + "".join(f"<th>{k.upper()}</th>" for k in xcols)
        farm_html = (f"<h2>{_bi('farms')}</h2><div class='scroll'><table><tr>{hd}</tr>{fr}</table></div>{cut}<p class='note'>{_bi('farms_note', p=float(ctx.params['report']['contract_partial_min_pct']))}</p>")
    extras_html = _extras_html(ctx)
    # map
    mp = overview_png(ctx)
    map_html = ""
    if mp:
        map_html = f"<h2>{_bi('map')}</h2><div class='map'><img alt='' src='data:image/png;base64,{mp[0]}'></div><div class='lgrow'>{legend}</div><p class='note'>{_bi('map_note')}</p>"
    # accuracy plan
    st = strata_areas(ctx)
    tbl, summ = sample_needs(st, ctx.params["report"])
    ar = "".join(f"<tr><th>{H.escape(r.stratum)}</th><td>{_num(r.area_ha, 0)}</td><td>{r.weight:.3f}</td><td>{r.expected_accuracy_guess:.2f}</td><td>{int(r.n_to_label)}</td></tr>" for r in tbl.itertuples())
    acc = (f"<h2>{_bi('acc')}</h2><div class='warn'>{_bi('acc_none')}</div><h3>{_bi('acc_plan')}</h3><div class='scroll'><table><tr><th>{_bi('st')}</th><th>{_bi('st_area')}</th><th>{_bi('st_w')}</th><th>{_bi('st_u')}</th><th>{_bi('st_n')}</th></tr>{ar}</table></div>"
           f"<p class='note'>{_bi('acc_guess')}</p><p>{_bi('acc_total', n=summ['n_total_planned'], se=summ['se_with_plan'])}</p><p class='note'>{_bi('unobs', ha=_num(st.attrs.get('unobserved_ha', 0), 0))}</p>")
    mw = ctx.main_window
    meta = [(_bi("area"), H.escape(ctx.aoi.name)), (_bi("season"), f"{mw['start']} → {mw['end']}"), (_bi("blocks"), str(len(ctx.plan.blocks))), (_bi("made"), time.strftime("%Y-%m-%d")), (_bi("version"), __version__)]
    metah = "".join(f"<div><span class='ml'>{a}</span><b>{b}</b></div>" for a, b in meta)
    cards = [("k_cult", f"{cult:,.0f} <small>{_bi('ha')}</small><br><small>{cult * 4:,.0f} {_bi('dunum')}</small>"),
             ("k_pivot", f"{npiv:,}" if npiv is not None else "-"), ("k_obs", f"{obs:.0f}%" if obs == obs else "-"), ("k_flag", f"{flag:,.0f} <small>{_bi('ha')}</small>")]
    if data is not None:
        keep = ["name", "area_in_run_ha", "observed_pct", "cultivated_ha", "cultivated_dunum", "cultivated_pct", "ha_pivot", "ha_pivot_probable", "ha_field_other", "flag_any_ha", "pivots_planted"]
        rec = lambda r: {k: (None if (isinstance(r[k], float) and r[k] != r[k]) else (r[k].item() if hasattr(r[k], "item") else r[k])) for k in keep}
        data.update(areas=[rec(r) for _, r in stats.iterrows()], total=rec(tot.iloc[0]) if allz else rec(stats.iloc[0]), pivots_total=npiv,
                    window={"start": mw["start"], "end": mw["end"]}, aoi=ctx.aoi.name, version=__version__, season=ctx.cfg["season"], made=time.strftime("%Y-%m-%d"),
                    sample_plan={"n_total_planned": int(summ["n_total_planned"]), "se_with_plan": float(summ["se_with_plan"])})
    cardh = "".join(f"<div class='card'><div class='cl'>{_bi(k)}</div><div class='cv'>{v}</div></div>" for k, v in cards)
    meth = f"<ul>{''.join('<li><span class=en>' + H.escape(e) + '</span><span class=ar>' + H.escape(a) + '</span></li>' for e, a in zip(*T['method_items']))}</ul>"
    src = "<ul>" + "".join(f"<li>{H.escape(s)}</li>" for s in json.load(open(ctx.path("run_summary.json"), encoding="utf-8")).get("sources", [])) + "</ul>" if os.path.exists(ctx.path("run_summary.json")) else ""
    first = "ar" if lang == "ar" else "en"
    tk = "title_summer" if ctx.cfg["season"] == "summer" else "title"
    if tk == "title_summer":
        acc = f"<div class='warn'>{_bi('summer_note')}</div>" + acc
    return PAGE.format(first=first, dir="rtl" if first == "ar" else "ltr", title=H.escape(f"{_t(tk, 0)} / {_t(tk, 1)}"), h1=_bi(tk), meta=metah, cards=cardh, sum=_bi("sum"),
                       areas=_bi("areas"), head=head, rows=rows, bars=bars, legend=legend, flags=_bi("flags"), fnote=_bi("flags_note"), fhead=fhead, frows=frows, farms=farm_html + extras_html, map=map_html, acc=acc,
                       method=_bi("method"), meth=meth, sources=_bi("sources"), src=src, caveat=_bi("caveat"), sw=H.escape(_t("lang_switch", 0 if first == "ar" else 1)))


def write(ctx, lang="ar") -> str:
    p = ctx.path("report.html")
    data = {}
    html_text = build(ctx, lang, data)
    with open(p, "w", encoding="utf-8") as f:
        f.write(html_text)
    with open(ctx.path("report_stats.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1, default=str)
    return p


PAGE = """<!doctype html>
<html lang="{first}" dir="{dir}" class="{first}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title>
<style>
:root{{--ink:#263238;--slate:#37474F;--teal:#00796B;--line:#CFD8DC;--bg:#F5F7F8;--warn:#E65100}}
*{{box-sizing:border-box}} body{{margin:0;font-family:Cairo,'Segoe UI',Tahoma,sans-serif;color:var(--ink);background:var(--bg);line-height:1.6}}
html.en .ar{{display:none}} html.ar .en{{display:none}}
header{{background:var(--slate);color:#fff;padding:22px 28px}} header h1{{margin:0 0 10px;font-size:26px}}
.meta{{display:flex;flex-wrap:wrap;gap:8px 28px;font-size:14px}} .meta .ml{{opacity:.75;margin-inline-end:6px}}
.sw{{float:inline-end;background:#fff;color:var(--slate);border:0;border-radius:6px;padding:6px 12px;cursor:pointer;font:inherit}}
main{{max-width:1100px;margin:0 auto;padding:18px 20px 40px}} h2{{color:var(--slate);border-bottom:2px solid var(--teal);padding-bottom:4px;margin-top:34px}} h3{{color:var(--teal)}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:12px;margin-top:16px}} .card{{background:#fff;border:1px solid var(--line);border-radius:8px;padding:12px 14px}}
.cl{{font-size:13px;color:#607D8B}} .cv{{font-size:26px;font-weight:700;color:var(--slate)}} .cv small{{font-size:14px;font-weight:400}}
.scroll{{overflow-x:auto}} table{{border-collapse:collapse;width:100%;background:#fff;font-size:14px}} th,td{{border:1px solid var(--line);padding:6px 8px;text-align:center}}
td{{direction:ltr;unicode-bidi:isolate}} td.tl{{direction:inherit;unicode-bidi:normal;text-align:start;font-size:13px;min-width:200px}} table.corr td{{min-width:54px}} tr:first-child th{{background:var(--slate);color:#fff}} tr th:first-child{{text-align:start;background:#ECEFF1;font-weight:700}} tr:first-child th:first-child{{background:var(--slate)}} tr.tot td,tr.tot th{{font-weight:700;background:#E0F2F1}}
.barrow{{display:grid;grid-template-columns:150px 1fr 110px;gap:10px;align-items:center;margin:6px 0}} .bar{{display:flex;height:18px;background:#ECEFF1;border-radius:3px;overflow:hidden}} .barval{{font-size:13px;color:#546E7A}}
.lgrow{{display:flex;flex-wrap:wrap;gap:6px 18px;font-size:13px;margin-top:8px}} .lg i{{display:inline-block;width:12px;height:12px;border-radius:2px;margin-inline-end:5px;vertical-align:-1px}}
.map{{background:#fff;border:1px solid var(--line);padding:6px;text-align:center}} .map img{{max-width:100%;height:auto;image-rendering:pixelated}}
.note{{color:#607D8B;font-size:13px}} .warn{{background:#FFF3E0;border-inline-start:4px solid var(--warn);padding:10px 14px;border-radius:4px}}
footer{{margin-top:34px;padding:12px 14px;background:#FFF3E0;border-radius:6px;color:#8D3A00;font-size:14px}}
@media print{{.sw{{display:none}} header{{-webkit-print-color-adjust:exact;print-color-adjust:exact}}}}
</style></head><body>
<header><button class="sw" onclick="var h=document.documentElement,a=h.className=='ar';h.className=a?'en':'ar';h.lang=h.className;h.dir=a?'ltr':'rtl';this.textContent=a?'العربية':'English'">{sw}</button>
<h1>{h1}</h1><div class="meta">{meta}</div></header>
<main>
<h2>{sum}</h2><div class="cards">{cards}</div>
<h2>{areas}</h2><div class="scroll"><table><tr>{head}</tr>{rows}</table></div>
<div style="margin-top:14px">{bars}</div><div class="lgrow">{legend}</div>
<h2>{flags}</h2><div class="scroll"><table><tr>{fhead}</tr>{frows}</table></div><p class="note">{fnote}</p>
{farms}
{map}
{acc}
<h2>{method}</h2>{meth}
<h2>{sources}</h2>{src}
<footer>{caveat}</footer>
</main></body></html>
"""
