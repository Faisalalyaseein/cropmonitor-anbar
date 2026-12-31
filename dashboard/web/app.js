'use strict';
/* Filters, the map page and the start. All shapes are loaded once; filtering and colouring happen here. */

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const fmt = n => Math.round(n).toLocaleString('en-US');
const dunum = ha => ha * 4;                       // the engine's unit: 1 ha = 4 dunum

const CLASSES = {1: 'محور مؤكد', 2: 'محور محتمل', 3: 'خضرة أخرى', 10: 'طحالب على الماء', 11: 'خضرة حضرية', 12: 'رسم يدوي'};
const REASONS = {pivot_probable: 'محور محتمل', near_water: 'قريب من الماء', reed: 'قصب وبردي محتمل', wetland: 'أرض رطبة',
  wadi: 'مسار وادي', evergreen: 'دائم الخضرة', outside: 'خارج العقود', allyear: 'أخضر شتاء وصيف'};
const STATE = {planted: ['مزروع', '#00695C'], partial: ['جزئياً', '#FF8F00'], not_planted: ['غير مزروع', '#D50000'],
  emerged: ['طلعت بيه خضرة', '#00695C'], not_yet: ['ما بيّن بعد', '#546E7A'], green_before: ['خضرا من قبل', '#FF8F00']};
const stateOf = st => STATE[st] || ['غير محلل', '#78909C'];      // a contract added where no run has looked yet
const MODES = {
  pat: {name: 'لوّن حسب النمط', cats: [['pivot', 'محور', '#1565C0'], ['probable', 'محور محتمل', '#D55E00'],
    ['field', 'خضرة أخرى', '#009E73'], ['other', 'مو محسوبة (طحالب، حضرية، أو مو زرع)', '#9E9E9E']],
    of: p => patternOf(p)},
  irr: {name: 'لوّن حسب نوع الري', cats: [], of: p => irrOf(p)},              // lists come with the labels, at start
  sea: {name: 'لوّن حسب المواسم', cats: [], of: p => seasonKey(p)},         // only when a year has both seasons
  crop: {name: 'لوّن حسب المحصول', cats: [], of: p => { const k = cropKey(p);
    return k === 'none' ? 'none' : MODES.crop.cats.some(c => c[0] === k) ? k : 'notcrop'; }},
};

let meta, fields = [], contracts = [], map, shapes, mode = 'pat';
let page = 'map', geo = {}, lastView = null, needZoom = false;
const hidden = new Set();

// a session that has ended (or an account switched off) goes back to the sign-in page
const get = name => fetch('api/' + name).then(r => { if (r.status === 401) location.reload(); if (!r.ok) throw new Error(name + ': ' + r.status); return r.json(); });
const on = k => $(`[data-l=${k}]`).checked;

/* ---------- what is shown ---------- */
const runInfo = run => meta.runs.find(r => r.run === run) || {};
const inSeason = (run, season = $('#season').value) => { const r = runInfo(run); return String(r.year) === $('#year').value && r.season === season; };
const inPlace = n => {
  const q = $('#f-qadaa').value, v = $('#f-nahia').value;
  return (!v || n === v) && (!q || meta.places.some(p => p.nahia === n && p.qadaa === q));
};
const seasonRuns = () => meta.runs.filter(r => inSeason(r.run));
const period = () => $('#year').value + '|' + $('#season').value;
const placesNow = () => meta.places.filter(p => p.periods.includes(period()));    // analysed in the chosen season
const filterState = () => ({crop: $('#f-crop').value, sec: $('#f-sec').value, in: $('#f-in').value, st: $('#f-st').value, irr: $('#f-irr').value,
  k: $('#f-k').value, sea: $('#f-sea').value, zp: $('#f-zp').value, zs: $('#f-zs').value, cert: $('#f-c').value, view: $('#f-view').checked});
