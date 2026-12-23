'use strict';
/* What a field is once people have said so, the card where they say it, and the review list.
   Declarations only; app.js starts it. */

const CROPC = ['#E0A300', '#D16BA5', '#00876C', '#B5391C', '#3A6FD8'];
const IRRC = {pivot: '#1565C0', sprinkler: '#D55E00', surface: '#009E73', drip: '#D16BA5', unknown: '#9E9E9E'};
const GROWN = ['ANN', 'PER'];                   // classes that count as cultivated once a person has chosen them

let lists = null, corrected = true, labels = {}, picked = [], multi = false, saved = '', armed = '', reviewing = false, clickedAt = null;
const entry = {source: '', confidence: '', observed: ''};          // remembered while the page stays open

/* ---------- what a field is ---------- */
const labOf = p => (corrected && p.lab) || null;
const decided = p => { const l = labOf(p); return !!(l && l.cls && l.cls !== 'UND'); };
const isCrop = p => decided(p) ? GROWN.includes(p.lab.cls) : p.k <= 3;
const isField = p => decided(p) ? isCrop(p) && p.ha >= meta.min_field_ha : !!p.f;
const irrOf = p => (labOf(p) && p.lab.irr) || p.irr || 'unknown';
const patternOf = p => {                      // what the field is on the map: the person's word first, then the detection
  if (!isCrop(p)) return 'other';
  const l = labOf(p);
  if (l && l.irr && l.irr !== 'unknown') return l.irr === 'pivot' ? 'pivot' : 'field';
  return {1: 'pivot', 2: 'probable'}[p.k] || 'field';
};
const certOf = p => decided(p) ? 'done' : p.c;
const cropKey = p => { const l = labOf(p); return !l || !l.cls ? 'none' : l.cls === 'ANN' ? 'ANN:' + l.crop : l.cls; };
const cropName = key => key === 'none' ? 'غير مصنّف' : key.startsWith('ANN:') ? key.slice(4) : lists.classes[key] || key;
const isAdmin = () => me.role !== 'viewer';

/* ---------- applying what the server holds ---------- */
function applyRecords(records) {               // merged into what is known; a null takes the record away
  for (const [id, r] of Object.entries(records)) if (r) labels[id] = r; else delete labels[id];
  for (const f of fields) f.p.lab = labels[f.p.id];
}
function applyHolders(holders) {
  for (const c of contracts) {
    c.p.holder0 ??= c.p.holder; c.p.sample0 ??= c.p.sample;
    c.p.holder = holders[c.p.id] || c.p.holder0;
    c.p.sample = holders[c.p.id] ? 0 : c.p.sample0;
  }
}

/* ---------- picking ---------- */
function restyle(item) { if (item.layer) item.layer.setStyle(item.isContract ? contractStyle(item) : fieldStyle(item)); }
function closeCard() {
  const old = picked; picked = []; saved = ''; armed = ''; $('#card').hidden = true;
  old.forEach(restyle);
}
function pick(items, point) {
  const old = picked;
  picked = items; armed = '';
  old.forEach(restyle);
  if (!items.length) return closeCard();
  items.forEach(f => { if (!shapes.hasLayer(f.layer)) shapes.addLayer(f.layer); restyle(f); f.layer.bringToFront(); });
  card(point);
}
function toggle(item) {                          // several fields at once; contracts are not mixed in
  if (item.isContract) return;
  const list = picked.filter(f => !f.isContract);
  pick(list.includes(item) ? list.filter(f => f !== item) : [...list, item]);
}

/* ---------- the card ---------- */
const same = (list, value) => list.every(x => value(x) === value(list[0])) ? value(list[0]) : null;
const chip = (on, data, text, colour, hint) =>
  `<button type="button" class="c${on ? ' on' : ''}" ${data}>${colour ? `<i class="dot" style="background:${colour}"></i>` : ''}${text}${hint ? `<kbd>${hint}</kbd>` : ''}</button>`;
const option = (list, chosen) => list.map(v => `<option ${v === chosen ? 'selected' : ''}>${esc(v)}</option>`).join('');

