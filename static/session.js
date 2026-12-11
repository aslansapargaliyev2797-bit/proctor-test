'use strict';
const SID = window.SID;
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const STAGES = { 1: 'Классический тест', 2: 'Ситуационный тест', 3: 'Блиц' };
const KIND = { violation: ['Нарушение', 'bad'], manual: ['Зафиксировано вами', 'bad'], reload: ['Обновление страницы', 'warn'], stage: ['Ход теста', ''], info: ['Информация', ''] };

let D = null, endAt = null, s2Filled = false, examineeHere = false;

async function post(body) {
  const r = await fetch(`/admin/api/session/${SID}/action`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || ('Ошибка ' + r.status));
  return j;
}

async function load() {
  const r = await fetch(`/admin/api/session/${SID}`);
  if (r.status === 401) { location.href = '/admin/login'; return; }
  if (r.status === 404) { document.body.innerHTML = '<div class="wrap"><div class="card">Тест удалён. <a href="/admin">К списку</a></div></div>'; return; }
  show(await r.json());
}

function fmtTime(ts) { return new Date(ts * 1000).toLocaleTimeString('ru-RU'); }

function show(d) {
  D = d;
  $('hFio').textContent = `${d.fio}${d.branch ? ' — ' + d.branch : ''}${d.position ? ', ' + d.position : ''}`;
  let cls = d.status === 'done' ? 'ok' : d.blocked ? 'bad' : d.paused && /^(stage|wait)/.test(d.status) ? 'warn' : 'ok';
  let txt = d.status_name;
  if (d.blocked) txt += ' — ЗАБЛОКИРОВАН (лимит обновлений)';
  else if (d.paused && /^(stage|wait)/.test(d.status)) txt += ' — пауза: ' + (d.pause_name || '');
  $('hStatus').innerHTML = `<span class="dot ${examineeHere ? 'on' : ''}"></span><span class="badge ${cls}">${esc(txt)}</span>`;
  if (d.test) { $('back').href = '/admin/test/' + d.test.id; $('back').textContent = '← ' + d.test.name; }
  endAt = d.remaining_now != null ? performance.now() + d.remaining_now * 1000 : null;
  $('sS1').textContent = `${d.s1[0]} / ${d.s1[1]}` + (d.status === 'stage1' ? ` (отвечено ${d.answered[1]})` : '');
  $('sS2').textContent = d.stage2_score == null ? '—' : `${d.stage2_score} / 10`;
  $('sS3').textContent = `${d.s3[0]} / ${d.s3[1]}` + (d.status === 'stage3' ? ` (вопрос ${d.blitz_index + 1})` : '');
  $('sV').textContent = d.violations;
  $('sR').textContent = d.reload_count + (d.reload_limit ? ` из ${d.reload_limit}` : '');

  const m = /^wait(\d)$/.exec(d.status);
  const bs = $('bStart');
  if (m) { bs.textContent = `Начать этап ${m[1]} «${STAGES[m[1]]}»`; bs.dataset.stage = m[1]; bs.classList.remove('hidden'); }
  else bs.classList.add('hidden');
  $('bUnblock').classList.toggle('hidden', !d.blocked);
  $('bFinish').classList.toggle('hidden', d.status === 'done');
  $('bDelete').classList.toggle('hidden', d.status !== 'done' && examineeHere);

  $('s2').innerHTML = d.stage2.map((q, i) => `<div style="margin-bottom:14px"><h3>Задание ${i + 1}</h3>
      <div style="display:flex;gap:10px">${q.image ? `<a href="${esc(q.image)}" target="_blank"><img src="${esc(q.image)}" style="width:140px;border-radius:6px"></a>` : ''}
      <div class="muted">${esc(q.text)}</div></div>` +
    ['Нарушения', 'Действия', 'Организация работ'].map((k) => `<div style="margin-top:6px"><b>${k}:</b> ${q.answer[k] ? esc(q.answer[k]).replace(/\n/g, '<br>') : '<span class="muted">нет ответа</span>'}</div>`).join('') +
    '</div>').join('');
  if (!s2Filled) { $('s2score').value = d.stage2_score ?? ''; $('s2comment').value = d.stage2_comment || ''; s2Filled = true; }

  $('events').innerHTML = d.events.map((e) => {
    const [name, c] = KIND[e.kind] || [e.kind, ''];
    const imgs = ['cam_file', 'screen_file'].filter((k) => e[k]).map((k) => `<a href="/admin/snap/${SID}/${e[k]}" target="_blank"><img src="/admin/snap/${SID}/${e[k]}" title="${k === 'cam_file' ? 'камера' : 'экран'}"></a>`).join('');
    return `<div class="ev ${e.kind}"><span class="t">${fmtTime(e.ts)}</span> <span class="badge ${c}">${name}</span> ${esc(e.text)}
      ${e.comment ? `<div><i>${esc(e.comment)}</i></div>` : ''}${imgs ? `<div>${imgs}</div>` : ''}</div>`;
  }).join('');
}

