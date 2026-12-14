'use strict';
const TOKEN = window.TOKEN;
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const TYPE_NAMES = { choice: 'Тест с вариантами', situation: 'Ситуационные задания', blitz: 'Блиц' };
const PAUSE_TEXT = {
  hidden: 'Вы ушли с вкладки теста.', blur: 'Вы переключились на другое окно или программу.',
  fullscreen: 'Вы вышли из полноэкранного режима.', screen: 'Показ экрана остановлен.',
  camera: 'Камера отключена.', reload: 'Страница была обновлена.', disconnect: 'Связь с сервером прерывалась.',
};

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
const testRunning = () => S && !S.preview && ['wait', 'run'].includes(S.status);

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
  if (!S || S.preview) return false;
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
  return '<div class="stepper">' + S.stages.map((st, i) => {
    const cls = i < cur ? 'done' : i === cur ? 'cur' : '';
    return `<div class="${cls}">${i + 1}. ${esc(st.title)}</div>`;
  }).join('') + '</div>';
}

const fmtNum = (x) => (Number.isInteger(x) ? String(x) : String(+x.toFixed(2)).replace('.', ','));
function plural(n, one, few, many) {
  const m10 = n % 10, m100 = n % 100;
  return m10 === 1 && m100 !== 11 ? one : m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14) ? few : many;
}

function stageInfo(st) {
  if (st.type === 'blitz') return `${st.count} ${plural(st.count, 'вопрос', 'вопроса', 'вопросов')}, на каждый — ${st.seconds} секунд. Вопросы переключаются автоматически, вернуться к предыдущему нельзя.`;
  const time = st.minutes ? ` На этап даётся ${fmtNum(+st.minutes)} мин. Когда время закончится, этап завершится автоматически, ответы сохранятся.` : ' Время не ограничено.';
  if (st.type === 'situation') return `${st.count} ${plural(st.count, 'задание', 'задания', 'заданий')} с изображениями. По каждому нужно письменно ответить: ${st.fields.map((f) => '«' + f + '»').join(', ')}.${time}`;
  return `${st.count} ${plural(st.count, 'вопрос', 'вопроса', 'вопросов')} с вариантами ответа.${time}`;
}

function imgHtml(src) { return src ? `<img class="qimg" src="${esc(src)}" alt="">` : ''; }

function render() {
  renderPanel();
  if (!S) return;
  const key = S.status + ':' + S.stage_index + (S.blitz ? ':' + S.blitz.index : '');
  if (key === renderedKey) return;
  renderedKey = key;
  const app = $('app');
  const st = S.status, i = S.stage_index, stage = S.stages[i];
  if (S.preview) $('who').innerHTML = '<span class="badge warn">ПРОСМОТР — ответы не сохраняются в результаты</span>';
  if (st === 'setup') {
    app.innerHTML = `<div class="card"><h2>Подготовка</h2><p>Следуйте указаниям в окне поверх страницы.</p></div>`;
  } else if (st === 'wait') {
    app.innerHTML = stepper(i) + `<div class="card"><h2>Этап ${i + 1}. ${esc(stage.title)}</h2><p>${stageInfo(stage)}</p>
      ${S.preview ? '<p><button id="bSelf">Начать этап (в просмотре — без проверяющего)</button></p>'
        : '<p class="badge warn">Дождитесь сигнала проверяющего: этап начнётся автоматически.</p>'}</div>`;
    if ($('bSelf')) $('bSelf').onclick = async () => setState(await api('self_start', {}));
  } else if (st === 'run') {
    if (stage.type === 'blitz') renderBlitz(); else if (stage.type === 'situation') renderSituation(); else renderChoice();
  } else if (st === 'done') {
    const [scores, total, max] = S.result;
    app.innerHTML = stepper(S.stages.length) + `<div class="card"><h2>Тестирование завершено</h2>
      <table>${scores.map((x, k) => `<tr><td>Этап ${k + 1} «${esc(x.title)}»</td><td><b>${x.type === 'situation' && !x.graded ? 'оценивается проверяющим' : fmtNum(x.score) + ' из ' + fmtNum(x.max)}</b></td></tr>`).join('')}
      <tr><td><b>Итого</b></td><td><b>${fmtNum(total)} из ${fmtNum(max)}</b>${scores.some((x) => !x.graded) ? ' <span class="muted">(без неоценённых заданий)</span>' : ''}</td></tr></table>
      ${ratingHtml(S.rating)}
      <p class="muted" style="margin-top:12px">${S.preview ? 'Это был просмотр — результат никуда не записан. Вкладку можно закрыть.' : 'Можно закрыть страницу и выйти из полноэкранного режима.'}</p></div>`;
    monitoring = false;
    try { if (window.TEST_TOKEN && !S.preview) localStorage.removeItem('ica_test_' + window.TEST_TOKEN); } catch (e) { /* */ }
    try { camStream && camStream.getTracks().forEach((t) => t.stop()); scrStream && scrStream.getTracks().forEach((t) => t.stop()); } catch (e) { /* */ }
    $('selfCam').classList.add('hidden');
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
  }
}

