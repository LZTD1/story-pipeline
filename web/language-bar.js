'use strict';
/* Языки озвучки и субтитров: галочки «Русский» / «English» (что озвучивать) и переключатель,
   какой язык сейчас открыт. Реплики, голоса, озвучка, субтитры и видео каждого языка хранятся
   отдельно; переключатель лишь показывает нужный язык в тех же шагах. */
(() => {
  const LANGS = [['ru', 'Русский', 'RU'], ['en', 'English', 'EN']];
  const bars = [];
  let saving = false, translatingAnim = false;
  const attempted = new Set();

  function bar(where, place = 'prepend') {
    const host = typeof where === 'string' ? document.querySelector(where) : where;
    if (!host) return;
    const box = document.createElement('div');
    box.className = 'lang-bar';
    box.innerHTML = `
      <span class="lang-bar-label">Языки озвучки и субтитров</span>
      <span class="lang-checks">${LANGS.map(([lang, title]) => `<label class="lang-check"><input type="checkbox" data-lang-check="${lang}"> ${title}</label>`).join('')}</span>
      <span class="segmented lang-switch" role="radiogroup" aria-label="Открытый язык">${LANGS.map(([lang, title, short]) => `<button type="button" role="radio" data-lang-open="${lang}" title="Показать: ${title}">${short}</button>`).join('')}</span>
      <button type="button" class="btn btn-ghost btn-sm" data-lang-translate hidden title="Перевести реплики с русского на английский (модель распределения голосов)">Перевести с русского</button>
      <span class="lang-note muted tiny" role="status"></span>`;
    if (place === 'before') host.before(box); else if (place === 'after') host.after(box); else host.prepend(box);
    bars.push(box);
  }
  bar('[data-panel="voice"] .panel-head', 'after');
  bar('#cuesCard');
  bar('[data-panel="subtitles"] .panel-head', 'after');
  bar('[data-panel="render"] .render-box');

  const untranslated = () => S.cues.filter(c => c.untranslated).length;
  function render() {
    const story = S.story, chosen = storyLanguages(story), busy = translatingAnim || !!window.speechWorkflow?.translating?.();
    const missing = S.lang === 'en' ? untranslated() : 0;
    for (const box of bars) {
      box.hidden = !story;
      box.querySelectorAll('[data-lang-check]').forEach(input => { input.checked = chosen.includes(input.dataset.langCheck); input.disabled = saving; });
      const sw = box.querySelector('.lang-switch');
      sw.hidden = chosen.length < 2;
      sw.querySelectorAll('[data-lang-open]').forEach(b => {
        b.setAttribute('aria-checked', String(b.dataset.langOpen === S.lang));
        b.disabled = !chosen.includes(b.dataset.langOpen);
      });
      const translate = box.querySelector('[data-lang-translate]');
      translate.hidden = S.lang !== 'en' || !S.cues.length;
      translate.disabled = busy;
      translate.textContent = busy ? 'Переводим…' : missing ? `Перевести с русского (${missing})` : 'Перевести заново';
      const note = box.querySelector('.lang-note');
      note.textContent = busy ? 'Реплики переводятся на английский…'
        : missing ? `Нужен перевод: ${missing} — английский текст появится после перевода`
        : chosen.length > 1 ? `Открыт: ${LANG_TITLE[S.lang]} · у каждого языка свои реплики, голоса, озвучка, субтитры и видео` : '';
    }
  }

  async function setLanguages(list) {
    if (!S.story || saving) return;
    if (!list.length) { toast('Отметьте хотя бы один язык', 'warn'); return render(); }
    const sid = S.story.id, previous = storyLanguages();
    saving = true; S.story.speechLanguages = list; render();
    try {
      const result = await api(`/api/stories/${sid}/speech/languages`, { method: 'POST', body: { languages: list } });
      if (S.story?.id === sid) S.story.speechLanguages = result.languages;
    } catch (e) {
      if (S.story?.id === sid) S.story.speechLanguages = previous;
      toast(e.message.includes('Неизвестное действие') || e.message.includes('Неизвестный маршрут') ? 'Сервер не обновлён: перезапустите его' : e.message, 'err');
    } finally { saving = false; }
    if (S.story?.id !== sid) return;
    if (!storyLanguages().includes(S.lang)) await open(storyLanguages()[0]);
    else render();
    window.refreshSteps?.();
    window.dispatchEvent(new CustomEvent('speech-languages', { detail: { languages: storyLanguages() } }));
  }

  /** Открыть язык: реплики, голоса, дорожки, субтитры и тайминги ролика переключаются на него. */
  async function open(lang) {
    if (!S.story || lang === S.lang) return render();
    if (typeof ttsRunning !== 'undefined' && ttsRunning) { toast('Дождитесь окончания озвучки', 'warn'); return render(); }
    S.lang = lang;
    localStorage.setItem(`speech-lang:${S.story.id}`, lang);
    stopPreviewAudio?.(); previewAudio?.clear?.(); window.voicePlayback?.dispose?.(); window.voicePlayback = null;
    S.assign = {};
    window.dispatchEvent(new CustomEvent('speech-language-change', { detail: { lang } }));
    render();
    try {
      if (window.speechWorkflow?.editing()) await window.speechWorkflow.reload();
      else await loadCurrentAnim(S.viewedAnimId);
    } catch (e) { toast(e.message, 'err'); }
    renderCueList(); renderVoiceTable(); renderAnimSide();
    window.refreshSteps?.();
    render();
  }

  /* Порядок «Сначала анимация»: реплики берутся из ролика, английский текст хранится у ролика. */
  async function translateAnimation(all = false) {
    if (!S.story || !S.viewedAnimId || S.lang !== 'en' || translatingAnim) return;
    const sid = S.story.id, aid = S.viewedAnimId;
    const targets = S.cues.filter(c => all || c.untranslated);
    if (!targets.length) return;
    translatingAnim = true; render();
    TaskStatus.progress('translate', 'Перевод реплик на английский', 30);
    try {
      const result = await api(`/api/stories/${sid}/translate`, { method: 'POST', body: { cues: targets.map(c => ({ key: c.key, text: plainCue(c.text) })), model: window.stageModel?.('voices') || '' } });
      if (S.story?.id !== sid || S.viewedAnimId !== aid || S.lang !== 'en') return;
      for (const cue of S.cues) {
        const text = result.texts?.[cue.key];
        if (text) { cue.text = text; delete cue.untranslated; delete cue.speech; }
      }
      await saveVoiceAssignments();
      TaskStatus.done('translate', `Переведено реплик: ${Object.keys(result.texts || {}).length}`);
      toast('Реплики переведены на английский. Проверьте текст, назначьте английские голоса и озвучьте.', 'ok', 7000);
      await loadCurrentAnim(aid);
      renderCueList(); renderVoiceTable();
    } catch (e) {
      TaskStatus.fail('translate', 'Перевод реплик: ошибка');
      toast('Перевод на английский: ' + e.message, 'err', 9000);
    } finally { translatingAnim = false; render(); }
  }

  async function translate(all) {
    if (window.speechWorkflow?.editing()) {
      const keys = all ? S.cues.map(c => c.key) : null;
      if (all && !(await uiConfirm('Все английские реплики будут переведены с русского заново. Ваши правки английского текста пропадут, изменённые реплики нужно будет озвучить заново.', { title: 'Перевести заново?', ok: 'Перевести заново' }))) return;
      return window.speechWorkflow.translate(keys);
    }
    if (all && !(await uiConfirm('Все английские реплики ролика будут переведены с русского заново. Ваши правки английского текста пропадут.', { title: 'Перевести заново?', ok: 'Перевести заново' }))) return;
    return translateAnimation(all);
  }

  document.addEventListener('change', e => {
    const input = e.target.closest?.('[data-lang-check]');
    if (!input) return;
    const chosen = new Set(storyLanguages());
    if (input.checked) chosen.add(input.dataset.langCheck); else chosen.delete(input.dataset.langCheck);
    setLanguages(['ru', 'en'].filter(l => chosen.has(l)));
  });
  document.addEventListener('click', e => {
    const opener = e.target.closest?.('[data-lang-open]');
    if (opener && !opener.disabled) { open(opener.dataset.langOpen); return; }
    const translateButton = e.target.closest?.('[data-lang-translate]');
    if (translateButton && !translateButton.disabled) translate(!untranslated());
  });

  // Английские реплики ролика без перевода переводятся сами — один раз за сеанс для каждой версии.
  window.addEventListener('studio-player-ready', () => {
    render();
    if (!S.story || S.lang !== 'en' || window.speechWorkflow?.editing() || !untranslated()) return;
    const mark = `${S.story.id}:${S.viewedAnimId}`;
    if (attempted.has(mark)) return;
    attempted.add(mark);
    translateAnimation(false);
  });
  /* Шаг «Анимация» при порядке «Сначала озвучка»: под какую длительность строится ролик. */
  const timing = document.createElement('p');
  timing.className = 'lang-timing muted tiny'; timing.hidden = true;
  document.querySelector('#btnGenAnim')?.after(timing);
  function renderTiming() {
    const langs = storyLanguages();
    timing.hidden = !S.story || S.story.workflowMode !== 'voice-first';
    timing.textContent = langs.length > 1
      ? 'Тайминги анимации — среднее русской и английской озвучки каждой реплики. Затем ролик сам подстраивается под голос каждого языка: русское и английское видео идут в темпе своей речи.'
      : `Тайминги анимации — по ${langs[0] === 'en' ? 'английской' : 'русской'} озвучке.`;
  }
  for (const name of ['studio-context', 'speech-language-change', 'voice-status', 'speech-translate']) window.addEventListener(name, render);
  for (const name of ['studio-context', 'speech-languages']) window.addEventListener(name, renderTiming);
  window.speechLanguage = { open, setLanguages, render, translate };
  render();
})();
