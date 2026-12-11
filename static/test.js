'use strict';
const TID = window.TID;
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const STAGES = { 1: 'Классический тест', 2: 'Ситуационный тест', 3: 'Блиц' };
const KIND = { violation: ['Нарушение', 'bad'], manual: ['Зафиксировано', 'bad'], reload: ['Обновление', 'warn'] };

let D = null, settingsFilled = false, loading = false, reloadAgain = false;
const tiles = {};   // sid -> { el, viewer, endAt }

async function post(body, isForm) {
  const r = await fetch(`/admin/api/test/${TID}/action`, isForm ? { method: 'POST', body } :
    { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || ('Ошибка ' + r.status));
  return j;
}

const fmtTime = (ts) => new Date(ts * 1000).toLocaleTimeString('ru-RU');
const mmss = (s) => `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(Math.floor(s % 60)).padStart(2, '0')}`;

async function load() {
  if (loading) { reloadAgain = true; return; }
  loading = true;
  try {
    const r = await fetch(`/admin/api/test/${TID}`);
    if (r.status === 401) { location.href = '/admin/login'; return; }
    if (r.status === 404) { location.href = '/admin'; return; }
    D = await r.json();
    window.ICE = D.ice;
    render();
  } finally {
    loading = false;
    if (reloadAgain) { reloadAgain = false; setTimeout(load, 200); }
  }
}
let debounce = null;
const soon = () => { clearTimeout(debounce); debounce = setTimeout(load, 300); };

function statusBadge(s) {
  let cls = s.status === 'done' ? 'ok' : s.blocked ? 'bad' : s.paused && /^(stage|wait)/.test(s.status) ? 'warn' : /^stage/.test(s.status) ? 'ok' : '';
  let t = s.status_name;
  if (s.blocked) t += ' — заблокирован';
  else if (s.paused && /^(stage|wait)/.test(s.status)) t += ' — пауза';
  return `<span class="badge ${cls}">${esc(t)}</span>`;
}

function progress(s) {
  if (s.status === 'stage1') return `Этап 1: отвечено ${s.answered[1] || 0} из ${s.s1[1]}`;
  if (s.status === 'stage2') return 'Этап 2: пишет ответы';
  if (s.status === 'stage3') return `Блиц: вопрос ${s.blitz_index + 1} из ${s.s3[1]}`;
  if (s.status === 'done') return `Итого ${s.total}`;
  return '';
}

function render() {
  const t = D.test;
  document.title = t.name + ' — проверяющий';
  $('hName').textContent = t.name;
  $('xls').href = `/admin/export.xlsx?test=${t.id}`;
  $('link').textContent = (D.base || location.origin) + t.link;
  $('sOpen').innerHTML = t.is_open ? '<span class="badge ok">открыта</span>' : '<span class="badge">закрыта</span>';
  $('bOpen').textContent = t.is_open ? 'Закрыть регистрацию' : 'Открыть регистрацию';
  $('sTotal').textContent = D.sessions.length;
  $('sOnline').textContent = D.sessions.filter((s) => s.online).length;
  $('sDone').textContent = D.sessions.filter((s) => s.status === 'done').length;

  $('startBtns').innerHTML = [1, 2, 3].map((n) => `<button data-stage="${n}" ${D.ready[n] ? '' : 'disabled class="sec"'}>
    Начать этап ${n} «${STAGES[n]}» для всех готовых (${D.ready[n]})</button>`).join('');
  document.querySelectorAll('#startBtns button').forEach((b) => {
    b.onclick = async () => {
      try { const j = await post({ action: 'start_all', stage: +b.dataset.stage }); msg('startMsg', `Этап начат у ${j.started} чел.`, true); load(); }
      catch (e) { msg('startMsg', e.message); }
    };
  });
  const run = [1, 2, 3].filter((n) => D.running[n]).map((n) => `этап ${n} — ${D.running[n]} чел.`);
  const setup = D.sessions.filter((s) => s.status === 'setup').length;
  $('running').textContent = (run.length ? 'Сейчас идёт: ' + run.join(', ') + ' ' : '') + (setup ? `Включают камеру и экран: ${setup}.` : '');

  // плитки активных участников
  const active = D.sessions.filter((s) => s.status !== 'done');
  $('activeCount').textContent = active.length ? `(${active.length})` : '';
  $('noActive').classList.toggle('hidden', active.length > 0);
  const keep = new Set(active.map((s) => s.id));
  for (const sid of Object.keys(tiles)) {
    if (!keep.has(+sid)) { tiles[sid].viewer.close(); tiles[sid].el.remove(); delete tiles[sid]; }
  }
  const recent = D.now - 30;
  for (const s of active) {
    let tl = tiles[s.id];
    if (!tl) {
      const el = document.createElement('div');
      el.className = 'tile';
      el.innerHTML = `<div class="tv"><video class="scr" autoplay muted playsinline></video><video class="cam" autoplay muted playsinline></video>
        <div class="none">Нет видео</div></div><div class="tb"></div>`;
      $('tiles').appendChild(el);
      const scr = el.querySelector('.scr'), cam = el.querySelector('.cam'), none = el.querySelector('.none');
      tl = tiles[s.id] = { el };
      tl.viewer = new Viewer(s.id, cam, scr, 'low', {
        onUpdate: soon, onPresence: soon,
        onVideo: (sid, on) => none.classList.toggle('hidden', on),
        onFail: () => { none.textContent = 'Видео не проходит через сеть'; none.classList.remove('hidden'); },
      });
      el.querySelector('.tv').onclick = () => window.open(`/admin/s/${s.id}`, '_blank');
    }
    tl.endAt = s.remaining != null && !s.paused ? performance.now() + s.remaining * 1000 : null;
    tl.paused = s.paused; tl.remaining = s.remaining; tl.status = s.status;
    const alarm = s.blocked || (s.paused && /^(stage|wait)/.test(s.status)) || (s.last_violation && s.last_violation > recent);
    tl.el.classList.toggle('alarm', !!alarm);
    const m = /^wait(\d)$/.exec(s.status);
    tl.el.querySelector('.tb').innerHTML = `<div style="display:flex;justify-content:space-between;gap:6px">
        <b>${esc(s.fio)}</b><span>${s.violations ? `<span class="badge bad">${s.violations}</span>` : ''}</span></div>
      <div class="muted">${esc(s.branch)}${s.position ? ', ' + esc(s.position) : ''}</div>
      <div style="margin-top:4px"><span class="dot ${s.online ? 'on' : ''}"></span>${statusBadge(s)}
        ${s.paused && s.pause_name && /^(stage|wait)/.test(s.status) ? `<div class="muted">${esc(s.pause_name)}</div>` : ''}</div>
      <div style="margin-top:4px;display:flex;justify-content:space-between;align-items:center;gap:6px">
        <span>${esc(progress(s))} <b class="ttimer"></b></span>
        <span>${m ? `<button class="small" data-one="${m[1]}">Начать этап ${m[1]}</button>` : ''}
          ${s.blocked ? '<button class="small bad" data-unblock="1">Разрешить</button>' : ''}</span></div>`;
    const b1 = tl.el.querySelector('[data-one]');
    if (b1) b1.onclick = () => sessAction(s.id, { action: 'start', stage: +b1.dataset.one });
    const b2 = tl.el.querySelector('[data-unblock]');
    if (b2) b2.onclick = () => sessAction(s.id, { action: 'unblock' });
  }

  // таблица всех участников
  $('list').innerHTML = D.sessions.length ? D.sessions.slice().reverse().map((s) => `<tr>
      <td><b>${esc(s.fio)}</b><div class="muted">${esc(s.branch)}, ${esc(s.position)} · ${esc(s.created)}</div></td>
      <td>${statusBadge(s)}</td><td>${s.s1[0]}/${s.s1[1]}</td><td>${s.s2 == null ? '<span class="muted">—</span>' : s.s2}</td>
      <td>${s.s3[0]}/${s.s3[1]}</td><td><b>${s.total}</b></td>
      <td>${s.violations ? `<span class="badge bad">${s.violations}</span>` : '0'}</td>
      <td><a class="btn sec small" href="/admin/s/${s.id}" target="_blank">Подробно</a></td></tr>`).join('')
    : '<tr><td colspan="8" class="muted">Пока никого</td></tr>';

  $('feed').innerHTML = D.feed.length ? D.feed.map((e) => {
    const [name, c] = KIND[e.kind] || [e.kind, ''];
    const imgs = ['cam_file', 'screen_file'].filter((k) => e[k]).map((k) => `<a href="/admin/snap/${e.session_id}/${e[k]}" target="_blank"><img src="/admin/snap/${e.session_id}/${e[k]}"></a>`).join('');
    return `<div class="ev ${e.kind}"><span class="t">${fmtTime(e.ts)}</span> <span class="badge ${c}">${name}</span>
      <a href="/admin/s/${e.session_id}" target="_blank"><b>${esc(e.fio)}</b></a>: ${esc(e.text)}
      ${e.comment ? `<div><i>${esc(e.comment)}</i></div>` : ''}${imgs ? `<div>${imgs}</div>` : ''}</div>`;
  }).join('') : '<div class="muted">Нарушений нет</div>';

  if (!settingsFilled) {
    $('setName').value = t.name; $('setM').value = t.stage1_minutes; $('setB').value = t.blitz_seconds; $('setR').value = t.reload_limit;
    settingsFilled = true;
  }
  $('qinfo').textContent = `Вопросов: этап 1 — ${t.counts[1]}, этап 2 — ${t.counts[2]}, этап 3 — ${t.counts[3]}.`;
  $('qdl').href = `/admin/test/${t.id}/questions.xlsx`;
  $('bDel').classList.toggle('hidden', D.sessions.length > 0);
}

setInterval(() => {
  for (const tl of Object.values(tiles)) {
    const el = tl.el.querySelector('.ttimer');
    if (!el) continue;
    let left = null;
    if (tl.endAt != null) left = Math.max(0, (tl.endAt - performance.now()) / 1000);
    else if (tl.paused && tl.remaining != null) left = tl.remaining;
    el.textContent = left == null ? '' : '· ' + mmss(left);
  }
}, 500);

async function sessAction(sid, body) {
  const r = await fetch(`/admin/api/session/${sid}/action`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  if (!r.ok) { const j = await r.json().catch(() => ({})); msg('startMsg', j.error || 'Ошибка'); }
  load();
}

function msg(id, text, ok) { $(id).innerHTML = `<div class="${ok ? 'okmsg' : 'err'}">${esc(text)}</div>`; setTimeout(() => { $(id).innerHTML = ''; }, 4000); }

$('bCopy').onclick = () => navigator.clipboard.writeText($('link').textContent).then(() => msg('startMsg', 'Ссылка скопирована', true));
$('bOpen').onclick = async () => { await post({ action: D.test.is_open ? 'close' : 'open' }); load(); };
$('bSet').onclick = async () => {
  try {
    await post({ action: 'settings', name: $('setName').value, stage1_minutes: $('setM').value, blitz_seconds: $('setB').value, reload_limit: $('setR').value });
    msg('setMsg', 'Сохранено', true); settingsFilled = false; load();
  } catch (e) { msg('setMsg', e.message); }
};
$('bQ').onclick = async () => {
  const f = $('qfile').files[0];
  if (!f) { msg('qmsg', 'Выберите файл .xlsx'); return; }
  const fd = new FormData(); fd.append('action', 'questions'); fd.append('file', f);
  try { const j = await post(fd, true); msg('qmsg', `Вопросы заменены: ${j.counts[1]} / ${j.counts[2]} / ${j.counts[3]}`, true); load(); }
  catch (e) { msg('qmsg', e.message); }
};
$('bDel').onclick = async () => {
  if (!confirm('Удалить тест?')) return;
  try { await post({ action: 'delete' }); location.href = '/admin'; } catch (e) { msg('qmsg', e.message); }
};

load();
setInterval(load, 4000);
