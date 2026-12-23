'use strict';
/* Going to a place by its coordinates or name, and adding a contract the contracts file does not have.
   Declarations only; app.js starts it. */

const CRS_NAMES = [['38', 'UTM 38N'], ['37', 'UTM 37N (القائم والغرب)'], ['ll', 'خط عرض وطول']];
const CRS_HINT = {38: '650000 3690000', 37: '690000 3800000', ll: '33.4250 43.3000'};
const NC = {open: '', crs: '38', picking: false, marker: null, outline: null, found: null, said: '', bad: false, values: {}};

/* ---------- reading what is typed ---------- */
const westernDigits = s => String(s).replace(/[٠-٩]/g, d => '٠١٢٣٤٥٦٧٨٩'.indexOf(d)).replace(/٫/g, '.');
function numbersIn(line) {
  return (westernDigits(line).match(/-?\d+(\.\d+)?/g) || []).map(Number);
}
function typedPoints(text) {                       // one point per line; a leading point number ("1: ...") is dropped
  const out = [];
  for (const raw of text.split(/\n/)) {
    const line = raw.replace(/^\s*\d{1,3}\s*[-:.)]\s+/, '').trim();
    if (!line) continue;
    const found = numbersIn(line);
    if (found.length !== 2) throw new Error(`السطر «${raw.trim()}» لازم بيه رقمين بس`);
    out.push(found);
  }
  return out;
}
const crsSelect = id => `<select id="${id}" aria-label="نظام الإحداثيات">${CRS_NAMES.map(([v, t]) => `<option value="${v}"${v === NC.crs ? ' selected' : ''}>${t}</option>`).join('')}</select>`;
const xyText = (pair) => `<bdi>${Math.round(pair[0])} ${Math.round(pair[1])}</bdi>`;

/* ---------- the panel ---------- */
function ncPanel(name) {
  NC.open = NC.open === name ? '' : name;
  NC.picking = false; NC.said = ''; NC.found = null;
  if (NC.outline) NC.outline.remove(), NC.outline = null;
  $('#find-b').classList.toggle('on', NC.open === 'find');
  $('#add-contract').classList.toggle('on', NC.open === 'add');
  const el = $('#nc');
  el.hidden = !NC.open;
  if (!NC.open) return;
  closeCard(); if (tool) setTool(''); if (areaKind) setArea('');
  el.innerHTML = NC.open === 'find' ? findHtml() : addHtml();
  if (NC.open === 'add') for (const [name_, v] of Object.entries(NC.values)) { const f = el.querySelector(`[name=${name_}]`); if (f) f.value = v; }
}
const headHtml = title => `<div class="dt"><b>${title}</b><span class="sp"></span><button type="button" data-nc="close" aria-label="سد">✕</button></div>`;
const saidHtml = () => `<p class="said ${NC.bad ? 'bad' : 'good'}" role="status" id="nc-said">${esc(NC.said)}</p>`;
function say(text, bad) { NC.said = text; NC.bad = bad; const p = $('#nc-said'); if (p) { p.textContent = text; p.className = 'said ' + (bad ? 'bad' : 'good'); } }