const sectionKey = p => `${p.n}|${p.sec || ''}|${p.secn || ''}`;
const inSection = p => !$('#f-sec').value || (p.in !== 0 && sectionKey(p) === $('#f-sec').value);
/* The filters above both pages. `anyPlace` leaves out the place filters (to compare places), `view` applies "what the map shows". */
/* «zp» and «zs»: the irrigation project and the sector of the layers a person linked. */
const inZones = p => (!$('#f-zp').value || p.zp === $('#f-zp').value) && (!$('#f-zs').value || p.zs === $('#f-zs').value);
function passes(f, {anyPlace = false, view = false, season, anySeason = false, anyZone = false} = {}) {
  const p = f.p, s = filterState();
  if (!anyZone && !inZones(p)) return false;
  if (!anySeason && !passesSeason(p, s.sea)) return false;
  if (!inSeason(p.run, season) || (!anyPlace && !(inPlace(p.n) && inSection(p)))) return false;
  if ((s.in === 'in' && !p.in) || (s.in === 'out' && p.in) || (s.in === 'mostly' && (p.in || p.pin >= 50))) return false;
  if ((s.st && p.st !== s.st) || (s.k && MODES.pat.of(p) !== s.k) || (s.cert && certOf(p) !== s.cert) || (s.crop && cropKey(p) !== s.crop)) return false;
  if (s.irr && (s.irr === 'spray' ? !['pivot', 'sprinkler'].includes(irrOf(p)) : irrOf(p) !== s.irr)) return false;
  return !(view && s.view && lastView && !lastView.intersects(f.bounds));
}
function passesContract(c, {anyPlace = false, view = false} = {}) {
  const p = c.p, s = filterState();
  if (String(p.y) !== $('#year').value || p.s !== $('#season').value) return false;
  if (!inZones(p) || (!anyPlace && !(inPlace(p.n) && inSection(p)))) return false;
  if (s.in === 'out' || s.in === 'mostly' || (s.st && p.st !== s.st)) return false;
  return !(view && s.view && lastView && !lastView.intersects(c.bounds));
}
const visibleFields = () => fields.filter(f => passes(f) && on(f.p.in ? 'inside' : 'outside') && !hidden.has(MODES[mode].of(f.p)));
const visibleContracts = () => on('contracts') ? contracts.filter(c => passesContract(c)) : [];

/* ---------- drawing ---------- */
const FAR = 12;                       // below this zoom the fields are drawn without outlines
const far = () => map.getZoom() < FAR;
let drawnFar = null;
let image = '', pictures = {};        // the analysed picture shown under the fields: '', 'tc' or 'ndvi'

/* The dates of the pictures of what is on the screen (they differ from one area to another). */
function imageDates() {
  if (!image) { $('#imgdate').textContent = ''; return; }
  const c = map.getCenter();
  const all = seasonRuns();
  const here = all.filter(r => r.bounds && L.latLngBounds(r.bounds).contains(c));
  const shown = here.length && map.getZoom() >= 10 ? here : all;
  if (!shown.length) { $('#imgdate').textContent = 'ما أكو صور لهاي السنة وهذا الموسم'; return; }
  const have = shown.filter(r => image === 'tc' ? r.truecolor : r.ndvi);
  if (!have.length) {
    $('#imgdate').textContent = image === 'tc' ? 'ما أكو صورة حقيقية منزلة هنا. شغّل التحليل وخيار الصورة الحقيقية مأشر.' : 'ما أكو صورة NDVI هنا.';
    return;
  }
  const from = have.map(r => r.image_start).sort()[0], to = have.map(r => r.image_end).sort().at(-1);
  const names = [...new Set(have.map(r => r.name))];
  $('#imgdate').innerHTML = `<b>Sentinel-2 · ${names.length === 1 ? esc(names[0]) : 'عدة مناطق'}</b><br>من <bdi>${esc(from)}</bdi> إلى <bdi>${esc(to)}</bdi>`
    + `<br>${image === 'tc' ? 'من أصفى أيام الفترة · ألوان الأرض الساطعة معدلة للعرض' : 'أعلى خضرة خلال الفترة'}${have.length < shown.length ? ' · بعض المناطق بدون صورة' : ''}`;
}
function showImage(kind) {
  $('#over-box').hidden = !kind;
  image = kind;
  $$('[data-img]').forEach(b => b.classList.toggle('on', b.dataset.img === kind));
  for (const [key, layer] of Object.entries(pictures)) key === kind ? layer.addTo(map) : layer.remove();
  $('#op').hidden = !kind;
  imageDates(); render();
}

let over = true;                             // the results stay on top of a picture until the person turns them off
function fieldStyle(f) {
  const colour = MODES[mode].cats.find(c => c[0] === MODES[mode].of(f.p))[2];
  const review = certOf(f.p) === 'review';
  if (picked.includes(f)) return {stroke: true, color: '#FFEB3B', weight: 4, dashArray: null, fillColor: colour, fillOpacity: image && !over ? .25 : .85};
  if (image && !over) return {stroke: true, color: image === 'ndvi' && colour === '#009E73' ? '#111' : colour, weight: far() ? .5 : review ? 1.4 : 2, dashArray: review ? '5 3' : null, fillColor: colour, fillOpacity: 0};   // the picture must stay readable
  return {stroke: !far(), color: review ? '#111' : '#fff', weight: review ? 1.2 : .7, dashArray: review ? '4 3' : null, fillColor: colour, fillOpacity: far() ? .9 : .72};
}
function contractStyle(c) {
  return picked.includes(c) ? {color: '#FFEB3B', weight: 4, fill: false}
    : {color: stateOf(c.p.st)[1], weight: far() ? .8 : 1.8, dashArray: c.p.new ? '8 5' : null, fill: false};
}

