/* Перетаскивание этапов: «Анимация» <-> группа «Реплики + Озвучка».
   Тянуть можно за любое место блока (мышью/пером) или за ручку ⋮⋮ (в том числе пальцем).
   Двигаются только элементы с классом .sortable-stage; группа едет целиком.
   Подключить один раз после загрузки страницы. */
(() => {
  const css = `
    #steps > .sortable-stage { position: relative; cursor: grab; user-select: none; -webkit-user-select: none;
      -webkit-user-drag: none; transition: transform .22s var(--ease, cubic-bezier(.22,1,.36,1)), box-shadow .2s, background-color .2s; }
    #steps > .sortable-stage * { cursor: inherit; -webkit-user-drag: none; }
    /* ручка ⋮⋮ не участвует в раскладке: стоит справа по центру, не сдвигая «4 Анимация» и «Реплики» */
    #steps > .sortable-stage > .stage-drag-grip { position: absolute; right: 8px; top: 50%; transform: translateY(-50%);
      margin: 0; padding: 4px 2px; line-height: 1; letter-spacing: -2px; touch-action: none; opacity: 0;
      color: var(--muted, #929294); transition: opacity .15s; z-index: 2; }
    #steps > .sortable-stage:hover > .stage-drag-grip, #steps > .sortable-stage.is-dragging > .stage-drag-grip,
    #steps > .sortable-stage > .stage-drag-grip:focus-visible { opacity: .8; }
    @media (hover: none) { #steps > .sortable-stage > .stage-drag-grip { opacity: .6; } }
    #steps > .sortable-stage.is-dragging { cursor: grabbing; transition: box-shadow .2s; z-index: 20;
      background: var(--strong, #242426); border-radius: var(--r-sm, 8px); box-shadow: 0 10px 26px rgba(0,0,0,.45); }
    #steps > .sortable-stage.is-dropping { z-index: 20; }
    @media (prefers-reduced-motion: reduce) { #steps > .sortable-stage { transition: none; } }`;
  const style = document.createElement('style');
  style.textContent = css;
  document.head.appendChild(style);

  const DURATION = 230;
  const THRESHOLD = 5;      // px: меньше — это обычный клик, не перетаскивание
  let busy = false;
  let suppressClick = false;

  const unitsOf = (c) => [...c.querySelectorAll(':scope > .sortable-stage')];

  function axisOf(units) {
    const a = units[0].getBoundingClientRect(), b = units[1].getBoundingClientRect();
    const vertical = Math.abs(b.top - a.top) >= Math.abs(b.left - a.left);
    return vertical
      ? { p: 'clientY', pos: r => r.top, size: r => r.height, t: v => `translateY(${v}px)` }
      : { p: 'clientX', pos: r => r.left, size: r => r.width, t: v => `translateX(${v}px)` };
  }

  function emitOrder(container) {
    const order = unitsOf(container).map(u => u.classList.contains('speech-stage-group') ? 'speech' : 'animation');
    container.dispatchEvent(new CustomEvent('stage-order-change', { bubbles: true, detail: { order } }));
  }

  function commit(container, units, moved, to) {
    if (!moved.isConnected || !container.isConnected) return;   // список перерисовали — ничего не переставляем
    units.forEach(u => { u.style.transition = 'none'; u.style.transform = ''; u.classList.remove('is-dragging', 'is-dropping'); });
    const rest = units.filter(u => u !== moved);
    const ref = rest[to] ? rest[to] : rest[rest.length - 1].nextSibling;
    container.insertBefore(moved, ref);
    void container.offsetHeight;
    units.forEach(u => { u.style.transition = ''; });
    emitOrder(container);
  }

  // старый код проекта мог включать нативный drag&drop (draggable=true на mousedown) — отключаем его для этих блоков
  document.addEventListener('dragstart', (e) => {
    if (e.target.closest && e.target.closest('#steps > .sortable-stage')) { e.preventDefault(); e.stopImmediatePropagation(); }
  }, true);

  // после перетаскивания гасим случайный клик по внутренним пунктам
  document.addEventListener('click', (e) => {
    if (suppressClick) { e.stopPropagation(); e.preventDefault(); }
  }, true);

  document.addEventListener('pointerdown', (e) => {
    if (busy || (e.pointerType === 'mouse' && e.button !== 0)) return;
    if (e.target.closest('button, a, input, select, textarea')) return;
    const unit = e.target.closest('#steps > .sortable-stage');
    if (!unit) return;
    const onGrip = !!e.target.closest('.stage-drag-grip');
    // пальцем — только за ручку, чтобы не ломать прокрутку
    if (e.pointerType === 'touch' && !onGrip) return;
    const container = unit.parentElement;
    const units = unitsOf(container);
    if (units.length < 2) return;

    const ax = axisOf(units);
    const rects = units.map(u => u.getBoundingClientRect());
    const from = units.indexOf(unit);
    const gap = Math.abs(ax.pos(rects[1]) - (ax.pos(rects[0]) + ax.size(rects[0])));
    const dragSize = ax.size(rects[from]);
    const dragStart0 = ax.pos(rects[from]);
    const first = ax.pos(rects[0]);
    const last = ax.pos(rects[rects.length - 1]) + ax.size(rects[rects.length - 1]);
    const startPointer = e[ax.p];
    const pid = e.pointerId;
    let dragging = false;
    let to = from;

    const move = (ev) => {
      if (ev.pointerId !== pid) return;
      let d = ev[ax.p] - startPointer;
      if (!dragging) {
        if (Math.abs(d) < THRESHOLD) return;
        dragging = true;
        busy = true;
        unit.classList.add('is-dragging');
        try { unit.setPointerCapture(pid); } catch (_) {}
      }
      // двигаем только в пределах всего списка этапов
      d = Math.max(first - dragStart0, Math.min(last - (dragStart0 + dragSize), d));
      unit.style.transform = ax.t(d) + ' scale(1.02)';

      // Меняемся местами, когда ПЕРЕДНИЙ край перетаскиваемого блока пересёк центр соседа.
      // (По центрам большой блок «Реплики+Озвучка» нельзя было опустить достаточно низко.)
      const dStart = dragStart0 + d, dEnd = dStart + dragSize;
      to = from;
      for (let i = from + 1; i < units.length; i++) {
        const oc = ax.pos(rects[i]) + ax.size(rects[i]) / 2;
        if (dEnd > oc) to = i; else break;
      }
      for (let i = from - 1; i >= 0; i--) {
        const oc = ax.pos(rects[i]) + ax.size(rects[i]) / 2;
        if (dStart < oc) to = i; else break;
      }

      units.forEach((u, i) => {
        if (i === from) return;
        let shift = 0;
        if (from < to && i > from && i <= to) shift = -(dragSize + gap);
        if (from > to && i >= to && i < from) shift = dragSize + gap;
        u.style.transform = shift ? ax.t(shift) : '';
      });
    };

    const end = (ev) => {
      if (ev.pointerId !== pid) return;
      document.removeEventListener('pointermove', move);
      document.removeEventListener('pointerup', end);
      document.removeEventListener('pointercancel', end);
      if (!dragging) return;                       // это был обычный клик
      try { unit.releasePointerCapture(pid); } catch (_) {}
      suppressClick = true;
      setTimeout(() => { suppressClick = false; }, 0);

      let final = 0;
      if (to > from) for (let i = from + 1; i <= to; i++) final += ax.size(rects[i]) + gap;
      if (to < from) for (let i = to; i < from; i++) final -= ax.size(rects[i]) + gap;
      unit.classList.remove('is-dragging');
      unit.classList.add('is-dropping');
      unit.style.transform = ax.t(final);
      setTimeout(() => { commit(container, units, unit, to); busy = false; }, DURATION);
    };

    document.addEventListener('pointermove', move);
    document.addEventListener('pointerup', end);
    document.addEventListener('pointercancel', end);
  });

  // Клавиатура: фокус на ⋮⋮ и стрелки вверх/вниз (или влево/вправо)
  document.addEventListener('keydown', (e) => {
    const grip = e.target.closest && e.target.closest('.stage-drag-grip');
    if (!grip || busy) return;
    const unit = grip.closest('.sortable-stage');
    const container = unit.parentElement;
    const units = unitsOf(container);
    const i = units.indexOf(unit);
    const prev = ['ArrowUp', 'ArrowLeft'].includes(e.key);
    const next = ['ArrowDown', 'ArrowRight'].includes(e.key);
    if (!prev && !next) return;
    e.preventDefault();
    if (prev && i > 0) container.insertBefore(unit, units[i - 1]);
    else if (next && i < units.length - 1) container.insertBefore(units[i + 1], unit);
    else return;
    emitOrder(container);
    grip.focus();
  });
})();