/* ---------- search ---------- */
function findHtml() {
  return `${headHtml('روح إلى مكان')}
    <form id="find-form"><div class="dr">${crsSelect('find-crs')}
      <input id="find-q" dir="ltr" autocomplete="off" placeholder="${CRS_HINT[NC.crs]}" aria-label="الإحداثيات"><button class="on">روح</button></div></form>
    <p class="note">بـ UTM اكتب X ثم Y. بخط العرض والطول اكتب العرض أولاً. ورابط OpenStreetMap ينقبل هنا هم.</p>
    <form id="name-form"><div class="dr"><input id="name-q" autocomplete="off" placeholder="اسم مكان (قرية، ناحية)" aria-label="اسم مكان"><button>ابحث بالاسم</button></div></form>
    <p class="note">البحث بالاسم يحتاج إنترنت، ويرسل الاسم المكتوب بس إلى <bdi>OpenStreetMap</bdi>.</p>
    <div id="find-list"></div>${saidHtml()}`;
}
async function goToPlace(lat, lng, crsUsed) {
  const at = await send('coords', {lat, lng});
  if (NC.marker) NC.marker.remove();
  const contract = visibleOrAll().find(c => inside(c, L.latLng(lat, lng)));
  const p = contract && contract.p;
  NC.marker = L.marker([lat, lng], {keyboard: false, icon: L.divIcon({className: 'pin', iconSize: [18, 18], html: '<span></span>'})}).addTo(map);
  NC.marker.bindPopup(`<div dir="rtl" class="place"><p><b>UTM ${at.zone}N</b> ${xyText(at[at.zone])}</p>
    <p><bdi>UTM ${at.zone === '38' ? '37' : '38'}N</bdi> ${xyText(at[at.zone === '38' ? '37' : '38'])}</p>
    <p>العرض والطول <bdi>${at.lat}, ${at.lng}</bdi></p>
    <p>${p ? `داخل عقد: المقاطعة ${sectorText(p)}، القطعة ${esc(tidy(p.par)) || 'غير مسجلة'} <button type="button" data-open="${esc(p.id)}">افتح العقد</button>` : 'ما أكو عقد بهاي النقطة'}</p>
    <p><a href="https://www.openstreetmap.org/?mlat=${at.lat}&mlon=${at.lng}#map=16/${at.lat}/${at.lng}" target="_blank" rel="noreferrer noopener">افتحه بـ <bdi>OpenStreetMap</bdi></a></p></div>`, {minWidth: 230});
  map.setView([lat, lng], Math.max(map.getZoom(), 15), {animate: false});
  NC.marker.openPopup();
  say(at.in_anbar ? '' : `هذا المكان برا الأنبار. تأكد من الزون${crsUsed ? ' (38N أو 37N)' : ''} ومن ترتيب الأرقام`, !at.in_anbar);
}
const visibleOrAll = () => contracts.filter(c => inSeason_(c.p));
const inSeason_ = p => String(p.y) === $('#year').value && p.s === $('#season').value;

