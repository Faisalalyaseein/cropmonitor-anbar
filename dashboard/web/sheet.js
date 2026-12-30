'use strict';
/* The printed map of one contract: the map takes about half the page, what is known about the contract is under it.
   It is shown on screen first, exactly as it prints. Declarations only; app.js starts it. */

const PLATFORM = 'المنصة الجغرافية لمراقبة الواقع الزراعي';
const AERIAL = 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}';
let sheet = null;                                 // {entry, row, run, bg, map, back, over}

const sheetParts = () => contracts.filter(c => c.p.id === sheet.entry.id && c.p.y === sheet.row.y && c.p.s === sheet.row.s);
const planted = () => fields.filter(f => f.p.in && f.p.cu === sheet.entry.id && runInfo(f.p.run).year === sheet.row.y
  && runInfo(f.p.run).season === sheet.row.s && isCrop(f.p));
const UTM = at => `<bdi dir="ltr">UTM ${at.zone}N: ${Math.round(at[at.zone][0])} ${Math.round(at[at.zone][1])}</bdi>`;
const known = (v, else_ = 'غير مسجل') => tidy(v) ? `<bdi>${esc(tidy(v))}</bdi>` : else_;
const dates = run => run.image_end ? `<bdi>${esc(run.image_start)}</bdi> إلى <bdi>${esc(run.image_end)}</bdi>` : 'غير معروف';

function sheetBackgrounds() {
  const {run} = sheet;
  return [['tc', 'صورة حقيقية (Sentinel-2)', run.truecolor], ['ndvi', 'NDVI (Sentinel-2)', run.ndvi],
    ['air', 'صورة جوية (إنترنت، بدون تاريخ)', true], ['none', 'بدون خلفية', true]];
}
function backgroundNote() {
  const {bg, run} = sheet;
  if (bg === 'tc') return `الخلفية: صورة قمر صناعي <bdi>Sentinel-2</bdi> من ${dates(run)}، أصفى أيام الفترة`;
  if (bg === 'ndvi') return `الخلفية: <bdi>NDVI</bdi> من <bdi>Sentinel-2</bdi>، أعلى خضرة من ${dates(run)} (الأخضر الغامق أكثف)`;
  if (bg === 'air') return `الخلفية: صورة جوية للتوضيح، تاريخها غير معروف. المزروع محسوب من صور ${dates(run)}`;
  return `بدون خلفية. المزروع محسوب من صور <bdi>Sentinel-2</bdi> من ${dates(run)}`;
}

/* ---------- the map on the sheet ---------- */
function sheetLayers() {
  const {map: m, bg, row, entry} = sheet;
  if (sheet.back) sheet.back.remove();
  sheet.over.clearLayers();
  sheet.back = null;
  if (bg === 'air') sheet.back = L.tileLayer(AERIAL, {maxZoom: 19, maxNativeZoom: 18, attribution: 'Esri, Maxar, Earthstar Geographics'});
  if (bg === 'tc' || bg === 'ndvi') sheet.back = L.tileLayer(`tiles/${bg}/${row.y}/${row.s}/{z}/{x}/{y}.png?v=2-${encodeURIComponent(meta.made)}`,
    {maxZoom: 19, maxNativeZoom: 15, attribution: 'contains modified Copernicus Sentinel data'});
  if (sheet.back) sheet.back.addTo(m);
  const line = (geometry, style) => sheet.over.addLayer(L.geoJSON(geometry, {interactive: false, style}));
  const view = m.getBounds().pad(.1), dark = bg === 'none';
  const around = contracts.filter(c => c.p.id !== entry.id && c.p.y === row.y && c.p.s === row.s && view.intersects(c.bounds));
  around.forEach(c => line(c.geometry, {color: dark ? '#90A4AE' : '#fff', weight: 1.2, fill: false}));
  if (around.length <= 30) around.forEach(c => {                       // parcel numbers, while they stay readable
    if (tidy(c.p.par) && m.getBounds().contains(c.centre)) sheet.over.addLayer(L.marker(c.centre, {interactive: false, keyboard: false,
      icon: L.divIcon({className: 'plabel', iconSize: null, html: `<span><bdi>${esc(tidy(c.p.par))}</bdi></span>`})}));
  });
  // over a picture the planted ground is only outlined lightly, so that the picture stays readable
  planted().forEach(f => line(f.geometry, {color: bg === 'ndvi' ? '#000' : '#00E676', weight: 1.6, fillColor: '#00C853',
    fillOpacity: bg === 'none' ? .85 : bg === 'ndvi' ? 0 : .28}));
  sheetParts().forEach(c => { line(c.geometry, {color: '#000', weight: 6, fill: false}); line(c.geometry, {color: '#FFEB3B', weight: 3, fill: false}); });
  $('#sheet-bg').innerHTML = backgroundNote();
}
function sheetMap() {
  const m = sheet.map = L.map('sheetmap', {zoomControl: true, zoomSnap: .25, maxZoom: 18, attributionControl: true});
  m.attributionControl.setPrefix(false);
  const bounds = sheetParts().reduce((b, c) => b.extend(c.bounds), L.latLngBounds([]));
  m.fitBounds(bounds, {padding: [80, 80], maxZoom: 17, animate: false});
  L.control.scale({imperial: false, position: 'bottomleft'}).addTo(m);
  sheet.over = L.layerGroup().addTo(m);
  sheetLayers();
  m.on('zoomend moveend', () => { sheetLayers(); });
}

