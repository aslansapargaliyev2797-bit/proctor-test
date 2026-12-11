'use strict';
/* Видео одного работника на стороне проверяющего.
   new Viewer(sid, camVideo, screenVideo, 'low' | 'high', { onUpdate, onPresence, onFail }) */
class Viewer {
  constructor(sid, camEl, scrEl, quality, hooks = {}) {
    Object.assign(this, { sid, camEl, scrEl, quality, hooks });
    this.pid = null; this.pc = null; this.oid = null; this.pending = []; this.ids = {};
    this.examineeHere = false; this.closed = false;
    this.connect();
    this.ping = setInterval(() => { if (this.ws && this.ws.readyState === 1) this.ws.send('{"type":"ping"}'); }, 20000);
  }

  connect() {
    if (this.closed) return;
    const ws = this.ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/examiner/${this.sid}`);
    ws.onmessage = (ev) => {
      const m = JSON.parse(ev.data);
      if (m.type === 'hello') { this.pid = m.pid; this.want(); }
      else if (m.type === 'update') { if (this.hooks.onUpdate) this.hooks.onUpdate(this.sid); }
      else if (m.type === 'presence') {
        const was = this.examineeHere; this.examineeHere = m.examinee;
        if (!m.examinee) this.clear();
        else if (!was) this.want();
        if (this.hooks.onPresence) this.hooks.onPresence(this.sid, m.examinee);
      } else if (m.type === 'signal') this.onSignal(m.data);
    };
    ws.onclose = () => { this.clear(); if (!this.closed) setTimeout(() => this.connect(), 2000); };
  }

  send(data) { if (this.ws && this.ws.readyState === 1) this.ws.send(JSON.stringify({ type: 'signal', data })); }
  want() { this.send({ kind: 'want-offer', quality: this.quality }); }

  clear() {
    if (this.pc) { try { this.pc.close(); } catch (e) { /* */ } }
    this.pc = null;
    this.camEl.srcObject = null; this.scrEl.srcObject = null;
    if (this.hooks.onVideo) this.hooks.onVideo(this.sid, false);
  }

  async onSignal(d) {
    if (d.to && d.to !== this.pid) return;
    if (d.kind === 'offer') {
      if (this.pc) { try { this.pc.close(); } catch (e) { /* */ } }
      this.oid = d.oid; this.pending = []; this.ids = { [d.cam]: this.camEl, [d.screen]: this.scrEl };
      const p = this.pc = new RTCPeerConnection({ iceServers: window.ICE || [] });
      p.onicecandidate = (e) => { if (e.candidate) this.send({ kind: 'ice', oid: d.oid, candidate: e.candidate }); };
      p.ontrack = (e) => {
        const el = this.ids[e.streams[0].id];
        if (!el || p !== this.pc) return;
        el.srcObject = e.streams[0];
        if (this.hooks.onVideo) this.hooks.onVideo(this.sid, true);
      };
      p.onconnectionstatechange = () => {
        if (p === this.pc && p.connectionState === 'failed' && this.hooks.onFail) this.hooks.onFail(this.sid);
      };
      try {
        await p.setRemoteDescription(d.sdp);
        await p.setLocalDescription(await p.createAnswer());
        if (p !== this.pc) return;
        this.send({ kind: 'answer', oid: d.oid, sdp: p.localDescription });
        for (const c of this.pending) { try { await p.addIceCandidate(c); } catch (e) { /* */ } }
        this.pending = [];
      } catch (e) { /* устаревшее предложение */ }
    } else if (d.kind === 'ice' && d.oid === this.oid && this.pc) {
      if (!this.pc.remoteDescription) this.pending.push(d.candidate);
      else { try { await this.pc.addIceCandidate(d.candidate); } catch (e) { /* */ } }
    }
  }

  close() {
    this.closed = true;
    clearInterval(this.ping);
    try { this.ws.close(); } catch (e) { /* */ }
    this.clear();
  }
}

function grabFrame(video, maxW = 1280) {
  if (!video || !video.videoWidth) return null;
  const cv = document.createElement('canvas');
  const k = Math.min(1, maxW / video.videoWidth);
  cv.width = Math.round(video.videoWidth * k); cv.height = Math.round(video.videoHeight * k);
  cv.getContext('2d').drawImage(video, 0, 0, cv.width, cv.height);
  return cv.toDataURL('image/jpeg', 0.7);
}