setInterval(() => {
  if (!D) return;
  const el = $('sTimer');
  const st = D.status;
  let t = /^stage(\d)$/.test(st) ? `Этап ${st.slice(5)}` : /^wait/.test(st) ? 'Ожидание' : st === 'done' ? 'Завершён' : 'Подготовка';
  if (endAt != null) {
    const left = D.paused ? (D.remaining_now || 0) : Math.max(0, (endAt - performance.now()) / 1000);
    t += ` · ${String(Math.floor(left / 60)).padStart(2, '0')}:${String(Math.floor(left % 60)).padStart(2, '0')}`;
    if (!D.paused && left <= 0) { endAt = null; setTimeout(load, 800); }
  }
  el.textContent = t + (D.paused && /^(stage|wait)/.test(st) ? ' (пауза)' : '');
}, 300);

// ---------------------------------------------------------------- кнопки
function msg(text, ok) { $('actMsg').innerHTML = `<div class="${ok ? 'okmsg' : 'err'}">${esc(text)}</div>`; setTimeout(() => { $('actMsg').innerHTML = ''; }, 4000); }

$('bStart').onclick = async () => { try { show(await post({ action: 'start', stage: +$('bStart').dataset.stage })); } catch (e) { msg(e.message); } };
$('bUnblock').onclick = async () => { try { show(await post({ action: 'unblock' })); } catch (e) { msg(e.message); } };

$('bManual').onclick = async () => {
  try {
    show(await post({ action: 'manual', comment: $('vComment').value, cam: grabFrame($('vCam')), screen: grabFrame($('vScr')) }));
    $('vComment').value = '';
    msg('Нарушение записано в журнал', true);
  } catch (e) { msg(e.message); }
};

$('bFinish').onclick = () => {
  $('modalBody').innerHTML = `<p>Завершить тест досрочно? Проверяемый больше не сможет отвечать.</p>
    <label>Причина (попадёт в журнал)</label><input type="text" id="finReason"><p class="row"><button class="bad" id="mYes">Завершить</button><button class="sec" id="mNo">Отмена</button></p>`;
  $('modal').classList.remove('hidden');
  $('mNo').onclick = () => $('modal').classList.add('hidden');
  $('mYes').onclick = async () => { $('modal').classList.add('hidden'); try { show(await post({ action: 'finish', comment: $('finReason').value })); } catch (e) { msg(e.message); } };
};

$('bDelete').onclick = () => {
  $('modalBody').innerHTML = `<p>Удалить запись этого работника вместе с ответами и снимками? Это нельзя отменить.</p><p class="row"><button class="bad" id="mYes">Удалить</button><button class="sec" id="mNo">Отмена</button></p>`;
  $('modal').classList.remove('hidden');
  $('mNo').onclick = () => $('modal').classList.add('hidden');
  $('mYes').onclick = async () => { const j = await post({ action: 'delete' }); location.href = j.test_id ? '/admin/test/' + j.test_id : '/admin'; };
};

$('bS2').onclick = async () => {
  try { show(await post({ action: 'stage2', score: $('s2score').value, comment: $('s2comment').value })); $('s2msg').innerHTML = '<div class="okmsg">Оценка сохранена</div>'; }
  catch (e) { $('s2msg').innerHTML = `<div class="err">${esc(e.message)}</div>`; }
};

// ---------------------------------------------------------------- видео
let viewer = null;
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
