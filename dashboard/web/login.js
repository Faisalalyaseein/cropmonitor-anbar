'use strict';
/* The door: sign in, or change a password (required after a super admin set it). */

const $ = s => document.querySelector(s);

async function send(path, body) {
  const r = await fetch('api/' + path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  const answer = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(answer.error || 'ما نجح الطلب');
  return answer;
}
const fail = err => { $('#error').textContent = err.message; $('#error').hidden = false; };
const enter = () => location.replace('./');

async function start() {
  const {user, setup} = await (await fetch('api/me')).json();
  const wanted = location.hash === '#password';
  $('#setup').hidden = !setup;
  $('#signin').hidden = setup || !!user;
  $('#change').hidden = !user;
  if (user) {
    $('#why').textContent = user.must_change ? `${user.name}، غير كلمة السر المؤقتة قبل ما تكمل.` : `تغيير كلمة سر ${user.name}`;
    $('#back').hidden = user.must_change;
    if (!user.must_change && !wanted) enter();
  }
}

$('#signin').addEventListener('submit', e => {
  e.preventDefault(); $('#error').hidden = true;
  const f = e.target;
  send('login', {username: f.username.value, password: f.password.value})
    .then(({user}) => { f.reset(); if (user.must_change) start(); else enter(); }).catch(fail);
});
$('#change').addEventListener('submit', e => {
  e.preventDefault(); $('#error').hidden = true;
  const f = e.target;
  if (f.elements.new.value !== f.again.value) return fail(new Error('الكلمتين الجديدتين مو متطابقتين'));
  send('password', {old: f.old.value, new: f.elements.new.value}).then(enter).catch(fail);
});
$('#leave').addEventListener('click', () => send('logout', {}).then(() => location.replace('./')).catch(fail));

start().catch(fail);
