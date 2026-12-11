'use strict';
const TOKEN = window.TOKEN;
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const STAGES = { 1: 'Классический тест', 2: 'Ситуационный тест', 3: 'Блиц' };
const PAUSE_TEXT = {
  hidden: 'Вы ушли с вкладки теста.', blur: 'Вы переключились на другое окно или программу.',
  fullscreen: 'Вы вышли из полноэкранного режима.', screen: 'Показ экрана остановлен.',
  camera: 'Камера отключена.', reload: 'Страница была обновлена.', disconnect: 'Связь с сервером прерывалась.',
};
const S2_FIELDS = [
  ['Нарушения', 'Какие нарушения вы видите на изображении?'],
  ['Действия', 'Какие действия необходимо предпринять?'],
  ['Организация работ', 'Как организовать эту работу безопасно?'],
];

let S = null;                 // состояние с сервера
let camStream = null, scrStream = null;
let monitoring = false;       // наблюдение за нарушениями включено
let localPause = null;        // причина паузы, замеченная на этой странице
let renderedKey = '';
let unloading = false;        // страница закрывается/обновляется — это не нарушение «ушёл с вкладки»
let endAt = null;             // момент окончания таймера (performance.now)
let ws = null;
const saveTimers = {};

// ---------------------------------------------------------------- сервер
async function api(path, body) {
  const opt = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  const r = await fetch(`/api/t/${TOKEN}/${path}`, opt);
  if (r.status === 404) { document.body.innerHTML = '<div class="wrap narrow"><div class="card">Ссылка недействительна. Обратитесь к проверяющему.</div></div>'; throw new Error('404'); }
  const j = await r.json().catch(() => ({}));
  if (r.status === 409 && j.state) { setState(j.state); return null; }
  if (!r.ok) throw new Error(j.error || r.status);
  return j;
}

function setState(st) {
  if (!st) return;
  const prev = S;
  S = st;
  $('who').textContent = S.fio || '';
  $('tname').textContent = S.test_name ? '· ' + S.test_name : '';
  if (S.remaining != null) endAt = performance.now() + S.remaining * 1000; else endAt = null;
  if (prev && prev.paused && !S.paused && !S.blocked) localPause = null;
  render();
}

async function refresh() { try { setState(await api('state')); } catch (e) { /* сеть */ } }

// ---------------------------------------------------------------- камера и экран
const live = (st) => !!st && st.getVideoTracks().some((t) => t.readyState === 'live');

async function startCamera() {
  try {
    camStream = await navigator.mediaDevices.getUserMedia({ video: { width: 640, height: 480 }, audio: false });
    const v = $('selfCam'); v.srcObject = camStream; v.classList.remove('hidden');
    camStream.getVideoTracks()[0].addEventListener('ended', () => violation('camera'));
    mediaChanged();
  } catch (e) {
    panelError('Не удалось включить камеру. Разрешите доступ к камере в браузере (значок камеры в адресной строке) и попробуйте снова.');
  }
  render();
}

async function startScreen() {
  try {
    const st = await navigator.mediaDevices.getDisplayMedia({
      video: { displaySurface: 'monitor', frameRate: { ideal: 5, max: 10 } }, audio: false,
      monitorTypeSurfaces: 'include', selfBrowserSurface: 'exclude', surfaceSwitching: 'exclude',
    });
    const tr = st.getVideoTracks()[0];
    const surf = tr.getSettings().displaySurface;
    if (surf && surf !== 'monitor') {
      st.getTracks().forEach((t) => t.stop());
      panelError('Нужно выбрать «Весь экран», а не окно или вкладку. Нажмите кнопку ещё раз.');
      render();
      return;
    }
    scrStream = st;
    $('hidScreen').srcObject = st;
    tr.addEventListener('ended', () => violation('screen'));
    mediaChanged();
  } catch (e) {
    panelError('Показ экрана не включён. Нажмите кнопку и выберите «Весь экран».');
  }
  render();
}

