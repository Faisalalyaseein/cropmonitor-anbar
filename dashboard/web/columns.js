'use strict';
/* «ربط أعمدة العقود»: which column of the contracts file means what, changed from the page. Saving prepares the data
   again on this computer (a few minutes), then the page reloads. The contracts file itself is not touched. */
const COLS = {data: null, busy: false};

async function colsAsk(url, body) {
  const r = await fetch(url, body && {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  if (r.status === 401) location.reload();
  const answer = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(answer.error || 'ما انجز الطلب');
  return answer;
}

const colsSamples = name => name && COLS.data.info[name] ? COLS.data.info[name].samples.join(' | ') : '';
const colsFilled = name => name && COLS.data.info[name] ? `${fmt(COLS.data.info[name].filled)} من ${fmt(COLS.data.count)}` : '';
const COLS_WARN = {empty: 'العمود فارغ', text: 'القيم مو أرقام', names: 'بيه أسماء أشخاص على ما يبين', repeated: 'أرقام متكررة'};
const colsOptions = chosen => COLS.data.columns.map(c => `<option value="${esc(c)}" ${c === chosen ? 'selected' : ''}>${esc(c)}</option>`).join('');
const colsExtra = (e = {label: '', column: ''}) => `<div class="row xrow"><select aria-label="العمود"><option value="">اختر العمود</option>${colsOptions(e.column)}</select>
  <input maxlength="40" placeholder="الاسم باللوحة" value="${esc(e.label)}" aria-label="الاسم باللوحة"><button type="button" data-xdrop title="شيل">✕</button></div>`;

function colsNow(t, chosen) { return chosen === COLS.data.none ? '' : chosen || t.auto; }

async function openColumns() {
  const box = $('#colmap');
  box.innerHTML = '<p>جاري قراءة الأعمدة ...</p>';
  box.showModal();
  try { COLS.data = await colsAsk('api/columns'); }
  catch (e) { box.innerHTML = `<p>${esc(e.message)}</p><button type="button" data-xclose>سد</button>`; return; }
  const d = COLS.data;
  box.innerHTML = `<h3>ربط أعمدة العقود</h3><p class="note">الملف <bdi>${esc(d.source)}</bdi>: <bdi>${fmt(d.count)}</bdi> عقد. اختار لكل حقل العمود المقابل وتأكد من الأمثلة.</p>
    <div class="wide"><table><thead><tr><th>الحقل باللوحة</th><th>وين يبين</th><th>العمود بملفك</th><th>أكثر القيم تكراراً</th><th>المملوء</th></tr></thead><tbody>`
    + d.targets.map(t => `<tr><td>${esc(t.label)}</td><td>${esc(t.use)}</td><td><select data-key="${t.key}">
        <option value="">${t.auto ? `تلقائي: ${esc(t.auto)}` : 'تلقائي: ما لكينا عمود'}</option><option value="${d.none}" ${t.chosen === d.none ? 'selected' : ''}>ما موجود بالملف</option>${colsOptions(t.chosen)}</select></td>
        <td class="smp"><bdi>${esc(colsSamples(colsNow(t, t.chosen)))}</bdi></td><td class="fil">${colsFilled(colsNow(t, t.chosen))}${t.warnings.map(w => ` <b class="bad">${COLS_WARN[w] || ''}</b>`).join('')}</td></tr>`).join('')
    + `</tbody></table></div><h3 class="next">حقول إضافية</h3><p class="note">عمود من ملفك والاسم اللي تريد يبين بيه.</p><div id="xrows">${d.extras.map(colsExtra).join('')}</div>
    <p><button type="button" data-xadd>+ أضف حقل</button></p>
    <p id="colsaid" class="note">الحفظ يعيد تجهيز البيانات (كم دقيقة). إدخالاتك تبقى، وملف العقود ما ينلمس.</p>
    <div class="row"><button type="button" class="on" data-xsave>احفظ وجهّز البيانات</button><button type="button" data-xclose>إلغاء</button></div>`;
}

async function saveColumns() {
  const map = {};
  $$('#colmap select[data-key]').forEach(s => { if (s.value) map[s.dataset.key] = s.value; });
  $$('#colmap .xrow').forEach(row => {
    const column = row.querySelector('select').value, label = row.querySelector('input').value.trim() || column;
    if (column) map['x:' + label] = column;
  });
  const said = $('#colsaid'), button = $('#colmap [data-xsave]');
  button.disabled = COLS.busy = true;
  said.textContent = 'دتتجهز البيانات من جديد، لا تسد الصفحة ...';
  try {
    let state = await colsAsk('api/columns', {map});
    while (state.running) {
      await new Promise(done => setTimeout(done, 3000));
      state = await colsAsk('api/columns/status');
    }
    if (state.error) throw new Error('ما تجهزت البيانات، وبقى الربط السابق: ' + state.error);
    location.reload();
  } catch (e) {
    said.textContent = e.message;
    button.disabled = COLS.busy = false;
  }
}

function columnsEvents() {
  $('#colbtn').onclick = openColumns;
  const box = $('#colmap');
  box.addEventListener('cancel', e => { if (COLS.busy) e.preventDefault(); });
  box.addEventListener('click', e => {
    if (e.target.closest('[data-xclose]') && !COLS.busy) box.close();
    else if (e.target.closest('[data-xadd]')) { if ($$('#xrows .xrow').length < COLS.data.max_extra) $('#xrows').insertAdjacentHTML('beforeend', colsExtra()); }
    else if (e.target.closest('[data-xdrop]')) e.target.closest('.xrow').remove();
    else if (e.target.closest('[data-xsave]')) saveColumns();
  });
  box.addEventListener('change', e => {
    const key = e.target.dataset.key;
    if (!key) return;
    const t = COLS.data.targets.find(x => x.key === key), name = colsNow(t, e.target.value), row = e.target.closest('tr');
    row.querySelector('.smp').innerHTML = `<bdi>${esc(colsSamples(name))}</bdi>`;
    row.querySelector('.fil').textContent = colsFilled(name);
  });
}
