'use strict';
const TID = window.TID;
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const KIND = { violation: ['Нарушение', 'bad'], manual: ['Зафиксировано', 'bad'], reload: ['Обновление', 'warn'] };
const fmtNum = (x) => (Number.isInteger(x) ? String(x) : String(+(+x).toFixed(2)).replace('.', ','));

let D = null, loading = false, reloadAgain = false;
const tiles = {};   // sid -> { el, viewer, endAt, paused, remaining }

async function post(body) {
  const r = await fetch(`/admin/api/test/${TID}/action`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || ('Ошибка ' + r.status));
  return j;
}
const fmtTime = (ts) => new Date(ts * 1000).toLocaleTimeString('ru-RU');
const mmss = (s) => `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(Math.floor(s % 60)).padStart(2, '0')}`;
function msg(id, text, ok) { $(id).innerHTML = `<div class="${ok ? 'okmsg' : 'err'}">${esc(text)}</div>`; setTimeout(() => { $(id).innerHTML = ''; }, 5000); }
function modal(html) { $('modalBody').innerHTML = html; $('modal').classList.remove('hidden'); }
function closeModal() { $('modal').classList.add('hidden'); }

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
  const cls = s.status === 'done' ? (s.ungraded ? 'warn' : 'ok') : s.blocked ? 'bad' : s.paused && s.status !== 'setup' ? 'warn' : s.status === 'run' ? 'ok' : '';
  let t = s.status_text;
  if (s.blocked) t += ' — заблокирован';
  else if (s.paused && s.status !== 'setup' && s.status !== 'done') t += ' — пауза';
  if (s.status === 'done' && s.ungraded) t += ', нужна оценка';
  return `<span class="badge ${cls}">${esc(t)}</span>`;
}

function progress(s) {
  if (s.status === 'run') {
    if (s.stage_type === 'blitz') return `${esc(s.stage_title)}: вопрос ${s.item_index + 1} из ${s.items_in_stage}`;
    if (s.stage_type === 'situation') return `${esc(s.stage_title)}: заданий с ответом ${s.answered} из ${s.items_in_stage}`;
    return `${esc(s.stage_title)}: отвечено ${s.answered} из ${s.items_in_stage}`;
  }
  if (s.status === 'done') return `Итого ${fmtNum(s.total)} из ${fmtNum(s.total_max)}`;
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
  $('bSnaps').textContent = `Удалить снимки нарушений (${D.snaps})`;
  $('bSnaps').disabled = !D.snaps;

  $('startBtns').innerHTML = t.stages.map((st, i) => `<button data-stage="${i}" ${D.ready[i] ? '' : 'disabled class="sec"'}>
    Начать этап ${i + 1} «${esc(st.title)}» для всех готовых (${D.ready[i]})</button>`).join('');
  document.querySelectorAll('#startBtns button').forEach((b) => {
    b.onclick = async () => {
      try { const j = await post({ action: 'start_all', stage: +b.dataset.stage }); msg('startMsg', `Этап начат у ${j.started} чел.`, true); load(); }
      catch (e) { msg('startMsg', e.message); }
    };
  });
  const run = t.stages.map((st, i) => (D.running[i] ? `этап ${i + 1} — ${D.running[i]} чел.` : '')).filter(Boolean);
  const setup = D.sessions.filter((s) => s.status === 'setup').length;
  $('running').textContent = [run.length ? 'Сейчас идёт: ' + run.join(', ') : '', setup ? `Включают камеру и экран: ${setup}` : ''].filter(Boolean).join('. ');

  // плитки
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
      const none = el.querySelector('.none');
      tl = tiles[s.id] = { el };
      tl.viewer = new Viewer(s.id, el.querySelector('.cam'), el.querySelector('.scr'), 'low', {
        onUpdate: soon, onPresence: soon,
        onVideo: (sid, on) => none.classList.toggle('hidden', on),
        onFail: () => { none.textContent = 'Видео не проходит через сеть'; none.classList.remove('hidden'); },
      });
      el.querySelector('.tv').onclick = () => window.open(`/admin/s/${s.id}`, '_blank');
    }
    tl.endAt = s.remaining != null && !s.paused ? performance.now() + s.remaining * 1000 : null;
    tl.paused = s.paused; tl.remaining = s.remaining;
    const alarm = s.blocked || (s.paused && s.status !== 'setup') || (s.last_violation && s.last_violation > recent);
    tl.el.classList.toggle('alarm', !!alarm);
    const canStart = s.status === 'wait';
    tl.el.querySelector('.tb').innerHTML = `<div style="display:flex;justify-content:space-between;gap:6px">
        <b>${esc(s.fio)}</b><span>${s.violations ? `<span class="badge bad">${s.violations}</span>` : ''}</span></div>
      <div class="muted">${esc(s.branch)}${s.position ? ', ' + esc(s.position) : ''}</div>
      <div style="margin-top:4px"><span class="dot ${s.online ? 'on' : ''}"></span>${statusBadge(s)}
        ${s.paused && s.pause_name && s.status !== 'setup' ? `<div class="muted">${esc(s.pause_name)}</div>` : ''}</div>
      <div style="margin-top:4px;display:flex;justify-content:space-between;align-items:center;gap:6px">
        <span>${progress(s)} <b class="ttimer"></b></span>
        <span>${canStart ? `<button class="small" data-one="${s.stage_index}">Начать этап ${s.stage_index + 1}</button>` : ''}
          ${s.blocked ? '<button class="small bad" data-unblock="1">Разрешить</button>' : ''}</span></div>`;
    const b1 = tl.el.querySelector('[data-one]');
    if (b1) b1.onclick = () => sessAction(s.id, { action: 'start', stage: +b1.dataset.one });
    const b2 = tl.el.querySelector('[data-unblock]');
    if (b2) b2.onclick = () => sessAction(s.id, { action: 'unblock' });
  }

  // таблица результатов
  $('lhead').innerHTML = `<tr><th>ФИО / филиал, должность</th><th>Статус</th>${t.stages.map((st, i) => `<th title="${esc(st.title)}">Этап ${i + 1}<br><span style="text-transform:none;font-weight:400">из ${fmtNum(st.max)}</span></th>`).join('')}<th>Итого</th><th>Нар.</th><th></th></tr>`;
  $('list').innerHTML = D.sessions.length ? D.sessions.slice().reverse().map((s) => `<tr>
      <td><b>${esc(s.fio)}</b><div class="muted">${esc(s.branch)}, ${esc(s.position)} · ${esc(s.created)}</div></td>
      <td>${statusBadge(s)}</td>
      ${s.scores.map((x) => `<td>${x.type === 'situation' && !x.graded && s.status === 'done' ? '<span class="badge warn">оценить</span>' : fmtNum(x.score)}</td>`).join('')}
      <td><b>${fmtNum(s.total)}</b></td>
      <td>${s.violations ? `<span class="badge bad">${s.violations}</span>` : '0'}</td>
      <td><a class="btn sec small" href="/admin/s/${s.id}" target="_blank">${s.status === 'done' && s.ungraded ? 'Оценить' : 'Подробно'}</a></td></tr>`).join('')
    : `<tr><td colspan="${t.stages.length + 5}" class="muted">Пока никого</td></tr>`;

  $('feed').innerHTML = D.feed.length ? D.feed.map((e) => {
    const [name, c] = KIND[e.kind] || [e.kind, ''];
    const imgs = ['cam_file', 'screen_file'].filter((k) => e[k]).map((k) => `<a href="/admin/snap/${e.session_id}/${e[k]}" target="_blank"><img src="/admin/snap/${e.session_id}/${e[k]}"></a>`).join('');
    return `<div class="ev ${e.kind}"><span class="t">${fmtTime(e.ts)}</span> <span class="badge ${c}">${name}</span>
      <a href="/admin/s/${e.session_id}" target="_blank"><b>${esc(e.fio)}</b></a>: ${esc(e.text)}
      ${e.comment ? `<div><i>${esc(e.comment)}</i></div>` : ''}${imgs ? `<div>${imgs}</div>` : ''}${e.snap_deleted ? '<div class="muted">снимок удалён</div>' : ''}</div>`;
  }).join('') : '<div class="muted">Нарушений нет</div>';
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

