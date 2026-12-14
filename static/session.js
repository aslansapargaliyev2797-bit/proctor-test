'use strict';
const SID = window.SID;
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const KIND = { violation: ['Нарушение', 'bad'], manual: ['Зафиксировано вами', 'bad'], reload: ['Обновление страницы', 'warn'], stage: ['Ход теста', ''], info: ['Информация', ''] };
const fmtNum = (x) => (Number.isInteger(x) ? String(x) : String(+(+x).toFixed(2)).replace('.', ','));

let D = null, endAt = null, gradeFilled = false, gradeDirty = false, examineeHere = false, viewer = null;

async function post(body) {
  const r = await fetch(`/admin/api/session/${SID}/action`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || ('Ошибка ' + r.status));
  return j;
}

async function load() {
  const r = await fetch(`/admin/api/session/${SID}`);
  if (r.status === 401) { location.href = '/admin/login'; return; }
  if (r.status === 404) { document.body.innerHTML = '<div class="wrap"><div class="card">Запись удалена. <a href="/admin">К списку тестов</a></div></div>'; return; }
  show(await r.json());
}
const fmtTime = (ts) => new Date(ts * 1000).toLocaleTimeString('ru-RU');

function show(d) {
  D = d;
  $('hFio').textContent = `${d.fio}${d.branch ? ' — ' + d.branch : ''}${d.position ? ', ' + d.position : ''}`;
  if (d.test) { $('back').href = '/admin/test/' + d.test.id; $('back').textContent = '← ' + d.test.name; }
  const cls = d.status === 'done' ? 'ok' : d.blocked ? 'bad' : d.paused && d.status !== 'setup' ? 'warn' : 'ok';
  let txt = d.status_text;
  if (d.blocked) txt += ' — ЗАБЛОКИРОВАН (лимит обновлений)';
  else if (d.paused && d.status !== 'setup' && d.status !== 'done') txt += ' — пауза: ' + (d.pause_name || '');
  $('hStatus').innerHTML = `<span class="dot ${examineeHere ? 'on' : ''}"></span><span class="badge ${cls}">${esc(txt)}</span>`;
  endAt = d.remaining != null ? performance.now() + d.remaining * 1000 : null;
  $('sScores').innerHTML = d.scores.map((x, i) => `<div><span class="muted">Этап ${i + 1}</span><b title="${esc(x.title)}">${x.type === 'situation' && !x.graded ? (d.status === 'done' ? 'оценить' : '—') : fmtNum(x.score)} / ${fmtNum(x.max)}</b></div>`).join('');
  $('sTotal').textContent = `${fmtNum(d.total)} / ${fmtNum(d.total_max)}`;
  $('sV').textContent = d.violations;
  $('sR').textContent = d.reload_count + (d.reload_limit ? ` из ${d.reload_limit}` : '');

  const bs = $('bStart');
  if (d.status === 'wait') { bs.textContent = `Начать этап ${d.stage_index + 1} «${d.stage_title}»`; bs.dataset.stage = d.stage_index; bs.classList.remove('hidden'); }
  else bs.classList.add('hidden');
  $('bUnblock').classList.toggle('hidden', !d.blocked);
  $('bFinish').classList.toggle('hidden', d.status === 'done');
  $('bDelete').classList.toggle('hidden', d.status !== 'done' && examineeHere);
  $('bAnnul').textContent = d.annulled ? 'Отменить аннулирование' : 'Аннулировать результат';

  // ситуационные задания
  if (!d.situation.length) {
    $('s2').innerHTML = '<p class="muted">В этом тесте нет ситуационных заданий.</p>';
    $('gradeRow').classList.add('hidden');
  } else if (!gradeDirty) {
    $('gradeRow').classList.remove('hidden');
    $('s2').innerHTML = d.situation.map((st) => `<h3 style="margin-top:6px">Этап ${st.stage + 1}. ${esc(st.title)}</h3>` + st.items.map((q, i) => `
      <div class="item"><div style="display:flex;gap:10px">${q.image ? `<a href="${esc(q.image)}" target="_blank"><img src="${esc(q.image)}" style="width:150px;border-radius:6px"></a>` : ''}
        <div><b>Задание ${i + 1}.</b> <span class="muted">${esc(q.text)}</span></div></div>` +
      st.fields.map((k) => `<div style="margin-top:6px"><b>${esc(k)}:</b> ${q.answer[k] ? esc(q.answer[k]).replace(/\n/g, '<br>') : '<span class="muted">нет ответа</span>'}</div>`).join('') +
      `<div class="row" style="margin-top:8px;align-items:center"><div style="flex:0 0 200px"><label>Балл (0–${fmtNum(q.max)})</label>
        <input type="number" min="0" max="${q.max}" step="0.5" data-gs="${st.stage}" data-gq="${esc(q.id)}" value="${q.score ?? ''}"></div></div></div>`).join('')).join('');
    document.querySelectorAll('[data-gq]').forEach((inp) => { inp.oninput = () => { gradeDirty = true; }; });
  }
  if (!gradeFilled) { $('gComment').value = d.grade_comment || ''; gradeFilled = true; }

  $('events').innerHTML = d.events.map((e) => {
    const [name, c] = KIND[e.kind] || [e.kind, ''];
    const imgs = ['cam_file', 'screen_file'].filter((k) => e[k]).map((k) => `<a href="/admin/snap/${SID}/${e[k]}" target="_blank"><img src="/admin/snap/${SID}/${e[k]}" title="${k === 'cam_file' ? 'камера' : 'экран'}"></a>`).join('');
    return `<div class="ev ${e.kind}"><span class="t">${fmtTime(e.ts)}</span> <span class="badge ${c}">${name}</span> ${esc(e.text)}
      ${e.comment ? `<div><i>${esc(e.comment)}</i></div>` : ''}${imgs ? `<div>${imgs}</div>` : ''}${e.snap_deleted ? '<div class="muted">снимок удалён</div>' : ''}</div>`;
  }).join('');
}

