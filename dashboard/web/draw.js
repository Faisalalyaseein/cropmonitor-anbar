'use strict';
/* Changing shapes: a pivot circle, a cut along a line, a merge. The browser only says where; the server does the
   geometry (server/shapes.py). Declarations only; app.js starts it. */

let tool = '', size = 80, centre = null, linePoints = [], cutOn = [], made = [], baseFields = [], fitNote = '', asked = 0;
let drawLayer, drawRenderer;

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
function toolBar(message, bad) {
  const el = $('#draw');
  el.hidden = !tool;
  if (!tool) return;
  const button = (data, text, on, off) => `<button type="button" ${data} class="${on ? 'on' : ''}" ${off ? 'disabled' : ''}>${text}</button>`;
  let row = '';
  if (tool === 'circle') row = `<span class="ct">الحجم (دونم)</span><span class="seg">${lists.pivot_sizes.map(s => button(`data-size="${s}"`, s, s === size)).join('')}</span>
    ${button('data-apply', 'احفظ المحور', false, !centre)}<p class="note">${fitNote || (centre ? 'اسحب النقطة إذا تريد تعدل المكان' : 'اضغط بأي مكان داخل المحور، وأنا ألكه المركز والحجم')}</p>`;
  if (tool === 'cut') row = `${button('data-apply', 'قص', false, linePoints.length < 2)} ${button('data-reset', 'مسح الخط', false, !linePoints.length)}
    <p class="note">اضغط نقطتين أو أكثر، والخط يعبر القطعة من طرف لطرف. ${cutOn.length ? `القص على ${fmt(cutOn.length)} قطعة محددة بس.` : 'ينقص كل حقل يعبره الخط.'}</p>`;
  if (tool === 'merge') row = `${button('data-apply', `ادمج${picked.length ? ' (' + picked.length + ')' : ''}`, false, picked.length < 2)}
    <p class="note">اضغط على قطعتين أو أكثر (داخل نفس العقد، أو خارج العقود).</p>`;
  el.innerHTML = `<div class="dt"><span class="seg">${button('data-tool="circle"', 'محوري', tool === 'circle')}${button('data-tool="cut"', 'خط قص', tool === 'cut')}${button('data-tool="merge"', 'دمج', tool === 'merge')}</span>
      <button type="button" data-undo>تراجع</button><span class="sp"></span><button type="button" data-close aria-label="إغلاق">✕</button></div>
    <div class="dr">${row}</div>
    ${message ? `<div class="said ${bad ? 'bad' : 'good'}" role="status">${esc(message)} ${made.length && !bad ? '<button type="button" data-classify>صنّف الناتج</button>' : ''}</div>` : ''}`;
}
function setTool(name) {
  if (name && !tool) { cutOn = picked.filter(f => !f.isContract); reviewing = false; saved = ''; $('#card').hidden = true; }
  if (name !== 'cut' && tool === 'cut') cutOn = [];
  tool = name; centre = null; linePoints = []; made = []; fitNote = ''; asked++;
  mark(name === 'cut' ? cutOn : []);
  $('#shape').classList.toggle('on', !!tool);
  $('#map').classList.toggle('drawing', !!tool);
  tool ? map.doubleClickZoom.disable() : map.doubleClickZoom.enable();
  preview(); toolBar();
}
function toolClick(latlng) {
  made = [];
  if (tool === 'circle') { centre = latlng; fitCircle(latlng); }
  if (tool === 'cut') linePoints.push(latlng);
  if (tool === 'merge') {
    const hit = visibleFields().find(x => inside(x, latlng));
    if (hit) mark(picked.includes(hit) ? picked.filter(f => f !== hit) : [...picked, hit]);
  }
  preview(); toolBar();
}
function fitCircle(latlng) {                     // the server suggests; the person looks and saves
  const mine = ++asked;
  fitNote = 'أدور على الدائرة ...';
  send('fit', {year: +$('#year').value, season: $('#season').value, centre: [latlng.lat, latlng.lng]}).then(found => {
    if (mine !== asked || tool !== 'circle') return;
    size = found.size; centre = L.latLng(found.lat, found.lng);
    fitNote = `لكيت محور ${found.size} دونم (الخضرة تغطي ${found.green}%). إذا مضبوط اضغط احفظ.`;
    preview(); toolBar();
  }).catch(err => { if (mine === asked && tool === 'circle') { fitNote = err.message; preview(); toolBar(); } });
}
function applyTool() {
  const body = {tool, year: +$('#year').value, season: $('#season').value};
  const ready = tool === 'circle' ? centre : tool === 'cut' ? linePoints.length > 1 : picked.length > 1;
  if (!ready) return;
  if (tool === 'circle') Object.assign(body, {size, centre: [centre.lat, centre.lng]});
  if (tool === 'cut') Object.assign(body, {line: linePoints.map(p => [p.lat, p.lng]), uids: cutOn.map(f => f.p.id)});
  if (tool === 'merge') body.uids = picked.map(f => f.p.id);
  toolBar('جاري الحفظ ...');
  send('shape', body).then(({done, records, shapes: state}) => {
    mark([]); cutOn = []; centre = null; linePoints = [];
    applyShapes(state); applyRecords(records); render(); reviewPanel();
    made = fields.filter(f => done.added.includes(f.p.id) && (done.tool !== 'circle' || f.p.pv));   // classify the pivot, not what is around it
    fitNote = '';
    mark(made); preview();
    toolBar(done.tool === 'circle' ? '✓ انحفظ المحور' : done.tool === 'cut' ? `✓ انقصّت ${fmt(done.removed)} قطعة` : `✓ اندمجت ${fmt(done.removed)} قطع`);
  }).catch(err => toolBar(err.message, true));
}

/* ---------- events ---------- */
function drawEvents() {
  map.createPane('draw').style.zIndex = 450;
  drawRenderer = L.svg({pane: 'draw', padding: .4});
  drawLayer = L.layerGroup().addTo(map);
  L.DomEvent.disableClickPropagation($('#draw'));
  $('#shape').hidden = !isAdmin();
  $('#shape').onclick = () => setTool(tool ? '' : 'circle');
  $('#draw').addEventListener('click', e => {
    const b = e.target.closest('button'); if (!b) return;
    const d = b.dataset;
    if ('tool' in d) setTool(d.tool);
    else if ('size' in d) { asked++; fitNote = ''; size = +d.size; preview(); toolBar(); }
    else if ('apply' in d) applyTool();
    else if ('reset' in d) { linePoints = []; preview(); toolBar(); }
    else if ('undo' in d) { made = []; undo(); }
    else if ('close' in d) setTool('');
    else if ('classify' in d) { const list = made; setTool(''); pick(list); }
  });
  document.addEventListener('keydown', e => {
    if (!tool || /INPUT|TEXTAREA|SELECT/.test(e.target.tagName)) return;
    if (e.key === 'Escape') setTool('');
    else if (e.key === 'Enter' && e.target.tagName !== 'BUTTON') applyTool();
  });
}