function render() {
  const shownF = visibleFields(), shownC = visibleContracts();
  // what is picked stays on the map even when a save takes it out of the current filter, so it can be undone
  const held = picked.filter(x => !shownF.includes(x) && !shownC.includes(x));
  drawnFar = far();
  shapes.clearLayers();
  for (const f of shownF) { f.layer.setStyle(fieldStyle(f)); shapes.addLayer(f.layer); }
  for (const c of shownC) { c.layer.setStyle(contractStyle(c)); shapes.addLayer(c.layer); }
  for (const x of held) { x.layer.setStyle(x.isContract ? contractStyle(x) : fieldStyle(x)); shapes.addLayer(x.layer); }
  for (const key of ['admin', 'river', 'zp', 'zs']) { const g = extra[key]; if (!g) continue; if (on(key)) { g.addTo(map); if (g.eachLayer) g.eachLayer(l => l.bringToFront && l.bringToFront()); } else g.remove(); }
  const count = shownF.filter(f => isField(f.p)), ha = shownF.reduce((s, f) => s + (isCrop(f.p) ? f.p.ha : 0), 0);
  $('#count').textContent = seasonRuns().length
    ? `المعروض: ${fmt(count.length)} حقل (1 هكتار فأكثر)، ${isEarly($('#season').value) ? 'خضرة جديدة' : 'مساحة مزروعة'} ${fmt(dunum(ha))} دونم`
    : 'ما أكو نتائج لهاي السنة وهذا الموسم';
  if (!$('#mtable').hidden) table();
  editLabels();
}

function legend() {
  $('#legend').innerHTML = `<select id="colorby" aria-label="طريقة التلوين">${Object.entries(MODES).map(([k, m]) => `<option value="${k}" ${k === mode ? 'selected' : ''}>${m.name}</option>`).join('')}</select>`
    + MODES[mode].cats.map(c => `<label><input type="checkbox" data-cat="${c[0]}" ${hidden.has(c[0]) ? '' : 'checked'}><i class="dot" style="background:${c[2]}"></i>${c[1]}</label>`).join('')
    + `<div style="margin-top:4px"><button data-allcat="hide">إخفاء الكل</button> <button data-allcat="show">إظهار الكل</button></div>
       <div class="ct">إطار العقد: ${isEarly($('#season').value) ? '<span style="color:#4DB6AC">طلعت خضرة</span> · <span style="color:#B0BEC5">ما بيّن بعد</span> · <span style="color:#FFCA28">خضرا من قبل</span>' : '<span style="color:#4DB6AC">مزروع</span> · <span style="color:#FFCA28">جزئياً</span> · <span style="color:#FF8A80">غير مزروع</span>'}<br>خط متقطع أسود: يحتاج مراجعة</div>`;
}

/* ---------- rows the card uses (label.js) ---------- */
function sectorText(p) { return p.sec || p.secn ? `${esc(p.sec || 'بلا رقم')} ${esc(p.secn || '')}` : 'غير مسجلة'; }
/* The official id, the zones of the linked layers and the person's own fields, as lines of a card. Only what has a value. */
const ownFields = p => [...(p.oid ? [['المعرّف الرسمي', p.oid]] : []), ...(p.zp ? [['مشروع الري', p.zp]] : []),
  ...(p.zs ? [['المقاطعة (طبقة)', p.zs]] : []), ...(meta.extra || []).filter(e => p[e.key]).map(e => [e.label, p[e.key]])];
const ownRows = p => ownFields(p).map(([t, v]) => `<dt>${esc(t)}</dt><dd><bdi>${esc(v)}</bdi></dd>`).join('');
function contractRows(c) {
  if (!c) return '';
  const p = c.p;
  return `<dt>القطعة</dt><dd>${esc(tidy(p.par))}</dd><dt>صاحب العقد</dt><dd>${esc(p.holder) || 'غير مسجل'}</dd>${p.number ? `<dt>رقم العقد</dt><dd><bdi>${esc(p.number)}</bdi></dd>` : ''}${p.file ? `<dt>رقم الإضبارة</dt><dd><bdi>${esc(p.file)}</bdi></dd>` : ''}${p.ifraz ? `<dt>الإفراز</dt><dd><bdi>${esc(p.ifraz)}</bdi></dd>` : ''}${p.farmer ? `<dt>رقم المزارع</dt><dd><bdi>${esc(p.farmer)}</bdi></dd>` : ''}
    ${ownRows(p)}<dt>حالة العقد</dt><dd><i class="dot" style="background:${stateOf(p.st)[1]}"></i> ${stateOf(p.st)[0]}، <bdi>${p.pct}%</bdi> ${grownWord(p.s)}</dd>`;
}
/* ---------- which shape is under a point ---------- */
function inRing(ring, x, y) {
  let hit = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [ax, ay] = ring[i], [bx, by] = ring[j];
    if ((ay > y) !== (by > y) && x < (bx - ax) * (y - ay) / (by - ay) + ax) hit = !hit;
  }
  return hit;
}
function inside(item, at) {
  if (!item.bounds.contains(at)) return false;
  const polys = item.geometry.type === 'Polygon' ? [item.geometry.coordinates] : item.geometry.coordinates;
  return polys.some(rings => inRing(rings[0], at.lng, at.lat) && !rings.slice(1).some(h => inRing(h, at.lng, at.lat)));
}