async function goFullscreenAndContinue() {
  try { if (!document.fullscreenElement) await document.documentElement.requestFullscreen(); } catch (e) { /* не критично */ }
  if (!document.fullscreenElement) { panelError('Не удалось включить полноэкранный режим. Нажмите кнопку ещё раз.'); render(); return; }
  monitoring = true;
  localPause = null;
  setState(await api('ready', {}));
}

function snapshot() {
  const out = {};
  const cv = $('cv');
  for (const [key, el] of [['cam', $('selfCam')], ['screen', $('hidScreen')]]) {
    try {
      if (!el.videoWidth) continue;
      const k = Math.min(1, 960 / el.videoWidth);
      cv.width = Math.round(el.videoWidth * k); cv.height = Math.round(el.videoHeight * k);
      cv.getContext('2d').drawImage(el, 0, 0, cv.width, cv.height);
      out[key] = cv.toDataURL('image/jpeg', 0.6);
    } catch (e) { /* нет кадра */ }
  }
  return out;
}

// ---------------------------------------------------------------- нарушения
const testRunning = () => S && !['new', 'setup', 'done'].includes(S.status);

async function violation(reason) {
  if (unloading || !monitoring || !testRunning()) return;
  if (localPause || S.paused) return;  // тест уже на паузе
  localPause = reason;
  render();
  try { setState(await api('pause', { reason, ...snapshot() })); } catch (e) { /* сеть */ }
}

document.addEventListener('visibilitychange', () => { if (document.hidden) setTimeout(() => violation('hidden'), 120); });
window.addEventListener('blur', () => setTimeout(() => { if (!document.hasFocus()) violation('blur'); }, 150));
document.addEventListener('fullscreenchange', () => { if (!document.fullscreenElement) violation('fullscreen'); });
window.addEventListener('beforeunload', (e) => {
  if (!testRunning()) return;
  unloading = true; setTimeout(() => { unloading = false; }, 3000);  // если проверяемый нажал «Остаться»
  e.preventDefault(); e.returnValue = '';
});
window.addEventListener('pagehide', () => { unloading = true; if (testRunning()) navigator.sendBeacon(`/api/t/${TOKEN}/bye`, ''); });
document.addEventListener('contextmenu', (e) => { if (testRunning()) e.preventDefault(); });
document.addEventListener('copy', () => {
  if (monitoring && testRunning()) api('event', { kind: 'violation', text: 'Попытка скопировать текст со страницы теста' }).catch(() => {});
});

// ---------------------------------------------------------------- видео для проверяющих (WebRTC)
// Каждый открытый экран проверяющего — отдельное соединение: в сетке группы видео уменьшенное,
// на странице одного работника — полное.
const peers = {};   // pid -> { pc, oid, quality }
let oidSeq = 0;

