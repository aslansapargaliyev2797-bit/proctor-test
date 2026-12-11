'use strict';
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
let settingsLoaded = false;

async function post(url, body) {
  const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || ('Ошибка ' + r.status));
  return j;
}

function statusBadge(s) {
  let cls = '';
  if (s.status === 'done') cls = 'ok';
  else if (s.blocked) cls = 'bad';
  else if (/^stage/.test(s.status)) cls = s.paused ? 'warn' : 'ok';
  let t = s.status_name + (s.blocked ? ' — заблокирован' : s.paused && /^(stage|wait)/.test(s.status) ? ' — пауза' : '');
  return `<span class="dot ${s.online ? 'on' : ''}" title="${s.online ? 'страница проверяемого открыта' : 'страница проверяемого не открыта'}"></span><span class="badge ${cls}">${esc(t)}</span>`;
}

async function load() {
  const r = await fetch('/admin/api/sessions');
  if (r.status === 401) { location.href = '/admin/login'; return; }
  const d = await r.json();
  $('list').innerHTML = d.sessions.length ? d.sessions.map((s) => `<tr>
      <td><b>${esc(s.fio)}</b><div class="muted">${esc([s.branch, s.position].filter(Boolean).join(', '))}</div></td>
      <td class="muted">${esc(s.created)}</td>
      <td>${statusBadge(s)}</td>
      <td>${s.s1[0]} / ${s.s1[1]}</td>
      <td>${s.s2 == null ? '<span class="muted">—</span>' : s.s2 + ' / 10'}</td>
      <td>${s.s3[0]} / ${s.s3[1]}</td>
      <td><b>${s.total}</b></td>
      <td>${s.violations ? `<span class="badge bad">${s.violations}</span>` : '0'}</td>
      <td style="white-space:nowrap"><a class="btn small" href="/admin/s/${s.id}">Наблюдать</a>
        <button class="sec small" data-link="${esc(location.origin + s.link)}">Ссылка</button></td></tr>`).join('')
    : '<tr><td colspan="9" class="muted">Тестов пока нет. Создайте первый выше.</td></tr>';
  document.querySelectorAll('[data-link]').forEach((b) => {
    b.onclick = () => { navigator.clipboard.writeText(b.dataset.link).then(() => { b.textContent = 'Скопировано'; setTimeout(() => { b.textContent = 'Ссылка'; }, 1500); }); };
  });
  const q = d.questions;
  $('qinfo').innerHTML = q.error ? `<span class="err">${esc(q.error)}</span>`
    : `Сейчас: этап 1 — ${q.counts[1]} вопр., этап 2 — ${q.counts[2]} задан., этап 3 — ${q.counts[3]} вопр. ${q.custom ? '(загружен ваш файл)' : '(демо-вопросы)'}`;
  if (!settingsLoaded) {
    $('setM').value = d.settings.stage1_minutes; $('setB').value = d.settings.blitz_seconds; $('setR').value = d.settings.reload_limit;
    settingsLoaded = true;
  }
}

$('bCreate').onclick = async () => {
  $('createMsg').innerHTML = '';
  try {
    const r = await post('/admin/api/sessions', { fio: $('fio').value, branch: $('branch').value, position: $('position').value });
    $('fio').value = ''; $('position').value = '';
    location.href = `/admin/s/${r.id}`;
  } catch (e) { $('createMsg').innerHTML = `<div class="err">${esc(e.message)}</div>`; }
};

$('bUpload').onclick = async () => {
  const f = $('qfile').files[0];
  if (!f) { $('qmsg').innerHTML = '<div class="err">Выберите файл .xlsx</div>'; return; }
  const fd = new FormData(); fd.append('file', f);
  const r = await fetch('/admin/api/questions', { method: 'POST', body: fd });
  const j = await r.json().catch(() => ({}));
  $('qmsg').innerHTML = r.ok ? `<div class="okmsg">Загружено: ${j.counts[1]} / ${j.counts[2]} / ${j.counts[3]}</div>` : `<div class="err">${esc(j.error)}</div>`;
  load();
};
$('bReset').onclick = async () => { await post('/admin/api/questions/reset', {}); $('qmsg').innerHTML = '<div class="okmsg">Демо-вопросы восстановлены</div>'; load(); };

$('bSet').onclick = async () => {
  try {
    await post('/admin/api/settings', { stage1_minutes: $('setM').value, blitz_seconds: $('setB').value, reload_limit: $('setR').value });
    $('setMsg').innerHTML = '<div class="okmsg">Сохранено</div>';
  } catch (e) { $('setMsg').innerHTML = `<div class="err">${esc(e.message)}</div>`; }
};

load();
setInterval(load, 4000);