/* ---------- table ---------- */
function table() {
  const view = map.getBounds();
  const rows = visibleFields().filter(f => (isField(f.p) || labOf(f.p)) && view.intersects(f.bounds)).sort((a, b) => b.p.ha - a.p.ha);
  $('#mtable').innerHTML = `<table><thead><tr><th>النمط</th><th>المساحة (دونم)</th><th>الناحية</th><th>العقود</th><th>المقاطعة</th><th>المحصول أو الصنف</th><th>الري</th><th>مراجعة</th></tr></thead><tbody>`
    + rows.slice(0, 200).map(f => `<tr data-id="${f.p.id}"><td>${MODES.pat.cats.find(c => c[0] === patternOf(f.p))[1]}</td><td>${fmt(dunum(f.p.ha))}</td>
      <td>${esc((meta.places.find(x => x.nahia === f.p.n) || {}).nahia_ar)}</td><td>${f.p.in ? 'داخل' : 'خارج'}</td><td>${f.p.in ? sectorText(f.p) : ''}</td><td>${cropKey(f.p) === 'none' ? '' : esc(cropName(cropKey(f.p)))}</td>
      <td>${lists.irrigation[irrOf(f.p)]}</td><td>${certOf(f.p) === 'review' ? 'تحتاج' : certOf(f.p) === 'done' ? 'مراجَع' : ''}</td></tr>`).join('')
    + `</tbody></table><p class="note" style="padding:4px 10px">${rows.length > 200 ? `أكبر 200 من ${fmt(rows.length)} حقل بالمنطقة المعروضة.` : `${fmt(rows.length)} حقل بالمنطقة المعروضة.`}</p>`;
}

/* ---------- filters ---------- */
function options(select, list, all) {
  select.innerHTML = `<option value="">${all}</option>` + list.map(([v, t]) => `<option value="${esc(v)}">${esc(t)}</option>`).join('');
}
function nahiaOptions() {
  const q = $('#f-qadaa').value;
  options($('#f-nahia'), meta.places.filter(p => !q || p.qadaa === q).map(p => [p.nahia, p.nahia_ar]), 'كل النواحي');
}
function zoomAll() {
  const places = meta.places.filter(p => inPlace(p.nahia));
  map.fitBounds(places.length && ($('#f-qadaa').value || $('#f-nahia').value)
    ? places.reduce((b, p) => b.extend(p.bounds), L.latLngBounds(places[0].bounds)) : meta.bounds);
}
function title() {                              // the name follows the chosen year and season; the dates are those of the images
  $('#odd').hidden = !oddPeriod($('#season').value);
  $('#odd').textContent = isEarly($('#season').value)
    ? 'أولي: خضرة جديدة طلعت بعد تشرين الثاني، لموسم السنة الجاية. ما تگول شنو المحصول، و«ما بيّن بعد» مو معناها ما انزرع. ما متحققة ميدانياً.'
    : 'تحليل بتواريخ غير الموسم: العتبات مضبوطة لنيسان، فأرقامه للمقارنة مو حصر للمزروع';
  syncStages();
  const t = `الواقع الزراعي في الأنبار، ${periodTitle()}`;
  $('#title').textContent = t; document.title = t;
  const dates = seasonRuns().flatMap(r => [r.image_start, r.image_end]).sort();
  $('#sub').innerHTML = 'المساحات المزروعة من صور الأقمار الصناعية' +
    (dates.length ? ` · صور من <bdi>${esc(dates[0])}</bdi> إلى <bdi>${esc(dates[dates.length - 1])}</bdi>` : '');
}

