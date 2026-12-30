'use strict';
/* Winter against summer of the same year. The pieces and contracts come with what the preparation saw
   (p.sp, p.pm, p.seen); nothing here changes them. Loaded before app.js; uses its helpers when called. */

const SEASONS = {both: ['مزروع شتاء وصيف', '#008F75'], one: ['هذا الموسم فقط', '#2A78D6'],
  perm: ['مرشح دائم (يحتاج تأكيد)', '#EB6834'], unknown: ['الموسم الثاني غير معروف', '#9E9E9E']};
const YEAR_STATE = {both: ['شتاء وصيف', '#008F75'], winter: ['شتوي فقط', '#2A78D6'], summer: ['صيفي فقط', '#9A7400'],
  none: ['غير مزروع', '#D50000'], unknown: ['غير معروف', '#78909C']};

const twoSeasons = year => ['winter', 'summer'].every(s => meta.runs.some(r => String(r.year) === String(year) && r.season === s));
const anyTwoSeasons = () => meta.runs.some(r => twoSeasons(r.year));
/* A person's crop or class settles what a candidate is, so it stops being one. */
const seasonKey = p => !isCrop(p) ? 'none' : p.pm && !decided(p) ? 'perm' : p.sp || 'unknown';
const passesSeason = (p, want) => !want || (want === 'both' ? isCrop(p) && p.sp === 'both' : seasonKey(p) === want);
const seasonTag = (key, list = SEASONS) => `<span class="st" style="background:${list[key][1]}">${list[key][0]}</span>`;

/* The card of a field: how green it was in January, in winter and in summer, and what that may mean. */
function greenRows(p) {
  if (!(p.pm || p.sp === 'both') || p.nw === null || p.ns === null) return '';
  const rows = [['كانون الثاني', p.nj], ['الموسم الشتوي', p.nw], ['الموسم الصيفي', p.ns]];
  return `<div class="ct">الخضرة (NDVI)</div>${rows.map(([t, v]) => `<div class="green"><span>${t}</span><i><b style="width:${v === null ? 0 : Math.max(2, Math.min(100, v / .9 * 100))}%"></b></i><bdi>${v === null ? '—' : v.toFixed(2)}</bdi></div>`).join('')}
    ${p.pm && !decided(p) ? '<p class="note">خضرة بالأوقات الثلاثة: ممكن بستان دائم الخضرة، جت، قصب وبردي، أو أدغال. الصور ما تفرق بينهن، فاختار من الأصناف.</p>' : ''}`;
}

/* ---------- «مسار العقد خلال الموسم»: December, February and April of one winter season ---------- */
const PATHS = {early_kept: ['طلع مبكر وثبت', '#00695C'], late_kept: ['طلع متأخر وثبت', '#2A78D6'], lost: ['طلع وما كمل', '#C62828'],
  april_only: ['بيّن بنيسان بس', '#6A1B9A'], nothing: ['ما طلع بكل الموسم', '#8D6E63'], green_before: ['أخضر من قبل كانون', '#9A7400'],
  not_observed: ['لم يُرصد', '#9E9E9E']};
const PATH_PARTS = {e12: 'تحليل كانون الأول', e02: 'تحليل شباط أو بداية آذار', winter: 'تحليل نيسان'};
const anyPaths = () => contracts.some(c => c.p.pth || c.p.pmiss);
const pathLabel = key => key && PATHS[key] ? PATHS[key][0] : '';
/* What to say for one contract in one winter: its class, or which analysis is missing. Empty for other periods. */
function pathText(p) {
  if (p.pth) return seasonTag(p.pth, PATHS);
  return p.pmiss ? `<span class="note">ينقص ${p.pmiss.split(',').map(k => PATH_PARTS[k] || k).join(' و')}</span>` : '';
}
/* Counts and dunum of each class among the contracts shown, on the statistics page of a winter that has early analyses. */
function pathBox(C) {
  const have = C.filter(c => c.p.pth), lack = C.filter(c => c.p.pmiss).length;
  if (!have.length && !lack) return '';
  const rows = Object.entries(PATHS).map(([key, [label, colour]]) => {
    const l = have.filter(c => c.p.pth === key);
    return l.length ? `<tr data-path="${key}" title="اضغط حتى تشوف قائمتها"><td><i class="dot" style="background:${colour}"></i> ${label}</td><td>${fmt(l.length)}</td><td>${fmt(dunum(sum(l, c => c.p.ha)))}</td></tr>` : '';
  }).join('');
  return `<div class="box full"><h3>مسار العقد خلال الموسم ${esc($('#year').value)}</h3><div class="wide"><table><thead><tr><th>المسار</th><th>عقود</th><th>دونم (مساحة العقد)</th></tr></thead><tbody>${rows || '<tr><td colspan="3">ما أكو عقد مكتمل التحليلات</td></tr>'}</tbody></table></div>
    <p class="note">من تحليل كانون الأول وشباط ونيسان، بدون تحقق ميداني. «طلع وما كمل» مو دليل فشل المحصول (ممكن أدغال انحرثت أو علف انحش أو خطأ صورة)، فهو قائمة للزيارة. «متأخر» ممكن زراعة متأخرة أو إنبات بطيء.${lack ? ` <bdi>${fmt(lack)}</bdi> عقد بلا تصنيف لأن تحليل من الثلاثة ينقصه.` : ''}</p></div>`;
}