function ratingHtml(r) {
  if (!r) return '';
  if (!r.counted) return `<p class="muted" style="margin-top:12px">${esc(r.reason)}</p>`;
  return `<div class="card" style="background:#f3f8fd;margin:14px 0 0">
    <h3>🏆 Рейтинг ${r.year} года</h3>
    <p style="margin:4px 0"><b>+${fmtNum(r.points)} очков</b> в рейтинг${+r.coef !== 1 ? ` (коэффициент теста ${fmtNum(+r.coef)})` : ''}${r.provisional ? ' — предварительно, ситуационные задания ещё оценит проверяющий' : ''}.</p>
    ${r.place ? `<p style="margin:4px 0">Вы на <b>${r.place}-м месте</b> в личном зачёте из ${r.people}.</p>` : ''}
    ${r.branch_place ? `<p style="margin:4px 0">Ваш филиал — на <b>${r.branch_place}-м месте</b> в лиге филиалов.</p>` : ''}
    <p style="margin:4px 0"><a href="/rating" target="_blank">Посмотреть весь рейтинг →</a></p></div>`;
}

function timerHtml() { return '<span class="timer" id="tm"></span>'; }
const optKind = (q) => (q.multi ? 'checkbox' : 'radio');

function renderChoice() {
  const i = S.stage_index, stage = S.stages[i], qs = S.items;
  $('app').innerHTML = stepper(i) + `<div class="sticky"><b>Этап ${i + 1}. ${esc(stage.title)}</b><span>${stage.minutes ? 'Осталось: ' + timerHtml() : ''}</span></div>` +
    qs.map((q, n) => `<div class="q" id="q_${esc(q.id)}"><div class="qt">${n + 1}. ${esc(q.text)}</div>${imgHtml(q.image)}
      ${q.multi ? '<div class="muted" style="margin-bottom:4px">Выберите все правильные варианты</div>' : ''}` +
      q.options.map((o, k) => `<label class="opt">
        <input type="${optKind(q)}" name="r_${esc(q.id)}" value="${k}" ${(S.answers[q.id] || []).includes(k) ? 'checked' : ''}>
        <span><b>${k + 1})</b> ${esc(o)}</span></label>`).join('') + '</div>').join('') +
    `<div class="card"><button id="bFin">Завершить этап ${i + 1}</button></div>`;
  qs.forEach((q) => document.querySelectorAll(`input[name="r_${CSS.escape(q.id)}"]`).forEach((inp) => {
    inp.onchange = () => {
      $('q_' + q.id).classList.remove('missing');
      const vals = [...document.querySelectorAll(`input[name="r_${CSS.escape(q.id)}"]:checked`)].map((x) => +x.value);
      api('answer', { stage: i, qid: q.id, answer: vals }).catch(() => {});
    };
  }));
  $('bFin').onclick = () => {
    const miss = qs.map((q, n) => [q, n + 1]).filter(([q]) => !document.querySelector(`input[name="r_${CSS.escape(q.id)}"]:checked`));
    const fin = async () => setState(await api('finish', { stage: i }));
    if (!miss.length) return confirmBox(`Завершить этап ${i + 1}? Изменить ответы после этого будет нельзя.`, fin);
    miss.forEach(([q]) => $('q_' + q.id).classList.add('missing'));
    confirmBox(`Вы не ответили на вопросы № ${miss.map((m) => m[1]).join(', ')}. Они будут засчитаны как неверные.`, fin,
      'Всё равно завершить', 'Вернуться к вопросам');
  };
}

