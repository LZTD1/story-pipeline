'use strict';
(() => {
  const step=document.createElement('span');step.className='step';step.dataset.step='9';step.innerHTML='<i>♫</i>Аудио';step.onclick=()=>showStep(9);$('.step[data-step="8"]').before(step);
  const panel=document.createElement('div');panel.className='panel';panel.dataset.panel='audio';
  panel.innerHTML=`<div class="panel-head"><h2>Музыка и эффекты</h2><p>Добавляются отдельно от анимации. Локальный процедурный синтез: без ИИ и внешних сервисов. Для каждой части свой выбор.</p></div><div id="audioPlayerSlot"></div><section class="studio-guide"><h3>1. Выберите музыку</h3><div class="studio-toolbar"><label class="field"><span>Настроение</span><select id="audioMood"><option value="calm">Спокойная</option><option value="warm">Тёплая</option><option value="tense">Напряжённая</option><option value="space">Космическая</option></select></label><button class="btn btn-primary" id="audioVariants">Создать 3 варианта</button><button class="btn btn-ghost" id="audioSilence">Без музыки</button><button class="btn btn-ghost" id="audioStop">Остановить прослушивание</button></div><div id="audioVariantList"></div></section><section class="studio-guide"><h3>2. Расставьте эффекты</h3><p>Эффекты синтетические, не реалистичные записи. Время задаётся по итоговому таймлайну после озвучки.</p><div class="studio-toolbar"><label class="field"><span>Эффект</span><select id="audioEffectType"><option value="hit">Удар / акцент</option><option value="step">Шорох / шаг</option><option value="wind">Шум / ветер</option><option value="bell">Звон</option><option value="whoosh">Переход / свист</option></select></label><label class="field"><span>Начало, с</span><input id="audioEffectTime" type="number" min="0" step="0.1" value="0"></label><label class="field"><span>Длительность, с</span><input id="audioEffectDuration" type="number" min="0.1" max="15" step="0.1" value="0.5"></label><button class="btn btn-primary" id="audioAddEffect">Добавить эффект</button></div><div id="audioEffectsList"></div></section><button class="btn btn-primary" id="audioSave">Сохранить аудио для этой части</button><p id="audioEditorStatus" role="status"></p>`;
  $('[data-panel="subtitles"]').after(panel);
  panel.querySelector('.panel-head p').textContent='ИИ создаёт музыкальную партитуру и расставляет эффекты по сценарию, коду сцены и итоговым таймкодам. Движок синтезирует звук по проверенному контракту. Это не просмотр видео моделью и не реалистичные аудиосэмплы.';
  const aiControls=document.createElement('section');aiControls.className='studio-guide';aiControls.innerHTML='<label class="field"><span>ИИ музыки и эффектов</span><select id="audioAiModel"></select></label><label class="field"><span>Пожелания к музыке и эффектам</span><textarea id="audioAiDirection" rows="3" placeholder="Например: лёгкая фантастическая музыка, без хоррора. Акценты на остановках времени, тихая музыка под диктором."></textarea></label>';
  panel.querySelector('.panel-head').after(aiControls);
  $('#audioVariants').textContent='ИИ: создать 3 варианта и эффекты';
  $('#audioMood').closest('label').hidden=true;
  function fillAudioModels(){const select=$('#audioAiModel'),saved=select.value||localStorage.getItem('audio-ai-model')||S.settings.animModel;select.innerHTML=[...new Set([saved,...S.models,S.settings.animModel,S.settings.chatModel].filter(Boolean))].map(m=>`<option value="${esc(m)}">${esc(m)}</option>`).join('');select.value=saved;select.onchange=()=>localStorage.setItem('audio-ai-model',select.value);}
  window.addEventListener('studio-models',fillAudioModels);fillAudioModels();
  let generating=false;
  let config={variants:[],selected:null,effects:[]},key='',dirty=false;
  window.audioProject=()=>config;
  function load(){const current=`${S.story?.id}:${$('#animPart').value}`;if(current===key)return;frame().contentWindow?.STA_AUDIO?.pause?.();key=current;config=structuredClone(S.story?.audioProjects?.[$('#animPart').value]||{variants:[],selected:null,effects:[]});dirty=false;render();}
  function changed(){dirty=true;$('#audioEditorStatus').textContent='Есть несохранённые изменения. Выбранный звук уже применяется к плееру и экспорту; сохраните его для следующего открытия.';render();}
  function render(){
    $('#audioVariantList').innerHTML=config.variants.map((v,i)=>`<div class="row-btns"><b>${config.selected===v.id?'✓ ':''}Вариант ${i+1} · ${esc(v.name||v.mood)}</b><button class="btn btn-ghost btn-sm" data-listen="${v.id}">Слушать</button><button class="btn btn-primary btn-sm" data-select="${v.id}">Выбрать</button></div>`).join('')||'Вариантов пока нет. Музыка не добавлена.';
    $$('[data-select]',panel).forEach(b=>b.onclick=()=>{config.selected=b.dataset.select;changed();});
    $$('[data-listen]',panel).forEach(b=>b.onclick=async()=>{const saved=config.selected;config.selected=b.dataset.listen;await frame().contentWindow?.STA_AUDIO?.play?.(+$('#seek').value);config.selected=saved;$('#audioEditorStatus').textContent='Прослушивание варианта. Для добавления в ролик нажмите «Выбрать».';});
    $('#audioEffectsList').innerHTML=config.effects.map((e,i)=>`<div class="row-btns"><span>${esc(e.type)} · ${e.time} с · ${e.duration} с</span><label>Громкость <input type="range" min="0" max="1" step=".05" value="${e.volume}" data-volume="${i}"></label><button class="btn btn-ghost btn-sm" data-remove="${i}">Удалить</button></div>`).join('')||'Эффекты не добавлены.';
    $$('[data-remove]',panel).forEach(b=>b.onclick=()=>{config.effects.splice(+b.dataset.remove,1);changed();});
    $$('[data-volume]',panel).forEach(b=>b.onchange=()=>{config.effects[+b.dataset.volume].volume=+b.value;changed();});
  }
  $('#audioVariants').onclick=async()=>{
    if(generating)return;
    if(!S.story||!S.viewedAnimId)return toast('Откройте сохранённый ролик перед генерацией аудио','warn');
    if(frame().contentWindow?.STA_TIMELINE_PENDING)return toast('Дождитесь синхронизации озвучки','warn');
    generating=true;$('#audioVariants').disabled=true;const sid=S.story.id,part=$('#animPart').value,anim=S.viewedAnimId;
    try{
      const job=await api(`/api/stories/${sid}/audio-generate/${part}`,{method:'POST',body:{model:$('#audioAiModel').value,animationId:anim,duration:+$('#seek').max,cues:S.cues,timeMap:frame().contentWindow?.STA_TIME_MAP||[],direction:$('#audioAiDirection').value}});
      let result=job;
      while(['queued','running'].includes(result.status)){
        $('#audioEditorStatus').textContent=result.message+' · '+result.model+'. Ожидаем ИИ; точный срок неизвестен.';
        await new Promise(resolve=>setTimeout(resolve,2500));result=await api(`/api/stories/${sid}/audio-jobs/${job.id}`);
      }
      if(result.status==='error')throw Error(result.message);
      if(S.story?.id!==sid||$('#animPart').value!==part||S.viewedAnimId!==anim)return toast('Аудио готово для другого ролика; откройте его и повторите запрос статуса','warn');
      config=result.result;changed();await api(`/api/stories/${sid}/audio-project/${part}`,{method:'POST',body:{project:config}});S.story.audioProjects||={};S.story.audioProjects[part]=structuredClone(config);dirty=false;
      $('#audioEditorStatus').textContent='ИИ создал и сохранил 3 музыкальных варианта и '+config.effects.length+' эффектов. Прослушайте, выберите музыку и проверьте моменты эффектов в плеере.';
    }catch(e){$('#audioEditorStatus').textContent='Генерация не завершена: '+e.message+'. Предыдущий аудиопроект не удалён.';}
    finally{generating=false;$('#audioVariants').disabled=false;}
  };
  $('#audioSilence').onclick=()=>{config.selected=null;frame().contentWindow?.STA_AUDIO?.pause?.();changed();};
  $('#audioStop').onclick=()=>frame().contentWindow?.STA_AUDIO?.pause?.();
  $('#audioAddEffect').onclick=()=>{const time=+$('#audioEffectTime').value,duration=+$('#audioEffectDuration').value;if(!Number.isFinite(time)||time<0||!Number.isFinite(duration)||duration<.1||duration>15)return toast('Проверьте время и длительность эффекта','err');config.effects.push({id:Math.floor(Math.random()*100000),type:$('#audioEffectType').value,time,duration,volume:1});changed();};
  $('#audioSave').onclick=async()=>{if(!S.story)return;try{await api(`/api/stories/${S.story.id}/audio-project/${$('#animPart').value}`,{method:'POST',body:{project:config}});S.story.audioProjects||={};S.story.audioProjects[$('#animPart').value]=structuredClone(config);dirty=false;$('#audioEditorStatus').textContent='✓ Аудио сохранено для этой части. Запустите плеер для проверки, затем экспортируйте видео.';}catch(e){toast(e.message,'err');}};
  window.addEventListener('studio-context',load);window.addEventListener('studio-player-ready',load);$('#animPart').addEventListener('change',load);
  window.addEventListener('beforeunload',e=>{if(dirty){e.preventDefault();e.returnValue='';}});load();
})();
