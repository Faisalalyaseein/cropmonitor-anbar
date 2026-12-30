'use strict';
/* The contracts page: find a contract by holder, numbers, section or parcel; its card, its history, its printout.
   Declarations only; app.js starts it. */

const REG = {text: '', sec: '', par: '', nahia: '', st: '', sea: '', path: '', chosen: '', said: '', bad: false, adding: false};
let moves = {}, moveKinds = [];              // contract id -> its transactions; the kinds the server accepts
const MONTHS = ['كانون الثاني', 'شباط', 'آذار', 'نيسان', 'أيار', 'حزيران', 'تموز', 'آب', 'أيلول', 'تشرين الأول', 'تشرين الثاني', 'كانون الأول'];
/* winter and summer are the two seasons; mMM is an analysis of other dates (early, mid-season...), named by its month */
const SEASON = {winter: 'شتوي', summer: 'صيفي', ...Object.fromEntries(MONTHS.map((m, i) => ['m' + String(i + 1).padStart(2, '0'), 'تحليل ' + m]))};
const oddPeriod = s => s.startsWith('m') || s.startsWith('e');
const isEarly = s => s.startsWith('e');          // early emergence: new green since November
const grownWord = s => isEarly(s) ? 'خضرة جديدة' : 'مزروع';
for (const m of [12, 1, 2, 3]) SEASON['e' + String(m).padStart(2, '0')] = 'طلوع مبكر (' + MONTHS[m - 1] + ')';
const periodName = s => oddPeriod(s) ? SEASON[s] : 'الموسم ' + (s === 'winter' ? 'الشتوي' : 'الصيفي');
const periodMonth = s => oddPeriod(s) ? +s.slice(1) : s === 'winter' ? 4 : 7;
const REG_LIMIT = 100;

const plain = v => String(v ?? '').trim().toLowerCase().replace(/[\u064B-\u0652\u0640]/g, '')      // Arabic typed in any of its forms
  .replace(/[أإآ]/g, 'ا').replace(/ى/g, 'ي').replace(/ة/g, 'ه').replace(/[٠-٩]/g, d => '٠١٢٣٤٥٦٧٨٩'.indexOf(d));
const tidy = v => String(v ?? '').replace(/\.0$/, '');                       // numbers that the source holds as 12.0
const innerNo = id => id.slice(-7).toUpperCase();
const stateOfPct = (pct, seen, season, parts) => isEarly(season)
  ? (pct >= 10 ? 'emerged' : seen !== null && seen < 70 ? 'outside_run' : (parts || []).includes('green_before') ? 'green_before' : 'not_yet')
  : pct >= 50 ? 'planted' : pct >= 10 ? 'partial' : seen !== null && seen < 80 ? 'outside_run' : 'not_planted';
const stateTag = st => `<span class="st" style="background:${stateOf(st)[1]}">${stateOf(st)[0]}</span>`;
const nahiaAr = n => (meta.places.find(x => x.nahia === n) || {}).nahia_ar
  || (geo.nahiyas && (geo.nahiyas.features.find(f => f.properties.name === n) || {properties: {}}).properties.ar) || n || 'غير معروفة';
const holderText = p => p.holder ? esc(p.holder) : p.number ? `عقد <bdi>${esc(p.number)}</bdi>` : 'بدون اسم';

