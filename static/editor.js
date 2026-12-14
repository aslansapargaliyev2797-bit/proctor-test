'use strict';
const TID = window.TID;
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const TYPES = { choice: 'Тест с вариантами', situation: 'Ситуационные задания', blitz: 'Блиц' };
const DEFAULT_FIELDS = ['Выявленные нарушения', 'Необходимые действия', 'Безопасная организация работ'];
const uid = (p) => p + Math.random().toString(16).slice(2, 10);

let T = null;          // { id, name, status, participants }
let C = null;          // конфигурация теста
let dirty = false;
let errors = [];       // [{stage, item, text}]

// ---------------------------------------------------------------- загрузка и сохранение
async function load() {
  const r = await fetch(`/admin/api/test/${TID}/config`);
  if (r.status === 401) { location.href = '/admin/login'; return; }
  const d = await r.json();
  T = { id: d.id, name: d.name, status: d.status, participants: d.participants };
  C = d.config;
  $('tName').value = d.name;
  $('reloadLimit').value = C.reload_limit ?? 2;
  $('coef').value = C.rating_coef ?? 1;
  $('shuffle').checked = C.shuffle !== false;
  setDirty(false);
  renderHead();
  render();
}

function renderHead() {
  const pub = T.status === 'published';
  $('hState').innerHTML = pub ? '<span class="badge ok">тест создан</span>' : '<span class="badge warn">черновик</span>';
  $('bDraft').classList.toggle('hidden', pub);
  $('bPublish').textContent = pub ? 'Сохранить изменения' : 'Создать тест';
  $('toTest').classList.toggle('hidden', !pub);
  $('toTest').href = `/admin/test/${TID}`;
  $('xlsOut').href = `/admin/test/${TID}/questions.xlsx`;
  $('pubNote').classList.toggle('hidden', !pub);
  $('pubNote').innerHTML = pub ? `<b>Тест уже создан${T.participants ? `, участников: ${T.participants}` : ''}.</b>
    Изменения действуют для работников, которые зарегистрируются после сохранения. Кто уже проходит или прошёл тест — остаётся со своей версией.` : '';
}

function setDirty(v) {
  dirty = v;
  $('dirty').classList.toggle('hidden', !v);
  if (v) $('saved').classList.add('hidden');
}
window.addEventListener('beforeunload', (e) => { if (dirty) { e.preventDefault(); e.returnValue = ''; } });

async function save(mode) {
  $('topErr').innerHTML = '';
  C.reload_limit = +$('reloadLimit').value || 0;
  C.rating_coef = $('coef').value === '' ? 1 : +$('coef').value;
  C.shuffle = $('shuffle').checked;
  const r = await fetch(`/admin/api/test/${TID}/config`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name: $('tName').value, config: C, mode }),
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) {
    errors = j.errors || [];
    $('topErr').innerHTML = `<div class="err">${esc(j.error || 'Ошибка ' + r.status)}${errors.length ? ` (${errors.length})` : ''}</div>`;
    render();
    const first = document.querySelector('.has-err');
    if (first) first.scrollIntoView({ behavior: 'smooth', block: 'center' });
    return false;
  }
  errors = [];
  const wasDraft = T.status !== 'published';
  T.status = j.status;
  C = j.config;
  setDirty(false);
  renderHead();
  render();
  if (wasDraft && j.status === 'published') { location.href = `/admin/test/${TID}`; return true; }
  $('saved').textContent = 'Сохранено'; $('saved').classList.remove('hidden');
  return true;
}

$('bDraft').onclick = () => save('draft');
$('bPublish').onclick = () => save('publish');
$('tName').oninput = () => setDirty(true);
$('reloadLimit').oninput = () => setDirty(true);
$('coef').oninput = () => setDirty(true);
$('shuffle').onchange = () => setDirty(true);