setInterval(() => {
  if (!D) return;
  let t = D.status === 'run' ? `Этап ${D.stage_index + 1}` : D.status === 'wait' ? 'Ожидание' : D.status === 'done' ? 'Завершён' : 'Подготовка';
  if (endAt != null && D.status === 'run') {
    const left = D.paused ? (D.remaining || 0) : Math.max(0, (endAt - performance.now()) / 1000);
    t += ` · ${String(Math.floor(left / 60)).padStart(2, '0')}:${String(Math.floor(left % 60)).padStart(2, '0')}`;
    if (!D.paused && left <= 0) { endAt = null; setTimeout(load, 800); }
  }
  $('sTimer').textContent = t + (D.paused && D.status !== 'setup' && D.status !== 'done' ? ' (пауза)' : '');
}, 300);

function msg(id, text, ok) { $(id).innerHTML = `<div class="${ok ? 'okmsg' : 'err'}">${esc(text)}</div>`; setTimeout(() => { $(id).innerHTML = ''; }, 4000); }

$('bStart').onclick = async () => { try { show(await post({ action: 'start', stage: +$('bStart').dataset.stage })); } catch (e) { msg('actMsg', e.message); } };
$('bUnblock').onclick = async () => { try { show(await post({ action: 'unblock' })); } catch (e) { msg('actMsg', e.message); } };

$('bManual').onclick = async () => {
  try {
    show(await post({ action: 'manual', comment: $('vComment').value, cam: grabFrame($('vCam')), screen: grabFrame($('vScr')) }));
    $('vComment').value = '';
    msg('actMsg', 'Нарушение записано в журнал', true);
  } catch (e) { msg('actMsg', e.message); }
};

function confirmModal(html, onYes, yesText, bad) {
  $('modalBody').innerHTML = html + `<p class="row"><button class="${bad ? 'bad' : ''}" id="mYes" style="flex:0 0 auto">${yesText}</button><button class="sec" id="mNo" style="flex:0 0 auto">Отмена</button></p>`;
  $('modal').classList.remove('hidden');
  $('mNo').onclick = () => $('modal').classList.add('hidden');
  $('mYes').onclick = () => { $('modal').classList.add('hidden'); onYes(); };
}

$('bFinish').onclick = () => confirmModal('<p>Завершить тест досрочно? Работник больше не сможет отвечать.</p><label>Причина (попадёт в журнал)</label><input type="text" id="finReason">',
  async () => { try { show(await post({ action: 'finish', comment: $('finReason') ? $('finReason').value : '' })); } catch (e) { msg('actMsg', e.message); } }, 'Завершить', true);

$('bDelete').onclick = () => confirmModal('<p>Удалить запись этого работника вместе с ответами и снимками? Это нельзя отменить.</p>',
  async () => { const j = await post({ action: 'delete' }); location.href = j.test_id ? '/admin/test/' + j.test_id : '/admin'; }, 'Удалить', true);

$('bAnnul').onclick = () => {
  if (D.annulled) {
    confirmModal('<p>Отменить аннулирование? Результат снова пойдёт в рейтинг.</p>',
      async () => { try { show(await post({ action: 'unannul' })); } catch (e) { msg('actMsg', e.message); } }, 'Отменить аннулирование');
    return;
  }
  confirmModal('<p>Аннулировать результат? В рейтинг пойдёт 0 очков за этот тест. Ответы и журнал сохранятся, решение можно отменить.</p><label>Причина (попадёт в журнал)</label><input type="text" id="annulReason">',
    async () => { try { show(await post({ action: 'annul', comment: $('annulReason') ? $('annulReason').value : '' })); } catch (e) { msg('actMsg', e.message); } }, 'Аннулировать', true);
};

$('bGrade').onclick = async () => {
  const grades = [...document.querySelectorAll('[data-gq]')].map((inp) => ({ stage: +inp.dataset.gs, qid: inp.dataset.gq, score: inp.value }));
  try {
    gradeDirty = false;
    show(await post({ action: 'grade', grades, comment: $('gComment').value }));
    msg('s2msg', 'Оценки сохранены', true);
  } catch (e) { gradeDirty = true; msg('s2msg', e.message); }
};

// ---------------------------------------------------------------- видео
function setNone(on, text) {
  for (const id of ['nCam', 'nScr']) { $(id).classList.toggle('hidden', !on); if (text) $(id).textContent = text; }
}
load().then(() => {
  window.ICE = D ? D.ice : [];
  viewer = new Viewer(SID, $('vCam'), $('vScr'), 'high', {
    onUpdate: load,
    onPresence: (sid, here) => { examineeHere = here; if (D) show(D); },
    onVideo: (sid, on) => setNone(!on, on ? null : (D && D.status === 'done' ? 'Тест завершён' : 'Нет видео')),
    onFail: () => setNone(true, 'Видео не проходит через сеть. Нужен TURN-сервер (см. инструкцию).'),
  });
});
setInterval(load, 5000);
