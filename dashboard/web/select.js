'use strict';
/* Choosing many fields at once by dragging on the map: a rectangle, or a free line around them (lasso).
   Declarations only; app.js starts it. */

let areaKind = '', areaPath = [], areaShape = null, areaAdd = false, areaDone = 0;

function setArea(kind) {                          // '' or the same kind again turns it off
  areaKind = kind === areaKind ? '' : kind;
  if (areaKind && tool) setTool('');
  areaPath = [];
  if (areaShape) { areaShape.remove(); areaShape = null; }
  $$('[data-area]').forEach(b => b.classList.toggle('on', b.dataset.area === areaKind));
  $('#map').classList.toggle('drawing', !!areaKind);
  for (const way of [map.dragging, map.boxZoom]) areaKind ? way.disable() : way.enable();
  if (areaKind) toast(areaKind === 'box' ? 'اسحب مستطيل فوق الحقول (Shift يضيف على المحدد)' : 'ارسم خط حر حول الحقول (Shift يضيف على المحدد)');
}
function areaRing() {
  if (areaKind !== 'box' || areaPath.length < 2) return areaPath;
  const a = areaPath[0], b = areaPath[areaPath.length - 1];
  return [a, L.point(b.x, a.y), b, L.point(a.x, b.y)];
}
function selectInside(ring) {
  const flat = ring.map(p => [p.x, p.y]);
  const found = visibleFields().filter(f => {
    if (!f.p.f && !f.p.lab) return false;          // crumbs are not fields
    const at = map.latLngToContainerPoint(f.centre);
    return inRing(flat, at.x, at.y);
  });
  if (!found.length) return toast('ما أكو حقول بالمنطقة المرسومة');
  const before = areaAdd ? picked.filter(f => !f.isContract) : [];
  multi = true; $('#multi').classList.add('on'); $('#all-shown').hidden = false;
  saved = ''; reviewing = false;
  pick([...new Set([...before, ...found])]);
}
function areaEvents() {
  const box = map.getContainer();
  const at = e => map.mouseEventToContainerPoint(e);
  box.addEventListener('pointerdown', e => {
    if (!areaKind || e.button !== 0 || e.target.closest('.leaflet-control')) return;
    areaPath = [at(e)]; areaAdd = e.shiftKey || e.ctrlKey || e.metaKey;
    box.setPointerCapture(e.pointerId);
  });
  box.addEventListener('pointermove', e => {
    if (!areaPath.length) return;
    const p = at(e);
    if (areaKind === 'box') areaPath = [areaPath[0], p];
    else if (p.distanceTo(areaPath[areaPath.length - 1]) > 3) areaPath.push(p);
    const corners = areaRing().map(q => map.containerPointToLatLng(q));
    if (areaShape) areaShape.setLatLngs(corners);
    else areaShape = L.polygon(corners, {renderer: drawRenderer, interactive: false, color: '#FFEB3B', weight: 2, dashArray: '5 4', fillOpacity: .12}).addTo(map);
  });
  box.addEventListener('pointerup', () => {
    if (!areaPath.length) return;
    const ring = areaRing();
    const size = L.bounds(ring).getSize();
    if (ring.length < 3 || Math.max(size.x, size.y) < 8) { areaPath = []; return; }     // a plain click: left to the map
    areaDone = Date.now();                          // the click that follows a drag is not a choice of a field
    setArea(areaKind);
    selectInside(ring);
  });
  $$('[data-area]').forEach(b => { b.onclick = () => setArea(b.dataset.area); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && areaKind) setArea(''); });
  // a click away from the card closes it; while a shape tool is open nothing is closed, so unsaved work stays
  const keeps = ['card', 'mapwrap', 'toolbar', 't-review', 'mtable', 'msg'];
  document.addEventListener('click', e => {
    if (!picked.length || tool || page !== 'map') return;
    if (e.composedPath().some(x => keeps.includes(x.id))) return;
    reviewing = false; closeCard();
  }, true);
}
