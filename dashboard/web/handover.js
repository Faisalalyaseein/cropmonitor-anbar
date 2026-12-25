'use strict';
/* Handing the entered data to another computer by flash drive: one file out, one file in.
   Declarations only; app.js starts it. */

const HAND = {said: '', bad: false, busy: false};

function handHtml() {
  return `<div class="dr"><b>🔁 تسليم البيانات</b><span class="sp"></span><button type="button" data-hand="close">✕</button></div>
    <p class="note">الحزمة بيها كل اللي انكتب على هذا الجهاز (المحاصيل، الأسماء والأرقام، الرسم، العقود المضافة، المعاملات) ويا منو ومتى.
      ما بيها صور ولا نتائج تحليل، فالجهاز الثاني يحتاج نفس نتائج التحليل وملف العقود.</p>
    <div class="dr"><a class="btn" href="api/handover" download>⬇️ صدّر حزمة</a>
      <label class="btn">⬆️ استورد حزمة<input type="file" id="hand-file" accept=".zip" hidden${HAND.busy ? ' disabled' : ''}></label></div>
    <p class="note">الاستيراد يضيف الجديد بس وما يمسح شي، وتنحفظ نسخة من بياناتك قبله. بيها بيانات عقود، فلا تنشارك خارج الدائرة.</p>
    <p class="said ${HAND.bad ? 'bad' : 'good'}" role="status">${esc(HAND.said)}</p>`;
}

function handToggle(open) {
  const el = $('#hand');
  el.hidden = !open;
  if (open) el.innerHTML = handHtml();
}

function handReport(r) {
  const parts = [r.added ? `✓ انضاف ${fmt(r.added)} حفظ من «${r.from}»` : 'ما أكو شي جديد بالحزمة'];
  if (r.undone) parts.push(`${fmt(r.undone)} تراجع انتقل وياها`);
  if (r.orphaned) parts.push(`${fmt(r.orphaned)} رسم ما ركب على بيانات هذا الجهاز`);
  if (r.unmatched) parts.push(`${fmt(r.unmatched)} تصنيف ما إله حقل هنا`);
  if (r.missing_runs.length) parts.push(`نتائج تحليل مو موجودة هنا: ${r.missing_runs.join('، ')}`);
  return parts.join('. ');
}

async function takePackage(file) {
  HAND.busy = true; HAND.bad = false; HAND.said = 'جاري الاستيراد ...'; handToggle(true);
  try {
    const r = await fetch('api/handover', {method: 'POST', headers: {'Content-Type': 'application/octet-stream'}, body: file});
    const answer = await r.json().catch(() => ({}));
    if (r.status === 401) location.reload();
    if (!r.ok) throw new Error(answer.error || 'ما نجح الاستيراد');
    applyRecords(answer.records); applyHolders(answer.holders); applyMoves(answer.events); applyVisits(answer.visits); applyShapes(answer.shapes);
    afterChange(); toolBar();
    if (page !== 'map') showPage(page);
    HAND.said = handReport(answer.report);
  } catch (err) {
    HAND.bad = true; HAND.said = err.message;
  }
  HAND.busy = false; handToggle(true);
}

function handEvents() {
  $('#handover').onclick = () => { HAND.said = ''; visitToggle(false); handToggle($('#hand').hidden); };
  $('#hand').addEventListener('click', e => { if (e.target.closest('[data-hand=close]')) handToggle(false); });
  $('#hand').addEventListener('change', e => { if (e.target.id === 'hand-file' && e.target.files[0]) takePackage(e.target.files[0]); });
}