$('bPreview').onclick = async () => {
  if (dirty && !(await save(T.status === 'published' ? 'publish' : 'draft'))) return;
  const r = await fetch(`/admin/api/test/${TID}/preview`, { method: 'POST' });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { $('topErr').innerHTML = `<div class="err">${esc(j.error)}</div>`; return; }
  window.open(j.url, '_blank');
};

$('xlsIn').onchange = async () => {
  const f = $('xlsIn').files[0];
  $('xlsIn').value = '';
  if (!f) return;
  const fd = new FormData(); fd.append('file', f);
  const r = await fetch('/admin/api/import-excel', { method: 'POST', body: fd });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { $('topErr').innerHTML = `<div class="err">${esc(j.error)}</div>`; return; }
  const n = j.config.stages.length;
  confirmBox(`Заменить все этапы и вопросы содержимым файла? В файле этапов: ${n}. Текущие этапы будут заменены (сохранится после нажатия «${$('bPublish').textContent}» или «Сохранить черновик»).`, () => {
    C.stages = j.config.stages; errors = []; setDirty(true); render();
  });
};

$('xlsOut').onclick = (e) => { if (dirty) { e.preventDefault(); $('topErr').innerHTML = '<div class="err">Сначала сохраните изменения — в Excel выгружается сохранённая версия.</div>'; } };

function confirmBox(text, onYes) {
  $('modalBody').innerHTML = `<p>${esc(text)}</p><p class="row"><button id="mYes" style="flex:0 0 auto">Да</button><button class="sec" id="mNo" style="flex:0 0 auto">Отмена</button></p>`;
  $('modal').classList.remove('hidden');
  $('mNo').onclick = () => $('modal').classList.add('hidden');
  $('mYes').onclick = () => { $('modal').classList.add('hidden'); onYes(); };
}

// ---------------------------------------------------------------- новые элементы
function newItem(type) {
  if (type === 'situation') return { id: uid('q'), text: '', image: '', max: 5 };
  return { id: uid('q'), text: '', image: '', options: ['', '', '', ''], correct: [], multi: false, scoring: 'all', points: 1 };
}
function newStage(type) {
  const st = { id: uid('st'), type, title: TYPES[type], items: [newItem(type)] };
  if (type === 'choice') st.minutes = 20;
  if (type === 'situation') { st.minutes = 15; st.fields = DEFAULT_FIELDS.slice(); }
  if (type === 'blitz') st.seconds = 15;
  return st;
}
document.querySelectorAll('[data-add-stage]').forEach((b) => {
  b.onclick = () => {
    C.stages.push(newStage(b.dataset.addStage)); setDirty(true); render();
    const last = document.querySelector('.stage:last-of-type');
    if (last) last.scrollIntoView({ behavior: 'smooth', block: 'start' });
  };
});

// ---------------------------------------------------------------- отрисовка
const errFor = (si, qi) => errors.filter((e) => e.stage === si && e.item === qi).map((e) => e.text);

function imageBlock(si, qi, it) {
  return `<div class="imgbox">
    ${it.image ? `<img src="${esc(it.image)}" alt="">` : '<div class="muted" style="padding:8px 0">Картинки нет</div>'}
    <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center">
      <label class="btn sec small" style="margin:0;color:var(--pri)">${it.image ? 'Заменить картинку' : 'Загрузить картинку'}
        <input type="file" accept="image/*" class="hidden" data-img="${si}:${qi}"></label>
      ${it.image ? `<button class="sec small" data-act="noimg" data-s="${si}" data-q="${qi}">Убрать</button>` : ''}
      <span class="muted" data-imgmsg="${si}:${qi}"></span>
    </div></div>`;
}