function connectWS() {
  ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/examinee/${TOKEN}`);
  ws.onmessage = (ev) => {
    const m = JSON.parse(ev.data);
    if (m.type === 'state') refresh();
    else if (m.type === 'peer-left') closePeer(m.pid);
    else if (m.type === 'signal') onSignal(m.data);
  };
  ws.onopen = () => {
    if (monitoring && !localPause && S && S.paused && S.pause_reason === 'disconnect') api('ready', {}).then(setState).catch(() => {});
  };
  ws.onclose = () => { Object.keys(peers).forEach(closePeer); setTimeout(connectWS, 2000); };
}
setInterval(() => { if (ws && ws.readyState === 1) ws.send(JSON.stringify({ type: 'ping' })); }, 20000);

const sendSig = (data) => { if (ws && ws.readyState === 1) ws.send(JSON.stringify({ type: 'signal', data })); };

function closePeer(pid) {
  const pr = peers[pid];
  if (pr && pr.pc) { try { pr.pc.close(); } catch (e) { /* */ } }
  delete peers[pid];
}

function mediaChanged() { Object.keys(peers).forEach(startRTC); }

async function applyQuality(p, quality) {
  if (quality !== 'low') return;
  const scrTracks = scrStream ? scrStream.getVideoTracks() : [];
  for (const snd of p.getSenders()) {
    if (!snd.track) continue;
    const prm = snd.getParameters();
    if (!prm.encodings || !prm.encodings.length) prm.encodings = [{}];
    Object.assign(prm.encodings[0], scrTracks.includes(snd.track)
      ? { scaleResolutionDownBy: 2.5, maxFramerate: 2, maxBitrate: 250000 }
      : { scaleResolutionDownBy: 2, maxFramerate: 5, maxBitrate: 120000 });
    try { await snd.setParameters(prm); } catch (e) { /* браузер не поддерживает — останется полное качество */ }
  }
}

async function startRTC(pid) {
  const pr = peers[pid];
  if (!pr || !live(camStream) || !live(scrStream)) return;
  if (pr.pc) { try { pr.pc.close(); } catch (e) { /* */ } }
  const oid = ++oidSeq;
  pr.oid = oid;
  const p = pr.pc = new RTCPeerConnection({ iceServers: (S && S.ice) || [] });
  camStream.getTracks().forEach((t) => p.addTrack(t, camStream));
  scrStream.getTracks().forEach((t) => p.addTrack(t, scrStream));
  p.onicecandidate = (e) => { if (e.candidate && pr.oid === oid) sendSig({ kind: 'ice', to: pid, oid, candidate: e.candidate }); };
  try {
    const offer = await p.createOffer();
    await p.setLocalDescription(offer);
    if (pr.oid !== oid) return;
    await applyQuality(p, pr.quality);
    sendSig({ kind: 'offer', to: pid, oid, sdp: p.localDescription, cam: camStream.id, screen: scrStream.id });
  } catch (e) { /* соединение заменено новым */ }
}

async function onSignal(d) {
  if (d.kind === 'want-offer') {
    peers[d.from] = peers[d.from] || {};
    peers[d.from].quality = d.quality || 'high';
    startRTC(d.from);
    return;
  }
  const pr = peers[d.from];
  if (!pr || !pr.pc || d.oid !== pr.oid) return;
  try {
    if (d.kind === 'answer') await pr.pc.setRemoteDescription(d.sdp);
    else if (d.kind === 'ice') await pr.pc.addIceCandidate(d.candidate);
  } catch (e) { /* устаревшее сообщение */ }
}

// ---------------------------------------------------------------- отрисовка
let panelErr = '';
function panelError(t) { panelErr = t; }

function needPanel() {
  if (!S) return false;
  if (S.status === 'setup') return true;
  if (!testRunning()) return false;
  return !monitoring || !!localPause || S.paused || S.blocked;
}

function renderPanel() {
  const p = $('panel');
  if (!needPanel()) { p.classList.add('hidden'); return; }
  p.classList.remove('hidden');
  let title, text;
  if (S.blocked) {
    $('panelBody').innerHTML = `<h2>Тест заблокирован</h2>
      <p>Страница обновлялась слишком много раз (${S.reload_count}, допустимо ${S.reload_limit}).</p>
      <p>Обратитесь к проверяющему. Как только он разрешит продолжить, тест откроется автоматически.</p>`;
    return;
  }
  if (S.status === 'setup') {
    title = 'Подготовка к тесту';
    text = 'Во время теста проверяющий видит изображение с вашей камеры и ваш рабочий стол. Включите камеру и показ всего экрана.';
  } else if (!monitoring) {
    title = 'Продолжение теста';
    text = (S.pause_reason === 'reload' ? 'Страница была обновлена. ' : '') + 'Ваши ответы сохранены, время на паузе не идёт. Включите камеру и показ экрана заново.';
  } else {
    title = 'Тест приостановлен';
    const r = localPause || S.pause_reason;
    text = (PAUSE_TEXT[r] || '') + ' Это записано в журнал проверяющего. Время на паузе не идёт, вопросы скрыты.';
  }
  const camOk = live(camStream), scrOk = live(scrStream);
  $('panelBody').innerHTML = `<h2>${title}</h2><p>${text}</p>
    <div class="check"><span>1. Камера ${camOk ? '<span class="badge ok">включена</span>' : '<span class="badge bad">выключена</span>'}</span>
      ${camOk ? '' : '<button id="bCam">Включить камеру</button>'}</div>
    <div class="check"><span>2. Показ экрана ${scrOk ? '<span class="badge ok">включён</span>' : '<span class="badge bad">выключен</span>'}
      <div class="muted">В окне браузера выберите «Весь экран».</div></span>
      ${scrOk ? '' : '<button id="bScr">Показать экран</button>'}</div>
    <div class="check"><span>3. Полноэкранный режим<div class="muted">Не выходите из него, не переключайтесь на другие окна и вкладки до конца теста.</div></span>
      <button id="bGo" ${camOk && scrOk ? '' : 'disabled'}>${S.status === 'setup' ? 'Начать' : 'Продолжить тест'}</button></div>
    ${panelErr ? `<div class="err">${esc(panelErr)}</div>` : ''}`;
  panelErr = '';
  if ($('bCam')) $('bCam').onclick = startCamera;
  if ($('bScr')) $('bScr').onclick = startScreen;
  $('bGo').onclick = goFullscreenAndContinue;
}

function stepper(cur) {
  return '<div class="stepper">' + [1, 2, 3].map((n) => {
    const cls = n < cur ? 'done' : n === cur ? 'cur' : '';
    return `<div class="${cls}">${n}. ${STAGES[n]}</div>`;
  }).join('') + '</div>';
}

function render() {
  renderPanel();
  if (!S) return;
  const key = S.status + (S.blitz ? ':' + S.blitz.index : '');
  if (key === renderedKey) return;
  renderedKey = key;
  const app = $('app');
  const st = S.status;
  if (st === 'new') {
    app.innerHTML = `<div class="card"><h2>Согласие на обработку персональных данных</h2>
      <p>Вы: <b>${esc(S.fio)}</b></p>
      <p>Во время тестирования проверяющий в реальном времени видит изображение с камеры вашего компьютера и ваш рабочий стол.
      Видео не записывается. При нарушениях правил (переход на другую вкладку или окно, выход из полноэкранного режима,
      отключение камеры или показа экрана) делается и сохраняется снимок камеры и экрана, событие записывается в журнал.</p>
      <p>Сохраняются: ФИО, филиал, должность, ответы, баллы, журнал событий и снимки нарушений. Данные обрабатываются
      в соответствии с Законом Республики Казахстан от 21 мая 2013 года № 94-V «О персональных данных и их защите».</p>
      <label style="display:flex;gap:8px;align-items:flex-start;color:var(--ink);font-size:15px">
        <input type="checkbox" id="agree" style="margin-top:4px"> Я согласен(-на) на обработку персональных данных и наблюдение во время теста</label>
      <p><button id="bAgree" disabled>Продолжить</button></p></div>`;
    $('agree').onchange = () => { $('bAgree').disabled = !$('agree').checked; };
    $('bAgree').onclick = async () => setState(await api('consent', {}));
  } else if (st === 'setup') {
    app.innerHTML = `<div class="card"><h2>Подготовка</h2><p>Следуйте указаниям в окне поверх страницы.</p></div>`;
  } else if (st.startsWith('wait')) {
    const n = +st.slice(4);
    const info = {
      1: `${S.counts[1]} вопросов с вариантами ответа, на этап даётся ${S.stage1_minutes} минут. Когда время закончится, этап завершится автоматически, засчитываются только данные ответы.`,
      2: `${S.counts[2]} задания с изображениями. По каждому нужно письменно ответить: какие нарушения вы видите, какие действия нужны и как организовать работу безопасно.`,
      3: `${S.counts[3]} коротких вопросов, на каждый — ${S.blitz_seconds} секунд. Вопросы переключаются автоматически, вернуться к предыдущему нельзя.`,
    }[n];
    app.innerHTML = stepper(n) + `<div class="card"><h2>Этап ${n}. ${STAGES[n]}</h2><p>${info}</p>
      <p class="badge warn">Дождитесь сигнала проверяющего: этап начнётся автоматически.</p></div>`;
  } else if (st === 'stage1') renderStage1();
  else if (st === 'stage2') renderStage2();
  else if (st === 'stage3') renderStage3();
  else if (st === 'done') {
    const r = S.result;
    app.innerHTML = stepper(4) + `<div class="card"><h2>Тестирование завершено</h2>
      <p>Этап 1 «Классический тест»: <b>${r.s1[0]} из ${r.s1[1]}</b></p>
      <p>Этап 2 «Ситуационный тест»: <b>${r.s2 == null ? 'оценивается проверяющим' : r.s2 + ' из 10'}</b></p>
      <p>Этап 3 «Блиц»: <b>${r.s3[0]} из ${r.s3[1]}</b></p>
      <p class="muted">Можно закрыть страницу и выйти из полноэкранного режима.</p></div>`;
    monitoring = false;
    try { if (window.TEST_TOKEN) localStorage.removeItem('ica_test_' + window.TEST_TOKEN); } catch (e) { /* */ }
    try { camStream && camStream.getTracks().forEach((t) => t.stop()); scrStream && scrStream.getTracks().forEach((t) => t.stop()); } catch (e) { /* */ }
    $('selfCam').classList.add('hidden');
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
  }
}

function timerHtml() { return '<span class="timer" id="tm">--:--</span>'; }

function renderStage1() {
  const qs = S.questions;
  $('app').innerHTML = stepper(1) + `<div class="sticky"><b>Этап 1. Классический тест</b><span>Осталось: ${timerHtml()}</span></div>` +
    qs.map((q, i) => `<div class="q" id="q_${esc(q.id)}"><div class="qt">${i + 1}. ${esc(q.text)}</div>` +
      ['A', 'B', 'C', 'D'].filter((k) => q.options[k]).map((k) => `<label class="opt">
        <input type="radio" name="r_${esc(q.id)}" value="${k}" ${S.answers[q.id] === k ? 'checked' : ''}>
        <span><b>${k})</b> ${esc(q.options[k])}</span></label>`).join('') + '</div>').join('') +
    '<div class="card"><button id="bFin1">Завершить этап 1</button></div>';
  qs.forEach((q) => document.querySelectorAll(`input[name="r_${CSS.escape(q.id)}"]`).forEach((inp) => {
    inp.onchange = () => { $('q_' + q.id).classList.remove('missing'); api('answer', { stage: 1, qid: q.id, answer: inp.value }).catch(() => {}); };
  }));
  $('bFin1').onclick = () => {
    const miss = qs.map((q, i) => [q, i + 1]).filter(([q]) => !document.querySelector(`input[name="r_${CSS.escape(q.id)}"]:checked`));
    if (!miss.length) return confirmBox('Завершить этап 1? Изменить ответы после этого будет нельзя.', finish1);
    miss.forEach(([q]) => $('q_' + q.id).classList.add('missing'));
    confirmBox(`Вы не ответили на вопросы № ${miss.map((m) => m[1]).join(', ')}. Они будут засчитаны как неверные.`, finish1,
      'Всё равно завершить', 'Вернуться к вопросам');
  };
}
async function finish1() { setState(await api('finish', { stage: 1 })); }

function renderStage2() {
  const qs = S.questions;
  $('app').innerHTML = stepper(2) + '<div class="sticky"><b>Этап 2. Ситуационный тест</b><span class="muted">Ответы сохраняются автоматически</span></div>' +
    qs.map((q, i) => `<div class="card task"><h3>Задание ${i + 1}</h3>${q.image ? `<img src="${esc(q.image)}" alt="">` : ''}
      <p>${esc(q.text)}</p>` + S2_FIELDS.map(([k, lbl]) => `<label>${lbl}</label>
      <textarea data-q="${esc(q.id)}" data-k="${k}">${esc((S.answers[q.id] || {})[k] || '')}</textarea><div style="height:10px"></div>`).join('') +
      '</div>').join('') + '<div class="card"><button id="bFin2">Завершить этап 2</button></div>';
  document.querySelectorAll('textarea[data-q]').forEach((ta) => {
    ta.oninput = () => scheduleSave(ta.dataset.q);
    ta.onpaste = () => api('event', { kind: 'violation', text: `Вставка текста из буфера обмена в ответ этапа 2 (${ta.dataset.q})` }).catch(() => {});
  });
  $('bFin2').onclick = () => confirmBox('Завершить этап 2? Изменить ответы после этого будет нельзя.', async () => {
    await Promise.all(qs.map((q) => saveTask(q.id)));
    setState(await api('finish', { stage: 2 }));
  });
}
function scheduleSave(qid) { clearTimeout(saveTimers[qid]); saveTimers[qid] = setTimeout(() => saveTask(qid), 700); }
function saveTask(qid) {
  clearTimeout(saveTimers[qid]);
  const ans = {};
  document.querySelectorAll(`textarea[data-q="${CSS.escape(qid)}"]`).forEach((t) => { ans[t.dataset.k] = t.value; });
  return api('answer', { stage: 2, qid, answer: ans }).catch(() => {});
}

function renderStage3() {
  const b = S.blitz;
  $('app').innerHTML = stepper(3) + `<div class="sticky"><b>Этап 3. Блиц — вопрос ${b.index + 1} из ${b.total}</b><span>${timerHtml()}</span></div>
    <div class="card"><div class="bar"><div id="tbar" style="width:100%"></div></div>
    <div class="blitz-q">${esc(b.question.text)}</div><div class="blitz-opts">` +
    ['A', 'B', 'C', 'D'].filter((k) => b.question.options[k]).map((k) => `<button data-k="${k}"><b>${k})</b>&nbsp;${esc(b.question.options[k])}</button>`).join('') +
    '</div></div>';
  document.querySelectorAll('.blitz-opts button').forEach((bt) => {
    bt.onclick = async () => {
      document.querySelectorAll('.blitz-opts button').forEach((x) => { x.disabled = true; });
      try { setState(await api('answer', { stage: 3, qid: b.question.id, answer: bt.dataset.k })); } catch (e) { refresh(); }
    };
  });
}

function confirmBox(text, onYes, yes = 'Завершить', no = 'Отмена') {
  $('modalBody').innerHTML = `<p>${esc(text)}</p><div class="row"><button id="mYes">${esc(yes)}</button><button class="sec" id="mNo">${esc(no)}</button></div>`;
  $('modal').classList.remove('hidden');
  $('mNo').onclick = () => $('modal').classList.add('hidden');
  $('mYes').onclick = () => { $('modal').classList.add('hidden'); onYes(); };
}

// ---------------------------------------------------------------- таймер
let lastTimeoutCheck = 0;
setInterval(() => {
  const el = $('tm');
  if (!el || !S) return;
  if (endAt == null) { el.textContent = S.paused ? 'пауза' : '--:--'; return; }
  const left = Math.max(0, (endAt - performance.now()) / 1000);
  const shown = S.paused ? (S.remaining || 0) : left;
  el.textContent = `${String(Math.floor(shown / 60)).padStart(2, '0')}:${String(Math.floor(shown % 60)).padStart(2, '0')}`;
  el.classList.toggle('low', shown <= (S.status === 'stage3' ? 5 : 60));
  if ($('tbar') && S.blitz_seconds) $('tbar').style.width = `${Math.min(100, (shown / S.blitz_seconds) * 100)}%`;
  if (!S.paused && left <= 0 && Date.now() - lastTimeoutCheck > 1000) { lastTimeoutCheck = Date.now(); refresh(); }
}, 250);

// ---------------------------------------------------------------- старт
(async () => {
  try { setState(await api('join', {})); } catch (e) { return; }
  connectWS();
})();