/* ---------- the page ---------- */
function sheetHtml() {
  const {entry, row, run, at} = sheet, p = row.part.p;
  const place = meta.places.find(x => x.nahia === p.n) || {};
  const made = new Date().toLocaleDateString('en-CA');
  const number = `${innerNo(entry.id)}-${row.y}${oddPeriod(row.s) ? row.s.toUpperCase() : row.s === 'summer' ? 'S' : 'W'}-${made.replaceAll('-', '')}`;
  const cell = (t, v) => `<tr><th>${t}</th><td>${v}</td></tr>`;
  const table = rows => `<table class="info">${rows.map(r => cell(...r)).join('')}</table>`;
  const history = contractHistory(entry);
  return `<header class="shead">
      <img src="img/logo-agri.png" alt="مديرية زراعة الأنبار">
      <div class="who"><b>محافظة الأنبار</b><span>مديرية الزراعة في الأنبار</span><span>الشعبة الزراعية: ${known(entry.p.div, 'غير مسجلة')}</span></div>
      <div class="title"><h1>خارطة عقد زراعي</h1><span>${periodName(row.s)} <bdi>${row.y}</bdi></span></div>
    </header>
    <div class="holder"><span>المتعاقد: <b>${holderText(p)}</b></span><span>رقم العقد: <b>${known(p.number, 'غير مدخل')}</b></span></div>
    <div class="mapbox">
      <div id="sheetmap" dir="ltr"></div>
      <div class="north" aria-label="الشمال">▲<span>شمال</span></div>
      <div class="key"><span><i class="k-contract"></i>حدود العقد</span><span><i class="k-planted"></i>${isEarly(row.s) ? 'الخضرة الجديدة داخله' : 'المزروع داخله'}</span><span><i class="k-other"></i>عقود مجاورة (رقم القطعة)</span></div>
    </div>
    <p class="bgnote" id="sheet-bg"></p>
    <div class="result">
      <div><b>${fmt(dunum(row.got))}</b><span>دونم ${grownWord(row.s)}</span></div>
      <div><b><bdi>${row.pct}%</bdi></b><span>${isEarly(row.s) ? 'نسبة الخضرة' : 'نسبة الزرع'}</span></div>
      <div><b>${fmt(dunum(row.ha))}</b><span>دونم على الخارطة</span></div>
      <div><b>${stateTag(row.st)}</b><span>حالة العقد</span></div>
    </div>
    <div class="cols">
      ${table([['القضاء', esc(p.qar || place.qadaa_ar || 'غير معروف')], ['الناحية', esc(nahiaAr(p.n))], ['المقاطعة', sectorText(p)],
        ['القطعة', known(p.par, 'غير مسجلة')], ['مركز العقد', UTM(at)], ['العرض والطول', `<bdi>${at.lat.toFixed(5)}, ${at.lng.toFixed(5)}</bdi>`]])}
      ${table([['رقم الإضبارة', known(p.file, 'غير مدخل')], ['الإفراز', known(p.ifraz, 'غير مدخل')], ['رقم المزارع', known(p.farmer, 'غير مدخل')], ['رمز نوع العقد', known(entry.p.ct)], ...ownFields(entry.p).map(([t, v]) => [esc(t), known(v)]),
        ...(p.new ? [['طبيعة الأرض', known(p.land)], ['مصدر المعلومة', known(p.src)]] : []),
        ['المساحة المسجلة', p.dec ? `<bdi>${fmt(p.dec)}</bdi> دونم` : 'غير مسجلة'], ['تاريخ الصور', dates(run)], ['رقم داخلي', `<bdi>${innerNo(entry.id)}</bdi>`]])}
    </div>
    ${history.length > 1 ? `<table class="past"><thead><tr><th>السنة</th><th>الموسم</th><th>المزروع (دونم)</th><th>النسبة</th><th>الحالة</th></tr></thead><tbody>`
      + history.slice(0, 4).map(r => `<tr><td>${r.y}</td><td>${SEASON[r.s]}</td><td>${fmt(dunum(r.got))}</td><td><bdi>${r.pct}%</bdi></td><td>${stateTag(r.st)}</td></tr>`).join('') + '</tbody></table>' : ''}
    ${p.new ? `<p class="bgnote">✚ عقد مضاف يدوياً إلى المنصة (مو من ملف العقود)، أدخله <bdi>${esc(p.by)}</bdi> بتاريخ <bdi>${esc((p.at || '').slice(0, 10))}</bdi>.</p>` : ''}
    <p class="warnline">المساحة المزروعة تقدير من صور الأقمار الصناعية، وما تعتبر دليلاً قانونياً.${p.sample ? ' <b>اسم المتعاقد تجريبي ومو حقيقي.</b>' : ''} للاستخدام الداخلي.</p>
    <footer class="sfoot"><span>صادرة من ${PLATFORM}</span><span>رقم الخارطة <bdi>${number}</bdi></span><span>طبعها <bdi>${esc(me.username)}</bdi> بتاريخ <bdi>${made}</bdi></span></footer>`;
}