function itemHtml(st, si, it, qi) {
  const errs = errFor(si, qi);
  const n = qi + 1;
  const head = `<div class="ihead"><b>${st.type === 'situation' ? 'Задание' : 'Вопрос'} ${n}</b><span class="sp"></span>
      <button class="sec small" data-act="qup" data-s="${si}" data-q="${qi}" ${qi === 0 ? 'disabled' : ''} title="Выше">↑</button>
      <button class="sec small" data-act="qdown" data-s="${si}" data-q="${qi}" ${qi === st.items.length - 1 ? 'disabled' : ''} title="Ниже">↓</button>
      <button class="sec small" data-act="qdel" data-s="${si}" data-q="${qi}" title="Удалить">✕</button></div>`;
  let body = `<textarea rows="2" data-f="text" data-s="${si}" data-q="${qi}" placeholder="${st.type === 'situation' ? 'Текст задания' : 'Текст вопроса'}">${esc(it.text)}</textarea>`;
  body += imageBlock(si, qi, it);
  if (st.type === 'situation') {
    body += `<div class="row" style="margin-top:8px"><div style="flex:0 0 180px"><label>Максимальный балл</label>
      <input type="number" min="0" step="0.5" data-f="max" data-s="${si}" data-q="${qi}" value="${it.max}"></div></div>`;
  } else {
    const kind = it.multi ? 'checkbox' : 'radio';
    body += `<div style="margin-top:8px"><label style="display:inline-flex;gap:6px;align-items:center;color:var(--ink)">
      <input type="checkbox" data-act="multi" data-s="${si}" data-q="${qi}" ${it.multi ? 'checked' : ''}> Несколько правильных ответов</label></div>
      <div class="muted" style="margin:4px 0">Отметьте правильн${it.multi ? 'ые варианты' : 'ый вариант'} слева:</div>` +
      it.options.map((o, oi) => `<div class="optrow">
        <input type="${kind}" name="c_${si}_${qi}" data-act="correct" data-s="${si}" data-q="${qi}" data-o="${oi}" ${it.correct.includes(oi) ? 'checked' : ''}>
        <input type="text" data-f="opt" data-s="${si}" data-q="${qi}" data-o="${oi}" value="${esc(o)}" placeholder="Вариант ${oi + 1}">
        <button class="sec small" data-act="odel" data-s="${si}" data-q="${qi}" data-o="${oi}" ${it.options.length <= 2 ? 'disabled' : ''} title="Удалить вариант">✕</button></div>`).join('') +
      `<div class="row" style="margin-top:6px;align-items:flex-end">
        <div style="flex:0 0 auto"><button class="sec small" data-act="oadd" data-s="${si}" data-q="${qi}" ${it.options.length >= 6 ? 'disabled' : ''}>+ вариант</button></div>
        <div style="flex:0 0 140px"><label>Баллов за вопрос</label><input type="number" min="0" step="0.5" data-f="points" data-s="${si}" data-q="${qi}" value="${it.points}"></div>
        ${it.multi ? `<div style="flex:1 1 260px"><label>Подсчёт</label><select data-f="scoring" data-s="${si}" data-q="${qi}">
          <option value="all" ${it.scoring !== 'partial' ? 'selected' : ''}>Всё или ничего — балл, только если отмечены все правильные и ни одного лишнего</option>
          <option value="partial" ${it.scoring === 'partial' ? 'selected' : ''}>Частично — доля балла за каждый верный, минус за каждый лишний</option></select></div>` : ''}
      </div>`;
  }
  return `<div class="item ${errs.length ? 'has-err' : ''}">${head}${body}${errs.map((e) => `<div class="err">${esc(e)}</div>`).join('')}</div>`;
}