/* ---------- statistics page: the year, both seasons ---------- */
function seasonBox() {
  const year = $('#year').value;
  if (!twoSeasons(year)) return '';
  const of = season => fields.filter(f => passes(f, {season, view: true, anySeason: true}) && isCrop(f.p));
  const w = of('winter'), s = of('summer');
  const area = list => fmt(dunum(sum(list, f => f.p.ha)));
  const tile = (key, season, list, label, note) => `<button type="button" class="sea" data-sea="${key}|${season}" title="اضغط حتى تشوفها على الخارطة">
    <b><bdi>${area(list)}</bdi></b><span><i class="dot" style="background:${SEASONS[key][1]}"></i>${label}</span><small>${note}</small></button>`;
  const perm = s.filter(f => seasonKey(f.p) === 'perm' && isField(f.p));       // as in the review list: 1 ha or more
  return `<div class="box full"><div class="row"><h3>الشتوي والصيفي ${esc(year)} (دونم)</h3>
      ${perm.length ? '<button type="button" data-permcsv title="للزيارة الميدانية">⬇ قائمة المرشح الدائم (CSV)</button>' : ''}</div>
    <div class="seas">
      ${tile('both', 'winter', w.filter(f => f.p.sp === 'both'), 'مزروع شتاء وصيف', 'حسب حقول الشتوي')}
      ${tile('one', 'winter', w.filter(f => f.p.sp === 'one'), 'شتوي فقط', 'موسمي')}
      ${tile('one', 'summer', s.filter(f => f.p.sp === 'one'), 'صيفي فقط', 'موسمي')}
      ${tile('perm', 'summer', perm, 'مرشح دائم', `${fmt(perm.length)} حقل صيفي (1 هكتار فأكثر)، للمراجعة`)}
      ${tile('unknown', 'winter', w.filter(f => f.p.sp !== 'both' && f.p.sp !== 'one'), 'شتوي، صيفه غير معروف', 'ما انشاف بالصيف، مو «غير مزروع»')}
    </div>
    <p class="note">المقارنة من الصورتين لنفس السنة. المرشح الدائم: أخضر بالموسمين بقيمة متقاربة وأخضر بكانون الثاني على أغلب الحقل. العتبات افتراض وما مقاسة دقتها.</p></div>`;
}

/* ---------- contracts ---------- */
/* The summer crop area inside every contract of a year, and how much of it stays green all year. One pass over the
   fields: asking per contract would walk them thousands of times. */
