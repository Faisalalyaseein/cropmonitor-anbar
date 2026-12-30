'use strict';
/* The season report of one place: two A4 pages, shown on screen exactly as they print. It follows the year, the season
   and the place filters (district, sub-district, section) and counts the person's corrections; the other filters do
   not change it. Declarations only; app.js starts nothing here, the button on the statistics page does. */

const REPORT_GREEN = '#008F75', REPORT_OUT = '#EB6834';
const theSeason = s => oddPeriod(s) ? SEASON[s] : 'ال' + SEASON[s];          // الشتوي، الصيفي

const sectionNo = p => (/^\s*(\d+)/.exec(tidy(p.sec)) || [])[1] || '';
/* The source mixes number and name in the section number and spells the names in several ways: group by the number. */
function sectionNames(entries) {
  const seen = new Map();
  for (const e of entries) {
    const p = e.part.p, no = sectionNo(p);
    const name = tidy(p.secn).trim() || tidy(p.sec).replace(/^\s*\d+\s*/, '').trim();
    if (!no || !name) continue;
    const n = seen.get(no) || seen.set(no, new Map()).get(no);
    n.set(name, (n.get(name) || 0) + 1);
  }
  return no => !no ? 'غير مسجلة' : seen.has(no) ? `${no} ${[...seen.get(no)].sort((a, b) => b[1] - a[1])[0][0]}` : no;
}

const placeFields = (year, season) => fields.filter(f => {
  const run = runInfo(f.p.run);
  return run.year === +year && run.season === season && inPlace(f.p.n) && inSection(f.p) && inZones(f.p);
});
const placeContracts = (year, season) => oncePerContract(contracts.filter(c => c.p.y === +year && c.p.s === season && inPlace(c.p.n) && inSection(c.p) && inZones(c.p)));

function reportScope() {
  const zones = [['#f-zp', 'مشروع الري'], ['#f-zs', 'المقاطعة']].filter(([id]) => $(id).value).map(([id, t]) => `${t} ${$(id).value}`);
  const place = placeScope();
  return zones.length ? {title: `${zones.join(' · ')} · ${place.title}`, sub: place.sub} : place;
}
function placeScope() {
  const q = $('#f-qadaa').value, n = $('#f-nahia').value, sec = $('#f-sec').value;
  const of = test => meta.places.find(test) || {};
  if (n) {
    const place = of(p => p.nahia === n), name = sec ? $('#f-sec').selectedOptions[0].text : '';
    return {title: `${name ? `المقاطعة ${name} · ` : ''}ناحية ${place.nahia_ar}`, sub: `قضاء ${place.qadaa_ar}`};
  }
  if (q) return {title: `قضاء ${of(p => p.qadaa === q).qadaa_ar}`, sub: sec ? `المقاطعة ${$('#f-sec').selectedOptions[0].text}` : ''};
  return {title: 'المناطق المحللة في الأنبار', sub: ''};
}

