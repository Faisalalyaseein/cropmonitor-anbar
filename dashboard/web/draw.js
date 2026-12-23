'use strict';
/* Changing shapes: a cut along a line, a merge, a pivot circle. The browser only says where; the server does the
   geometry (server/shapes.py). Nothing is saved before the person has seen the result and said yes.
   Declarations only; app.js starts it. */

let tool = '', size = 80, centre = null, linePoints = [], cutOn = [], made = [], baseFields = [], fitNote = '', asked = 0;
let drawLayer, drawRenderer, pending = null, replaceId = '', sure = {seen: false, warned: false, source: ''};

/* ---------- the saved shapes over the prepared ones ---------- */
function applyShapes(state) {
  const gone = new Set(state.removed);
  fields = baseFields.filter(f => !gone.has(f.p.id)).concat(state.added.features.map(x => shape(x, false)));
  if (picked.some(p => !p.isContract && !fields.includes(p))) closeCard();
  applyRecords({});
}

/* ---------- picking and previews ---------- */
function mark(items) {                            // highlighted without the entry card
  const old = picked; picked = items; old.forEach(restyle);
  items.forEach(f => { if (!shapes.hasLayer(f.layer)) shapes.addLayer(f.layer); restyle(f); f.layer.bringToFront(); });
}
function preview() {
  drawLayer.clearLayers();
  editLabels();                               // the saved numbers step aside while a result is shown
  if (pending) {                              // the result, dashed, with the size of each piece
    L.geoJSON(pending.result.added, {renderer: drawRenderer, interactive: false,
      style: {color: '#FFEB3B', weight: 3, dashArray: '7 5', fillOpacity: .08}}).addTo(drawLayer);
    for (const x of pending.result.added.features.filter(x => x.properties.ha >= meta.min_field_ha)) {   // crumbs get no label
      const at = L.geoJSON(x).getBounds().getCenter();
      drawLayer.addLayer(L.marker(at, {interactive: false, keyboard: false,
        icon: L.divIcon({className: 'elabel new', iconSize: null, html: `<span><bdi>${fmt(dunum(x.properties.ha))}</bdi> دونم</span>`})}));
    }
    return;
  }
  if (tool === 'circle' && centre) {
    const radius = Math.sqrt(size * 2500 / Math.PI);
    drawLayer.addLayer(L.circle(centre, {radius, renderer: drawRenderer, interactive: false, color: '#FFEB3B', weight: 3, fillOpacity: .12}));
    const handle = L.marker(centre, {draggable: true, keyboard: false, icon: L.divIcon({className: 'handle', iconSize: [16, 16]})});
    handle.on('drag', e => { asked++; fitNote = ''; centre = e.latlng; drawLayer.eachLayer(l => l.setRadius && l.setLatLng(centre)); });
    drawLayer.addLayer(handle);
  }
  if (tool === 'cut' && linePoints.length) {
    drawLayer.addLayer(L.polyline(linePoints, {renderer: drawRenderer, interactive: false, color: '#FFEB3B', weight: 3}));
    linePoints.forEach(p => drawLayer.addLayer(L.circleMarker(p, {renderer: drawRenderer, interactive: false, radius: 5, color: '#263238', fillColor: '#FFEB3B', fillOpacity: 1})));
  }
}

/* ---------- the tool bar ---------- */
const TOOLS = [['cut', '✂️ خط قص'], ['merge', '🔗 دمج'], ['circle', '⭕ محور']];
const button = (data, text, on, off) => `<button type="button" ${data} class="${on ? 'on' : ''}" ${off ? 'disabled' : ''}>${text}</button>`;
const ready = () => tool === 'circle' ? !!centre : tool === 'cut' ? linePoints.length > 1 : picked.length > 1;
const canSave = () => pending && (!pending.result.warnings.length || sure.warned) && (tool !== 'circle' || (sure.seen && sure.source));

