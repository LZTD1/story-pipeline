'use strict';
(() => {
  const step=document.createElement('button');step.type='button';step.className='step';step.dataset.step='9';step.innerHTML='<i>♫</i>Аудио';step.onclick=()=>{if(!S.story)return showTab('library');showTab('content');showStep(9);};$('.step[data-step="8"]').before(step);
  const panel=document.createElement('div');panel.className='panel';panel.dataset.panel='audio';
  panel.innerHTML=`<div class="panel-head"><h2>Музыка и эффекты</h2><p>ИИ создаёт контракт, сервер отдельно рендерит музыку через FluidSynth и эффекты через Pedalboard/DSP. Каналы можно слушать и регулировать независимо.</p></div><div id="audioPlayerSlot"></div><section class="studio-guide"><h3>1. Выберите музыку</h3><div class="studio-toolbar"><label class="field"><span>Настроение</span><select id="audioMood"><option value="calm">Спокойная</option><option value="warm">Тёплая</option><option value="tense">Напряжённая</option><option value="space">Космическая</option></select></label><button class="btn btn-primary" id="audioVariants">Создать 3 варианта</button><button class="btn btn-ghost" id="audioSilence">Без музыки</button></div><div id="audioVariantList"></div></section><section class="studio-guide"><h3>2. Расставьте эффекты</h3><p>Эффекты синтетические, не реалистичные записи. Время задаётся по итоговому таймлайну после озвучки.</p><div class="studio-toolbar"><label class="field"><span>Эффект</span><select id="audioEffectType"><option value="hit">Удар / акцент</option><option value="step">Шорох / шаг</option><option value="wind">Шум / ветер</option><option value="bell">Звон</option><option value="whoosh">Переход / свист</option></select></label><label class="field"><span>Начало, с</span><input id="audioEffectTime" type="number" min="0" step="0.1" value="0"></label><label class="field"><span>Длительность, с</span><input id="audioEffectDuration" type="number" min="0.1" max="15" step="0.1" value="0.5"></label><button class="btn btn-primary" id="audioAddEffect">Добавить эффект</button></div><div id="audioEffectsList"></div></section><button class="btn btn-primary" id="audioSave">Сохранить аудио для этой части</button><p id="audioEditorStatus" role="status"></p>`;
  $('[data-panel="subtitles"]').after(panel);
  panel.querySelector('.panel-head p').textContent='ИИ генерирует только эффекты. Для музыки создайте английский промпт по сюжету, откройте Suno и загрузите получившийся MP3. Музыка и эффекты остаются отдельными каналами.';
  const aiControls=document.createElement('section');aiControls.className='studio-guide';aiControls.innerHTML='<label class="field"><span>ИИ музыки и эффектов</span><select id="audioAiModel"></select></label><label class="field"><span>Пожелания к музыке и эффектам</span><textarea id="audioAiDirection" rows="3" placeholder="Например: лёгкая фантастическая музыка, без хоррора. Акценты на остановках времени, тихая музыка под диктором."></textarea></label>';
  panel.querySelector('.panel-head').after(aiControls);
  $('#audioVariants').textContent='ИИ: создать только эффекты';
  $('#audioMood').closest('label').hidden=true;
  const effectsSection=$('#audioEffectsList').closest('section');
  effectsSection.querySelector('.studio-toolbar').remove();
   effectsSection.querySelector('p').remove();
  const level=document.createElement('label');level.className='field';level.innerHTML='<span>Насыщенность эффектов</span><select id="effectsLevel"><option value="low">Низкая — деликатные акценты</option><option value="medium" selected>Средняя — выразительные и умеренные</option><option value="high">Высокая — широкие, сложные, красивые</option></select>';effectsSection.prepend(level);
  effectsSection.querySelector('h3').textContent='1. Звуковые эффекты';
  effectsSection.prepend($('#audioVariants'));
  const musicSection=$('#audioVariantList').closest('section');
  musicSection.querySelector('h3').textContent='2. Фоновая музыка из Suno';
  effectsSection.after(musicSection);
  $('#audioAiModel').closest('label').querySelector('span').textContent='ИИ эффектов';
  $('#audioAiDirection').closest('label').querySelector('span').textContent='Пожелания к эффектам';
  $('#audioAiDirection').placeholder='Например: тихий скрип двери и шаги, без случайных ударов под речь.';
  const suno=document.createElement('div');
  suno.innerHTML='<label class="field"><span>ИИ промпта для Suno</span><select id="sunoModel"></select></label><label class="field"><span>Пожелания к музыке</span><textarea id="sunoDirection" rows="2" placeholder="Например: немного юмора и загадки, спокойный темп, без хоррора"></textarea></label><button id="sunoGenerate" class="btn btn-primary">Создать английский промпт по сюжету</button><label class="field"><span>Промпт для Suno — музыка без слов</span><textarea id="sunoPrompt" rows="6" maxlength="4000" placeholder="Здесь появится английский промпт. Его можно отредактировать."></textarea></label><div class="row-btns"><button id="sunoCopy" class="btn btn-ghost">Скопировать промпт</button><a class="btn btn-ghost" href="https://suno.com/create" target="_blank" rel="noopener noreferrer">Открыть Suno</a><label class="btn btn-primary">Загрузить MP3<input id="sunoUpload" type="file" accept=".mp3,audio/mpeg" hidden></label></div><p class="muted">В Suno включите Instrumental — без вокала. Музыка начнётся с начала ролика; длинный трек обрежется по длительности видео, короткий закончится без зацикливания.</p><p id="sunoStatus" role="status"></p>';
  musicSection.querySelector('h3').after(suno);
  const workspace=document.createElement('div');workspace.className='audio-workspace';
  const preview=document.createElement('div');preview.className='audio-preview';
  const controls=document.createElement('div');controls.className='audio-controls';
  panel.querySelector('.panel-head').after(workspace);
  workspace.append(preview,controls);preview.append($('#audioPlayerSlot'));
  controls.append(aiControls,effectsSection,musicSection,$('#audioSave'),$('#audioEditorStatus'));
  function fillAudioModels(){const select=$('#audioAiModel'),saved=select.value||localStorage.getItem('audio-ai-model')||S.settings.animModel;select.innerHTML=[...new Set([saved,...S.models,S.settings.animModel,S.settings.chatModel].filter(Boolean))].map(m=>modelOption(m,S.settings.animModel)).join('');select.value=saved;select.onchange=()=>localStorage.setItem('audio-ai-model',select.value);}
  function fillSunoModels(){const select=$('#sunoModel'),saved=select.value||localStorage.getItem('suno-prompt-model')||S.settings.chatModel;select.innerHTML=[...new Set([saved,...S.models,S.settings.chatModel].filter(Boolean))].map(m=>modelOption(m,S.settings.chatModel)).join('');select.value=saved;select.onchange=()=>localStorage.setItem('suno-prompt-model',select.value);}
  window.addEventListener('studio-models',()=>{fillAudioModels();fillSunoModels();});fillAudioModels();fillSunoModels();
  let generating=false;
  let config={variants:[],selected:null,effects:[]},key='',dirty=false;
  window.audioProject=()=>config;
  function load(){const current=`${S.story?.id}:${$('#animPart').value}`;if(current===key)return;if(pending)flush();audioSaved?.('');frame().contentWindow?.STA_AUDIO?.pause?.();key=current;config=structuredClone(S.story?.audioProjects?.[$('#animPart').value]||{variants:[],selected:null,effects:[]});$('#sunoPrompt').value=config.musicPrompt||'';dirty=false;render();}
  function preloadSelected(){frame().contentWindow?.STA_AUDIO?.preload?.().catch(e=>console.warn('Audio preload:',e));}
  // Автосохранение: каждое изменение сохраняется само через мгновение, кнопка «Сохранить» не нужна.
  let pending=null;
  function changed(){
    dirty=true;render();
    if(!S.story)return;
    clearTimeout(pending?.timer);
    pending={sid:S.story.id,part:$('#animPart').value,timer:setTimeout(()=>flush(),700)};
    audioSaved('saving');
  }
  async function flush(){
    if(!pending)return;
    const {sid,part}=pending;clearTimeout(pending.timer);pending=null;
    try{await save(sid,part);if(key===`${sid}:${part}`&&!pending)audioSaved('saved');}
    catch(e){if(key===`${sid}:${part}`)audioSaved('error',e.message);}
  }
  window.addEventListener('pagehide',()=>{if(!pending)return;const {sid,part}=pending;pending=null;
    fetch(`/api/stories/${sid}/audio-project/${part}`,{method:'POST',keepalive:true,headers:{'Content-Type':'application/json'},body:JSON.stringify({project:config})}).catch(()=>{});});
  function render(){
     $('#audioVariantList').innerHTML=config.variants.map((v,i)=>`<div class="row-btns"><b>${config.selected===v.id?'✓ ':''}Вариант ${i+1} · ${esc(v.name||v.mood)}</b>${v.audioUrl?`<audio controls preload="none" data-stem-volume="music" src="${esc(v.previewUrl||v.audioUrl)}"></audio>`:`<button class="btn btn-ghost btn-sm" data-listen="${v.id}">Слушать</button>`}<button class="btn btn-primary btn-sm" data-select="${v.id}">Выбрать</button></div>`).join('')+(config.variants.some(v=>v.audioUrl)?'<p class="muted tiny">Мини-плеер — прослушать трек отдельно. В ролике звучит трек с ✓; громкость — в микшере.</p>':'')||'Вариантов пока нет. Музыка не добавлена.';
    $$('[data-select]',panel).forEach(b=>b.onclick=()=>{config.selected=b.dataset.select;changed();});
    $$('[data-listen]',panel).forEach(b=>b.onclick=async()=>{const saved=config.selected;config.selected=b.dataset.listen;await frame().contentWindow?.STA_AUDIO?.play?.(+$('#seek').value);config.selected=saved;$('#audioEditorStatus').textContent='Прослушивание варианта. Для добавления в ролик нажмите «Выбрать».';});
      const clock=t=>`${Math.floor(t/60)}:${String(Math.floor(t%60)).padStart(2,'0')}`;
      $('#audioEffectsList').innerHTML=`${config.stems?.effectsUrl?`<audio controls preload="none" data-stem-volume="effects" src="${esc(config.stems.effectsUrl)}"></audio>`:''}${config.effects.map((e,i)=>`<article class="effect-card"><div class="effect-copy"><b>${esc(String(e.name||'Звук события').slice(0,80))}</b><span>${clock(Number(e.time))} · ${Number(e.duration).toFixed(1)} с · ${esc(e.type||'эффект')}</span></div><div class="effect-actions"><button class="icon-btn" data-effect-play="${i}" aria-label="Прослушать эффект">▶</button><button class="icon-btn" data-remove="${i}" aria-label="Удалить эффект">×</button></div></article>`).join('')||'<p class="muted">Эффекты не добавлены</p>'}`;
      $$('[data-effect-play]',panel).forEach(b=>b.onclick=()=>{const effect=config.effects[+b.dataset.effectPlay];$('#seek').value=effect.time;$('#seek').dispatchEvent(new Event('input'));if(!playing)$('#btnPlay').click();});
    $$('[data-remove]',panel).forEach(b=>b.onclick=()=>{config.effects.splice(+b.dataset.remove,1);config.stems={};changed();});
     $$('[data-volume]',panel).forEach(b=>b.onchange=()=>{config.effects[+b.dataset.volume].volume=+b.value;config.stems={};changed();});
     $$('[data-stem-volume]',panel).forEach(a=>{a.volume=+(a.dataset.stemVolume==='music'?$('#musicVolume').value:$('#effectsVolume').value);a.onplay=()=>{$$('audio[data-stem-volume]').forEach(o=>{if(o!==a)o.pause();});if(playing)$('#btnPlay').click();};});
     preloadSelected();
  }
  $('#audioVariants').onclick=async()=>{
    if(generating)return;
    if(!S.story||!S.viewedAnimId)return toast('Откройте сохранённый ролик перед генерацией аудио','warn');
    if(frame().contentWindow?.STA_TIMELINE_PENDING)return toast('Дождитесь синхронизации озвучки','warn');
    generating=true;$('#audioVariants').disabled=true;const sid=S.story.id,part=$('#animPart').value,anim=S.viewedAnimId;
    TaskStatus.progress('audio-fx',`Эффекты ч.${part}`,null);let ok=false;
    try{
      const job=await api(`/api/stories/${sid}/audio-generate/${part}`,{method:'POST',body:{effectsLevel:$('#effectsLevel').value,model:$('#audioAiModel').value,animationId:anim,duration:+$('#seek').max,cues:S.cues,timeMap:frame().contentWindow?.STA_TIME_MAP||[],direction:$('#audioAiDirection').value}});
      let result=job;
      while(['queued','running'].includes(result.status)){
        $('#audioEditorStatus').textContent=result.message+' · '+result.model+'. Ожидаем ИИ; точный срок неизвестен.';
        await new Promise(resolve=>setTimeout(resolve,2500));result=await api(`/api/stories/${sid}/audio-jobs/${job.id}`);
      }
      if(result.status==='error')throw Error(result.message);
      if(S.story?.id!==sid||$('#animPart').value!==part||S.viewedAnimId!==anim)return toast('Аудио готово для другого ролика; откройте его и повторите запрос статуса','warn');
      config={...config,effects:result.result.effects,stems:result.result.stems,effectsEngine:result.result.effectsEngine,duration:result.result.duration,animationId:anim};changed();await save();
      $('#audioEditorStatus').textContent='ИИ создал и сохранил '+config.effects.length+' эффектов. Загруженная музыка и промпт не изменены.';ok=true;
    }catch(e){$('#audioEditorStatus').textContent='Генерация не завершена: '+e.message+'. Предыдущий аудиопроект не удалён.';}
    finally{generating=false;$('#audioVariants').disabled=false;if(ok)TaskStatus.done('audio-fx',`Эффекты ч.${part} готовы`);else TaskStatus.fail('audio-fx',`Эффекты ч.${part}: ошибка`);}
  };
  $('#audioSilence').onclick=()=>{config.selected=null;frame().contentWindow?.STA_AUDIO?.pause?.();changed();};
  async function save(sid=S.story?.id,part=$('#animPart').value){if(!sid)return;if(pending&&pending.sid===sid&&pending.part===part){clearTimeout(pending.timer);pending=null;}const snapshot=structuredClone(config);await api(`/api/stories/${sid}/audio-project/${part}`,{method:'POST',body:{project:snapshot}});if(S.story?.id===sid){S.story.audioProjects||={};S.story.audioProjects[part]=snapshot;}if(key===`${sid}:${part}`)dirty=false;}
  $('#audioSave').hidden=true;
  const audioSaved=saveIndicator($('#audioSave'),'audioSaved');
  $('#sunoPrompt').oninput=()=>{config.musicPrompt=$('#sunoPrompt').value;changed();};
  $('#sunoCopy').onclick=async()=>{const input=$('#sunoPrompt');try{if(navigator.clipboard?.writeText)await navigator.clipboard.writeText(input.value);else{input.focus();input.select();if(!document.execCommand('copy'))throw Error('Выделите и скопируйте текст вручную');}$('#sunoStatus').textContent='Промпт скопирован. Вставьте его в Suno и включите Instrumental.';}catch(e){input.focus();input.select();$('#sunoStatus').textContent=e.message;}};
  $('#sunoGenerate').onclick=async()=>{if(!S.story||!S.viewedAnimId)return toast('Откройте сохранённый ролик','warn');const context=key,sid=S.story.id,part=$('#animPart').value;$('#sunoGenerate').disabled=true;try{let job=await api(`/api/stories/${sid}/audio-generate/${part}`,{method:'POST',body:{mode:'music-prompt',animationId:S.viewedAnimId,duration:+$('#seek').max,model:$('#sunoModel').value,direction:$('#sunoDirection').value}});while(['queued','running'].includes(job.status)){if(key===context)$('#sunoStatus').textContent=job.message;await new Promise(r=>setTimeout(r,2000));job=await api(`/api/stories/${sid}/audio-jobs/${job.id}`);}if(job.status==='error')throw Error(job.message);if(key!==context)return;if(!job.result.musicPrompt)throw Error('Дождитесь завершения генерации эффектов и повторите');config.musicPrompt=job.result.musicPrompt;$('#sunoPrompt').value=config.musicPrompt;changed();await save();$('#sunoStatus').textContent='Промпт готов и сохранён. Скопируйте его в Suno.';}catch(e){$('#sunoStatus').textContent=e.message;}finally{$('#sunoGenerate').disabled=false;}};
  $('#sunoUpload').onchange=async()=>{const file=$('#sunoUpload').files[0];if(!file||!S.story)return;const context=key,sid=S.story.id,part=$('#animPart').value;try{if(file.size>50*1024*1024)throw Error('Максимальный размер MP3 — 50 МБ');$('#sunoStatus').textContent='Загружаем и проверяем MP3…';const result=await api(`/api/stories/${sid}/music-upload/${part}`,{method:'POST',body:file,raw:true});if(key!==context)return;config.variants.push({...result.variant,name:file.name});config.selected=result.variant.id;changed();await save();$('#sunoStatus').textContent='MP3 загружен, выбран и сохранён. Музыка добавлена на задний фон.';}catch(e){$('#sunoStatus').textContent=e.message;}finally{$('#sunoUpload').value='';}};
  window.addEventListener('studio-context',load);window.addEventListener('studio-player-ready',load);$('#animPart').addEventListener('change',load);
  window.addEventListener('beforeunload',e=>{if(dirty&&!pending){e.preventDefault();e.returnValue='';}});load();
})();