/* ---------- the map: four flat paths, zoomed to where the contracts and the planting are ---------- */
function reportMap(L, C) {
  const q = $('#f-qadaa').value, n = $('#f-nahia').value;
  const analysed = new Set(placesNow().map(p => p.nahia));
  const borders = geo.nahiyas.features.filter(f => n ? f.properties.name === n : q ? f.properties.q === q : analysed.has(f.properties.name));
  const green = L.filter(f => isCrop(f.p));
  const at = [...green, ...C].map(x => [px(x.centre.lng), py(x.centre.lat)]);
  let x0, y0, x1, y1;
  if (at.length) {                       // leave out a few far-off pieces, so the busy area is large enough to read
    const xs = at.map(a => a[0]).sort((a, b) => a - b), ys = at.map(a => a[1]).sort((a, b) => a - b);
    const low = v => v[Math.floor(v.length * .01)], high = v => v[Math.ceil(v.length * .99) - 1];
    [x0, y0, x1, y1] = [low(xs), low(ys), high(xs), high(ys)];
  } else [x0, y0, x1, y1] = boxOf(borders.length ? borders : geo.nahiyas.features);
  const pad = Math.max(x1 - x0, y1 - y0, .02) * .07;
  x0 -= pad; y0 -= pad; x1 += pad; y1 += pad;
  const join = list => list.map(x => outline(x.geometry)).join('');
  const layer = (d, fill, stroke = fill, width = .6) => `<path d="${d}" fill="${fill}" stroke="${stroke}" stroke-width="${width}" vector-effect="non-scaling-stroke"/>`;
  return `<svg class="rmap" viewBox="${x0} ${y0} ${x1 - x0} ${y1 - y0}" preserveAspectRatio="xMidYMid meet" role="img" aria-label="خارطة المزروع">
    ${layer(join(borders), '#F4F1EA', 'none')}
    ${layer(join(C), '#D6DBDE', 'none')}
    ${layer(join(green.filter(f => f.p.in || !meta.has_contracts)), REPORT_GREEN)}
    ${meta.has_contracts ? layer(join(green.filter(f => !f.p.in)), REPORT_OUT) : ''}
    ${layer(join(borders), 'none', '#37474F', 1.4)}
  </svg>`;
}

/* ---------- the pages ---------- */
const share = (a, b) => b ? `${Math.round(100 * a / b)}%` : '—';
const reportBar = (label, value, whole, colour) => `<div class="rbar"><span>${label}</span><i><b style="width:${whole ? 100 * value / whole : 0}%;background:${colour}"></b></i><strong><bdi>${fmt(value)}</bdi></strong><em><bdi>${share(value, whole)}</bdi></em></div>`;
const reportTable = (heads, rows, none) => `<table><thead><tr>${heads.map(h => `<th>${h}</th>`).join('')}</tr></thead><tbody>${rows.length
  ? rows.map(r => `<tr>${r.map(c => `<td>${c}</td>`).join('')}</tr>`).join('') : `<tr><td colspan="${heads.length}">${none}</td></tr>`}</tbody></table>`;

function comparison(year, season, total, C, ids) {
  const rows = [], other = season === 'winter' ? 'summer' : 'winter';
  const then = meta.runs.filter(r => r.year === year - 1 && r.season === season);
  if (then.length) {
    const before = areaOf(placeFields(year - 1, season));
    const areas = runs => [...new Set(runs.map(r => r.area))].sort().join('|');
    rows.push([`السنة السابقة (${theSeason(season)} <bdi>${year - 1}</bdi>)`, `<bdi>${fmt(before)}</bdi> دونم، والفرق <bdi dir="ltr">${total >= before ? '+' : ''}${fmt(total - before)}</bdi>`
      + (areas(then) === areas(seasonRuns()) ? '' : ' (المناطق المحللة مختلفة، فالمقارنة تقريبية)')]);
  } else rows.push([`السنة السابقة (${theSeason(season)} <bdi>${year - 1}</bdi>)`, 'لا يوجد تحليل لها بعد']);
  let unseen = 0;
  if (oddPeriod(season)) return {html: reportTable(['المقارنة', 'النتيجة'], rows, ''), unseen};   // not one of the two seasons
  if (twoSeasons(year)) {
    rows.push([`الموسم ${theSeason(other)} <bdi>${year}</bdi> (دونم مزروع)`, `<bdi>${fmt(areaOf(placeFields(year, other)))}</bdi>`]);
    if (C.length) {
      const summers = summerByContract(String(year)), count = {};
      for (const e of registerList()) if (ids.has(e.id)) {
        const state = contractYear(e, String(year), summers).state;
        count[state] = (count[state] || 0) + 1;
      }
      unseen = count.unknown || 0;
      rows.push(['العقود بالموسمين', Object.entries(YEAR_STATE).filter(([k]) => count[k]).map(([k, v]) => `${v[0]}: <bdi>${fmt(count[k])}</bdi>`).join('، ')]);
    }
  } else rows.push([`الموسم ${theSeason(other)} <bdi>${year}</bdi>`, 'لا يوجد تحليل له بعد']);
  return {html: reportTable(['المقارنة', 'النتيجة'], rows, ''), unseen};
}