/* The years offered are those that have results; a season without results for the chosen year cannot be picked. */
function periodChoices() {
  const kept = $('#season').value;
  const have = [...new Set(meta.runs.filter(r => String(r.year) === $('#year').value).map(r => r.season))]
    .sort((a, b) => periodMonth(a) - periodMonth(b));
  $('#season').innerHTML = have.map(s => `<option value="${s}">${periodName(s)}</option>`).join('');
  $('#season').value = have.includes(kept) ? kept : have[0];
}

function sectionOptions() {
  const select = $('#f-sec'), old = select.value;
  const chosen = $('#f-qadaa').value || $('#f-nahia').value;
  const list = new Map();
  if (chosen) for (const f of fields) if (f.p.in && inSeason(f.p.run) && inPlace(f.p.n)) {
    const name = f.p.sec || f.p.secn ? `${f.p.sec || 'بلا رقم'} ${f.p.secn || ''}` : 'غير مسجلة';
    list.set(sectionKey(f.p), $('#f-nahia').value ? name : `${name} (${(meta.places.find(x => x.nahia === f.p.n) || {}).nahia_ar})`);
  }
  options(select, [...list].sort((a, b) => a[1].localeCompare(b[1], 'ar', {numeric: true})), chosen ? 'كل المقاطعات' : 'اختر ناحية أولاً');
  select.disabled = !chosen;
  select.value = list.has(old) ? old : '';
}

/* ---------- pages ---------- */
/* The filters that sit behind «فلاتر أكثر»; a chosen one shows as a chip while they are folded away. */
const MORE_FILTERS = ['#f-sec', '#f-zp', '#f-zs', '#f-st', '#f-irr', '#f-k', '#f-sea', '#f-c'];
function filterChips() {
  const open = $('#filters').classList.contains('open');
  const set = MORE_FILTERS.filter(id => $(id).value);
  const list = set.map(id => [id, `${$(id).closest('label').firstChild.textContent.trim()}: ${$(id).selectedOptions[0].textContent}`]);
  if ($('#f-view').checked) list.push(['#f-view', 'المعروض بالخارطة فقط']);
  $('#chips').innerHTML = open ? '' : list.map(([id, text]) => `<button type="button" data-off="${id}" title="إزالة هذا الفلتر">${esc(text)} ✕</button>`).join('');
  $('#clear').hidden = !list.length && !['#f-qadaa', '#f-nahia', '#f-in', '#f-crop'].some(id => $(id).value);
}

/* «عرض» to look, search and print; «شغل» to enter crops and names and to draw. Remembered on this computer. */
function setMode(work) {
  working = work;
  try { localStorage.setItem('cm-mode', work ? 'work' : ''); } catch { /* private window: not remembered */ }
  $$('[data-mode]').forEach(b => b.classList.toggle('on', (b.dataset.mode === 'work') === working));
  $('#mode').hidden = me.role === 'viewer';
  $('#multi').hidden = $('#undo').hidden = $('#shape').hidden = !isAdmin();
  $('#add-contract').hidden = !isAdmin() || !meta.has_contracts;
  $('#handover').hidden = !isAdmin();
  $('#colbtn').hidden = !isAdmin() || !meta.has_contracts;
  $('#visit-btn').hidden = !isAdmin();
  if (!isAdmin()) { handToggle(false); visitToggle(false); }
  if (!isAdmin() && NC.open === 'add') ncPanel('add');
  $$('[data-area]').forEach(b => { b.hidden = !isAdmin(); });
  if (!isAdmin() && areaKind) setArea('');
  $('[data-tab=review]').hidden = !isAdmin();
  if (!isAdmin()) {
    if (!$('#t-review').hidden) $('[data-tab=layers]').click();
    if (tool) setTool('');
    multi = false; $('#multi').classList.remove('on'); $('#all-shown').hidden = true;
  }
  closeCard(); refresh();
}

function refresh() {
  filterChips();
  if (page === 'map') { render(); reviewPanel(); } else if (page === 'reg') renderRegister(); else renderStats();
}
function showPage(name) {
  page = name;
  if (name === 'map') corrected = true;          // entering crops always works on the corrected view
  $('#page').hidden = name !== 'map'; $('#stats').hidden = name !== 'stats';
  $('#users').hidden = name !== 'users'; $('#reg').hidden = name !== 'reg'; $('#filters').hidden = name === 'users' || name === 'reg';
  $('#nav-reg').classList.toggle('on', name === 'reg');
  $('#nav-users').classList.toggle('on', name === 'users');
  $('#nav-map').classList.toggle('on', name === 'map'); $('#nav-stats').classList.toggle('on', name === 'stats');
  if (tool) setTool('');
  closeCard();
  if (name === 'users') return loadUsers();
  if (name === 'map') { map.invalidateSize(); if (needZoom) zoomAll(); needZoom = false; }
  refresh();
}
function placeChanged() {
  sectionOptions(); closeCard(); refresh();
  if (page === 'map') zoomAll(); else needZoom = true;
}
function choosePlace(level, key) {              // a click on the statistics page; the same click again removes the filter
  if (level === 'qadaa') {
    $('#f-qadaa').value = $('#f-qadaa').value === key ? '' : key; nahiaOptions();
  } else {
    const same = $('#f-nahia').value === key;
    $('#f-qadaa').value = ''; nahiaOptions(); $('#f-nahia').value = same ? '' : key;
  }
  placeChanged();
}
function showOnMap() {
  const list = fields.filter(f => passes(f, {view: true}));
  needZoom = false;
  showPage('map');
  if (list.length) map.fitBounds(list.reduce((b, f) => b.extend(f.bounds), L.latLngBounds(list[0].bounds.getSouthWest(), list[0].bounds.getNorthEast())), {animate: false});
}

