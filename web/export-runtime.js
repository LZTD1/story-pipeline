// Runs in an isolated, network-blocked render page before generated scripts.
(() => {
  let clock = 0;
  Date.now = () => clock * 1000;
  try { Object.defineProperty(performance, 'now', {value: () => clock * 1000}); } catch {}
  window.requestAnimationFrame = () => 0;
  window.cancelAnimationFrame = () => {};
  window.setTimeout = window.setInterval = () => 0;
  window.open = () => null;
  let seed = 1;
  Math.random = () => ((seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0) / 4294967296);
  // Keep logical coordinates at 540×960, but rasterize every path at 2×.
  const proto = HTMLCanvasElement.prototype;
  const width = Object.getOwnPropertyDescriptor(proto, 'width');
  const height = Object.getOwnPropertyDescriptor(proto, 'height');
  const getContext = proto.getContext;
  const scaled = new WeakSet();
  const transform = CanvasRenderingContext2D.prototype.setTransform;
  const reset = CanvasRenderingContext2D.prototype.resetTransform;
  const drawImage = CanvasRenderingContext2D.prototype.drawImage;
  for (const [name, prop] of [['width', width], ['height', height]]) {
    Object.defineProperty(proto, name, {get() { return prop.get.call(this) / (scaled.has(this) ? 2 : 1); },
      set(value) { prop.set.call(this, value * (scaled.has(this) ? 2 : 1));
        if (scaled.has(this)) transform.call(getContext.call(this, '2d'), 2, 0, 0, 2, 0, 0); }});
  }
  proto.getContext = function(type, ...args) {
    const ctx = getContext.call(this, type, ...args);
    if (type === '2d' && ctx && !scaled.has(this)) {
      const w = width.get.call(this), h = height.get.call(this);
      width.set.call(this, w * 2); height.set.call(this, h * 2); scaled.add(this);
      transform.call(ctx, 2, 0, 0, 2, 0, 0);
    }
    return ctx;
  };
  CanvasRenderingContext2D.prototype.setTransform = function(...args) {
    if (!scaled.has(this.canvas)) return transform.apply(this, args);
    const a = args.length === 1 ? [args[0].a ?? 1, args[0].b ?? 0, args[0].c ?? 0, args[0].d ?? 1, args[0].e ?? 0, args[0].f ?? 0] : args;
    return transform.apply(this, a.map(v => v * 2));
  };
  // getTransform() отдаёт логическую матрицу (без внутреннего 2×). Иначе сцена, которая
  // запоминает матрицу (const BASE = g.getTransform()) и потом делает g.setTransform(BASE),
  // получила бы 4× и в видео остался бы только левый верхний угол кадра.
  const getTransform = CanvasRenderingContext2D.prototype.getTransform;
  CanvasRenderingContext2D.prototype.getTransform = function() {
    const m = getTransform.call(this);
    return scaled.has(this.canvas) ? new DOMMatrix([m.a / 2, m.b / 2, m.c / 2, m.d / 2, m.e / 2, m.f / 2]) : m;
  };
  CanvasRenderingContext2D.prototype.resetTransform = function() {
    return scaled.has(this.canvas) ? transform.call(this, 2, 0, 0, 2, 0, 0) : reset.call(this);
  };
  CanvasRenderingContext2D.prototype.drawImage = function(image, ...args) {
    if (image instanceof HTMLCanvasElement && scaled.has(image)) {
      if (args.length === 2) args.push(image.width, image.height);
      else if (args.length === 8) args = args.map((v, i) => i < 4 ? v * 2 : v);
    }
    return drawImage.call(this, image, ...args);
  };
  window.setupOfflineExport = p => {
    if (typeof window.STA_RENDER !== 'function') throw Error('В анимации нет STA_RENDER(t)');
    document.querySelectorAll('audio,video').forEach(m => { m.pause(); m.muted = true; });
    document.querySelectorAll('input,button,select').forEach(n => n.remove());
    document.getAnimations().forEach(a => a.pause());
    const style = document.createElement('style');
    style.textContent = 'html,body{width:540px!important;height:960px!important;margin:0!important;padding:0!important;overflow:hidden!important}canvas,svg{max-width:540px;max-height:960px}';
    document.head.append(style);
    const scene = document.querySelector('canvas,svg');
    if (!scene) throw Error('В анимации нет Canvas или SVG');
    scene.style.width = '540px'; scene.style.height = '960px';
    window.STA_SET_SUBTITLES?.({enabled:false});
    const render = window.STA_RENDER.bind(window);
    const overlay = document.createElement('canvas');
    overlay.width = 540; overlay.height = 960;
    overlay.style.cssText = 'position:fixed;inset:0;width:540px;height:960px;z-index:2147483647;pointer-events:none';
    document.body.append(overlay);
    const g = overlay.getContext('2d');
    const mapTime = t => {
      let offset = 0;
      for (const s of p.timeMap || []) {
        if (t < s.start) return t - offset;
        if (t < s.end) return s.oldStart + (t - s.start) * (s.oldEnd - s.oldStart) / (s.end - s.start);
        offset = s.end - s.oldEnd;
      }
      return t - offset;
    };
    window.renderOfflineFrame = t => {
      clock = t; seed = 1;
      document.getAnimations().forEach(a => { a.pause(); a.currentTime = mapTime(t) * 1000; });
      render(mapTime(t));
      g.clearRect(0, 0, 540, 960);
      if (p.subtitles?.enabled) StudioRuntime.subtitles(g, p.subtitles, p.cues, t);
    };
    const canvases = [...document.querySelectorAll('canvas')].filter(c => c !== overlay);
    window.offlineDirectCanvas = canvases.length === 1 && !document.querySelector('svg') && typeof VideoEncoder === 'function';
    // Some Windows/GPU setups expose VideoEncoder without H.264: then the
    // renderer falls back to the lossless screenshot path instead of failing.
    window.offlineDirectSupported = async () => {
      try {
        return !!(await VideoEncoder.isConfigSupported({codec:'avc1.64002a', width:1080, height:1920, bitrate:32000000,
          framerate:60, latencyMode:'quality', avc:{format:'annexb'}})).supported;
      } catch { return false; }
    };
    window.encodeOfflineChunk = async ({start, end, fps}) => {
      if (!window.offlineDirectCanvas) throw Error('Прямое кодирование недоступно для этой сцены');
      const config = {codec:'avc1.64002a', width:1080, height:1920, bitrate:32000000,
        framerate:fps, latencyMode:'quality', avc:{format:'annexb'}};
      if (!(await VideoEncoder.isConfigSupported(config)).supported) throw Error('H.264 WebCodecs недоступен');
      // OffscreenCanvas bypasses the logical-coordinate compatibility wrapper:
      // these are physical 1080×1920 pixels, not an upscaled screenshot.
      const output = new OffscreenCanvas(1080, 1920), ctx = output.getContext('2d', {alpha:false});
      const packets = []; let error;
      const encoder = new VideoEncoder({output:chunk => {
        const bytes = new Uint8Array(chunk.byteLength); chunk.copyTo(bytes); packets.push(bytes);
      }, error:e => { error = e; }});
      encoder.configure(config);
      try {
        for (let index = start; index < end; index++) {
          window.renderOfflineFrame(index / fps);
          ctx.fillStyle = '#000'; ctx.fillRect(0, 0, 1080, 1920);
          ctx.drawImage(canvases[0], 0, 0, 1080, 1920);
          ctx.drawImage(overlay, 0, 0, 1080, 1920);
          const frame = new VideoFrame(output, {timestamp:Math.round((index - start) * 1e6 / fps), duration:Math.round(1e6 / fps)});
          encoder.encode(frame, {keyFrame:index === start}); frame.close();
          if (encoder.encodeQueueSize >= 8) await encoder.flush();
          if (error) throw error;
          if ((index - start) % 15 === 0) await window.exportProgress(index + 1);
        }
        await encoder.flush();
        if (error) throw error;
        // Return compressed H.264, never PNG or full-frame RGBA over CDP.
        const blob = new Blob(packets, {type:'video/h264'});
        return await new Promise((resolve, reject) => {
          const reader = new FileReader(); reader.onload = () => resolve(reader.result.split(',')[1]);
          reader.onerror = reject; reader.readAsDataURL(blob);
        });
      } finally { encoder.close(); }
    };
    window.renderOfflineFrame(0);
  };
})();
