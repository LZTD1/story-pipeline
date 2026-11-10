/* Generated animation code stays in an opaque, network-restricted frame. */
'use strict';
const PreviewRuntime = (() => {
  const policy = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; font-src data: blob:; media-src data: blob:; connect-src 'none'; frame-src 'none'; base-uri 'none'; form-action 'none'";
  const READY_TIMEOUT = 25000, REQUEST_TIMEOUT = 15000;
  function bridge(channel, origin) {
    const send = (data, transfer = []) => parent.postMessage({channel, ...data}, origin, transfer);
    const later = window.setTimeout.bind(window);       // настоящий таймер нужен мосту; сценам таймеры закрыты
    window.requestAnimationFrame = () => 0;
    window.cancelAnimationFrame = () => {};
    window.setInterval = () => 0;
    window.setTimeout = () => 0;
    window.addEventListener('error', e => send({type: 'error', error: e.message}));
    let reported = '';
    function issues() {
      const errors = window.STA_SCENE_ERRORS || {}, key = JSON.stringify(errors);
      if (key !== reported) { reported = key; send({type: 'issues', errors}); }
    }
    /* Пустой кадр — почти один цвет на всём холсте (затемнение в начале сцены, чёрный экран). */
    function frameStats() {
      const source = document.querySelector('canvas');
      if (!source) return {blank: false};
      const probe = document.createElement('canvas'); probe.width = 27; probe.height = 48;
      const g = probe.getContext('2d', {willReadFrequently: true});
      g.drawImage(source, 0, 0, 27, 48);
      const data = g.getImageData(0, 0, 27, 48).data, seen = new Set();
      let min = 255, max = 0;
      for (let i = 0; i < data.length; i += 4) {
        const v = (data[i] * 299 + data[i + 1] * 587 + data[i + 2] * 114) / 1000;
        if (v < min) min = v; if (v > max) max = v;
        seen.add((data[i] >> 4) + ',' + (data[i + 1] >> 4) + ',' + (data[i + 2] >> 4));
      }
      return {blank: seen.size <= 2 && max - min < 12, colors: seen.size, range: Math.round(max - min)};
    }
    window.addEventListener('message', async e => {
      if (e.source !== parent || e.origin !== origin || e.data?.channel !== channel) return;
      const {type, id, time} = e.data;
      try {
        if (type === 'render') {
          window.STA_RENDER(Number(time) || 0);
          issues();
          if (id) send({type: 'result', id});
        } else if (type === 'probe') {
          window.STA_RENDER(Number(time) || 0);
          issues();
          send({type: 'result', id, value: frameStats()});
        } else if (type === 'snapshot') {
          const canvas = document.querySelector('canvas');
          if (!canvas) throw Error('В анимации нет canvas');
          const bitmap = await createImageBitmap(canvas);
          send({type: 'result', id, bitmap}, [bitmap]);
        }
      } catch (error) { send({type: 'error', id, error: String(error?.message || error)}); }
    });
    window.addEventListener('DOMContentLoaded', async () => {
      try {
        if (typeof window.STA_RENDER !== 'function') throw Error('В анимации нет STA_RENDER(t)');
        document.querySelectorAll('audio,video').forEach(media => { media.pause(); media.muted = true; media.autoplay = false; });
        document.getAnimations?.().forEach(animation => animation.pause());
        window.STA_SET_SUBTITLES?.({enabled: false});
        // Шрифты надписей внутри кадра: ждём недолго, чтобы первый кадр не мерил текст запасным шрифтом.
        try {
          if (document.fonts?.load) await Promise.race([
            Promise.all([document.fonts.load('500 20px "Story Sans"'), document.fonts.load('700 20px "Story Sans"')]),
            new Promise(resolve => later(resolve, 1500))]);
        } catch {}
        send({type: 'ready', duration: Number(window.STA_DURATION), cues: window.STA_CUES?.() || [], engine: window.STA_ENGINE || null});
      } catch (error) { send({type: 'error', error: String(error?.message || error)}); }
    });
  }
  // crypto.randomUUID() существует только в защищённом контексте (HTTPS или localhost).
  // Сервер часто открывают по http://IP:порт — там вызов бросал TypeError до загрузки кадра,
  // и плеер оставался чёрным. getRandomValues доступен везде; Math.random — последний запас.
  function channelId() {
    try { if (typeof crypto.randomUUID === 'function') return crypto.randomUUID(); } catch {}
    const bytes = new Uint8Array(16);
    try { crypto.getRandomValues(bytes); }
    catch { for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256); }
    return Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('');
  }
  /* Шрифты приложения для надписей в кадре: кадр изолирован от сети, поэтому встраиваются в документ. */
  let fontCss = null;
  function fonts() {
    if (!fontCss) fontCss = Promise.all([['Story Sans', 500, 'story-sans-500.woff'], ['Story Sans', 700, 'story-sans-700.woff']].map(async ([family, weight, file]) => {
      const response = await fetch('/fonts/' + file);
      if (!response.ok) throw Error('font');
      const bytes = new Uint8Array(await response.arrayBuffer());
      let binary = '';
      for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
      return `@font-face{font-family:"${family}";font-weight:${weight};font-display:block;src:url(data:font/woff;base64,${btoa(binary)}) format("woff")}`;
    })).then(rules => rules.join('')).catch(() => { fontCss = null; return ''; });
    return fontCss;
  }
  let current = null, dispose = () => {}, generation = 0;
  function clear() { generation++; dispose(); dispose = () => {}; current = null; }
  function load(frame, canvas, html, onError, onIssues) {
    clear();
    const own = generation, channel = channelId(), pending = new Map();
    let sequence = 0, active = true, readyResolve, readyReject;
    const ready = new Promise((resolve, reject) => { readyResolve = resolve; readyReject = reject; });
    ready.catch(() => {});
    const readyTimer = setTimeout(() => readyReject(Error('Анимация не ответила за ' + READY_TIMEOUT / 1000 + ' с')), READY_TIMEOUT);
    const send = data => { try { frame.contentWindow?.postMessage({channel, ...data}, '*'); } catch {} };
    const request = data => new Promise((resolve, reject) => {
      if (!active) return reject(Error('Предпросмотр закрыт'));
      const id = ++sequence;
      const timer = setTimeout(() => { pending.delete(id); reject(Error('Анимация не ответила')); }, REQUEST_TIMEOUT);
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
      probe: time => request({type: 'probe', time}),
      snapshot: () => request({type: 'snapshot'}),
      /* Показать первый содержательный кадр: сцена может начинаться с затемнения, и в t=0 экран был бы чёрным. */
      async poster(times = [0, .2, .5, 1, 2, 3.5]) {
        for (const time of times) {
          const stats = await request({type: 'probe', time});
          if (!stats?.blank) return time;
        }
        send({type: 'render', time: 0});
        return 0;
      },
      sceneErrors: {},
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
        runtime.engine = data.engine || null;
        readyResolve(runtime);
      } else if (data.type === 'issues') {
        runtime.sceneErrors = data.errors && typeof data.errors === 'object' ? data.errors : {};
        try { onIssues?.(runtime.sceneErrors); } catch {}
      } else if (data.type === 'result' || data.type === 'error') {
        const entry = pending.get(data.id);
        if (entry) {
          clearTimeout(entry.timer); pending.delete(data.id);
          if (data.type === 'error') entry.reject(Error(data.error)); else entry.resolve(data.bitmap ?? data.value);
        } else if (data.type === 'error') {
          clearTimeout(readyTimer); readyReject(Error(data.error)); try { onError?.(String(data.error)); } catch {}
        } else data.bitmap?.close?.();
      }
    }
    window.addEventListener('message', receive);
    dispose = () => {
      active = false; clearTimeout(readyTimer);
      window.removeEventListener('message', receive);
      try { runtime.STA_AUDIO?.close?.(); } catch {}
      try { runtime.STA_AUDIO?.pause?.(); } catch {}
      readyReject(Error('Предпросмотр закрыт'));
      for (const {reject, timer} of pending.values()) { clearTimeout(timer); reject(Error('Предпросмотр закрыт')); }
      pending.clear();
      try { canvas.getContext('2d').clearRect(0, 0, canvas.width, canvas.height); } catch {}
    };
    // Never parse untrusted markup in the parent, even in an inert document.
    const guard = `(${bridge.toString()})(${JSON.stringify(channel)},${JSON.stringify(location.origin)});`;
    const sizing = 'html,body{width:540px!important;height:960px!important;margin:0!important;padding:0!important;overflow:hidden!important;min-width:0!important;min-height:0!important}';
    const write = css => {
      if (!active || own !== generation) return;
      try {
        frame.setAttribute('sandbox', 'allow-scripts');
        frame.srcdoc = `<!doctype html><html><head><meta http-equiv="Content-Security-Policy" content="${policy}"><script>${guard}<\/script><style>${sizing}${css}</style>` + html;
      } catch (error) { clearTimeout(readyTimer); readyReject(error); }
    };
    // Шрифты не блокируют показ дольше 2,5 с: без них надписи рисуются запасным шрифтом.
    Promise.race([fonts(), new Promise(resolve => setTimeout(() => resolve(''), 2500))]).then(write, () => write(''));
    return ready;
  }
  return {load, clear, current: () => current};
})();
