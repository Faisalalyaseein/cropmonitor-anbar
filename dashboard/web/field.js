'use strict';
/* The field visit loop: the places chosen here go out as a Mergin Maps project, and the synced answers come back.
   Declarations only; app.js starts it. */

const VISIT = {said: '', bad: false, busy: false, force: false,
  lists: {outside: {on: true, n: 10}, notplanted: {on: true, n: 10}, check: {on: false, n: 10}, picked: {on: false, n: 200}}};
let visitsOf = {};                                   // field id or contract id -> what visitors answered

const REACHED = {yes: 'وصلوا للمكان', seen: 'شافوه من بعيد', no: 'ما وصلوا'};
function applyVisits(all) { visitsOf = all || {}; }

function visitText(v) {
  if (v.reached === 'no') return `${REACHED.no}${v.note ? '، ' + v.note : ''}`;
  const what = v.cls === 'ANN' ? v.crop || lists.classes.ANN : lists.classes[v.cls] || '';
  return [what, v.irr && v.irr !== 'unknown' ? lists.irrigation[v.irr] : '', v.note].filter(Boolean).join('، ');
}
const visitShort = key => { const v = (visitsOf[key] || []).slice(-1)[0]; return v ? visitText(v) : ''; };
const visitRows = key => !visitsOf[key] ? '' : `<div class="vis"><b>📱 الزيارة الميدانية</b>${[...visitsOf[key]].reverse().map(v =>
  `<p class="note"><bdi>${esc((v.visited_at || v.at).slice(0, 16))}</bdi>${v.observer ? '، ' + esc(v.observer) : ''}
    (${REACHED[v.reached] || ''}): ${esc(visitText(v))}${v.photo ? `، صورة <bdi>${esc(v.photo)}</bdi> بمجلد المشروع` : ''}</p>`).join('')}</div>`;

/* ---------- what can go on the list: the season and place that are chosen, largest first ---------- */
function visitCandidates() {
  const year = +$('#year').value, season = $('#season').value;
  const L = placeFields(year, season), C = meta.has_contracts ? placeContracts(year, season) : [];
  const large = list => [...list].sort((a, b) => b.p.ha - a.p.ha);
  const asField = why => f => ({id: f.p.id, type: 'field', why});
  const asContract = why => c => ({id: c.p.id, type: 'contract', why});
  return {
    outside: large(meta.has_contracts ? L.filter(f => isField(f.p) && isCrop(f.p) && !f.p.in && !(f.p.pin >= 50)) : []).map(asField('outside')),
    notplanted: large(C.filter(c => c.p.st === 'not_planted')).map(asContract('notplanted')),
    check: large(L.filter(f => isField(f.p) && certOf(f.p) === 'review')).map(asField('check')),
    picked: picked.map(x => x.isContract ? asContract('picked')(x) : asField('picked')(x)),
  };
}
const VISIT_LISTS = {outside: 'أكبر الحقول المزروعة خارج العقود', notplanted: 'أكبر العقود اللي ما انزرعت',
  check: 'أكبر الحقول اللي تحتاج تأكيد', picked: 'الحقول المحددة هسه بالخارطة'};
function visitChosen(all) {
  const out = [];
  for (const [key, choice] of Object.entries(VISIT.lists)) if (choice.on) out.push(...all[key].slice(0, choice.n));
  return out;
}

function visitHtml() {
  const all = visitCandidates(), total = visitChosen(all).length;
  return `<div class="dr"><b>📱 زيارة ميدانية</b><span class="sp"></span><button type="button" data-visit="close">✕</button></div>
    <p class="note">القائمة من <b>${esc([reportScope().title, reportScope().sub].filter(Boolean).join(' · '))}</b>، ${esc(SEASON[$('#season').value])} <bdi>${esc($('#year').value)}</bdi>. تغيير المكان أو الموسم فوق يغيرها.</p>
    ${Object.entries(VISIT_LISTS).filter(([k]) => k !== 'picked' || all.picked.length).map(([k, label]) => `<label class="vl">
      <input type="checkbox" data-list="${k}" ${VISIT.lists[k].on ? 'checked' : ''}> <span>${label} <span class="muted">(${fmt(all[k].length)})</span></span>
      ${k === 'picked' ? '' : `<input type="number" min="1" max="100" data-n="${k}" value="${VISIT.lists[k].n}" aria-label="كم مكان">`}</label>`).join('')}
    <div class="dr"><button type="button" class="on" data-visit="export" ${total && total <= 200 && !VISIT.busy ? '' : 'disabled'}>⬇️ صدّر مشروع Mergin (${fmt(total)} مكان)</button></div>
    <p class="note">فك الضغط بمجلد، ارفعه من QGIS بإضافة <bdi>Mergin Maps</bdi>، والفريق يعبّي بالموبايل ويزامن. بيه بيانات عقود، فلا ينشارك خارج الدائرة.</p>
    <hr>
    <div class="dr"><label class="btn">⬆️ استورد نتائج الزيارة<input type="file" id="visit-file" accept=".gpkg,.zip" hidden${VISIT.busy ? ' disabled' : ''}></label></div>
    <label class="vl"><input type="checkbox" data-force ${VISIT.force ? 'checked' : ''}> <span>طبّق المحصول حتى لو الزيارة بعد صور الموسم بأكثر من 90 يوم</span></label>
    <p class="note">اختار <bdi>visits.gpkg</bdi> من مجلد المشروع بعد المزامنة.</p>
    <p class="said ${VISIT.bad ? 'bad' : 'good'}" role="status">${esc(VISIT.said)}</p>`;
}