/* ---------- start ---------- */
const extra = {};
function shape(feature, isContract) {
  const layer = L.geoJSON(feature, {interactive: false, renderer: extra.renderer}).getLayers()[0];
  return {p: feature.properties, geometry: feature.geometry, layer, isContract,
    bounds: layer.getBounds(), centre: layer.getBounds().getCenter()};
}

async function start() {
  me = (await get('me')).user;
  if (!me) return location.reload();
  userMenu(); usersEvents();
  const [m, f, c, nahiyas, qadaas, river, entered, zones] = await Promise.all(['meta', 'fields', 'contracts', 'nahiyas', 'qadaas', 'river', 'labels', 'zones'].map(get));
  meta = m; geo = {nahiyas, qadaas}; lists = entered.lists;
  MODES.irr.cats = Object.entries(lists.irrigation).map(([k, t]) => [k, t, IRRC[k]]);
  MODES.crop.cats = [...lists.crops.map((c, i) => ['ANN:' + c, c, CROPC[i % 5]]), ['notcrop', 'مو محصول موسمي', '#8D6E63'], ['none', 'غير مصنّف', '#9E9E9E']];
  options($('#f-crop'), [...lists.crops.map(c => ['ANN:' + c, c]), ...Object.entries(lists.classes).filter(([k]) => k !== 'ANN'), ['none', 'غير مصنّف']], 'الكل');
  options($('#f-irr'), [['spray', 'محوري أو مرشات'], ...Object.entries(lists.irrigation)], 'الكل');
  if (anyTwoSeasons()) MODES.sea.cats = [...Object.entries(SEASONS).map(([k, v]) => [k, ...v]), ['none', 'مو زرع', '#CFD8DC']];
  else { delete MODES.sea; $('#f-sea').closest('label').hidden = true; }
  options($('#f-sea'), Object.entries(SEASONS).map(([k, v]) => [k, v[0]]), 'الكل');
  map = L.map('map', {zoomControl: false, preferCanvas: true});
  map.attributionControl.setPrefix('Leaflet');
  extra.renderer = L.canvas({padding: .4});
  const base = {
    sat: L.tileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
      {maxZoom: 19, maxNativeZoom: 18, attribution: 'Imagery: Esri, Maxar, Earthstar Geographics'}),
    street: L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {maxZoom: 19, attribution: '© OpenStreetMap contributors'}),
  };
  const TILES = 2;                        // raised when the pictures are drawn differently, so a browser's kept copy is not used
  // year and season are read when a tile is asked for: the two lists are filled after this
  const analysed = kind => L.tileLayer(`tiles/${kind}/{year}/{season}/{z}/{x}/{y}.png?v=${TILES}-${encodeURIComponent(meta.made)}`, {year: () => $('#year').value, season: () => $('#season').value,
    maxZoom: 19, maxNativeZoom: 15, zIndex: 5, bounds: meta.bounds, attribution: 'Sentinel-2 (Copernicus)'});
  pictures = {tc: analysed('tc'), ndvi: analysed('ndvi')};

  map.fitBounds(meta.bounds);
  base.sat.addTo(map);
  baseFields = fields = f.features.map(x => shape(x, false));
  contracts = c.features.map(x => shape(x, true));
  shapes = L.layerGroup().addTo(map);
  applyShapes(entered.shapes); applyRecords(entered.labels); applyHolders(entered.holders); applyMoves(entered.events); applyVisits(entered.visits); moveKinds = entered.lists.events;

  const outlines = () => {                              // the places analysed in the chosen season are drawn stronger
    const analysed = new Set(placesNow().map(p => p.nahia));
    return L.geoJSON(nahiyas, {interactive: false, renderer: extra.renderer,
      style: x => ({color: '#fff', weight: analysed.has(x.properties.name) ? 2 : 1, dashArray: '8 6', fill: false}),
      onEachFeature: (x, l) => { if (analysed.has(x.properties.name)) l.bindTooltip(x.properties.ar, {permanent: true, direction: 'center', className: 'nlabel'}); }});
  };
  extra.admin = outlines();
  extra.river = L.geoJSON(river, {interactive: false, renderer: extra.renderer, style: {color: '#1e78b4', weight: 3}});
  for (const [key, kind, colour, all] of [['zp', 'project', '#6A1B9A', 'كل المشاريع'], ['zs', 'sector', '#AD1457', 'كل المقاطعات']]) {
    const names = (meta.zones || {})[kind];
    if (!names) continue;                             // no layer of this kind was linked
    options($('#f-' + key), names.map(n => [n, n]), all);
    $('#f-' + key).closest('label').hidden = false;
    $(`[data-l=${key}]`).closest('label').hidden = false;
    extra[key] = L.geoJSON(zones, {filter: x => x.properties.kind === kind, interactive: false, renderer: extra.renderer,
      style: {color: colour, weight: 2, dashArray: '2 6', fill: false},
      onEachFeature: (x, l) => l.bindTooltip(esc(x.properties.name), {permanent: true, direction: 'center', className: 'nlabel'})});
  }

  const seasons = meta.runs.filter(r => !oddPeriod(r.season));
  const latest = (seasons.length ? seasons : meta.runs).reduce((a, b) => b.image_end > a.image_end ? b : a);     // open on the newest season
  $('#year').innerHTML = [...new Set(meta.runs.map(r => r.year))].sort((a, b) => b - a).map(y => `<option>${y}</option>`).join('');
  $('#year').value = latest.year; periodChoices(); $('#season').value = latest.season;
  options($('#f-qadaa'), [...new Map(meta.places.map(p => [p.qadaa, p.qadaa_ar]))], 'كل الأقضية');
  nahiaOptions(); sectionOptions();
  $('#sample').hidden = meta.has_contracts;
  if (!meta.has_contracts) {                        // nothing about contracts is known: say so and take those controls away
    document.body.classList.add('nocontracts');
    $('#sample').textContent = 'ماكو ملف عقود: داخل العقود وخارجها وحالتها ما محسوبة. أضفه من QGIS: تبويب التشغيل، الخطوة ٣ «العقود والطبقات»';
  }
  for (const kind of ['tc', 'ndvi']) $(`[data-img=${kind}]`).disabled = !meta.runs.some(r => kind === 'tc' ? r.truecolor : r.ndvi);
  title(); legend();
  lastView = map.getBounds();
  $('#msg').hidden = true;

  /* events */
  map.on('click', e => {
    if (areaKind || Date.now() - areaDone < 400) return;
    if (NC.open === 'add' && NC.picking) return addPoint(e.latlng).catch(err => say(err.message, true));
    if (tool) return toolClick(e.latlng);
    const point = e.containerPoint; clickedAt = e.latlng;
    const hit = visibleFields().find(x => inside(x, e.latlng)) || visibleContracts().find(x => inside(x, e.latlng));
    const add = isAdmin() && (multi || e.originalEvent.ctrlKey || e.originalEvent.metaKey || e.originalEvent.shiftKey);
    saved = ''; reviewing = false;
    const held = e.originalEvent.ctrlKey || e.originalEvent.metaKey || e.originalEvent.shiftKey;
    if (add && hit) toggle(hit); else if (hit) pick([hit], point); else if (!held) closeCard();      // empty ground closes the card
  });
  map.on('zoomend', () => { if (far() !== drawnFar) render(); });
  map.on('moveend', () => { if (page !== 'map') return; lastView = map.getBounds(); if (!$('#mtable').hidden) table(); editLabels(); imageDates(); });
  $$('[name=base]').forEach(r => r.addEventListener('change', () => {
    Object.values(base).forEach(l => l.remove()); if (base[r.value]) base[r.value].addTo(map);
  }));
  $$('[data-l]').forEach(b => b.addEventListener('change', () => {
    render();
  }));
  $$('[data-img]').forEach(b => b.addEventListener('click', () => showImage(b.dataset.img)));
  $('#over').addEventListener('change', e => { over = e.target.checked; render(); });
  $('#op').addEventListener('input', e => Object.values(pictures).forEach(l => l.setOpacity(e.target.value / 100)));
  L.DomEvent.disableClickPropagation($('#imagery')); L.DomEvent.disableScrollPropagation($('#imagery'));
  $('#legend').addEventListener('change', e => {
    if (e.target.id === 'colorby') { mode = e.target.value; hidden.clear(); legend(); }
    else e.target.checked ? hidden.delete(e.target.dataset.cat) : hidden.add(e.target.dataset.cat);
    render();
  });
  $('#legend').addEventListener('click', e => {
    const what = e.target.dataset.allcat;
    if (!what) return;
    hidden.clear(); if (what === 'hide') MODES[mode].cats.forEach(k => hidden.add(k[0]));
    legend(); render();
  });
  labelEvents(); drawEvents(); areaEvents(); stageEvents();
  const periodChanged = () => {
    periodChoices(); title(); legend(); sectionOptions(); closeCard(); if (tool) setTool('');
    Object.values(pictures).forEach(l => l.redraw()); imageDates();
    const shown = map.hasLayer(extra.admin); extra.admin.remove(); extra.admin = outlines(); if (shown) extra.admin.addTo(map);
    refresh();
  };
  for (const id of ['#year', '#season']) $(id).addEventListener('change', periodChanged);
  $('#f-qadaa').addEventListener('change', () => { nahiaOptions(); placeChanged(); });
  $('#f-nahia').addEventListener('change', placeChanged);
  for (const id of ['#f-sec', '#f-in', '#f-st', '#f-irr', '#f-k', '#f-sea', '#f-c', '#f-crop', '#f-view', '#f-zp', '#f-zs']) $(id).addEventListener('change', () => { closeCard(); refresh(); });
  $('#more').onclick = () => {
    const open = $('#filters').classList.toggle('open');
    $('#more').classList.toggle('on', open); $('#more').setAttribute('aria-expanded', open);
    filterChips(); if (page === 'map') map.invalidateSize();
  };
  $('#chips').addEventListener('click', e => {
    const b = e.target.closest('[data-off]'); if (!b) return;
    const el = $(b.dataset.off); if (el.type === 'checkbox') el.checked = false; else el.value = '';
    el.dispatchEvent(new Event('change'));
  });
  $$('[data-mode]').forEach(b => b.addEventListener('click', () => setMode(b.dataset.mode === 'work')));
  $('#preset').onclick = () => { $('#f-in').value = 'mostly'; $('#f-irr').value = 'spray'; closeCard(); refresh(); };
  $('#clear').onclick = () => {
    for (const id of ['#f-qadaa', '#f-in', '#f-st', '#f-irr', '#f-k', '#f-sea', '#f-c', '#f-crop', '#f-zp', '#f-zs']) $(id).value = '';
    $('#f-view').checked = false; nahiaOptions(); placeChanged();
  };
  $('#nav-stats').onclick = () => showPage('stats');
  $('#nav-map').onclick = () => showPage('map');
  $('#nav-reg').onclick = () => showPage('reg');
  $('#nav-reg').hidden = !meta.has_contracts;
  registerEvents(); sheetEvents(); newContractEvents(); handEvents(); visitEvents(); columnsEvents();
  if (location.hash.startsWith("#map=") && meta.has_contracts) {       // a link straight to one contract's map
    showPage("reg"); openSheet(decodeURIComponent(location.hash.slice(5)));
  }
  $('#nav-users').onclick = () => showPage('users');
  $('#stats').addEventListener('click', statsClick);
  $('#stats').addEventListener('change', e => { if (e.target.id === 'metric') { STATS.metric = e.target.value; renderStats(); } });
  $('#zin').onclick = () => map.zoomIn();
  $('#zout').onclick = () => map.zoomOut();
  $('#zall').onclick = zoomAll;
  $('#half').onclick = e => {
    const show = $('#mtable').hidden; $('#mtable').hidden = !show; e.target.classList.toggle('on', show);
    map.invalidateSize(); if (show) table();
  };
  $('#side-t').onclick = e => {
    const off = $('#page').classList.toggle('noside'); e.target.textContent = off ? 'إظهار اللوحة' : 'إخفاء اللوحة'; map.invalidateSize();
  };
  $('#mtable').addEventListener('click', e => {
    const tr = e.target.closest('tr[data-id]'); if (!tr) return;
    const item = fields.find(x => x.p.id === tr.dataset.id);
    map.fitBounds(item.bounds, {maxZoom: 16, animate: false});
    saved = ''; pick([item], map.latLngToContainerPoint(item.centre));
    $$('#mtable tr').forEach(r => r.classList.toggle('sel', r.dataset.id === item.p.id));
  });
  let was = ''; try { was = localStorage.getItem('cm-mode'); } catch { /* private window */ }
  setMode(was === 'work');
  window.dashboard = {map, fields, contracts, visibleFields, visibleContracts};   // for checking by hand
  showPage('stats');
}

start().catch(err => { $('#msg').hidden = false; $('#msg').textContent = 'ما انفتحت البيانات: ' + err.message; });
