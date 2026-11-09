/* Generated animation code stays in an opaque, network-restricted frame. */
'use strict';
const PreviewRuntime = (() => {
  const policy = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data: blob:; media-src data: blob:; connect-src 'none'; frame-src 'none'; base-uri 'none'; form-action 'none'";
  function bridge(channel, origin) {
    const send = (data, transfer = []) => parent.postMessage({channel, ...data}, origin, transfer);
    window.requestAnimationFrame = () => 0;
    window.cancelAnimationFrame = () => {};
    window.setInterval = () => 0;
    window.setTimeout = () => 0;
    window.addEventListener('error', e => send({type: 'error', error: e.message}));
    window.addEventListener('message', async e => {
      if (e.source !== parent || e.origin !== origin || e.data?.channel !== channel) return;
      const {type, id, time} = e.data;
      try {
        if (type === 'render') {
          window.STA_RENDER(Number(time) || 0);
          if (id) send({type: 'result', id});
        } else if (type === 'snapshot') {
          const canvas = document.querySelector('canvas');
          if (!canvas) throw Error('В анимации нет canvas');
          const bitmap = await createImageBitmap(canvas);
          send({type: 'result', id, bitmap}, [bitmap]);
        }
      } catch (error) { send({type: 'error', id, error: String(error?.message || error)}); }
    });
    window.addEventListener('DOMContentLoaded', () => {
      try {
        if (typeof window.STA_RENDER !== 'function') throw Error('В анимации нет STA_RENDER(t)');
        document.querySelectorAll('audio,video').forEach(media => { media.pause(); media.muted = true; media.autoplay = false; });
        document.getAnimations?.().forEach(animation => animation.pause());
        window.STA_SET_SUBTITLES?.({enabled: false});
        send({type: 'ready', duration: Number(window.STA_DURATION), cues: window.STA_CUES?.() || []});
      } catch (error) { send({type: 'error', error: String(error?.message || error)}); }
    });
  }
  let current = null, dispose = () => {};
  function clear() { dispose(); current = null; }
  function load(frame, canvas, html, onError) {
    clear();
    const channel = crypto.randomUUID(), pending = new Map();
    let sequence = 0, active = true, readyResolve, readyReject;
    const ready = new Promise((resolve, reject) => { readyResolve = resolve; readyReject = reject; });
    const readyTimer = setTimeout(() => readyReject(Error('Анимация не ответила')), 10000);
    const send = data => frame.contentWindow.postMessage({channel, ...data}, '*');
    const request = data => new Promise((resolve, reject) => {
      if (!active) return reject(Error('Предпросмотр закрыт'));
      const id = ++sequence;
      const timer = setTimeout(() => { pending.delete(id); reject(Error('Анимация не ответила')); }, 10000);
      pending.set(id, {resolve, reject, timer});
      send({...data, id});
    });
    const runtime = {
      canvas,
      STA_RENDER(time) {
        if (!active) return;
        const ctx = canvas.getContext('2d');
        ctx.clearRect(0, 0, canvas.width, canvas.height);
        send({type: 'render', time});
      },
      check: time => request({type: 'render', time}),
      snapshot: () => request({type: 'snapshot'}),
    };
    current = runtime;
    function receive(e) {
      if (!active || e.source !== frame.contentWindow || e.origin !== 'null' || e.data?.channel !== channel) return;
      const data = e.data;
      if (data.type === 'ready') {
        clearTimeout(readyTimer);
        runtime.STA_DURATION = Number.isFinite(data.duration) && data.duration > 0 ? data.duration : 0;
        const cues = Array.isArray(data.cues) ? data.cues.filter(c => c && typeof c.key === 'string' && typeof c.text === 'string' && Number.isFinite(c.start) && Number.isFinite(c.end)) : [];
        runtime.STA_CUES = () => cues;
        readyResolve(runtime);
      } else if (data.type === 'result' || data.type === 'error') {
        const entry = pending.get(data.id);
        if (entry) {
          clearTimeout(entry.timer); pending.delete(data.id);
          if (data.type === 'error') entry.reject(Error(data.error)); else entry.resolve(data.bitmap);
        } else if (data.type === 'error') {
          clearTimeout(readyTimer); readyReject(Error(data.error)); onError(String(data.error));
        } else data.bitmap?.close?.();
      }
    }
    window.addEventListener('message', receive);
    dispose = () => {
      active = false; clearTimeout(readyTimer);
      window.removeEventListener('message', receive);
      runtime.STA_AUDIO?.pause?.();
      readyReject(Error('Предпросмотр закрыт'));
      for (const {reject, timer} of pending.values()) { clearTimeout(timer); reject(Error('Предпросмотр закрыт')); }
      pending.clear(); canvas.getContext('2d').clearRect(0, 0, canvas.width, canvas.height);
    };
    // Never parse untrusted markup in the parent, even in an inert document.
    const guard = `(${bridge.toString()})(${JSON.stringify(channel)},${JSON.stringify(location.origin)});`;
    const sizing = 'html,body{width:540px!important;height:960px!important;margin:0!important;padding:0!important;overflow:hidden!important;min-width:0!important;min-height:0!important}';
    frame.setAttribute('sandbox', 'allow-scripts');
    frame.srcdoc = `<!doctype html><html><head><meta http-equiv="Content-Security-Policy" content="${policy}"><script>${guard}<\/script><style>${sizing}</style>` + html;
    return ready;
  }
  return {load, clear, current: () => current};
})();