/* One entry per contract, with one line per year and season it was analysed in. */
function registerList() {
  const byId = new Map();
  for (const c of contracts) {
    const p = c.p;
    let e = byId.get(p.id);
    if (!e) byId.set(p.id, e = {id: p.id, p, rows: new Map()});
    const key = p.y + '|' + p.s;
    const r = e.rows.get(key) || {y: p.y, s: p.s, ha: 0, got: 0, n: 0, sh: 0, nvs: 0, svs: 0, nvw: 0, svw: 0, part: c};
    r.ha += p.ha; r.got += p.got; r.n += 1; r.sh += (p.seen ?? 100) * p.ha;
    if (p.nv != null) { r.nvs += p.nv * p.ha; r.nvw += p.ha; }
    if (p.sv != null) { r.svs += p.sv * p.ha; r.svw += p.ha; }
    (r.sts = r.sts || []).push(p.st);
    if (p.ha >= r.part.p.ha) r.part = c;                       // a contract crossing two areas: show its larger part
    e.rows.set(key, r);
  }
  for (const e of byId.values()) for (const r of e.rows.values()) {
    r.pct = r.n === 1 ? r.part.p.pct : Math.round(1000 * r.got / r.ha) / 10;
    r.seen = r.ha ? r.sh / r.ha : null;
    r.st = r.n === 1 ? r.part.p.st : stateOfPct(r.pct, r.seen, r.s, r.sts);
    r.nv = r.nvw ? r.nvs / r.nvw : null; r.sv = r.svw ? r.svs / r.svw : null;
  }
  return [...byId.values()];
}
const contractHistory = e => [...e.rows.values()].sort((a, b) => b.y - a.y || periodMonth(b.s) - periodMonth(a.s));

/* The middle NDVI of the sub-district's contracts in one analysis: what a contract's own value is set against. */
const nahiaMedians = new Map();
function nahiaNdvi(n, y, s) {
  const key = `${n}|${y}|${s}`;
  if (!nahiaMedians.has(key)) {
    const all = contracts.filter(c => c.p.n === n && c.p.y === y && c.p.s === s && c.p.nv != null).map(c => c.p.nv).sort((a, b) => a - b);
    nahiaMedians.set(key, all.length ? (all[(all.length - 1) >> 1] + all[all.length >> 1]) / 2 : null);
  }
  return nahiaMedians.get(key);
}
const ndviCell = v => v == null ? '—' : `<bdi dir="ltr">${v.toFixed(2)}</bdi><i class="nbar"><b style="width:${Math.max(0, Math.min(1, v)) * 100}%"></b></i>`;

function searched() {
  const q = plain(REG.text), sec = plain(tidy(REG.sec)), par = plain(tidy(REG.par));
  const year = $('#year').value, summers = REG.sea ? summerByContract(year) : null;
  return registerList().filter(e => {
    const p = e.p, now = e.rows.get(period());
    if (q && !([p.number, p.holder, p.mom, p.file, p.farmer, ...ownFields(p).map(x => x[1])].some(v => plain(v).includes(q)) || innerNo(e.id).toLowerCase() === q)) return false;
    const no = plain(tidy(p.sec));                             // the source often holds "21 name" as the number
    if (sec && !(no === sec || no.startsWith(sec + ' ') || (!/^\d+$/.test(sec) && (no.includes(sec) || plain(p.secn).includes(sec))))) return false;
    if (par && plain(tidy(p.par)) !== par) return false;
    if (REG.nahia && p.n !== REG.nahia) return false;
    if (REG.sea) { const c = contractYear(e, year, summers); if (REG.sea === 'perm' ? !c.perm : c.state !== REG.sea) return false; }
    if (REG.path && !(now && now.part.p.pth === REG.path)) return false;
    return !REG.st || (now && now.st === REG.st);
  }).sort((a, b) => !tidy(a.p.sec) - !tidy(b.p.sec) || tidy(a.p.sec).localeCompare(tidy(b.p.sec), 'ar', {numeric: true})   // no section: last
    || !tidy(a.p.par) - !tidy(b.p.par) || tidy(a.p.par).localeCompare(tidy(b.p.par), 'ar', {numeric: true}));
}