function contractCard(c) {
  const p = c.p, own = fields.filter(f => f.p.in && f.p.cu === p.id && runInfo(f.p.run).area === p.a && inSeason(f.p.run));
  const pieces = own.filter(f => f.p.f || f.p.lab);
  const holder = !isAdmin() ? '' : `<form id="holder" data-id="${esc(p.id)}"><label>اسم صاحب العقد
      <input name="name" maxlength="100" value="${p.sample ? '' : esc(p.holder)}" placeholder="${p.sample ? 'الاسم الحالي تجريبي' : ''}" autocomplete="off"></label>
    <button>حفظ الاسم</button></form>`;
  return {
    head: `🔒 عقد، قطعة ${esc(p.par)}`,
    tiles: [[STATE[p.st][0], 'حالة العقد'], [`<bdi>${fmt(dunum(p.ha))}</bdi> دونم`, 'مساحة العقد بالمنطقة']],
    body: `<dl><dt>المقاطعة</dt><dd>${sectorText(p)}</dd>${contractRows(c)}<dt>المزروع</dt><dd><bdi>${fmt(dunum(p.got))}</bdi> دونم</dd></dl>
      ${isAdmin() ? holder + (pieces.length ? `<button type="button" data-pieces="${esc(p.id)}">صنف حقول هذا العقد (${pieces.length})</button>` : '') : ''}
      <p class="note">حدود العقد وبياناته مقفولة. حالة العقد محسوبة آلياً وما تتغير بالتصنيف.</p>`,
  };
}

function fieldCard(list) {
  const one = list.length === 1, f = list[0], p = f.p;
  const key = same(list, x => cropKey(x.p)), irr = same(list, x => irrOf(x.p));
  const area = list.reduce((s, x) => s + x.p.ha, 0);
  let body = '', info = '';                 // the taps come first, what is known about the field under them
  if (one) {
    const run = runInfo(p.run), place = meta.places.find(x => x.nahia === p.n), l = p.lab;
    const contract = p.in ? contracts.find(c => c.p.id === p.cu && c.p.a === run.area && c.p.y === run.year && c.p.s === run.season) : null;
    info += `<dl><dt>الناحية</dt><dd>${esc(place ? place.nahia_ar : p.n)}</dd>${p.in ? `<dt>المقاطعة</dt><dd>${sectorText(p)}</dd>` : ''}
      <dt>النمط الآلي</dt><dd>${p.pv ? `محور مرسوم، حجم ${p.pv} دونم (الخضرة المكشوفة بداخله ${fmt(dunum(p.green))} دونم)` : CLASSES[p.k] || p.k}</dd>
      <dt>تاريخ الصور</dt><dd><bdi>${esc(run.image_start)}</bdi> إلى <bdi>${esc(run.image_end)}</bdi></dd>
      <dt>البعد عن الفرات</dt><dd><bdi>${(p.d / 1000).toFixed(1)}</bdi> كم</dd>${contractRows(contract)}</dl>`;
    if (l) info += `<p class="note">سجله <bdi>${esc(l.by)}</bdi> في <bdi>${esc(l.at.slice(0, 16))}</bdi>: ${esc(l.source)}، ${esc(l.confidence)}، تاريخ المشاهدة <bdi>${esc(l.observed)}</bdi></p>`;
    const why = (p.r || '').split(',').filter(Boolean).map(r => `<span class="chip">${REASONS[r] || esc(r)}</span>`).join('');
    if (why && certOf(p) !== 'done') body += `<div class="ct">يحتاج تأكيد لأن:</div><div>${why}</div>`;
  }
  if (!isAdmin()) body += '<p class="note">للعرض فقط. التصنيف للأدمن.</p>';
  else {
    if (one && p.k <= 3 && !p.pv) body += '<button type="button" class="fit" data-fit>⭕ خليه محور دائري</button>';
    const note = one ? (p.lab && p.lab.note) || '' : '';
    body += `<div class="ct">شنو مزروع؟</div>
      <div class="chips">${lists.crops.map((c, i) => chip(key === 'ANN:' + c, `data-crop="${esc(c)}"`, esc(c), CROPC[i % 5], i < 9 ? i + 1 : '')).join('')}</div>
      <div class="ct">مو محصول موسمي؟</div>
      <div class="chips">${Object.entries(lists.classes).filter(([k]) => k !== 'ANN').map(([k, t]) => chip(key === k, `data-cls="${k}"`, t)).join('')}</div>
      <div class="ct">نوع الري</div>
      <div class="chips">${Object.entries(lists.irrigation).map(([k, t]) => chip(irr === k, `data-irr="${k}"`, t, IRRC[k])).join('')}</div>
      <details ${$('#card details[open]') ? 'open' : ''}><summary>${esc(entry.source || lists.sources[0])} · ${esc(entry.confidence || lists.confidence[0])} · <bdi>${entry.observed || 'تاريخ الصورة'}</bdi> (غيّر)</summary>
        <label>المصدر<select data-e="source">${option(lists.sources, entry.source)}</select></label>
        <label>الثقة<select data-e="confidence">${option(lists.confidence, entry.confidence)}</select></label>
        <label>تاريخ المشاهدة (فارغ = تاريخ الصورة)<input type="date" data-e="observed" value="${entry.observed}"></label>
      </details>
      ${one ? `<label class="note">ملاحظة<input data-note maxlength="500" value="${esc(note)}" autocomplete="off"></label>` : ''}`;
  }
  body += info;
  return {
    head: one ? (p.in ? 'داخل عقد' : 'خارج العقود') : `${fmt(list.length)} حقل محدد`,
    tiles: [[key === null ? 'مختلف' : esc(cropName(key)), 'المحصول أو الصنف'], [`<bdi>${fmt(dunum(area))}</bdi> دونم`, 'المساحة']],
    body,
  };
}

