'use strict';
/* Общие элементы интерфейса без зависимостей:
   SVG-иконки, собственные диалоги вместо prompt/confirm и статус задач во вкладке браузера. */
(() => {
  const svg = (body, extra = '') => `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"${extra}>${body}</svg>`;
  const ICONS = {
    brand: svg('<rect x="6" y="2.5" width="12" height="19" rx="2.8"/><path d="M10.4 9.2v5.6l4.6-2.8z" fill="currentColor" stroke="none"/>'),
    projects: svg('<rect x="3.5" y="3.5" width="7" height="7" rx="1.6"/><rect x="13.5" y="3.5" width="7" height="7" rx="1.6"/><rect x="3.5" y="13.5" width="7" height="7" rx="1.6"/><rect x="13.5" y="13.5" width="7" height="7" rx="1.6"/>'),
    settings: svg('<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2.2"/><circle cx="9" cy="17" r="2.2"/>'),
    plus: svg('<path d="M12 5v14M5 12h14"/>'),
    logout: svg('<path d="M12 3.5v7.5"/><path d="M6.6 6.9a7.6 7.6 0 1 0 10.8 0"/>'),
    more: svg('<circle cx="5.5" cy="12" r="1.8" fill="currentColor" stroke="none"/><circle cx="12" cy="12" r="1.8" fill="currentColor" stroke="none"/><circle cx="18.5" cy="12" r="1.8" fill="currentColor" stroke="none"/>'),
    chevron: svg('<path d="M6.5 9.5l5.5 5.5 5.5-5.5"/>'),
    ai: svg('<path d="M12 3.5l1.9 4.6 4.6 1.9-4.6 1.9L12 16.5l-1.9-4.6L5.5 10l4.6-1.9z"/><path d="M18.5 15.5l.8 1.9 1.9.8-1.9.8-.8 1.9-.8-1.9-1.9-.8 1.9-.8z"/>'),
    server: svg('<rect x="4" y="4" width="16" height="6.5" rx="1.6"/><rect x="4" y="13.5" width="16" height="6.5" rx="1.6"/><path d="M8 7.2h.01M8 16.8h.01"/>'),
    pc: svg('<rect x="3.5" y="4" width="17" height="11.5" rx="1.8"/><path d="M9 20h6M12 15.5V20"/>'),
    voice: svg('<path d="M4 10v4M8 6.5v11M12 3.5v17M16 7.5v9M20 10.5v3"/>'),
    accounts: svg('<circle cx="12" cy="8.2" r="3.7"/><path d="M4.5 20c.6-3.9 3.6-6 7.5-6s6.9 2.1 7.5 6"/>'),
    copy: svg('<rect x="8.5" y="8.5" width="11" height="11" rx="2"/><path d="M15.5 8.5V6a1.5 1.5 0 0 0-1.5-1.5H6A1.5 1.5 0 0 0 4.5 6v8A1.5 1.5 0 0 0 6 15.5h2.5"/>'),
    check: svg('<path d="M5 12.5l4.5 4.5L19 7.5"/>'),
    expand: svg('<path d="M4.5 9V4.5H9M15 4.5h4.5V9M19.5 15v4.5H15M9 19.5H4.5V15"/>'),
    close: svg('<path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/>'),
    redo: svg('<path d="M19 12a7 7 0 1 1-2.05-4.95"/><path d="M19.5 4.5v4h-4"/>'),
    grip: svg('<circle cx="9" cy="6.5" r="1.3" fill="currentColor" stroke="none"/><circle cx="15" cy="6.5" r="1.3" fill="currentColor" stroke="none"/><circle cx="9" cy="12" r="1.3" fill="currentColor" stroke="none"/><circle cx="15" cy="12" r="1.3" fill="currentColor" stroke="none"/><circle cx="9" cy="17.5" r="1.3" fill="currentColor" stroke="none"/><circle cx="15" cy="17.5" r="1.3" fill="currentColor" stroke="none"/>'),
    help: svg('<circle cx="12" cy="12" r="8.5"/><path d="M9.6 9.4a2.5 2.5 0 0 1 4.8.9c0 1.7-2.4 2.1-2.4 3.7M12 17h.01"/>'),
  };
  window.ICONS = ICONS;
  window.icon = name => ICONS[name] || '';
  // Значки в разметке: <span data-icon="plus"></span> — вместо символов, которых нет в шрифте.
  for (const el of document.querySelectorAll('[data-icon]')) el.insertAdjacentHTML('afterbegin', ICONS[el.dataset.icon] || '');

  /* ---------- Режим для продвинутых: технические детали скрыты по умолчанию ---------- */
  const advanced = () => localStorage.getItem('ui-advanced') === '1';
  document.body.classList.toggle('advanced', advanced());
  const toggle = document.querySelector('#setAdvanced');
  if (toggle) {
    toggle.checked = advanced();
    toggle.addEventListener('change', () => {
      try { localStorage.setItem('ui-advanced', toggle.checked ? '1' : '0'); } catch {}
      document.body.classList.toggle('advanced', toggle.checked);
    });
  }

  /* ---------- Диалоги ---------- */
  function uiDialog({title = '', text = '', html = '', input = null, ok = 'OK', cancel = 'Отмена', danger = false, wide = false} = {}) {
    return new Promise(resolve => {
      const dialog = document.createElement('dialog');
      dialog.className = 'ui-dialog' + (wide ? ' ui-dialog-wide' : '');
      const form = document.createElement('form');
      form.method = 'dialog';
      form.innerHTML = `<h3 class="ui-dialog-title"></h3><div class="ui-dialog-body"></div><div class="ui-dialog-actions"></div>`;
      form.querySelector('h3').textContent = title;
      const body = form.querySelector('.ui-dialog-body');
      if (text) { const p = document.createElement('p'); p.className = 'ui-dialog-text'; p.textContent = text; body.append(p); }
      if (html) body.insertAdjacentHTML('beforeend', html);
      let field = null;
      if (input) {
        const label = document.createElement('label'); label.className = 'field';
        label.innerHTML = '<span></span>';
        label.firstChild.textContent = input.label || '';
        field = document.createElement(input.multiline ? 'textarea' : 'input');
        if (input.multiline) { field.rows = input.rows || 12; field.spellcheck = false; }
        field.value = input.value || ''; field.placeholder = input.placeholder || ''; field.maxLength = input.maxLength || 200;
        label.append(field); body.append(label);
      }
      const actions = form.querySelector('.ui-dialog-actions');
      if (cancel) {
        const no = document.createElement('button'); no.type = 'button'; no.className = 'btn btn-ghost'; no.textContent = cancel;
        no.onclick = () => dialog.close('cancel'); actions.append(no);
      }
      const yes = document.createElement('button'); yes.type = 'submit'; yes.value = 'ok';
      yes.className = 'btn ' + (danger ? 'btn-danger' : 'btn-primary'); yes.textContent = ok; actions.append(yes);
      dialog.append(form);
      document.body.append(dialog);
      dialog.addEventListener('close', () => {
        const accepted = dialog.returnValue === 'ok';
        resolve(accepted ? (field ? field.value : true) : null);
        dialog.remove();
      });
      dialog.addEventListener('click', e => { if (e.target === dialog) dialog.close('cancel'); });
      dialog.showModal();
      // Длинный диалог открывается с начала, а не прокрученным к кнопке «Готово».
      (field || yes).focus({ preventScroll: true });
      dialog.scrollTop = 0;
      if (field) field.select();
    });
  }
  window.uiDialog = uiDialog;

  /* ---------- автосохранение: «Сохраняем…» → «Сохранено ✓» ---------- */
  window.saveIndicator = (anchor, id) => {
    let el = document.getElementById(id);
    if (!el) {
      el = document.createElement('span');
      el.id = id; el.className = 'save-state'; el.setAttribute('role', 'status');
      anchor.after(el);
    }
    return (state, message = '') => {
      el.dataset.state = state;
      el.textContent = state === 'saving' ? 'Сохраняем…' : state === 'saved' ? 'Сохранено ✓' : state === 'error' ? `Не сохранено: ${message}` : '';
    };
  };
  window.uiConfirm = (text, options = {}) => uiDialog({title: options.title || 'Подтвердите', text, ok: options.ok || 'Продолжить', danger: !!options.danger, html: options.html || ''}).then(Boolean);
  window.uiPrompt = (title, value = '', options = {}) => uiDialog({title, input: {label: options.label || '', value, placeholder: options.placeholder || ''}, ok: options.ok || 'Сохранить', text: options.text || ''});

  /* ---------- Статус задач во вкладке браузера ---------- */
  const tasks = new Map();          // id -> {label, percent, since}
  let base = document.title || 'Story Studio';
  let notice = null;                // {text, kind} — итог задачи, пока вкладка не просмотрена
  let noticeTimer = 0;
  const favicon = document.querySelector('link[rel="icon"]');
  const originalIcon = favicon?.href || '';
  let lastIcon = '';

  function drawIcon(kind, percent) {
    const canvas = document.createElement('canvas'); canvas.width = canvas.height = 64;
    const ctx = canvas.getContext('2d');
    ctx.lineCap = 'round';
    ctx.lineWidth = 10;
    ctx.strokeStyle = '#3a3a3e';
    ctx.beginPath(); ctx.arc(32, 32, 24, 0, Math.PI * 2); ctx.stroke();
    if (kind === 'busy') {
      ctx.strokeStyle = '#dfbd75';
      const start = -Math.PI / 2;
      const part = percent == null ? 0.25 : Math.max(0.04, Math.min(1, percent / 100));
      const offset = percent == null ? (Date.now() / 600) % (Math.PI * 2) : 0;
      ctx.beginPath(); ctx.arc(32, 32, 24, start + offset, start + offset + part * Math.PI * 2); ctx.stroke();
    } else {
      ctx.fillStyle = kind === 'done' ? '#6bc89e' : '#e69595';
      ctx.beginPath(); ctx.arc(32, 32, 29, 0, Math.PI * 2); ctx.fill();
      ctx.strokeStyle = '#111112'; ctx.lineWidth = 8;
      ctx.beginPath();
      if (kind === 'done') { ctx.moveTo(19, 33); ctx.lineTo(28, 42); ctx.lineTo(45, 23); }
      else { ctx.moveTo(32, 17); ctx.lineTo(32, 36); ctx.moveTo(32, 47); ctx.lineTo(32, 47.5); }
      ctx.stroke();
    }
    return canvas.toDataURL('image/png');
  }
  function setIcon(href) {
    if (!favicon || href === lastIcon) return;
    lastIcon = href; favicon.href = href;
  }
  function render() {
    const list = [...tasks.values()].sort((a, b) => a.since - b.since);
    let title = base;
    if (list.length) {
      const main = list.find(t => t.percent != null) || list[0];
      const more = list.length > 1 ? ` (+${list.length - 1})` : '';
      title = `${main.percent != null ? Math.floor(main.percent) + '%' : '⏳'} · ${main.label}${more} · ${base}`;
      setIcon(drawIcon('busy', main.percent));
    } else if (notice) {
      title = `${notice.kind === 'done' ? '✓' : '⚠'} ${notice.text} · ${base}`;
      setIcon(drawIcon(notice.kind, 100));
    } else setIcon(originalIcon);
    if (document.title !== title) document.title = title;
    window.dispatchEvent(new CustomEvent('task-status', {detail: {tasks: list, notice}}));
  }
  function finish(kind, id, text) {
    tasks.delete(id);
    notice = {text, kind};
    clearTimeout(noticeTimer);
    // Итог висит во вкладке, пока её не откроют; если вкладка на экране — несколько секунд.
    if (document.visibilityState === 'visible') noticeTimer = setTimeout(clearNotice, 6000);
    render();
  }
  function clearNotice() { notice = null; render(); }
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible' && notice && !tasks.size) { clearTimeout(noticeTimer); noticeTimer = setTimeout(clearNotice, 4000); }
  });
  setInterval(() => { if ([...tasks.values()].some(t => t.percent == null)) render(); }, 700);
  window.TaskStatus = {
    setBase(title) { base = title || 'Story Studio'; render(); },
    progress(id, label, percent = null) {
      const old = tasks.get(id);
      tasks.set(id, {id, label, percent: percent == null || !Number.isFinite(+percent) ? null : Math.max(0, Math.min(100, +percent)), since: old?.since || Date.now()});
      if (notice) { notice = null; clearTimeout(noticeTimer); }
      render();
    },
    done(id, text) { finish('done', id, text); },
    fail(id, text) { finish('error', id, text); },
    clear(id) { if (tasks.delete(id)) render(); },
    has: id => tasks.has(id),
    list: () => [...tasks.values()],
  };
})();