function regRows() {
  const list = searched();
  if (!list.some(e => e.id === REG.chosen)) REG.chosen = list.length ? list[0].id : '';
  const shown = list.slice(0, REG_LIMIT);
  const chosen = list.find(e => e.id === REG.chosen);
  if (chosen && !shown.includes(chosen)) shown.unshift(chosen);
  $('#reg-count').textContent = list.length > REG_LIMIT ? `${fmt(list.length)} عقد، تبين أول ${REG_LIMIT}. ضيق البحث.` : `${fmt(list.length)} عقد`;
  $('#reg-rows').innerHTML = shown.map(e => {
    const now = e.rows.get(period()), p = e.p;
    return `<tr class="pick${e.id === REG.chosen ? ' sel' : ''}" data-id="${esc(e.id)}" tabindex="0"><td><bdi>${esc(p.number) || '—'}</bdi></td><td>${holderText(p)}</td><td><bdi>${esc(tidy(p.sec)) || '—'}</bdi> / <bdi>${esc(tidy(p.par)) || '—'}</bdi></td>
      <td>${fmt(dunum((now || contractHistory(e)[0]).ha))}</td><td>${esc(nahiaAr(p.n))}</td><td>${now ? stateTag(now.st) : '<span class="note">ما محلل بهذا الموسم</span>'}${now && now.part.p.pth ? `<br>${pathText(now.part.p)}` : ''}</td></tr>`;
  }).join('') || '<tr><td colspan="6">ماكو عقد يطابق البحث</td></tr>';
  regCard(chosen);
}

/* The contract's outline and the cultivated pieces inside it, drawn without any background. */
function regSketch(part) {
  const p = part.p;
  const own = fields.filter(f => f.p.in && f.p.cu === p.id && runInfo(f.p.run).year === p.y && runInfo(f.p.run).season === p.s && isCrop(f.p));
  const [x0, y0, x1, y1] = boxOf([part]);
  const pad = Math.max(x1 - x0, y1 - y0) * .06;
  return `<svg class="sketch" dir="ltr" viewBox="${x0 - pad} ${y0 - pad} ${x1 - x0 + 2 * pad} ${y1 - y0 + 2 * pad}" role="img" aria-label="شكل العقد والمزروع داخله">
    ${own.map(f => `<path d="${outline(f.geometry)}" fill="#009E73"/>`).join('')}
    <path d="${outline(part.geometry)}" fill="none" stroke="#263238" stroke-width="2" vector-effect="non-scaling-stroke"/></svg>`;
}

function regFacts(e, r) {
  const p = e.p;
  return `<dl><dt>الناحية</dt><dd>${esc(nahiaAr(p.n))}</dd><dt>المقاطعة</dt><dd>${sectorText(p)}</dd><dt>القطعة</dt><dd>${esc(tidy(p.par)) || 'غير مسجلة'}</dd>
    <dt>رقم العقد</dt><dd>${p.number ? `<bdi>${esc(p.number)}</bdi>` : 'غير مدخل'}</dd><dt>رقم الإضبارة</dt><dd>${p.file ? `<bdi>${esc(p.file)}</bdi>` : 'غير مدخل'}</dd><dt>الإفراز</dt><dd>${p.ifraz ? `<bdi>${esc(p.ifraz)}</bdi>` : 'غير مدخل'}</dd>
    <dt>رقم المزارع</dt><dd>${p.farmer ? `<bdi>${esc(p.farmer)}</bdi>` : 'غير مدخل'}</dd>${p.mom ? `<dt>اسم الأم</dt><dd><bdi>${esc(p.mom)}</bdi></dd>` : ''}
    <dt>المساحة المسجلة</dt><dd>${p.dec ? `<bdi>${fmt(p.dec)}</bdi> دونم` : 'غير مسجلة'}</dd><dt>المساحة على الخارطة</dt><dd><bdi>${fmt(dunum(r.ha))}</bdi> دونم</dd>
    ${pathText(r.part.p) ? `<dt>مسار الموسم</dt><dd>${pathText(r.part.p)}</dd>` : ''}${ownRows(p)}<dt>رقم داخلي</dt><dd><bdi>${innerNo(e.id)}</bdi></dd></dl>`;
}
/* A season's planted area once the person's crops and drawings are counted: the automatic figure plus what they changed.
   null when nothing inside the contract was changed. */