function renderSituation() {
  const i = S.stage_index, stage = S.stages[i], qs = S.items;
  $('app').innerHTML = stepper(i) + `<div class="sticky"><b>Этап ${i + 1}. ${esc(stage.title)}</b>
      <span>${stage.minutes ? 'Осталось: ' + timerHtml() : '<span class="muted">Ответы сохраняются автоматически</span>'}</span></div>` +
    qs.map((q, n) => `<div class="card task"><h3>Задание ${n + 1}</h3>${q.image ? `<img src="${esc(q.image)}" alt="">` : ''}
      <p>${esc(q.text)}</p>` + stage.fields.map((f) => `<label>${esc(f)}</label>
      <textarea data-q="${esc(q.id)}" data-k="${esc(f)}">${esc((S.answers[q.id] || {})[f] || '')}</textarea><div style="height:10px"></div>`).join('') +
      '</div>').join('') + `<div class="card"><button id="bFin">Завершить этап ${i + 1}</button></div>`;
  document.querySelectorAll('textarea[data-q]').forEach((ta) => {
    ta.oninput = () => scheduleSave(ta.dataset.q);
    ta.onpaste = () => api('event', { kind: 'violation', text: `Вставка текста из буфера обмена в ответ (этап ${i + 1})` }).catch(() => {});
  });
  $('bFin').onclick = () => confirmBox(`Завершить этап ${i + 1}? Изменить ответы после этого будет нельзя.`, async () => {
    await Promise.all(qs.map((q) => saveTask(q.id)));
    setState(await api('finish', { stage: i }));
  });
}
function scheduleSave(qid) { clearTimeout(saveTimers[qid]); saveTimers[qid] = setTimeout(() => saveTask(qid), 700); }
function saveTask(qid) {
  clearTimeout(saveTimers[qid]);
  delete saveTimers[qid];
  const ans = {};
  document.querySelectorAll(`textarea[data-q="${CSS.escape(qid)}"]`).forEach((t) => { ans[t.dataset.k] = t.value; });
  return api('answer', { stage: S.stage_index, qid, answer: ans }).catch(() => {});
}
// перед автоматическим завершением этапа по времени — сохранить набранный текст
function flushSituation() {
  if (S && S.status === 'run' && S.stages[S.stage_index].type === 'situation') Object.keys(saveTimers).forEach((k) => saveTask(k));
}

function renderBlitz() {
  const i = S.stage_index, stage = S.stages[i], b = S.blitz, q = b.item;
  $('app').innerHTML = stepper(i) + `<div class="sticky"><b>Этап ${i + 1}. ${esc(stage.title)} — вопрос ${b.index + 1} из ${b.total}</b><span>${timerHtml()}</span></div>
    <div class="card"><div class="bar"><div id="tbar" style="width:100%"></div></div>
    <div class="blitz-q">${esc(q.text)}</div>${imgHtml(q.image)}
    ${q.multi ? '<div class="muted">Выберите все правильные варианты и нажмите «Ответить»</div>' : ''}<div class="blitz-opts">` +
    q.options.map((o, k) => `<button data-k="${k}"><b>${k + 1})</b>&nbsp;${esc(o)}</button>`).join('') +
    `</div>${q.multi ? '<p><button id="bAns" style="margin-top:14px">Ответить</button></p>' : ''}</div>`;
  const send = async (vals) => {
    document.querySelectorAll('.blitz-opts button, #bAns').forEach((x) => { x.disabled = true; });
    try { setState(await api('answer', { stage: i, qid: q.id, answer: vals })); } catch (e) { refresh(); }
  };
  document.querySelectorAll('.blitz-opts button').forEach((bt) => {
    bt.onclick = () => {
      if (!q.multi) return send([+bt.dataset.k]);
      bt.classList.toggle('picked');
    };
  });
  if ($('bAns')) $('bAns').onclick = () => send([...document.querySelectorAll('.blitz-opts button.picked')].map((x) => +x.dataset.k));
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
  if (!el || !S || S.status !== 'run') return;
  const stage = S.stages[S.stage_index];
  if (endAt == null) { el.textContent = S.paused ? 'пауза' : ''; return; }
  const left = Math.max(0, (endAt - performance.now()) / 1000);
  const shown = S.paused ? (S.remaining || 0) : left;
  el.textContent = `${String(Math.floor(shown / 60)).padStart(2, '0')}:${String(Math.floor(shown % 60)).padStart(2, '0')}`;
  el.classList.toggle('low', shown <= (stage.type === 'blitz' ? 5 : 60));
  if ($('tbar') && stage.seconds) $('tbar').style.width = `${Math.min(100, (shown / stage.seconds) * 100)}%`;
  if (!S.paused && left <= 1.5 && stage.type === 'situation') flushSituation();
  if (!S.paused && left <= 0 && Date.now() - lastTimeoutCheck > 1000) { lastTimeoutCheck = Date.now(); setTimeout(refresh, 300); }
}, 250);

// ---------------------------------------------------------------- старт
(async () => {
  try { setState(await api('join', {})); } catch (e) { return; }
  connectWS();
})();