$('bCopy').onclick = () => navigator.clipboard.writeText($('link').textContent).then(() => msg('startMsg', 'Ссылка скопирована', true));
$('bOpen').onclick = async () => { await post({ action: D.test.is_open ? 'close' : 'open' }); load(); };

$('bProto').onclick = () => {
  const unfinished = D.sessions.filter((s) => s.status !== 'done');
  const ungraded = D.sessions.filter((s) => s.ungraded);
  const dl = () => { closeModal(); location.href = `/admin/test/${TID}/protocol.docx`; };
  if (!unfinished.length && !ungraded.length) { dl(); return; }
  modal(`<h2>Сформировать протокол?</h2>
    ${ungraded.length ? `<p>Не выставлена оценка за ситуационные задания: <b>${ungraded.map((s) => esc(s.fio)).join(', ')}</b>. В протоколе у них будет «не оценено».</p>` : ''}
    ${unfinished.length ? `<p>Ещё не завершили тест: <b>${unfinished.map((s) => esc(s.fio)).join(', ')}</b>. В протоколе будет отметка «не завершил(а)».</p>` : ''}
    <p class="row"><button id="mYes" style="flex:0 0 auto">Сформировать всё равно</button><button class="sec" id="mNo" style="flex:0 0 auto">Отмена</button></p>`);
  $('mNo').onclick = closeModal;
  $('mYes').onclick = dl;
};

$('bPreview').onclick = async () => {
  const r = await fetch(`/admin/api/test/${TID}/preview`, { method: 'POST' });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { msg('startMsg', j.error || 'Ошибка'); return; }
  window.open(j.url, '_blank');
};

$('bSnaps').onclick = async () => {
  const sz = await (await fetch(`/admin/api/test/${TID}/snaps-size`)).json();
  modal(`<h2>Удалить снимки нарушений?</h2>
    <p>Будет удалено файлов: <b>${sz.files}</b> (${fmtNum(sz.mb)} МБ) по всем участникам этого теста.
    Записи о нарушениях в журнале и результаты останутся, у них появится пометка «снимок удалён». Вернуть снимки будет нельзя.</p>
    <label>Чтобы подтвердить, впишите слово УДАЛИТЬ</label><input type="text" id="snapConfirm" autocomplete="off">
    <div id="snapErr"></div>
    <p class="row"><button class="bad" id="mYes" style="flex:0 0 auto">Удалить снимки</button><button class="sec" id="mNo" style="flex:0 0 auto">Отмена</button></p>`);
  $('mNo').onclick = closeModal;
  $('mYes').onclick = async () => {
    try { const j = await post({ action: 'delete_snaps', confirm: $('snapConfirm').value }); closeModal(); msg('protoMsg', `Удалено снимков: ${j.deleted}`, true); load(); }
    catch (e) { $('snapErr').innerHTML = `<div class="err">${esc(e.message)}</div>`; }
  };
};

load();
setInterval(() => { if ($('modal').classList.contains('hidden')) load(); }, 4000);