function correctedHa(e, r) {
  const own = fields.filter(f => f.p.in && f.p.cu === e.id && runInfo(f.p.run).year === r.y && runInfo(f.p.run).season === r.s);
  if (!own.some(f => f.p.lab || f.p.ed)) return null;
  const now = p => p.lab && p.lab.cls && p.lab.cls !== 'UND' ? GROWN.includes(p.lab.cls) : p.k <= 3;
  const change = own.reduce((sum, f) => sum + (now(f.p) - (f.p.k <= 3)) * f.p.ha, 0);
  return Math.min(r.ha, Math.max(0, r.got + change));
}
function regHistory(e, buttons) {
  const rows = contractHistory(e), after = rows.map(r => correctedHa(e, r)), changed = after.some(v => v !== null);
  return `<table class="hist"><thead><tr><th>السنة</th><th>الفترة</th><th>${rows.some(r => isEarly(r.s)) ? 'المزروع أو الخضرة الجديدة' : 'المزروع'} (دونم)</th>${changed ? '<th>بعد تعديلك</th>' : ''}<th>النسبة</th><th>الحالة</th><th title="وسيط NDVI داخل العقد">NDVI</th><th title="وسيط SAVI داخل العقد، أقل تأثراً بلون التربة">SAVI</th><th title="وسيط NDVI لعقود نفس الناحية بنفس الفترة">NDVI الناحية</th>${buttons ? '<th></th>' : ''}</tr></thead><tbody>`
    + rows.map((r, i) => `<tr><td>${r.y}</td><td>${SEASON[r.s]}</td><td>${fmt(dunum(r.got))}</td>${changed ? `<td>${after[i] === null ? '—' : fmt(dunum(after[i]))}</td>` : ''}<td><bdi>${r.pct}%</bdi></td><td>${stateTag(r.st)}</td><td>${ndviCell(r.nv)}</td><td><bdi dir="ltr">${r.sv == null ? '—' : r.sv.toFixed(2)}</bdi></td><td>${ndviCell(nahiaNdvi(e.p.n, r.y, r.s))}</td>
      ${buttons ? `<td><button type="button" data-show="${r.y}|${r.s}">خارطة</button></td>` : ''}</tr>`).join('') + '</tbody></table>';
}

/* ---------- transactions: what happened to the contract, one line each ---------- */
function applyMoves(all) { moves = all || {}; }

function movesHtml(e) {
  const list = moves[e.id] || [], p = e.p;
  const shown = list.length ? `<table><thead><tr><th>التاريخ</th><th>المعاملة</th><th>من</th><th>إلى</th><th>رقم الكتاب</th><th>أدخلها</th></tr></thead><tbody>`
    + list.map(m => `<tr><td><bdi>${esc(m.date)}</bdi></td><td>${esc(m.kind)}${m.note ? `<br><span class="note">${esc(m.note)}</span>` : ''}</td><td>${esc(m.from) || '—'}</td>
      <td>${esc(m.to) || '—'}</td><td><bdi>${esc(m.doc) || '—'}</bdi></td><td><bdi>${esc(m.by)}</bdi><br><bdi class="note">${esc(m.at.slice(0, 16).replace('T', ' '))}</bdi></td></tr>`).join('') + '</tbody></table>'
    : '<p class="note">ما مسجلة أي معاملة على هذا العقد.</p>';
  if (!isAdmin()) return `<h4>المعاملات</h4>${shown}`;
  const input = (name, label, value = '', extra = 'maxlength="100"') => `<label>${label}<input name="${name}" value="${esc(value)}" autocomplete="off" ${extra}></label>`;
  return `<h4>المعاملات</h4>${shown}
    <details id="move-box"${REG.adding ? ' open' : ''}><summary>➕ معاملة جديدة</summary>
      <form id="move-form" data-id="${esc(e.id)}">
        <label>النوع<select name="kind">${moveKinds.map(k => `<option>${esc(k)}</option>`).join('')}</select></label>
        ${input('date', 'تاريخ المعاملة', '', 'type="date" required')}${input('from', 'من', p.sample ? '' : p.holder)}${input('to', 'إلى')}
        ${input('doc', 'رقم الكتاب', '', 'maxlength="60"')}${input('note', 'ملاحظة', '', 'maxlength="500"')}
        <label class="tick"><input type="checkbox" name="holder"> خلي «إلى» هو المتعاقد الحالي</label><button>سجّل المعاملة</button></form></details>`;
}