function stageHtml(st, si) {
  const errs = errFor(si, null);
  const timing = st.type === 'blitz'
    ? `<div style="flex:0 0 170px"><label>Секунд на каждый вопрос</label><input type="number" min="3" max="600" data-sf="seconds" data-s="${si}" value="${st.seconds}"></div>`
    : `<div style="flex:0 0 190px"><label>Минут на этап (0 — без ограничения)</label><input type="number" min="0" max="600" data-sf="minutes" data-s="${si}" value="${st.minutes}"></div>`;
  const fields = st.type === 'situation' ? `<div style="margin-top:10px"><label>Поля для ответа работника (у каждого задания)</label>
      ${st.fields.map((f, fi) => `<div class="optrow"><input type="text" data-ff="${fi}" data-s="${si}" value="${esc(f)}">
        <button class="sec small" data-act="fdel" data-s="${si}" data-o="${fi}" ${st.fields.length <= 1 ? 'disabled' : ''}>✕</button></div>`).join('')}
      <button class="sec small" data-act="fadd" data-s="${si}" ${st.fields.length >= 6 ? 'disabled' : ''}>+ поле</button></div>` : '';
  const total = st.items.reduce((a, it) => a + (+(st.type === 'situation' ? it.max : it.points) || 0), 0);
  return `<div class="card stage ${errs.length ? 'has-err' : ''}">
    <div class="ihead" style="margin-bottom:10px"><span class="badge">Этап ${si + 1}</span>
      <span class="muted">${TYPES[st.type]} · ${st.items.length} ${st.type === 'situation' ? 'зад.' : 'вопр.'} · макс. ${+total.toFixed(2)} балл.</span><span class="sp"></span>
      <button class="sec small" data-act="sup" data-s="${si}" ${si === 0 ? 'disabled' : ''}>↑ Этап выше</button>
      <button class="sec small" data-act="sdown" data-s="${si}" ${si === C.stages.length - 1 ? 'disabled' : ''}>↓ Ниже</button>
      <button class="sec small" data-act="sdel" data-s="${si}">Удалить этап</button></div>
    <div class="row">
      <div style="flex:2 1 260px"><label>Название этапа</label><input type="text" data-sf="title" data-s="${si}" value="${esc(st.title)}"></div>
      <div style="flex:1 1 200px"><label>Формат</label><select data-act="stype" data-s="${si}">
        ${Object.entries(TYPES).map(([k, v]) => `<option value="${k}" ${k === st.type ? 'selected' : ''}>${v}</option>`).join('')}</select></div>
      ${timing}
    </div>${fields}
    ${errs.map((e) => `<div class="err">${esc(e)}</div>`).join('')}
    <div style="margin-top:12px">${st.items.map((it, qi) => itemHtml(st, si, it, qi)).join('')}</div>
    <button class="sec" data-act="qadd" data-s="${si}">+ ${st.type === 'situation' ? 'Добавить задание' : 'Добавить вопрос'}</button>
  </div>`;
}

function render() {
  $('stages').innerHTML = C.stages.length ? C.stages.map(stageHtml).join('')
    : `<div class="card ${errFor(null, null).length ? 'has-err' : ''}"><p class="muted" style="margin:0">Этапов пока нет. Добавьте первый этап кнопками ниже${errFor(null, null).length ? '' : '.'}</p>
       ${errFor(null, null).map((e) => `<div class="err">${esc(e)}</div>`).join('')}</div>`;
}

// ---------------------------------------------------------------- правки без перерисовки (поля ввода)
$('stages').addEventListener('input', (e) => {
  const el = e.target, si = +el.dataset.s, qi = +el.dataset.q;
  if (el.dataset.f) {
    const it = C.stages[si].items[qi];
    if (el.dataset.f === 'opt') it.options[+el.dataset.o] = el.value;
    else if (['max', 'points'].includes(el.dataset.f)) it[el.dataset.f] = el.value;
    else it[el.dataset.f] = el.value;
  } else if (el.dataset.sf) {
    C.stages[si][el.dataset.sf] = el.value;
  } else if (el.dataset.ff !== undefined) {
    C.stages[si].fields[+el.dataset.ff] = el.value;
  } else return;
  setDirty(true);
});

// ---------------------------------------------------------------- кнопки (с перерисовкой)
function move(arr, i, d) { const j = i + d; if (j < 0 || j >= arr.length) return; [arr[i], arr[j]] = [arr[j], arr[i]]; }