function confirmRows() {
  const r = pending.result;
  const sizes = list => {                                  // pieces too small to be a field are only counted
    const big = list.filter(ha => ha >= meta.min_field_ha), small = list.length - big.length;
    return [...big.map(ha => `<bdi>${fmt(dunum(ha))}</bdi>`), ...(small ? [`${small} قطع صغيرة`] : [])].join(' + ');
  };
  const before = r.removed.map(x => x.ha), after = r.added.features.map(x => x.properties.ha);
  const numbers = r.removed.slice(0, 4).map(x => pieceNo(x.id)).join('، ') + (r.removed.length > 4 ? ' ...' : '');
  return `<b>متأكد من الحفظ؟</b>
    <p class="note">قبل: ${before.length} قطعة (رقم <bdi>${numbers}</bdi>)، ${sizes(before)} دونم<br>
    بعد: ${after.length} قطعة، ${sizes(after)} (بالدونم). شكلها الجديد بالخط المتقطع على الخارطة.</p>
    ${r.warnings.length ? `<ul class="warn">${r.warnings.map(w => `<li>${esc(w)}</li>`).join('')}</ul>
      <label class="chk"><input type="checkbox" data-sure="warned" ${sure.warned ? 'checked' : ''}> قرأت التنبيهات وأريد أكمل</label>` : ''}
    ${tool === 'circle' ? `<label class="chk">شلون تأكدت إنه محور؟ <select data-sure="source"><option value="">اختار</option>${option(lists.sources, sure.source)}</select></label>
      <label class="chk"><input type="checkbox" data-sure="seen" ${sure.seen ? 'checked' : ''}> شفت الدائرة على الصورة الجوية وهي مطابقة</label>` : ''}
    ${button('data-confirm', '✔ إي، احفظ', true, !canSave())} ${button('data-back', '✎ لا، أرجع أعدل')}`;
}
function toolBar(message, bad) {
  const el = $('#draw');
  el.hidden = !tool;
  if (!tool) return;
  let row = '';
  if (pending) row = confirmRows();
  else if (tool === 'circle') row = `<span class="ct">الحجم (دونم)</span><span class="seg">${lists.pivot_sizes.map(s => button(`data-size="${s}"`, s, s === size)).join('')}</span>
    ${button('data-apply', 'معاينة', false, !ready())} ${replaceId ? button('data-new', 'محور جديد بداله') : ''}
    <p class="note">${fitNote || (replaceId ? `تعدل المحور رقم <bdi>${pieceNo(replaceId)}</bdi>: اسحب النقطة أو غير الحجم`
      : centre ? 'اسحب النقطة إذا تريد تعدل المكان' : 'لمحور جديد: اضغط داخله وأنا أقترح المركز والحجم. لتعديل محور مرسوم: اضغط عليه')}</p>`;
  else if (tool === 'cut') row = `${button('data-apply', 'معاينة', false, !ready())} ${button('data-reset', 'مسح الخط', false, !linePoints.length)}
    <p class="note">اضغط نقطتين أو أكثر، والخط يعبر القطعة من طرف لطرف. ${cutOn.length ? `القص على ${fmt(cutOn.length)} قطعة محددة بس.` : 'ينقص كل حقل يعبره الخط.'}</p>`;
  else if (tool === 'merge') row = `${button('data-apply', `معاينة${picked.length ? ' (' + picked.length + ')' : ''}`, false, !ready())}
    <p class="note">اضغط على قطعتين أو أكثر (داخل نفس العقد، أو خارج العقود).</p>`;
  el.innerHTML = `<div class="dt"><span class="seg">${TOOLS.map(([k, t]) => button(`data-tool="${k}"`, t, tool === k)).join('')}</span>
      ${button('data-undo', 'تراجع')}<span class="sp"></span><button type="button" data-close aria-label="إغلاق">✕</button></div>
    <div class="dr">${row}</div>
    ${message ? `<div class="said ${bad ? 'bad' : 'good'}" role="status">${esc(message)} ${made.length && !bad ? '<button type="button" data-classify>صنّف الناتج</button>' : ''}</div>` : ''}`;
}
function startOver() { pending = null; sure = {seen: false, warned: false, source: ''}; }
function setTool(name) {
  if (name && !tool) { cutOn = picked.filter(f => !f.isContract); reviewing = false; saved = ''; $('#card').hidden = true; }
  if (!name) cutOn = [];
  tool = name; centre = null; linePoints = []; made = []; fitNote = ''; replaceId = ''; asked++; startOver();
  mark(name === 'cut' || name === 'merge' ? cutOn.filter(f => fields.includes(f)) : []);
  $('#shape').classList.toggle('on', !!tool);
  $('#map').classList.toggle('drawing', !!tool);
  tool ? map.doubleClickZoom.disable() : map.doubleClickZoom.enable();
  preview(); toolBar();
  if (tool === 'circle' && cutOn.length === 1 && fields.includes(cutOn[0])) {     // opened from one field: start there
    const f = cutOn[0];
    if (f.p.pv) editPivot(f); else toolClick(clickedAt && inside(f, clickedAt) ? clickedAt : f.centre);
  }
}
function editPivot(f) {
  replaceId = f.p.id; size = f.p.pv; centre = f.centre; fitNote = ''; asked++;
  mark([f]); preview(); toolBar();
}
function toolClick(latlng) {
  if (pending) return toast('أكد الحفظ أو ارجع أعدل أول');
  made = [];
  const hit = visibleFields().find(x => inside(x, latlng));
  if (tool === 'circle') {
    if (!replaceId && hit && hit.p.pv) return editPivot(hit);
    centre = latlng; if (!replaceId) fitCircle(latlng);
  }
  if (tool === 'cut') linePoints.push(latlng);
  if (tool === 'merge' && hit) mark(picked.includes(hit) ? picked.filter(f => f !== hit) : [...picked, hit]);
  preview(); toolBar();
}
function fitCircle(latlng) {                     // the server suggests; the person looks and saves
  const mine = ++asked;
  fitNote = 'أدور على الدائرة ...';
  send('fit', {year: +$('#year').value, season: $('#season').value, centre: [latlng.lat, latlng.lng]}).then(found => {
    if (mine !== asked || tool !== 'circle' || pending) return;
    size = found.size; centre = L.latLng(found.lat, found.lng);
    fitNote = `لكيت محور ${found.size} دونم (الخضرة تغطي ${found.green}%). إذا مضبوط اضغط معاينة.`;
    preview(); toolBar();
  }).catch(err => { if (mine === asked && tool === 'circle' && !pending) { fitNote = err.message; preview(); toolBar(); } });
}
function shapeRequest() {
  const body = {tool, year: +$('#year').value, season: $('#season').value};
  if (tool === 'circle') Object.assign(body, {size, centre: [centre.lat, centre.lng]}, replaceId ? {replace: replaceId} : {});
  if (tool === 'cut') Object.assign(body, {line: linePoints.map(p => [p.lat, p.lng]), uids: cutOn.map(f => f.p.id)});
  if (tool === 'merge') body.uids = picked.map(f => f.p.id);
  return body;
}
function previewTool() {                         // first step: show what would happen, save nothing
  if (!ready() || pending) return;
  const body = shapeRequest(), mine = ++asked;
  toolBar('أحسب النتيجة ...');
  send('shape', {...body, preview: true}).then(result => {
    if (mine !== asked || tool !== body.tool) return;
    startOver(); pending = {body, result};
    preview(); toolBar();
  }).catch(err => { if (mine === asked) toolBar(err.message, true); });
}
function saveTool() {                            // second step: the person said yes
  if (!canSave()) return;
  const {body} = pending;
  const extra = body.tool === 'circle' ? {source: sure.source, confidence: sure.source === lists.sources[1] ? 'أكيد' : 'مرجّح'} : {};
  startOver(); preview(); toolBar('جاري الحفظ ...');
  send('shape', {...body, ...extra}).then(({done, records, shapes: state}) => {
    mark([]); cutOn = []; centre = null; linePoints = []; replaceId = '';
    applyShapes(state); applyRecords(records); render(); reviewPanel();
    made = fields.filter(f => done.added.includes(f.p.id) && (done.tool !== 'circle' || f.p.pv));   // classify the pivot, not what is around it
    fitNote = '';
    mark(made); preview();
    if (made.length && map.getZoom() < 14) map.fitBounds(made.reduce((b, f) => b.extend(f.bounds), L.latLngBounds([])), {maxZoom: 15});
    const numbers = made.slice(0, 4).map(f => pieceNo(f.p.id)).join('، ');
    toolBar(`✓ ${done.tool === 'circle' ? 'انحفظ المحور' : done.tool === 'cut' ? `انقصّت ${fmt(done.removed)} قطعة` : `اندمجت ${fmt(done.removed)} قطع`}، رقم ${numbers}`);
  }).catch(err => toolBar(err.message, true));
}

