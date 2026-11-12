'use strict';
(() => {
  const steps=document.querySelector('#steps'),animation=steps.querySelector('[data-step="4"]');
  const speech=document.createElement('div');speech.className='speech-stage-group';
  animation.after(speech);speech.append(steps.querySelector('[data-step="5"]'),steps.querySelector('[data-step="6"]'));
  for(const line of steps.querySelectorAll('.step-line'))line.remove();
  const message=document.createElement('p');message.className='speech-workflow-status muted tiny';steps.after(message);
  const editing=()=>S.story?.workflowMode==='voice-first'&&[5,6].includes(S.step);
  let context='',request=0,saving=false,checked='';
  function arrange(){
    if(S.story?.workflowMode==='voice-first')animation.before(speech);else animation.after(speech);
  }
  async function mode(value){
    if(!S.story||saving)return;
    if(ttsRunning)return toast('Дождитесь завершения озвучки','warn');
    const sid=S.story.id,previous=S.story.workflowMode||'animation-first';
    if(value===previous)return;
    saving=true;S.story.workflowMode=value;arrange();steps.classList.add('workflow-saving');
    try{
      await api(`/api/stories/${sid}/speech/workflow`,{method:'POST',body:{mode:value}});
    }catch(e){
      if(S.story?.id===sid){S.story.workflowMode=previous;arrange();}
      toast(e.message.includes('Неизвестный маршрут')?'Сервер не обновлён: порядок не сохранён. Требуется перезапуск сервера.':e.message,'err');return;
    }finally{saving=false;steps.classList.remove('workflow-saving');}
    if(S.story?.id!==sid)return;
    context='';await update();if(value==='animation-first')await loadCurrentAnim();
  }
  for(const block of [animation,speech]){
    block.classList.add('sortable-stage');block.title='Перетащите блок, чтобы изменить порядок';
    const grip=document.createElement('span');grip.className='stage-drag-grip';grip.innerHTML=icon('grip');grip.title='Перетащить этап';grip.tabIndex=0;grip.setAttribute('role','button');grip.setAttribute('aria-label',block===speech?'Переместить Реплики и Озвучку вместе':'Переместить Анимацию');
    block.prepend(grip);
    grip.addEventListener('click',e=>{e.stopPropagation();e.preventDefault();});
  }
  steps.addEventListener('stage-order-change',e=>{
    if(e.target!==steps)return;
    if(!S.story||saving||ttsRunning){arrange();return;}
    mode(e.detail.order[0]==='speech'?'voice-first':'animation-first');
  });
  const outdatedList=()=>S.lang==='en'?((S.story.speechOutdatedByLang||={}).en||=[]):(S.story.speechOutdated||=[]);
  const setOutdated=list=>{if(S.lang==='en')(S.story.speechOutdatedByLang||={}).en=list;else S.story.speechOutdated=list;};
  function install(draft){
    S.story.speechDrafts||={};S.story.speechDrafts[langKey($('#animPart').value)]=draft;
    let time=0;S.cues=draft.cues.map(c=>{const track=draft.tracks[c.key],duration=track?.text===speechText(c)&&track.voice===draft.assign[c.key]?track.duration:0;const cue={...c,start:time,end:time+duration};time+=duration+.15;return cue;});S.assign={...draft.assign};syncCues();
    renderCueList();renderVoiceTable();
  }
  function changed(flag){$('#scriptChangedNote').hidden=!flag;$('#btnReloadSpeech').classList.toggle('btn-primary',!!flag);$('#btnReloadSpeech').classList.toggle('btn-ghost',!flag);}
  function draft(){return S.story?.speechDrafts?.[langKey($('#animPart').value)]||{cues:[],assign:{},tracks:{}};}
  /* Английские реплики повторяют русские и переводятся моделью; непереведённые помечены untranslated. */
  const translating=new Set(),autoTried=new Set();
  async function translate(keys,{auto=false}={}){
    if(!editing()||S.lang!=='en')return;
    const sid=S.story.id,part=+$('#animPart').value,mark=`${sid}:${part}`;
    if(translating.has(mark))return;
    if(auto){if(autoTried.has(mark))return;autoTried.add(mark);}
    translating.add(mark);window.dispatchEvent(new CustomEvent('speech-translate',{detail:{busy:true}}));
    TaskStatus.progress('translate',`Перевод реплик ч.${part}`,30);
    try{
      const result=await api(`/api/stories/${sid}/speech/translate`,{method:'POST',body:{part,lang:'en',...(keys?{keys}:{}),model:window.stageModel?.('voices')||''}});
      if(S.story?.id===sid&&+$('#animPart').value===part&&editing()&&S.lang==='en'){apply(result.draft,result.fingerprint);await synced(result.sync,{quiet:true});}
      TaskStatus.done('translate',`Переведено реплик: ${result.translated}`);
      if(!auto||result.translated)toast(`Реплики переведены на английский: ${result.translated}. Проверьте текст и озвучьте.`,'ok',6000);
    }catch(e){TaskStatus.fail('translate','Перевод реплик: ошибка');toast('Перевод на английский: '+e.message,'err',9000);}
    finally{translating.delete(mark);window.dispatchEvent(new CustomEvent('speech-translate',{detail:{busy:false}}));}
  }
  async function update(){
    arrange();
    $('#btnSplitSpeech').hidden=!editing();
    $('#btnReloadSpeech').hidden=!editing();$('#btnRelink').hidden=editing();
    if(!editing()){changed(false);checked='';}
    message.textContent=S.story?.workflowMode==='voice-first'?'Сначала озвучка → анимация под речь':'';
    if(!editing()){if(context){context='';loadCurrentAnim().catch(e=>toast(e.message,'err'));}return;}
    const sid=S.story.id,part=+$('#animPart').value,lang=S.lang,key=`${sid}:${part}:${lang}`;
    if(context===key){install(draft());
      // Вернулись на шаг (например, после правки сценария) — проверяем, не устарели ли реплики.
      if(checked!==`${key}:${S.step}`){checked=`${key}:${S.step}`;api(`/api/stories/${sid}/speech/prepare`,{method:'POST',body:{part,lang}}).then(r=>{if(editing()&&S.story?.id===sid&&+$('#animPart').value===part&&S.lang===lang){changed(r.scriptChanged);
        // Русские реплики могли измениться: английские подстраиваются и ждут перевода.
        if(lang==='en'&&JSON.stringify(r.draft.cues)!==JSON.stringify(draft().cues)){install(r.draft);}
        if(lang==='en'&&r.draft.cues.some(c=>c.untranslated))translate(null,{auto:true});}}).catch(()=>{});}
      return;}
    checked=`${key}:${S.step}`;
    const seq=++request;
    try{const result=await api(`/api/stories/${sid}/speech/prepare`,{method:'POST',body:{part,lang}});if(seq!==request||!editing()||S.story?.id!==sid||+$('#animPart').value!==part||S.lang!==lang)return;context=key;install(result.draft);changed(result.scriptChanged);
      if(lang==='en'&&result.draft.cues.some(c=>c.untranslated))translate(null,{auto:true});}catch(e){toast(e.message,'err');}
  }
  $('#btnReloadSpeech').onclick=async()=>{
    if(!editing())return;
    if(ttsRunning)return toast('Дождитесь окончания озвучки','warn');
    const sid=S.story.id,part=+$('#animPart').value,lang=S.lang;
    if(lang==='en'){
      if(!(await uiConfirm(`Английские реплики части ${part} будут переведены заново с русских. Ваши правки английского текста пропадут, изменённые реплики нужно будет озвучить заново.`,{title:'Перевести заново?',ok:'Перевести заново'})))return;
      try{const result=await api(`/api/stories/${sid}/speech/reload`,{method:'POST',body:{part,lang}});if(S.story?.id===sid&&+$('#animPart').value===part&&editing()&&S.lang==='en'){apply(result.draft,result.fingerprint);await translate(null);}}catch(e){toast(e.message,'err');}
      return;
    }
    const voiced=Object.keys(draft().tracks||{}).length;
    const text=`Реплики части ${part} будут собраны заново из утверждённого сценария. Ручные правки реплик и транскрипции пропадут`+(voiced?`, озвучка всех реплик (${voiced}) сбросится — её нужно будет сделать заново.`:'.')+' Готовые анимации получат новую озвучку, когда все реплики будут озвучены (если число реплик не изменится).';
    if(!(await uiConfirm(text,{title:'Собрать реплики заново?',ok:'Собрать заново',danger:voiced>0})))return;
    try{
      const result=await api(`/api/stories/${sid}/speech/reload`,{method:'POST',body:{part,lang}});
      if(S.story?.id===sid&&+$('#animPart').value===part&&editing()&&S.lang===lang){apply(result.draft,result.fingerprint);changed(result.scriptChanged);synced(result.sync,{quiet:true});
        toast(`Реплики собраны заново: ${result.draft.cues.length}. ${Object.keys(result.draft.assign).length?'Голос сохранён — нажмите «Озвучить недостающие».':'Назначьте голоса и озвучьте.'}`,'ok');}
    }catch(e){toast(e.message,'err');}
  };
  $('#btnSplitSpeech').onclick=async()=>{
    if(!editing()||ttsRunning)return toast('Дождитесь окончания озвучки','warn');
    if(S.lang!=='ru')return toast('Разбивайте реплики на вкладке «Русский» — английские подстроятся и переведутся','warn',7000);
    if(!(await uiConfirm('Разбить длинные реплики? Текст сохранится, но изменённые реплики нужно озвучить заново.',{title:'Разбить длинные реплики?',ok:'Разбить'})))return;
    const sid=S.story.id,part=+$('#animPart').value;
    try{
      await save();
      const result=await api(`/api/stories/${sid}/speech/split`,{method:'POST',body:{part,lang:'ru'}});
      if(S.story?.id===sid&&+$('#animPart').value===part&&editing()){install(result.draft);toast('Длинные реплики разбиты; изменённые реплики нужно озвучить заново','ok');}
    }catch(e){toast(e.message,'err');}
  };
  function outdated(part,fingerprint){
    const samePart=(S.story.animations||[]).filter(a=>a.part===part).map(a=>a.id);
    setOutdated([...outdatedList().filter(id=>!samePart.includes(id)),...(S.story.animations||[]).filter(a=>a.part===part&&S.story.speechSnapshots?.[langKey(a.id)]&&S.story.speechSnapshots[langKey(a.id)]!==fingerprint).map(a=>a.id)]);renderAnimSide();
  }
  async function save(){
    const sid=S.story.id,part=+$('#animPart').value,lang=S.lang;
    // Непереведённая английская реплика уходит пустой: сервер оставит её ждать перевода.
    const result=await api(`/api/stories/${sid}/speech/save`,{method:'POST',body:{part,lang,cues:S.cues.map(({key,text,speech,untranslated})=>untranslated?{key,text:''}:speech?{key,text,speech}:{key,text}),assign:S.assign}});
    if(S.story?.id===sid){
      S.story.speechDrafts||={};S.story.speechDrafts[langKey(part,lang)]=result.draft;
      outdated(part,result.fingerprint);
      await synced(result.sync);
    }
  }
  /* Сервер сам переносит полностью озвученный черновик в анимации части. Здесь — обновить
     состояние на странице: дорожки роликов, тайминги, ошибки. Возвращает true, если перенос был. */
  async function synced(result,{quiet=false,reload=false}={}){
    if(!result||!S.story)return false;
    const sid=S.story.id,ids=result.synced||[],errors=Object.values(result.errors||{});
    if(!ids.length&&!errors.length)return false;
    const story=await api(`/api/stories/${sid}`).catch(()=>null);
    if(story&&S.story?.id===sid){
      for(const key of ['voiceTracks','voiceAssignments','cueTexts','cueSpeech','speechSnapshots','speechTimelines','speechSyncErrors','speechOutdated','speechOutdatedByLang','animations'])S.story[key]=story[key];
      renderAnimSide();
    }
    const versions=ids.map(id=>'v'+((S.story?.animations||[]).find(a=>a.id===id)?.version??id)).join(', ');
    if(!quiet&&ids.length)toast(`Новая озвучка перенесена в анимацию (${versions}) — перегенерировать ролик не нужно`,'ok',7000);
    if(!quiet&&errors.length)toast(errors[0],'warn',10000);
    if(reload&&!editing()&&ids.includes(S.viewedAnimId))await loadCurrentAnim(S.viewedAnimId);
    return ids.length>0;
  }
  /* Сброс транскрипций (keys=null — всех реплик части): голос снова читает тексты реплик. */
  async function reset(keys){
    if(!editing())return;
    if(ttsRunning)return toast('Дождитесь окончания озвучки','warn');
    const sid=S.story.id,part=+$('#animPart').value,lang=S.lang;
    try{
      const result=await api(`/api/stories/${sid}/speech/reset`,{method:'POST',body:keys?{part,keys,lang}:{part,lang}});
      if(S.story?.id!==sid||+$('#animPart').value!==part||!editing())return;
      apply(result.draft,result.fingerprint);changed(result.scriptChanged);
      const moved=await synced(result.sync,{quiet:true});
      const back=result.restored?`Прежняя озвучка вернулась без новой генерации: ${result.restored}. `:'';
      toast(result.missing?`Транскрипции сброшены — голос снова читает реплики. ${back}Озвучить заново: ${result.missing} — нажмите «Озвучить недостающие».`
        :`Транскрипции сброшены — голос снова читает реплики. ${back}${moved?'Анимация получила эту озвучку.':''}`,'ok',8000);
    }catch(e){toast(e.message,'err');}
  }
  async function tts(cues,force){
    if(ttsRunning)return;const sid=S.story.id,part=+$('#animPart').value,lang=S.lang;
    ttsRunning=true;ttsStop=false;$('#btnCancelTts').hidden=false;busy($('#btnTts'),true,'Озвучиваю…');
    const label=`Озвучка ч.${part}`;let ok=false,interrupted=false,moved=[],problem='';
    TaskStatus.progress('tts',label,0);
    try{
      await save();
      for(const [index,cue] of cues.entries()){
        if(ttsStop||S.story?.id!==sid||+$('#animPart').value!==part||S.lang!==lang){interrupted=true;break;}
        if(cue.untranslated){problem='Есть непереведённые реплики — переведите их и озвучьте';continue;}
        const old=draft().tracks[cue.key];
        if(!force&&old?.text===speechText(cue)&&old.voice===S.assign[cue.key]&&old.model===window.stageModel('tts'))continue;
        TaskStatus.progress('tts',`${label} ${index+1}/${cues.length}`,index/cues.length*100);
        const result=await api(`/api/stories/${sid}/speech/tts`,{method:'POST',body:{part,lang,key:cue.key,model:window.stageModel('tts')}});
        if(S.story?.id===sid&&+$('#animPart').value===part&&S.lang===lang){install(result.draft);outdated(part,result.fingerprint);}
        if(await synced(result.sync,{quiet:true}))moved=(result.sync.synced||[]).map(id=>'v'+((S.story?.animations||[]).find(a=>a.id===id)?.version??id));
        const failure=Object.values(result.sync?.errors||{})[0];if(failure)problem=failure;
      }
      ok=!interrupted;
      if(ttsStop)toast('Очередь озвучки остановлена','warn');
      else if(moved.length)toast(`Озвучка сохранена и перенесена в анимацию (${moved.join(', ')}) — перегенерировать ролик не нужно.`,'ok',7000);
      else if(problem)toast(problem,'warn',10000);
      else toast((S.story?.animations||[]).some(a=>a.part===part&&S.story.speechSnapshots?.[langKey(a.id)])?'Озвучка сохранена. Озвучьте все изменённые реплики — анимация получит новый звук сама.':'Озвучка сохранена. Теперь можно создать анимацию под её темп.','ok');
    }catch(e){toast(e.message,'err');}finally{ttsRunning=false;$('#btnCancelTts').hidden=true;busy($('#btnTts'),false);
      if(ok)TaskStatus.done('tts',`${label} готова`);else if(interrupted)TaskStatus.clear('tts');else TaskStatus.fail('tts',`${label}: ошибка`);}
  }
  function apply(value,fingerprint){
    if(!editing())return;install(value);
    const part=+$('#animPart').value;
    setOutdated([...outdatedList().filter(id=>!(S.story.animations||[]).some(a=>a.id===id&&a.part===part)),...(S.story.animations||[]).filter(a=>a.part===part&&S.story.speechSnapshots?.[langKey(a.id)]&&S.story.speechSnapshots[langKey(a.id)]!==fingerprint).map(a=>a.id)]);renderAnimSide();
  }
  window.speechWorkflow={editing,save,tts,update,apply,reset,synced,translate,translating:()=>translating.size>0,reload:()=>{context='';return update();},tracks:()=>Object.entries(draft().tracks).map(([key,t])=>({id:t.id,cueKey:key,voiceId:t.voice,stressed:t.text,duration:t.duration,ok:true}))};
  window.addEventListener('studio-context',update);$('#animPart').addEventListener('change',()=>{context='';update();});
})();