async function reportHtml() {
  const year = +$('#year').value, season = $('#season').value, has = meta.has_contracts;
  const L = placeFields(year, season), C = has ? placeContracts(year, season) : [], scope = reportScope();
  const total = areaOf(L), inside = areaOf(L.filter(f => f.p.in)), outside = total - inside;
  const edges = areaOf(L.filter(f => !f.p.in && f.p.pin >= 50));
  const state = s => C.filter(c => c.p.st === s).length;
  const planted = state('planted'), partial = state('partial'), idle = state('not_planted'), unseen = state('outside_run');
  const pivots = new Set(L.filter(f => isField(f.p) && ['pivot', 'sprinkler'].includes(irrOf(f.p))).map(f => f.p.run + '|' + f.p.g)).size;
  const fieldsCount = L.filter(f => isField(f.p)).length;
  const ids = new Set(C.map(c => c.p.id));

  // section table and the two visit lists
  const rows = new Map();
  for (const e of registerList()) if (ids.has(e.id)) rows.set(e.id, e.rows.get(year + '|' + season));
  const entries = [...rows.values()], nameOfSection = sectionNames(entries);
  const bySection = new Map();
  for (const [id, row] of rows) {
    const key = sectionNo(row.part.p);
    const x = bySection.get(key) || bySection.set(key, [0, 0, 0, 0, 0]).get(key);
    const st = C.find(c => c.p.id === id).p.st;
    x[0]++; if (st === 'planted') x[1]++; else if (st === 'partial') x[2]++; else if (st === 'not_planted') x[3]++;
    x[4] += dunum(row.got);
  }
  const sorted = [...bySection].sort((a, b) => b[1][0] - a[1][0]);
  const top = sorted.slice(0, 7).map(([no, x]) => [`<bdi>${esc(nameOfSection(no))}</bdi>`, ...x.map(fmt)]);
  const rest = sorted.slice(7);
  if (rest.length) top.push([`باقي المقاطعات (${rest.length})`, ...[0, 1, 2, 3, 4].map(i => fmt(sum(rest, r => r[1][i])))]);

  const notPlanted = C.filter(c => c.p.st === 'not_planted').map(c => ({p: c.p, row: rows.get(c.p.id)}))
    .sort((a, b) => b.row.ha - a.row.ha).slice(0, 6)
    .map(({p, row}) => [`<bdi>${esc(p.number) || '—'}</bdi>`, `<bdi>${esc(nameOfSection(sectionNo(p)))}</bdi>`, `<bdi>${esc(tidy(p.par)) || '—'}</bdi>`, fmt(dunum(row.ha))]);
  const biggest = has ? L.filter(f => isField(f.p) && isCrop(f.p) && !f.p.in && f.p.pin < 50).sort((a, b) => b.p.ha - a.p.ha).slice(0, 6) : [];
  const at = await Promise.all(biggest.map(f => send('coords', {lat: f.centre.lat, lng: f.centre.lng})));
  const outRows = biggest.map((f, i) => [i + 1, `<bdi dir="ltr">${at[i].zone}N: ${Math.round(at[i][at[i].zone][0])} ${Math.round(at[i][at[i].zone][1])}</bdi>`, fmt(dunum(f.p.ha)), esc(visitShort(f.p.id))]);

  const comp = comparison(year, season, total, C, ids);
  const runs = seasonRuns().filter(r => L.some(f => f.p.run === r.run));
  const dates = (runs.length ? runs : seasonRuns()).flatMap(r => [r.image_start, r.image_end]).sort();
  const checked = L.filter(f => decided(f.p)).length;
  const made = new Date().toLocaleDateString('en-CA'), number = `R-${year}${oddPeriod(season) ? season.toUpperCase() : season === 'summer' ? 'S' : 'W'}-${made.replaceAll('-', '')}`;
  const page = (n, body) => `<div class="rpage"><header class="rhead">
      <div class="rlogos"><img src="img/logo-agri.png" alt="مديرية زراعة الأنبار"><img src="img/logo-anbar.png" alt="محافظة الأنبار"></div>
      <div class="rtitle"><b>تقرير الموسم الزراعي</b><span><bdi>${esc(scope.title)}</bdi>${scope.sub ? ` · <bdi>${esc(scope.sub)}</bdi>` : ''} · ${periodName(season)} <bdi>${year}</bdi></span></div>
      <img class="rgiz" src="img/logo-gizdz.png" alt="GIZ"></header>${body}
    <footer class="rfoot"><span>${PLATFORM} · رقم التقرير <bdi>${number}</bdi> · طبعه <bdi>${esc(me.username)}</bdi> بتاريخ <bdi>${made}</bdi></span><span>صفحة ${n} من 2</span></footer></div>`;
  const kpi = (v, label) => `<div><b><bdi>${v}</bdi></b><span>${label}</span></div>`;

  const lead = !L.length ? 'ما أكو نتائج لهذا المكان بهذا الموسم.'
    : `بلغ المزروع بـ${periodName(season)} <bdi>${year}</bdi> حوالي <b><bdi>${fmt(total)}</bdi></b> دونم`
    + (has ? `، <b><bdi>${share(inside, total)}</bdi></b> منها داخل العقود. ومن <bdi>${fmt(C.length)}</bdi> عقداً، <b><bdi>${fmt(planted)}</bdi></b> مزروع، و<bdi>${fmt(partial)}</bdi> مزروع جزئياً، و<b><bdi>${fmt(idle)}</bdi></b> لم يُزرع.` : '.');

  const short = runs.some(r => r.partial);              // some of this place was read in the contracts' blocks only
  const first = `<p class="rlead">${lead}</p>
    ${short ? '<p class="rwarn">⚠ التحليل لا يغطي كل هذا المكان بهذا الموسم (بلوكات العقود فقط)، فالمزروع وخارج العقود أقل من الواقع.</p>' : ''}
    <div class="rkpi">${kpi(fmt(total), 'دونم مزروع')}${has ? kpi(fmt(outside), 'دونم خارج العقود المتوفرة') : kpi(fmt(fieldsCount), 'حقل (1 هكتار فأكثر)')}
      ${has ? kpi(share(planted + partial, C.length), 'من العقود فيها زرع (10% فأكثر)') : kpi('—', 'العقود غير متوفرة')}
      ${kpi(fmt(pivots), has ? `محور أو مرشة، منها ${fmt(pivotsOutside(L))} خارج العقود` : 'محور أو مرشة')}</div>
    <div class="rmapbox">${reportMap(L, C)}</div>
    <div class="rkey"><span><i style="background:${REPORT_GREEN}"></i>${has ? 'مزروع داخل العقود' : 'مزروع'}</span>${has ? `<span><i style="background:${REPORT_OUT}"></i>مزروع خارج العقود</span><span><i style="background:#D6DBDE"></i>أرض عقود بلا زرع</span>` : ''}<span><i style="background:#F4F1EA;border:1px solid #999"></i>باقي الأرض</span></div>
    ${has ? `<div class="rtwo"><div><h2>المزروع (دونم)</h2>${reportBar('داخل العقود', inside, total, REPORT_GREEN)}${reportBar('خارج العقود', outside, total, REPORT_OUT)}
        ${edges >= 1 ? `<p class="rnote">من «خارج العقود» <bdi>${fmt(edges)}</bdi> دونم أطراف حقول أغلبها داخل عقد.</p>` : ''}</div>
      <div><h2>حالة العقود (عدد)</h2>${reportBar('مزروع', planted, C.length, REPORT_GREEN)}${reportBar('مزروع جزئياً', partial, C.length, '#7FC1B2')}${reportBar('لم يُزرع', idle, C.length, '#90A4AE')}${unseen ? reportBar('غير محلل', unseen, C.length, '#CFD8DC') : ''}
        <p class="rnote">مزروع: نصف العقد أو أكثر. جزئياً: من 10% إلى 50%.</p></div></div>` : ''}
    <div><h2>المقارنة</h2>${comp.html}</div>`;

  const second = `${has ? `<h2>حسب المقاطعة</h2>${reportTable(['المقاطعة', 'العقود', 'مزروع', 'جزئياً', 'لم يُزرع', 'المزروع داخلها (دونم)'], top, 'ماكو عقود بهذا المكان')}
      <h2>للزيارة: أكبر العقود التي لم تُزرع</h2>${reportTable(['رقم العقد', 'المقاطعة', 'القطعة', 'المساحة (دونم)'], notPlanted, 'ماكو عقد غير مزروع')}
      <p class="rnote">«—» يعني أن المعلومة غير موجودة في بيانات العقود.</p>
      <h2>للزيارة: أكبر الحقول المزروعة خارج العقود</h2>${reportTable(['#', 'الإحداثي (UTM)', 'المساحة (دونم)', 'ملاحظة الزيارة'], outRows, 'ماكو حقل خارج العقود')}`
    : '<p class="rnote">ملف العقود غير متوفر، فلا توجد جداول للعقود.</p>'}
    <h2>حدود هذه الأرقام</h2><ul class="rlimits">
      <li>من صور <bdi>Sentinel-2</bdi> للفترة <bdi>${esc(dates[0])}</bdi> إلى <bdi>${esc(dates[dates.length - 1])}</bdi>. تكشف الخضرة، ولا تحدد نوع المحصول ولا الإنتاج.</li>
      <li>دقة النتائج لم تُقَس ميدانياً بعد.</li>
      <li>${corrected ? (checked ? `تشمل تصحيح الموظفين على <bdi>${fmt(checked)}</bdi> حقل.` : 'لا يوجد تصحيح يدوي على حقول هذا المكان.') : 'أرقام آلية، بدون التصحيح اليدوي.'}</li>
      ${has ? '<li>«خارج العقود» يعني خارج طبقة العقود المتوفرة، ولا يعني تجاوزاً قبل مراجعة الأضابير.</li>' : ''}
      ${comp.unseen ? `<li>مقارنة الموسمين غير مكتملة: <bdi>${fmt(comp.unseen)}</bdi> عقداً لم تُشاهَد بأحد الموسمين.</li>` : ''}
      ${short ? '<li>بعض المناطق حُللت ببلوكات العقود فقط، فالمزروع وخارج العقود فيها أقل من الواقع.</li>' : ''}
    </ul><p class="rcredit">${CREDIT}</p>`;
  return page(1, first) + page(2, second);
}