/* ---------- events ---------- */
function drawEvents() {
  map.createPane('draw').style.zIndex = 450;
  drawRenderer = L.svg({pane: 'draw', padding: .4});
  drawLayer = L.layerGroup().addTo(map);
  L.DomEvent.disableClickPropagation($('#draw'));
  $('#shape').hidden = !isAdmin();
  $('#shape').onclick = () => setTool(tool ? '' : 'cut');
  $('#draw').addEventListener('click', e => {
    const b = e.target.closest('button'); if (!b) return;
    const d = b.dataset;
    if ('tool' in d) setTool(d.tool);
    else if ('size' in d) { asked++; fitNote = ''; size = +d.size; preview(); toolBar(); }
    else if ('apply' in d) previewTool();
    else if ('confirm' in d) saveTool();
    else if ('back' in d) { startOver(); preview(); toolBar(); }
    else if ('new' in d) { replaceId = ''; centre = null; fitNote = ''; mark([]); preview(); toolBar(); }
    else if ('reset' in d) { linePoints = []; preview(); toolBar(); }
    else if ('undo' in d) { made = []; startOver(); preview(); undo(); }
    else if ('close' in d) setTool('');
    else if ('classify' in d) { const list = made; setTool(''); pick(list); }
  });
  $('#draw').addEventListener('change', e => {
    const k = e.target.dataset.sure;
    if (!k || !pending) return;
    sure[k] = k === 'source' ? e.target.value : e.target.checked;
    toolBar();
  });
  document.addEventListener('keydown', e => {
    if (!tool || /INPUT|TEXTAREA|SELECT/.test(e.target.tagName)) return;
    if (e.key === 'Escape') { if (!pending) return setTool(''); startOver(); preview(); toolBar(); }
    else if (e.key === 'Enter' && e.target.tagName !== 'BUTTON') previewTool();      // Enter never confirms a save
  });
}