function regSay(text, bad) {
  REG.said = text; REG.bad = !!bad;
  const p = $('#reg-card .said');
  if (p) { p.textContent = text; p.className = 'said ' + (bad ? 'bad' : 'good'); }
}

function regCard(e) {
  const el = $('#reg-card');
  if (!e) { el.innerHTML = '<p class="note">اختر عقد من القائمة.</p>'; return; }
  const p = e.p, r = e.rows.get(period()) || contractHistory(e)[0];
  const input = (name, label, value, hint = '') => `<label>${label}<input name="${name}" maxlength="${name === 'name' ? 100 : 40}" value="${esc(value)}" placeholder="${hint}" autocomplete="off"></label>`;
  const own = isAdmin() ? '<button type="button" data-undo title="يرجع آخر حفظ إلك">↩️ تراجع</button>' : '';
  el.innerHTML = `<h3>${holderText(p)}</h3>
    <div class="regtop">${regSketch(r.part)}${regFacts(e, r)}</div>
    <p class="note">الرسم: حدود العقد، والأخضر هو ال${isEarly(r.s) ? 'خضرة الجديدة' : 'مزروع'} داخله بـ${periodName(r.s)} ${r.y}.</p>
    ${seasonStrip(e)}${regHistory(e, true)}${addedRows(p)}
    <div class="acts"><button type="button" class="on" data-show="${r.y}|${r.s}">أرني على الخارطة</button><button type="button" data-print>🖨️ خارطة العقد للطباعة</button>${own}</div>
    ${!isAdmin() ? (me.role === 'viewer' ? '' : '<p class="note">لإدخال الاسم والأرقام اختر «شغل» فوق.</p>') : `<form id="reg-form" data-id="${esc(e.id)}">${input('name', 'اسم المتعاقد', p.holder || '')}
      ${input('number', 'رقم العقد', p.number || '')}${input('file', 'رقم الإضبارة', p.file || '')}${input('ifraz', 'الإفراز', p.ifraz || '')}${input('farmer', 'رقم المزارع', p.farmer || '')}<button>حفظ</button></form>`}
    <p class="said ${REG.bad ? 'bad' : 'good'}" role="status">${esc(REG.said)}</p>
    ${visitRows(e.id)}${movesHtml(e)}`;
}

function renderRegister() {
  if (!$('#reg-q')) {
    const field = (id, label, value, type = 'search') => `<label>${label}<input id="${id}" type="${type}" value="${esc(value)}" autocomplete="off"></label>`;
    $('#reg').innerHTML = `<div class="regbar">${field('reg-q', 'رقم العقد، المتعاقد، الإضبارة، أو رقم المزارع', REG.text)}${field('reg-sec', 'المقاطعة', REG.sec)}${field('reg-par', 'القطعة', REG.par)}
        <label>الناحية<select id="reg-n"><option value="">كل النواحي المحللة</option>${[...new Set(contracts.map(c => c.p.n))].map(n => `<option value="${esc(n)}">${esc(nahiaAr(n))}</option>`).join('')}</select></label>
        ${anyTwoSeasons() ? `<label>الشتوي والصيفي<select id="reg-sea"><option value="">الكل</option>${Object.entries(YEAR_STATE).map(([k, v]) => `<option value="${k}">${v[0]}</option>`).join('')}<option value="perm">فيه مرشح دائم</option></select></label>` : ''}
        ${anyPaths() ? `<label>مسار الموسم<select id="reg-path"><option value="">الكل</option>${Object.entries(PATHS).map(([k, v]) => `<option value="${k}">${v[0]}</option>`).join('')}</select></label>` : ''}
        <label>حالة العقد<select id="reg-st"><option value="">الكل</option>${Object.entries(STATE).map(([k, s]) => `<option value="${k}">${s[0]}</option>`).join('')}</select></label></div>
      <p class="note"><button type="button" data-csv>⬇ القائمة CSV</button> <span id="reg-count"></span> · البحث يشمل العقود داخل المناطق المحللة بس.</p>
      <div class="regcols"><div class="regbox"><table><thead><tr><th>رقم العقد</th><th>المتعاقد</th><th>المقاطعة / القطعة</th><th>دونم</th><th>الناحية</th><th>الحالة</th></tr></thead><tbody id="reg-rows"></tbody></table></div>
        <div class="regbox" id="reg-card"></div></div>`;
    $('#reg-n').value = REG.nahia; $('#reg-st').value = REG.st; if ($('#reg-sea')) $('#reg-sea').value = REG.sea;
    if ($('#reg-path')) $('#reg-path').value = REG.path;
  }
  regRows();
}