function visitToggle(open) {
  const el = $('#visit');
  el.hidden = !open;
  if (open) el.innerHTML = visitHtml();
}

async function visitExport() {
  VISIT.busy = true; VISIT.bad = false; VISIT.said = 'جاري تجهيز المشروع ...'; visitToggle(true);
  try {
    const places = visitChosen(visitCandidates());
    const r = await fetch('api/visit/export', {method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({places, year: +$('#year').value, season: $('#season').value})});
    if (r.status === 401) location.reload();
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || 'ما نجح التصدير');
    const name = /filename="([^"]+)"/.exec(r.headers.get('Content-Disposition') || '');
    const url = URL.createObjectURL(await r.blob()), a = document.createElement('a');
    a.href = url; a.download = name ? name[1] : 'cropmonitor-visits.zip';
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    VISIT.said = `✓ نزل الملف ${a.download} بمجلد التنزيلات`;
  } catch (err) {
    VISIT.bad = true; VISIT.said = err.message;
  }
  VISIT.busy = false; visitToggle(true);
}

function visitReport(r) {
  const parts = [r.added ? `✓ الأجوبة المضافة: ${fmt(r.added)}` : r.known ? 'الأجوبة كلها مستوردة من قبل' : 'ما أكو أي جواب معبّى بالملف'];
  if (r.labelled) parts.push(`تغير صنف ${fmt(r.labelled)} حقل${r.followed ? ` (وياها ${fmt(r.followed)} بالموسم الثاني)` : ''}`);
  if (r.late) parts.push(`${fmt(r.late)} زيارة متأخرة عن الموسم: انحفظت بس ما غيرت الصنف`);
  if (r.nocrop) parts.push(`${fmt(r.nocrop)} بدون محصول: ما غيرت الصنف`);
  if (r.gone) parts.push(`${fmt(r.gone)} قطعة تغير شكلها بعد التصدير`);
  if (r.away) parts.push(`${fmt(r.away)} مكان ما وصلوه`);
  if (r.wrong) parts.push(`${fmt(r.wrong)} سطر بيه قيمة غير معروفة وما انأخذ`);
  if (r.added && r.known) parts.push(`${fmt(r.known)} موجودة من قبل`);
  return parts.join('. ');
}

async function visitImport(file) {
  VISIT.busy = true; VISIT.bad = false; VISIT.said = 'جاري الاستيراد ...'; visitToggle(true);
  try {
    const r = await fetch('api/visit/import' + (VISIT.force ? '?force=1' : ''),
      {method: 'POST', headers: {'Content-Type': 'application/octet-stream'}, body: file});
    const answer = await r.json().catch(() => ({}));
    if (r.status === 401) location.reload();
    if (!r.ok) throw new Error(answer.error || 'ما نجح الاستيراد');
    applyRecords(answer.records); applyVisits(answer.visits);
    afterChange();
    if (page !== 'map') showPage(page);
    VISIT.said = visitReport(answer.report);
  } catch (err) {
    VISIT.bad = true; VISIT.said = err.message;
  }
  VISIT.busy = false; visitToggle(true);
}

function visitEvents() {
  $('#visit-btn').onclick = () => { VISIT.said = ''; handToggle(false); visitToggle($('#visit').hidden); };
  $('#visit').addEventListener('click', e => {
    const b = e.target.closest('[data-visit]');
    if (!b) return;
    if (b.dataset.visit === 'close') visitToggle(false); else visitExport();
  });
  $('#visit').addEventListener('change', e => {
    const d = e.target.dataset;
    if (e.target.id === 'visit-file') { if (e.target.files[0]) visitImport(e.target.files[0]); return; }
    if (d.list) VISIT.lists[d.list].on = e.target.checked;
    else if (d.n) VISIT.lists[d.n].n = Math.min(100, Math.max(1, Math.round(+e.target.value) || 10));
    else if ('force' in d) VISIT.force = e.target.checked;
    visitToggle(true);
  });
}