async function findCoords(text) {
  const link = text.match(/openstreetmap\.org.*?#map=\d+(?:\.\d+)?\/(-?\d+(?:\.\d+)?)\/(-?\d+(?:\.\d+)?)/)
    || text.match(/openstreetmap\.org.*?mlat=(-?\d+(?:\.\d+)?)&mlon=(-?\d+(?:\.\d+)?)/);
  if (link) return goToPlace(+link[1], +link[2]);
  const found = numbersIn(text);
  if (found.length !== 2) throw new Error('اكتب رقمين: ' + CRS_HINT[NC.crs]);
  const at = await send('coords', NC.crs === 'll' ? {lat: found[0], lng: found[1]} : {crs: NC.crs, x: found[0], y: found[1]});
  return goToPlace(at.lat, at.lng, NC.crs !== 'll');
}
async function findName(text) {
  if (!text.trim()) return;
  say('يبحث ...');
  const box = L.geoJSON(geo.qadaas).getBounds();
  const query = new URLSearchParams({format: 'jsonv2', limit: 6, 'accept-language': 'ar', bounded: 1, q: text.trim(),
    viewbox: [box.getWest(), box.getNorth(), box.getEast(), box.getSouth()].join(',')});
  let list;
  try {
    const r = await fetch('https://nominatim.openstreetmap.org/search?' + query);
    if (!r.ok) throw new Error();
    list = await r.json();
  } catch { return say('ما وصلت لـ OpenStreetMap. تأكد من الإنترنت', true); }
  $('#find-list').innerHTML = list.map(x => `<button type="button" class="hit" data-at="${+x.lat},${+x.lon}">${esc(x.display_name)}</button>`).join('');
  say(list.length ? '' : 'ما لكيت هذا الاسم بالأنبار على OpenStreetMap', !list.length);
}

/* ---------- a new contract ---------- */
function choices(name, values) {
  return `<datalist id="dl-${name}">${[...new Set(values.map(tidy).filter(Boolean))].sort((a, b) => a.localeCompare(b, 'ar', {numeric: true})).map(v => `<option value="${esc(v)}">`).join('')}</datalist>`;
}
function addHtml() {
  const all = contracts.map(c => c.p);
  const field = (name, label, extra = '') => `<label>${label}<input name="${name}" autocomplete="off" ${extra}></label>`;
  const pick_ = (name, label, list) => `<label>${label}<select name="${name}">${list.map(v => `<option>${v}</option>`).join('')}</select></label>`;
  return `${headHtml('➕ عقد جديد')}
    <p class="note">للعقد اللي مو موجود بطبقة العقود. ملف العقود الأصلي ما يتغير.</p>
    <div class="dr">${crsSelect('nc-crs')}<button type="button" data-nc="pick" title="كل ضغطة على الخارطة تضيف زاوية">🖱️ من الخارطة</button><button type="button" data-nc="clear">امسح النقاط</button></div>
    <textarea id="nc-points" dir="ltr" rows="5" aria-label="زوايا العقد" placeholder="${CRS_HINT[NC.crs]}&#10;نقطة بكل سطر، بالدوران حول الأرض"></textarea>
    <p class="note" id="nc-info">ثلاث نقاط أو أكثر: X ثم Y بكل سطر (بخط العرض والطول: العرض أولاً).</p>
    <form id="nc-form"><div class="grid">
      ${field('name', 'المتعاقد الحالي', 'maxlength="100"')}${field('number', 'رقم العقد', 'maxlength="40"')}
      ${field('file', 'رقم الإضبارة', 'maxlength="40"')}${field('ifraz', 'الإفراز', 'maxlength="40"')}
      ${field('farmer', 'رقم المزارع', 'maxlength="40"')}${field('par', 'رقم القطعة', 'maxlength="40"')}
      ${field('sec', 'رقم المقاطعة', 'maxlength="40" list="dl-sec"')}${field('secn', 'اسم المقاطعة', 'maxlength="100" list="dl-secn"')}
      ${field('div', 'الشعبة الزراعية', 'maxlength="60" list="dl-div"')}${field('ct', 'رمز نوع العقد', 'maxlength="20" list="dl-ct"')}
      ${pick_('land', 'طبيعة الأرض', ['غير معروف', 'صحراوي', 'غير صحراوي'])}${field('law', 'القانون الزراعي', 'maxlength="20"')}
      ${field('dec', 'المساحة المسجلة (دونم)', 'inputmode="decimal"')}${pick_('src', 'مصدر المعلومة', ['غير محدد', 'سجل رسمي', 'عقد ورقي', 'إفادة المتعاقد', 'زيارة ميدانية'])}
    </div>${field('note', 'ملاحظة', 'maxlength="500"')}
    ${choices('sec', all.map(p => p.sec))}${choices('secn', all.map(p => p.secn))}${choices('div', all.map(p => p.div))}${choices('ct', all.map(p => p.ct))}
    <div class="dr" id="nc-acts"><button class="on">معاينة</button></div></form>
    <div id="nc-confirm"></div>${saidHtml()}`;
}
const ncAttrs = () => Object.fromEntries(new FormData($('#nc-form')));
const ncBody = () => ({crs: NC.crs, points: typedPoints($('#nc-points').value), attrs: ncAttrs()});

function drawOutline(geometry, solid) {
  if (NC.outline) NC.outline.remove();
  NC.outline = geometry ? L.geoJSON(geometry, {interactive: false, style: {color: '#FF4081', weight: 3, dashArray: solid ? '' : '7 5', fillOpacity: .12}}).addTo(map) : null;
}
async function ncPreview(zoom) {
  const body = ncBody();
  const r = await send('contract', {...body, preview: true});
  drawOutline(r.geometry);
  if (zoom) map.fitBounds(NC.outline.getBounds(), {maxZoom: 16, padding: [60, 60], animate: false});
  $('#nc-info').innerHTML = `القضاء <b>${esc(r.qadaa_ar)}</b> · الناحية <b>${esc(r.nahia_ar)}</b> · المساحة على الخارطة <b><bdi>${fmt(r.dunum)}</bdi></b> دونم`;
  return r;
}
let ncTimer = 0;
function pointsChanged() {                          // the outline follows the typing
  $('#nc-confirm').innerHTML = ''; say('');
  clearTimeout(ncTimer);
  ncTimer = setTimeout(() => {
    try { if (typedPoints($('#nc-points').value).length >= 3) ncPreview(false).catch(e => { drawOutline(null); say(e.message, true); }); else drawOutline(null); }
    catch (e) { say(e.message, true); }
  }, 700);
}
async function addPoint(latlng) {                    // a click on the map while picking corners
  const at = await send('coords', {lat: latlng.lat, lng: latlng.lng});
  const line = NC.crs === 'll' ? `${at.lat} ${at.lng}` : `${Math.round(at[NC.crs][0])} ${Math.round(at[NC.crs][1])}`;
  const box = $('#nc-points');
  box.value = (box.value.trim() ? box.value.trim() + '\n' : '') + line;
  pointsChanged();
}
async function ncAsk() {
  const r = await ncPreview(true);
  if (!Object.values(ncAttrs()).some((v, i) => v && ['name', 'number', 'par'].includes(Object.keys(ncAttrs())[i])))
    return say('اكتب على الأقل اسم المتعاقد أو رقم العقد أو رقم القطعة', true);
  $('#nc-confirm').innerHTML = `${r.warnings.map(w => `<p class="warn">⚠️ ${esc(w)}</p>`).join('')}
    <p><b>متأكد تريد تضيف هذا العقد؟</b> شوف حدوده الوردية على الصورة.</p>
    <div class="dr"><button type="button" class="on" data-nc="save">إي، احفظ العقد</button><button type="button" data-nc="back">لا، أرجع أعدل</button></div>`;
  say('');
}
function ncApplied(r) {
  applyRecords(r.records); applyHolders(r.holders); applyShapes(r.shapes); applyHolders(r.holders); render();
  if ($('#reg-q')) regRows();
}
async function ncSave() {
  const r = await send('contract', ncBody());
  NC.values = {}; NC.open = 'add'; ncPanel('add');              // closes it
  ncApplied(r);
  toast('✓ انحفظ العقد');
  REG.chosen = r.done; REG.text = REG.sec = REG.par = REG.st = REG.nahia = '';
  const mine = contracts.filter(c => c.p.id === r.done), now = mine.find(c => inSeason_(c.p)) || mine[0];
  if (now) { map.fitBounds(now.bounds, {maxZoom: 16, animate: false}); pick([now], map.latLngToContainerPoint(now.centre)); }
}
async function removeContract(id) {
  const r = await send('contract/remove', {contract: id});
  closeCard(); ncApplied(r); toast('✓ انحذف العقد المضاف');
}

/* ---------- events ---------- */
function addedRows(p) {                              // what the cards say about a contract added by hand
  return !p.new ? '' : `<p class="added">✚ عقد مضاف يدوياً: <bdi>${esc(p.by)}</bdi>، <bdi>${esc((p.at || '').slice(0, 10))}</bdi>${p.src && p.src !== 'غير محدد' ? '، ' + esc(p.src) : ''}${p.note ? '<br>' + esc(p.note) : ''}</p>`
    + (isAdmin() ? `<button type="button" class="danger" data-remove="${esc(p.id)}">احذف العقد المضاف</button>` : '');
}
function removeClick(button) {                       // a second press confirms
  if (button.dataset.armed) return removeContract(button.dataset.remove).catch(e => toast(e.message));
  button.dataset.armed = '1'; button.textContent = 'متأكد؟ اضغط مرة ثانية للحذف';
}
function newContractEvents() {
  $('#find-b').onclick = () => ncPanel('find');
  $('#add-contract').onclick = () => ncPanel('add');
  const el = $('#nc');
  L.DomEvent.disableClickPropagation(el); L.DomEvent.disableScrollPropagation(el);
  el.addEventListener('submit', e => {
    e.preventDefault();
    const done = e.target.id === 'find-form' ? findCoords($('#find-q').value) : e.target.id === 'name-form' ? findName($('#name-q').value) : ncAsk();
    done.catch(err => say(err.message, true));
  });
  el.addEventListener('change', e => {
    if (e.target.id !== 'find-crs' && e.target.id !== 'nc-crs') return;
    NC.crs = e.target.value;
    if (e.target.id === 'find-crs') $('#find-q').placeholder = CRS_HINT[NC.crs];
    else { $('#nc-points').value = ''; $('#nc-points').placeholder = CRS_HINT[NC.crs]; pointsChanged(); }
  });
  el.addEventListener('input', e => {
    if (e.target.id === 'nc-points') return pointsChanged();
    if (e.target.closest('#nc-form')) { NC.values[e.target.name] = e.target.value; $('#nc-confirm').innerHTML = ''; }
  });
  el.addEventListener('click', e => {
    const act = e.target.closest('[data-nc]'), hit = e.target.closest('[data-at]');
    if (hit) { const [lat, lng] = hit.dataset.at.split(',').map(Number); return goToPlace(lat, lng).catch(err => say(err.message, true)); }
    if (!act) return;
    const what = act.dataset.nc;
    if (what === 'close') { NC.values = {}; return ncPanel(NC.open); }
    if (what === 'pick') { NC.picking = !NC.picking; act.classList.toggle('on', NC.picking); return say(NC.picking ? 'اضغط على زوايا العقد بالدوران' : ''); }
    if (what === 'clear') { $('#nc-points').value = ''; return pointsChanged(); }
    if (what === 'back') { $('#nc-confirm').innerHTML = ''; return; }
    if (what === 'save') { act.disabled = true; return ncSave().catch(err => { act.disabled = false; say(err.message, true); }); }
  });
  $('#map').addEventListener('click', e => {
    const open = e.target.closest('[data-open]');
    if (!open) return;
    const mine = visibleOrAll().find(c => c.p.id === open.dataset.open);
    if (mine) { map.closePopup(); ncPanel(NC.open); pick([mine], map.latLngToContainerPoint(mine.centre)); }
  });
}