function regShow(id, key) {
  const e = registerList().find(x => x.id === id);
  if (!e) return;
  const r = e.rows.get(key) || contractHistory(e)[0];
  $('#clear').click();                                             // a filter left on could hide the contract
  $('#year').value = String(r.y); periodChoices(); $('#season').value = r.s; $('#year').dispatchEvent(new Event('change'));
  const box = $('[data-l=contracts]'); if (!box.checked) box.click();
  needZoom = false;
  showPage('map');
  map.fitBounds(r.part.bounds, {maxZoom: 15, animate: false});
  saved = ''; reviewing = false;
  pick([r.part], map.latLngToContainerPoint(r.part.centre));
}

function registerEvents() {
  const el = $('#reg');
  el.addEventListener('input', e => {
    const key = {'reg-q': 'text', 'reg-sec': 'sec', 'reg-par': 'par', 'reg-n': 'nahia', 'reg-st': 'st', 'reg-sea': 'sea', 'reg-path': 'path'}[e.target.id];
    if (key) { REG[key] = e.target.value; REG.said = ''; REG.adding = false; regRows(); }
  });
  const choose = e => {
    const row = e.target.closest('tr[data-id]');
    if (row) { REG.chosen = row.dataset.id; REG.said = ''; REG.bad = REG.adding = false; regRows(); $(`#reg-rows tr[data-id="${CSS.escape(row.dataset.id)}"]`).focus(); }
  };
  el.addEventListener('click', e => {
    const show = e.target.closest('[data-show]');
    if (show) return regShow(REG.chosen, show.dataset.show);
    if (e.target.closest('[data-print]')) return openSheet(REG.chosen);
    if (e.target.closest('[data-csv]')) return registerCsv();
    if (e.target.closest('[data-undo]')) return undo();
    if (e.target.closest('#move-box > summary')) { REG.adding = !$('#move-box').open; return; }
    const remove = e.target.closest('[data-remove]');
    if (remove) return removeClick(remove);
    choose(e);
  });
  el.addEventListener('keydown', e => { if (e.key === 'Enter' && e.target.matches('tr[data-id]')) choose(e); });
  el.addEventListener('submit', e => {
    e.preventDefault();
    const f = e.target;
    if (f.id === 'move-form') {
      const event = {holder: f.elements.holder.checked};
      for (const name of ['kind', 'date', 'from', 'to', 'doc', 'note']) event[name] = f.elements[name].value;
      return send('event', {contract: f.dataset.id, event})       // on refusal what was typed stays
        .then(({events, holders}) => { applyMoves(events); applyHolders(holders); REG.adding = false; REG.said = '✓ انسجلت المعاملة'; REG.bad = false; regRows(); })
        .catch(err => regSay(err.message, true));
    }
    const body = {contract: f.dataset.id, number: f.elements.number.value, file: f.elements.file.value,
      ifraz: f.elements.ifraz.value, farmer: f.elements.farmer.value, name: f.elements.name.value};
    send('holder', body).then(({holders}) => { applyHolders(holders); REG.said = '✓ انحفظ'; REG.bad = false; regRows(); })
      .catch(err => regSay(err.message, true));
  });
}