function card(point) {
  if (!picked.length) return;
  const el = $('#card'), scroll = el.scrollTop;
  const c = picked[0].isContract ? contractCard(picked[0]) : fieldCard(picked);
  const foot = `<div class="cf"><span class="said ${saved.startsWith('✓') ? 'good' : 'bad'}" role="status">${esc(saved)}</span>
    ${isAdmin() && saved.startsWith('✓') ? '<button type="button" data-undo>تراجع</button>' : ''}<span class="sp"></span>
    ${reviewing || (!picked[0].isContract && isAdmin()) ? '<button type="button" class="on" data-next>التالي المشكوك</button>' : ''}</div>`;
  el.innerHTML = `<div class="ch"><b>${c.head}</b><button type="button" data-x aria-label="إغلاق">✕</button></div>
    <div class="tiles">${c.tiles.map(t => `<div class="tile"><b>${t[0]}</b><span>${t[1]}</span></div>`).join('')}</div>${c.body}${foot}`;
  el.hidden = false;
  el.scrollTop = point ? 0 : scroll;
  const wrap = $('#mapwrap').getBoundingClientRect();
  if (point) {
    let x = point.x + 24; if (x + el.offsetWidth > wrap.width - 6) x = point.x - el.offsetWidth - 24;
    el.style.left = Math.max(6, x) + 'px';
    el.style.top = Math.max(8, Math.min(point.y - 40, wrap.height - el.offsetHeight - 8)) + 'px';
  } else el.style.top = Math.max(8, Math.min(parseFloat(el.style.top) || 8, wrap.height - el.offsetHeight - 8)) + 'px';
}

/* ---------- saving ---------- */
function afterChange() {                         // colours, counts, the review list and the open card
  saved ||= '';
  render(); reviewPanel(); card();
}
function save(change) {
  const list = picked.filter(f => !f.isContract);
  if (!isAdmin() || !list.length) return;
  const key = JSON.stringify(change) + list.length;
  if (list.length > 50 && armed !== key) {       // many at once: the same button a second time
    armed = key; saved = `اضغط مرة ثانية حتى تطبق على ${fmt(list.length)} حقل`; return card();
  }
  armed = '';
  const sent = Object.fromEntries(Object.entries(entry).filter(([, v]) => v));
  send('labels', {uids: list.map(f => f.p.id), change, entry: sent})
    .then(({records}) => { applyRecords(records); saved = `✓ انحفظ ${list.length > 1 ? 'لـ ' + fmt(list.length) + ' حقل' : ''}`; afterChange(); toast(saved); })
    .catch(err => { saved = err.message; card(); });
}
function undo() {
  send('undo', {}).then(({records, holders, shapes: state}) => {
    applyRecords(records); applyHolders(holders); if (state) applyShapes(state);
    saved = '✓ تراجعنا عن آخر حفظ'; afterChange(); toolBar(); toast(saved); })
    .catch(err => { saved = err.message; card(); toast(err.message); });
}
function toast(text) {
  $('#msg').textContent = text; $('#msg').hidden = false;
  clearTimeout(toast.timer); toast.timer = setTimeout(() => { $('#msg').hidden = true; }, 2500);
}

/* ---------- the review list ---------- */
const queue = () => fields.filter(f => passes(f) && isField(f.p) && certOf(f.p) === 'review' && !(f.p.lab && f.p.lab.cls === 'UND'))
  .sort((a, b) => b.p.ha - a.p.ha);