function summerByContract(year) {
  const by = new Map();
  for (const f of fields) {
    if (!f.p.in || !isCrop(f.p)) continue;
    const run = runInfo(f.p.run);
    if (run.year !== +year || run.season !== 'summer') continue;
    const x = by.get(f.p.cu) || {all: 0, perm: 0};
    x.all += f.p.ha; if (seasonKey(f.p) === 'perm') x.perm += f.p.ha;
    by.set(f.p.cu, x);
  }
  return by;
}
/* One contract in one year: what each season says, and the area inside it that stays green all year. */
function contractYear(e, year, summers = summerByContract(year)) {
  const of = season => {
    const r = e.rows.get(year + '|' + season);
    if (!r) return 'unknown';
    if (r.pct >= 10) return 'yes';
    return r.st === 'outside_run' || r.st === 'none' || (r.seen !== null && r.seen < 80) ? 'unknown' : 'no';
  };
  const winter = of('winter'), summer = of('summer');
  const state = winter === 'unknown' || summer === 'unknown' ? 'unknown'
    : winter === 'yes' && summer === 'yes' ? 'both' : winter === 'yes' ? 'winter' : summer === 'yes' ? 'summer' : 'none';
  const {all, perm} = summers.get(e.id) || {all: 0, perm: 0};
  return {winter, summer, state, perm, mostlyPerm: perm > 0 && perm > .5 * all};
}
const CELL = {yes: ['مزروع', 'good'], no: ['غير مزروع', 'bad'], unknown: ['ما مرصود', '']};
function seasonStrip(e) {
  const years = [...new Set([...e.rows.values()].map(r => r.y))].filter(twoSeasons).sort((a, b) => b - a);
  if (!years.length) return '';
  return `<h4>المواسم</h4><table><thead><tr><th>السنة</th><th>شتوي</th><th>صيفي</th><th>الحكم</th></tr></thead><tbody>`
    + years.map(y => {
      const c = contractYear(e, y), cell = v => `<span class="sc ${CELL[v][1]}">${CELL[v][0]}</span>`;
      return `<tr><td>${y}</td><td>${cell(c.winter)}</td><td>${cell(c.summer)}</td><td>${seasonTag(c.state, YEAR_STATE)}`
        + `${c.perm ? `<br><span class="note">${c.mostlyPerm ? 'أغلب مزروعه' : 'منه'} مرشح دائم: <bdi>${fmt(dunum(c.perm))}</bdi> دونم</span>` : ''}</td></tr>`;
    }).join('') + '</tbody></table>';
}

/* ---------- lists to take to the field (CSV, opens in Excel) ---------- */
function saveCsv(name, header, rows) {
  const cell = v => { const t = String(v ?? ''); return '"' + (/^[=+\-@]/.test(t) && isNaN(+t) ? "'" + t : t).replace(/"/g, '""') + '"'; };
  const text = '\uFEFF' + [header, ...rows].map(r => r.map(cell).join(',')).join('\r\n');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([text], {type: 'text/csv;charset=utf-8'}));
  a.download = name; document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 4000);
}
function permCsv() {
  const year = $('#year').value;
  const list = fields.filter(f => passes(f, {season: 'summer', view: true, anySeason: true}) && seasonKey(f.p) === 'perm' && isField(f.p))
    .sort((a, b) => b.p.ha - a.p.ha);
  saveCsv(`permanent-candidates-${year}.csv`,
    ['رقم القطعة', 'المساحة (دونم)', 'الناحية', 'داخل العقود', 'المقاطعة', 'قطعة العقد', 'رقم العقد', 'خط العرض', 'خط الطول', 'ملاحظة الزيارة'],
    list.map(f => {
      const c = f.p.cu ? contracts.find(x => x.p.id === f.p.cu) : null;
      return [pieceNo(f.p.id), Math.round(dunum(f.p.ha)), nahiaAr(f.p.n), f.p.in ? 'داخل' : 'خارج', tidy(f.p.sec), tidy(f.p.par),
        c ? c.p.number || '' : '', f.centre.lat.toFixed(5), f.centre.lng.toFixed(5), ''];
    }));
}
function registerCsv() {
  const year = $('#year').value;
  const summers = summerByContract(year);
  saveCsv(`contracts-seasons-${year}.csv`,
    ['رقم العقد', 'المتعاقد', 'اسم الأم', 'المقاطعة', 'القطعة', 'الناحية', 'المساحة (دونم)', 'شتوي ' + year, 'صيفي ' + year, 'الحكم', 'مرشح دائم (دونم)', 'رقم داخلي', 'المعرّف الرسمي', 'مسار الموسم', 'مشروع الري', 'المقاطعة (طبقة)', ...(meta.extra || []).map(e => e.label)],
    searched().map(e => {
      const p = e.p, c = contractYear(e, year, summers), r = e.rows.get(period()) || contractHistory(e)[0];
      return [p.number || '', p.holder || '', p.mom || '', tidy(p.sec), tidy(p.par), nahiaAr(p.n), Math.round(dunum(r.ha)),
        CELL[c.winter][0], CELL[c.summer][0], YEAR_STATE[c.state][0], Math.round(dunum(c.perm)), innerNo(e.id), p.oid || '', pathLabel(r.part.p.pth), p.zp || '', p.zs || '', ...(meta.extra || []).map(x => p[x.key] || '')];
    }));
}
