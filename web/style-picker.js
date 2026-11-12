'use strict';
/* Выбор визуального решения проекта:
   • шаг «Стиль» — три варианта от ИИ карточками с палитрой, один становится стилем истории;
   • шаг «Анимация» — модальное окно техник отрисовки с анимированным превью и уровень анимации. */
(() => {
  let styles = [], details = [], fallback = 'flat', chosen = fallback, level = 'medium', pending = null, saving = 0;   // fallback — стиль по умолчанию из каталога сервера
  const ROLE_HINT = {bg: 'фон', surface: 'поверхности', primary: 'основной', secondary: 'дополнительный', accent: 'акцент', ink: 'контур', shadow: 'тень', highlight: 'свет'};
  const VALUE = {light: 'светлый ключ', mid: 'средний ключ', dark: 'тёмный ключ'};
  const styleOf = id => styles.find(s => s.id === id) || styles.find(s => s.id === fallback) || styles[0] || {id: 'flat', name: 'Моушн-дизайн', tagline: ''};

  /* ---------- шаг «Анимация»: техника и уровень ---------- */
  function paintChoice() {
    const style = styleOf(chosen);
    $('#motionStyle').value = style.id;
    $('#motionStyleName').textContent = style.name;
    $('#motionStyleTagline').textContent = style.tagline || '';
    const thumb = $('#motionStyleThumb');
    if (style.poster && thumb.getAttribute('src') !== style.poster) thumb.src = style.poster;
    $$('#detailLevel button').forEach(b => b.setAttribute('aria-checked', String(b.dataset.level === level)));
    $('#detailHint').textContent = details.find(d => d.id === level)?.hint || '';
  }
  async function save() {
    if (!S.story) return;
    const sid = S.story.id, token = ++saving;
    try {
      const r = await api(`/api/stories/${sid}/anim/options`, {method: 'POST', body: {motionStyle: chosen, detailLevel: level}});
      if (S.story?.id === sid && token === saving) { S.story.motionStyle = r.motionStyle; S.story.detailLevel = r.detailLevel; }
    } catch (e) { toast('Выбор не сохранён: ' + e.message, 'err'); }
  }
  function renderLevels() {
    $('#detailLevel').innerHTML = details.map(d => `<button type="button" role="radio" data-level="${esc(d.id)}" aria-checked="false" title="${esc(d.hint)}">${esc(d.name)}</button>`).join('');
    $$('#detailLevel button').forEach(b => b.onclick = () => { if (level === b.dataset.level) return; level = b.dataset.level; paintChoice(); save(); });
  }
  function renderModal() {
    $('#styleModalGrid').innerHTML = styles.map(s => `
      <button type="button" class="style-tile" data-style="${esc(s.id)}" aria-pressed="false">
        <span class="style-tile-media"><img src="${esc(s.preview)}" alt="Пример анимации в стиле «${esc(s.name)}»" loading="lazy" width="216" height="384" data-poster="${esc(s.poster)}"></span>
        <span class="style-tile-body"><b>${esc(s.name)}</b><small>${esc(s.tagline)}</small></span>
        <span class="style-tile-mark">✓ выбран</span>
      </button>`).join('');
    $$('#styleModalGrid .style-tile').forEach(tile => {
      const img = tile.querySelector('img');
      // Если анимированное превью не загрузилось, показываем статичный кадр, а не пустую плитку.
      img.onerror = () => { if (img.dataset.poster && img.getAttribute('src') !== img.dataset.poster) img.src = img.dataset.poster; };
      tile.onclick = () => { pending = tile.dataset.style; markModal(); };
      tile.ondblclick = () => { pending = tile.dataset.style; applyModal(); };
    });
  }
  function markModal() {
    $$('#styleModalGrid .style-tile').forEach(t => { const on = t.dataset.style === pending; t.setAttribute('aria-pressed', String(on)); t.classList.toggle('is-selected', on); });
    const style = styleOf(pending);
    $('#styleModalStatus').textContent = pending === chosen ? `Сейчас выбран: ${style.name}` : `Будет выбран: ${style.name}`;
    $('#styleModalApply').textContent = pending === chosen ? 'Оставить этот стиль' : `Выбрать «${style.name}»`;
  }
  function applyModal() {
    const changed = pending && pending !== chosen;
    if (pending) chosen = pending;
    $('#styleModal').hidden = true;
    paintChoice();
    if (changed) { save(); toast(`Визуальный стиль: ${styleOf(chosen).name}. Он будет использован при следующей генерации.`, 'ok'); }
  }
  $('#btnMotionStyle').onclick = () => {
    if (!styles.length) return toast('Список стилей ещё загружается', 'warn');
    if (!$('#styleModalGrid').children.length) renderModal();
    pending = chosen; markModal();
    $('#styleModal').hidden = false;
    $('#styleModalGrid .style-tile.is-selected')?.focus();
  };
  $('#styleModalApply').onclick = applyModal;

  /* ---------- шаг «Стиль»: три карточки ---------- */
  const cards = document.createElement('div'); cards.id = 'styleCards'; cards.className = 'style-cards';
  const direction = $('#styleEditor .style-direction'), result = $('#styleEditor .style-result');
  (direction || $('#styleEditor')).after(cards);
  if (direction) $('#styleEditor').insertBefore(cards, result || null);
  if (result) {
    // Полный текст стиля нужен моделям и для точечной правки; автору достаточно карточек.
    const box = document.createElement('details'); box.className = 'style-text-box';
    const summary = document.createElement('summary'); summary.textContent = 'Текст выбранного стиля';
    result.before(box); box.append(summary, result);
  }
  /* Мини-сцена из цветов палитры: видно, как роли работают вместе. */
  function art(p) {
    const c = role => esc(p[role] || '#888888');
    return `<svg viewBox="0 0 180 112" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <rect width="180" height="112" fill="${c('bg')}"/>
      <circle cx="138" cy="30" r="26" fill="${c('highlight')}" opacity=".22"/><circle cx="138" cy="30" r="13" fill="${c('highlight')}"/>
      <path d="M0 78 Q40 46 84 66 T180 54 V112 H0Z" fill="${c('secondary')}"/>
      <path d="M0 88 Q60 74 110 84 T180 80 V112 H0Z" fill="${c('surface')}"/>
      <path d="M104 84 V58 l17-13 17 13 v26Z" fill="${c('shadow')}" stroke="${c('ink')}" stroke-width="2" stroke-linejoin="round"/>
      <rect x="116" y="64" width="10" height="11" rx="1.5" fill="${c('accent')}"/>
      <ellipse cx="52" cy="98" rx="15" ry="3.5" fill="${c('shadow')}" opacity=".55"/>
      <path d="M43 97 V73 q0-9 9-9 t9 9 V97Z" fill="${c('primary')}" stroke="${c('ink')}" stroke-width="2" stroke-linejoin="round"/>
      <circle cx="52" cy="55" r="9.5" fill="${c('highlight')}" stroke="${c('ink')}" stroke-width="2"/>
      <circle cx="68" cy="80" r="4.5" fill="${c('accent')}" stroke="${c('ink')}" stroke-width="1.5"/>
    </svg>`;
  }
  function card(option, index, selected) {
    const palette = Object.fromEntries(option.palette.map(item => [item.role, item.hex]));
    const main = option.mainColor || {}, rows = [['Приём', option.signature], ['Опора в сценарии', option.anchor], ['Свет', option.light], ['Формы', option.shapes], ['Герои', option.characters], ['Мир', option.world], ['Движение', option.motion], ['Цвет по ходу истории', option.colorScript], ['Избегать', option.avoid]].filter(r => r[1]);
    return `<article class="style-card${selected ? ' is-selected' : ''}" data-option="${index}">
      <div class="style-card-art">${art(palette)}<span class="style-card-num">${index + 1}</span></div>
      <div class="style-card-body">
        <h3>${esc(option.name)}</h3>
        <p class="style-card-tagline">${esc(option.tagline || '')}</p>
        <div class="style-main"><i style="background:${esc(main.hex || palette.primary)}"></i><span><small>Основной цвет</small><b>${esc(main.name || 'основной')}</b><code>${esc((main.hex || palette.primary || '').toUpperCase())}</code></span></div>
        <div class="style-swatches" role="list" aria-label="Палитра">${option.palette.map(item => `<span role="listitem" class="style-swatch" tabindex="0" title="${esc(item.title)} · ${esc(item.name)} · ${esc(item.hex.toUpperCase())}${item.use ? ' — ' + esc(item.use) : ''}"><i style="background:${esc(item.hex)}"></i><small>${esc(ROLE_HINT[item.role] || item.role)}</small></span>`).join('')}</div>
        <div class="style-chips"><span class="part-chip">${esc(VALUE[option.valueKey] || 'средний ключ')}</span>${(option.mood || []).map(m => `<span class="part-chip">${esc(m)}</span>`).join('')}</div>
        ${option.warnings?.length ? `<p class="style-card-warn tiny">Проверьте читаемость: ${esc(option.warnings.join('; '))}.</p>` : ''}
        <details class="style-card-more"><summary>Подробнее о стиле</summary><dl>${rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('')}</dl>
          <ul class="style-card-palette">${option.palette.map(item => `<li><i style="background:${esc(item.hex)}"></i><b>${esc(item.name)}</b><code>${esc(item.hex.toUpperCase())}</code><span>${esc(item.use || item.title)}</span></li>`).join('')}</ul></details>
        <button type="button" class="btn ${selected ? 'btn-ghost' : 'btn-primary'} btn-block" data-choose="${index}" ${selected ? 'disabled' : ''}>${selected ? '✓ Этот стиль выбран' : 'Выбрать этот стиль'}</button>
      </div></article>`;
  }
  function renderOptions() {
    const set = S.story?.styleOptions, options = set?.options || [];
    if (!S.story) { cards.innerHTML = ''; return; }
    if (!options.length) {
      const data = S.story.visualStyleData;
      cards.innerHTML = data?.paletteInfo?.length
        ? `<p class="style-cards-head muted tiny">Текущий стиль проекта:</p>${card({...data, palette: data.paletteInfo}, 0, true)}`
        : `<div class="style-cards-empty"><b>${S.story.visualStyle ? 'Стиль проекта задан текстом' : 'Стиль ещё не выбран'}</b><p class="muted tiny">Нажмите «Сгенерировать стили»: ИИ прочитает сценарий и предложит три разных решения с палитрой, светом и описанием героев. ${S.story.visualStyle ? 'Текущий текст стиля сохранится, пока вы не выберете новый вариант.' : ''}</p></div>`;
      return;
    }
    cards.innerHTML = (set.world ? `<p class="style-cards-head muted tiny"><b>Мир истории:</b> ${esc(set.world)}</p>` : '')
      + `<div class="style-cards-grid">${options.map((o, i) => card(o, i, set.selected === i)).join('')}</div>`;
    $$('#styleCards [data-choose]').forEach(button => button.onclick = () => choose(+button.dataset.choose, button));
  }
  async function choose(index, button) {
    if (!S.story) return;
    const sid = S.story.id, current = (S.story.visualStyle || '').trim(), set = S.story.styleOptions;
    const known = (set?.options || []).some(o => o.text.trim() === current);
    if (current && !known && !(await uiConfirm('Текущий текст стиля будет заменён выбранным вариантом. Продолжить?', {title: 'Заменить стиль?', ok: 'Заменить'}))) return;
    busy(button, true, 'Сохраняю…');
    try {
      const r = await api(`/api/stories/${sid}/anim/style`, {method: 'POST', body: {selectOption: index}});
      if (S.story?.id !== sid) return;
      S.story.visualStyle = r.style; S.story.visualStyleData = r.data; S.story.styleOptions.selected = r.selected;
      $('#styleText').value = r.style;
      $('#styleStatus').textContent = `Выбран стиль «${r.data.name}». Он общий для всех частей; текст можно поправить ниже.`;
      renderOptions();
      window.renderPartChips?.();
      toast(`Стиль «${r.data.name}» выбран`, 'ok');
    } catch (e) { busy(button, false); toast(e.message, 'err', 7000); }
  }

  window.stylePicker = {
    catalog(data) { styles = data.styles || []; details = data.details || []; if (styles.some(s => s.id === data.defaultStyle)) fallback = data.defaultStyle; renderLevels(); paintChoice(); },
    restore() {
      chosen = styles.some(s => s.id === S.story?.motionStyle) ? S.story.motionStyle : styleOf(fallback).id;
      level = details.some(d => d.id === S.story?.detailLevel) ? S.story.detailLevel : 'medium';
      paintChoice(); renderOptions();
    },
    options: () => ({motionStyle: chosen, motionDepth: 'web-vector', detailLevel: level}),
    renderOptions,
  };
  if (S.motionCatalog) window.stylePicker.catalog(S.motionCatalog);
  window.stylePicker.restore();
})();
