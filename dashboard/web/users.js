'use strict';
/* The accounts page, for the super admin only (the server checks this again). Declarations only; app.js starts it. */

const ROLES = {viewer: ['مشاهد', 'يتفرج ويفلتر ويطبع'], admin: ['أدمن', 'ويصنف الحقول ويدخل أسماء أصحاب العقود'],
  super: ['سوبر أدمن', 'ويدير الحسابات']};
let me = null, accounts = [], resetting = null;

async function send(path, body) {
  const r = await fetch('api/' + path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  const answer = await r.json().catch(() => ({}));
  if (r.status === 401) location.reload();
  if (!r.ok) throw new Error(answer.error || 'ما نجح الطلب');
  return answer;
}

const roleOptions = chosen => Object.entries(ROLES)
  .map(([key, r]) => `<option value="${key}" ${key === chosen ? 'selected' : ''}>${r[0]}</option>`).join('');

function accountRow(u) {
  const own = u.id === me.id;
  const reset = resetting === u.id
    ? `<form class="reset" data-id="${u.id}"><input name="password" type="password" dir="ltr" minlength="8" required
         autocomplete="new-password" aria-label="كلمة سر مؤقتة" placeholder="كلمة سر مؤقتة">
       <button class="on">حفظ</button><button type="button" data-cancel>إلغاء</button></form>`
    : `<button data-reset="${u.id}">كلمة سر جديدة</button>`;
  return `<tr class="${u.active ? '' : 'off'}">
    <td dir="ltr">${esc(u.username)}</td><td>${esc(u.name)}</td>
    <td>${own ? ROLES[u.role][0] : `<select data-role="${u.id}" aria-label="دور ${esc(u.username)}">${roleOptions(u.role)}</select>`}</td>
    <td>${u.active ? (u.must_change ? 'فعال، بعده ما غير كلمة السر' : 'فعال') : 'موقوف'}</td>
    <td>${own ? '<span class="note">حسابك</span>' : `<button data-active="${u.id}">${u.active ? 'إيقاف' : 'تفعيل'}</button> ${reset}`}</td></tr>`;
}

function accountTable() {
  $('#accounts').innerHTML = accounts.map(accountRow).join('');
}

function renderUsers() {
  $('#users').innerHTML = `<div class="box">
    <h2>الحسابات</h2>
    <div class="scroll"><table><thead><tr><th>اسم المستخدم</th><th>الاسم</th><th>الدور</th><th>الحالة</th><th></th></tr></thead>
    <tbody id="accounts"></tbody></table></div>
    <p class="note">الحساب ما ينمسح، بس ينوقف، حتى تبقى السجلات تأشر على شخص معروف.</p></div>
  <div class="box"><h2>حساب جديد</h2>
    <form id="new-user">
     <label>اسم المستخدم (إنكليزي)<input name="username" dir="ltr" autocomplete="off" required></label>
     <label>الاسم<input name="name" autocomplete="off"></label>
     <label>الدور<select name="role">${roleOptions('viewer')}</select></label>
     <label>كلمة سر مؤقتة<input name="password" type="password" dir="ltr" minlength="8" autocomplete="new-password" required></label>
     <button class="on">إضافة</button>
    </form>
    <p class="note">${Object.values(ROLES).map(r => `<b>${r[0]}</b>: ${r[1]}`).join(' · ')}<br>
     صاحب الحساب يغير كلمة السر المؤقتة أول ما يدخل.</p></div>
  <p id="users-msg" role="status"></p>`;
  accountTable();
}

function tell(text, bad) { const m = $('#users-msg'); m.textContent = text; m.className = bad ? 'bad' : 'good'; }

function change(path, body, done) {
  return send(path, body).then(list => { accounts = list; resetting = null; accountTable(); tell(done); return true; })
    .catch(err => { tell(err.message, true); accountTable(); return false; });
}

async function loadUsers() {
  const r = await fetch('api/users');
  if (!r.ok) return location.reload();
  accounts = await r.json(); resetting = null; renderUsers();
}

function usersEvents() {
  const box = $('#users');
  box.addEventListener('submit', e => {
    e.preventDefault();
    const f = e.target;
    if (f.id === 'new-user') {
      change('users/create', {username: f.username.value, name: f.elements.name.value, role: f.role.value, password: f.password.value},
        'انضاف الحساب').then(ok => { if (ok) f.reset(); });
    } else change('users/update', {id: +f.dataset.id, password: f.password.value}, 'تغيرت كلمة السر. يغيرها صاحبها أول ما يدخل');
  });
  box.addEventListener('change', e => {
    const id = +e.target.dataset.role;
    if (id) change('users/update', {id, role: e.target.value}, 'تغير الدور');
  });
  box.addEventListener('click', e => {
    const d = e.target.dataset;
    if (d.reset) { resetting = +d.reset; accountTable(); $('#accounts form input').focus(); }
    else if ('cancel' in d) { resetting = null; accountTable(); }
    else if (d.active) {
      const u = accounts.find(a => a.id === +d.active);
      change('users/update', {id: u.id, active: !u.active}, u.active ? 'انوقف الحساب' : 'تفعل الحساب');
    }
  });
}

/* the name in the header, with "change password" and "sign out" */
function userMenu() {
  if (me.local) return;                        // no sign-in: nobody to show, sign out or manage
  $('.who').hidden = false;
  $('#me').textContent = me.name;
  $('#me').title = $('#me-role').textContent = ROLES[me.role][0];
  $('#me').onclick = e => { e.stopPropagation(); $('#me-menu').hidden = !$('#me-menu').hidden; };
  document.addEventListener('click', e => { if (!e.target.closest('#me-menu')) $('#me-menu').hidden = true; });
  $('#signout').onclick = () => send('logout', {}).then(() => location.reload());
  $('#nav-users').hidden = me.role !== 'super';
}