/* ---------- on screen and on paper ---------- */
function closeReport() {
  if (!$('#reportview')) return;
  for (const id of ['#sheetview', '#sheetpage']) if ($(id)) $(id).remove();
  document.body.classList.remove('printsheet');
  document.removeEventListener('keydown', reportKey);
}
const reportKey = e => { if (e.key === 'Escape') closeReport(); };
async function openReport() {
  closeSheet(); closeReport();
  const pages = await reportHtml();
  closeReport();
  const view = document.body.appendChild(Object.assign(document.createElement('div'), {id: 'sheetview'}));
  view.innerHTML = `<div class="sbar" id="reportview"><span class="hint">التقرير يتبع السنة والموسم والقضاء والناحية والمقاطعة اللي مختارها</span>
      <button type="button" class="on" id="report-print">🖨️ اطبع أو احفظ PDF</button><button type="button" id="report-close">✕ سد</button></div>${pages}`;
  document.head.appendChild(Object.assign(document.createElement('style'), {id: 'sheetpage', textContent: '@page{size:A4;margin:0}'}));
  document.body.classList.add('printsheet');
  $('#report-close').onclick = closeReport;
  $('#report-print').onclick = async () => {
    await Promise.all($$('.rpage img').map(i => i.decode().catch(() => {})));
    window.print();
  };
  document.addEventListener('keydown', reportKey);
  view.scrollTop = 0;
}
