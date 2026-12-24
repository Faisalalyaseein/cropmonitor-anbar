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
    ['رقم العقد', 'المتعاقد', 'المقاطعة', 'القطعة', 'الناحية', 'المساحة (دونم)', 'شتوي ' + year, 'صيفي ' + year, 'الحكم', 'مرشح دائم (دونم)', 'رقم داخلي'],
    searched().map(e => {
      const p = e.p, c = contractYear(e, year, summers), r = e.rows.get(period()) || contractHistory(e)[0];
      return [p.number || '', p.holder || '', tidy(p.sec), tidy(p.par), nahiaAr(p.n), Math.round(dunum(r.ha)),
        CELL[c.winter][0], CELL[c.summer][0], YEAR_STATE[c.state][0], Math.round(dunum(c.perm)), innerNo(e.id)];
    }));
}