$('stages').addEventListener('change', async (e) => {
  const el = e.target, si = +el.dataset.s, qi = +el.dataset.q;
  if (el.dataset.img) {
    const [s, q] = el.dataset.img.split(':').map(Number);
    const f = el.files[0];
    if (!f) return;
    const msg = document.querySelector(`[data-imgmsg="${s}:${q}"]`);
    if (msg) msg.textContent = 'Загружаю…';
    const fd = new FormData(); fd.append('file', f);
    const r = await fetch('/admin/api/image', { method: 'POST', body: fd });
    const j = await r.json().catch(() => ({}));
    if (!r.ok) { if (msg) { msg.textContent = j.error || 'Ошибка'; msg.style.color = 'var(--bad)'; } return; }
    C.stages[s].items[q].image = j.url; setDirty(true); render();
    return;
  }
  const act = el.dataset.act;
  if (act === 'stype') {
    const old = C.stages[si];
    const nt = el.value;
    const keepChoice = old.type !== 'situation' && nt !== 'situation';
    const st = newStage(nt);
    st.id = old.id; st.title = Object.values(TYPES).includes(old.title) ? TYPES[nt] : old.title;
    if (keepChoice) st.items = old.items;
    else if (old.items.some((it) => it.text || it.image)) {
      st.items = old.items.map((it) => (nt === 'situation' ? { id: it.id, text: it.text, image: it.image, max: 5 }
        : { ...newItem(nt), id: it.id, text: it.text, image: it.image }));
    }
    C.stages[si] = st;
  } else if (act === 'multi') {
    const it = C.stages[si].items[qi];
    it.multi = el.checked;
    if (!it.multi && it.correct.length > 1) it.correct = it.correct.slice(0, 1);
  } else if (act === 'correct') {
    const it = C.stages[si].items[qi], o = +el.dataset.o;
    if (it.multi) it.correct = el.checked ? [...new Set([...it.correct, o])].sort() : it.correct.filter((x) => x !== o);
    else it.correct = [o];
    setDirty(true);
    return;  // без перерисовки
  } else if (el.dataset.f === 'scoring') {
    C.stages[si].items[qi].scoring = el.value; setDirty(true); return;
  } else return;
  setDirty(true); render();
});

$('stages').addEventListener('click', (e) => {
  const el = e.target.closest('button[data-act]');
  if (!el) return;
  const act = el.dataset.act, si = +el.dataset.s, qi = +el.dataset.q, o = +el.dataset.o;
  const st = C.stages[si];
  const it = st && !Number.isNaN(qi) ? st.items[qi] : null;
  const run = () => { setDirty(true); render(); };
  if (act === 'sup') { move(C.stages, si, -1); run(); }
  else if (act === 'sdown') { move(C.stages, si, 1); run(); }
  else if (act === 'sdel') confirmBox(`Удалить этап ${si + 1} «${st.title}» со всеми вопросами?`, () => { C.stages.splice(si, 1); run(); });
  else if (act === 'qadd') { st.items.push(newItem(st.type)); run(); }
  else if (act === 'qup') { move(st.items, qi, -1); run(); }
  else if (act === 'qdown') { move(st.items, qi, 1); run(); }
  else if (act === 'qdel') {
    const doIt = () => { st.items.splice(qi, 1); run(); };
    if (it.text || it.image) confirmBox(`Удалить ${st.type === 'situation' ? 'задание' : 'вопрос'} ${qi + 1}?`, doIt); else doIt();
  } else if (act === 'oadd') { it.options.push(''); run(); }
  else if (act === 'odel') {
    it.options.splice(o, 1);
    it.correct = it.correct.filter((c) => c !== o).map((c) => (c > o ? c - 1 : c));
    run();
  } else if (act === 'noimg') { it.image = ''; run(); }
  else if (act === 'fadd') { st.fields.push(''); run(); }
  else if (act === 'fdel') { st.fields.splice(o, 1); run(); }
});

load();