async function openSheet(id) {
  const entry = registerList().find(x => x.id === id);
  if (!entry) return;
  closeSheet();
  const row = entry.rows.get(period()) || contractHistory(entry)[0];
  const run = meta.runs.find(x => x.area === row.part.p.a && x.year === row.y && x.season === row.s) || {};
  const at = await send('coords', {lat: row.part.centre.lat, lng: row.part.centre.lng});
  closeSheet();
  sheet = {entry, row, run, at, bg: '', map: null, back: null, over: null};
  const choices = sheetBackgrounds().filter(c => c[2]);
  sheet.bg = choices[0][0];
  const view = document.body.appendChild(Object.assign(document.createElement('div'), {id: 'sheetview'}));
  view.innerHTML = `<div class="sbar">
      <label>خلفية الخارطة <select id="sheet-choice">${choices.map(c => `<option value="${c[0]}">${c[1]}</option>`).join('')}</select></label>
      <span class="hint">تكدر تحرك الخارطة وتكبرها قبل الطباعة</span>
      <button type="button" class="on" id="sheet-print">🖨️ اطبع</button><button type="button" id="sheet-close">✕ سد</button>
    </div><div id="sheet">${sheetHtml()}</div>`;
  document.head.appendChild(Object.assign(document.createElement('style'), {id: 'sheetpage', textContent: '@page{size:A4;margin:0}'}));
  document.body.classList.add('printsheet');
  $('#sheet-choice').onchange = e => { sheet.bg = e.target.value; sheetLayers(); };
  $('#sheet-print').onclick = printSheet;
  $('#sheet-close').onclick = closeSheet;
  sheetMap();
}
function closeSheet() {
  if (!sheet) return;
  if (sheet.map) sheet.map.remove();
  sheet = null;
  for (const id of ['#sheetview', '#sheetpage']) if ($(id)) $(id).remove();
  document.body.classList.remove('printsheet');
}
async function printSheet() {                     // wait for the pictures, so the map is not printed half empty
  const button = $('#sheet-print');
  button.disabled = true;
  const layer = sheet.back;
  if (layer && layer.isLoading()) await new Promise(done => { layer.once('load', done); setTimeout(done, 8000); });
  await Promise.all($$('#sheet img.leaflet-tile, #sheet header img').map(i => i.decode().catch(() => {})));
  button.disabled = false;
  window.print();
}
function sheetEvents() {
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && sheet) closeSheet(); });
}