function goTo(item) {
  reviewing = true;
  map.fitBounds(item.bounds, {maxZoom: 16, animate: false});
  saved = '';
  pick([item], map.latLngToContainerPoint(item.centre));
}
function next() {
  const item = queue().find(f => !picked.includes(f));
  if (item) goTo(item); else { saved = 'خلصت قائمة المراجعة بهاي الفلاتر'; card(); }
}
function reviewPanel() {
  const list = queue();
  $('#nrev').textContent = fmt(list.length);
  $('#t-review').innerHTML = '<p class="note">تحتاج تأكيد، الأكبر أولاً. اضغط حتى تروح إله.</p>' + list.slice(0, 25).map(f => {
    const place = meta.places.find(x => x.nahia === f.p.n);
    const why = (f.p.r || '').split(',').filter(Boolean).map(r => `<span class="chip">${REASONS[r] || esc(r)}</span>`).join('');
    return `<button type="button" class="q" data-go="${f.p.id}"><b><bdi>${fmt(dunum(f.p.ha))}</bdi> دونم</b>، ${esc(place ? place.nahia_ar : f.p.n)}<br>${why}</button>`;
  }).join('') + (list.length > 25 ? `<p class="note">تبين أكبر 25 من ${fmt(list.length)}.</p>` : '');
}

/* ---------- events ---------- */
function labelEvents() {
  $('#card').addEventListener('click', e => {
    const b = e.target.closest('button'); if (!b) return;
    const d = b.dataset;
    if ('x' in d) { reviewing = false; closeCard(); }
    else if ('crop' in d) save({cls: 'ANN', crop: d.crop});
    else if ('cls' in d) save({cls: d.cls});
    else if ('irr' in d) save({irr: d.irr});
    else if ('undo' in d) undo();
    else if ('next' in d) { saved = ''; next(); }
    else if ('fit' in d) {                        // from the card: fit a circle where the field was tapped
      const f = picked[0], at = clickedAt && inside(f, clickedAt) ? clickedAt : f.centre;
      setTool('circle'); toolClick(at); }
    else if ('pieces' in d) {
      const c = picked[0].p;
      saved = '';
      pick(fields.filter(f => f.p.in && f.p.cu === c.id && inSeason(f.p.run) && runInfo(f.p.run).area === c.a && (f.p.f || f.p.lab)));
    }
  });
  $('#card').addEventListener('change', e => {
    const k = e.target.dataset.e;
    if (k) { entry[k] = e.target.value; armed = ''; card(); }
    else if ('note' in e.target.dataset) save({note: e.target.value});
  });
  $('#card').addEventListener('submit', e => {
    e.preventDefault();
    const f = e.target;
    send('holder', {contract: f.dataset.id, name: f.elements.name.value})
      .then(({holders}) => { applyHolders(holders); saved = '✓ انحفظ الاسم'; card(); })
      .catch(err => { saved = err.message; card(); });
  });
  $('#t-review').addEventListener('click', e => {
    const q = e.target.closest('[data-go]'); if (q) goTo(fields.find(f => f.p.id === q.dataset.go));
  });
  $$('[data-tab]').forEach(t => t.addEventListener('click', () => {
    $$('[data-tab]').forEach(x => x.classList.toggle('on', x === t));
    $('#t-layers').hidden = t.dataset.tab !== 'layers'; $('#t-review').hidden = t.dataset.tab !== 'review';
  }));
  $('#multi').hidden = $('#undo').hidden = !isAdmin();
  $('#multi').onclick = () => {
    multi = !multi; $('#multi').classList.toggle('on', multi); $('#all-shown').hidden = !multi;
    if (!multi) closeCard(); else toast('اضغط على الحقول حتى تحددها');
  };
  $('#all-shown').onclick = () => {
    const view = map.getBounds(), list = visibleFields().filter(f => f.p.f && view.intersects(f.bounds));
    if (!list.length) return toast('ما أكو حقول بالشاشة');
    saved = ''; pick(list);
  };
  $('#undo').onclick = undo;
  document.addEventListener('keydown', e => {
    if (tool) return;
    if (e.key === 'Escape') return closeCard();
    if (/INPUT|TEXTAREA|SELECT/.test(e.target.tagName) || e.ctrlKey || e.metaKey || e.altKey || page !== 'map') return;
    const i = +e.key - 1;
    if (picked.length && !picked[0].isContract && i >= 0 && i < lists.crops.length) save({cls: 'ANN', crop: lists.crops[i]});
  });
}
