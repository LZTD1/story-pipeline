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
  function install(draft){
    S.story.speechDrafts||={};S.story.speechDrafts[String($('#animPart').value)]=draft;
    let time=0;S.cues=draft.cues.map(c=>{const track=draft.tracks[c.key],duration=track?.text===c.text&&track.voice===draft.assign[c.key]?track.duration:0;const cue={...c,start:time,end:time+duration};time+=duration+.15;return cue;});S.assign={...draft.assign};syncCues();
    renderCueList();renderVoiceTable();
  }
  function changed(flag){$('#scriptChangedNote').hidden=!flag;$('#btnReloadSpeech').classList.toggle('btn-primary',!!flag);$('#btnReloadSpeech').classList.toggle('btn-ghost',!flag);}
  function draft(){return S.story?.speechDrafts?.[String($('#animPart').value)]||{cues:[],assign:{},tracks:{}};}
  async function update(){
    arrange();
    $('#btnSplitSpeech').hidden=!editing();
    $('#btnReloadSpeech').hidden=!editing();$('#btnRelink').hidden=editing();
    if(!editing()){changed(false);checked='';}
    message.textContent=S.story?.workflowMode==='voice-first'?'Сначала озвучка → анимация под речь':'';
    if(!editing()){if(context){context='';loadCurrentAnim().catch(e=>toast(e.message,'err'));}return;}
    const sid=S.story.id,part=+$('#animPart').value,key=`${sid}:${part}`;
    if(context===key){install(draft());
      // Вернулись на шаг (например, после правки сценария) — проверяем, не устарели ли реплики.
      if(checked!==`${key}:${S.step}`){checked=`${key}:${S.step}`;api(`/api/stories/${sid}/speech/prepare`,{method:'POST',body:{part}}).then(r=>{if(editing()&&S.story?.id===sid&&+$('#animPart').value===part)changed(r.scriptChanged);}).catch(()=>{});}
      return;}
    checked=`${key}:${S.step}`;
    const seq=++request;
    try{const result=await api(`/api/stories/${sid}/speech/prepare`,{method:'POST',body:{part}});if(seq!==request||!editing()||S.story?.id!==sid||+$('#animPart').value!==part)return;context=key;install(result.draft);changed(result.scriptChanged);}catch(e){toast(e.message,'err');}
  }
  $('#btnReloadSpeech').onclick=async()=>{
    if(!editing())return;
    if(ttsRunning)return toast('Дождитесь окончания озвучки','warn');
    const sid=S.story.id,part=+$('#animPart').value;
    const voiced=Object.keys(draft().tracks||{}).length;
    const text=`Реплики части ${part} будут собраны заново из утверждённого сценария. Ручные правки реплик пропадут`+(voiced?`, озвучка всех реплик (${voiced}) сбросится — её нужно будет сделать заново.`:'.')+' Уже созданные анимации не изменятся.';
    if(!(await uiConfirm(text,{title:'Собрать реплики заново?',ok:'Собрать заново',danger:voiced>0})))return;
    try{
      const result=await api(`/api/stories/${sid}/speech/reload`,{method:'POST',body:{part}});
      if(S.story?.id===sid&&+$('#animPart').value===part&&editing()){apply(result.draft,result.fingerprint);changed(result.scriptChanged);
        toast(`Реплики собраны заново: ${result.draft.cues.length}. ${Object.keys(result.draft.assign).length?'Голос сохранён — нажмите «Озвучить недостающие».':'Назначьте голоса и озвучьте.'}`,'ok');}
    }catch(e){toast(e.message,'err');}
  };
  $('#btnSplitSpeech').onclick=async()=>{
    if(!editing()||ttsRunning)return toast('Дождитесь окончания озвучки','warn');
    if(!(await uiConfirm('Разбить длинные реплики? Текст сохранится, но изменённые реплики нужно озвучить заново.',{title:'Разбить длинные реплики?',ok:'Разбить'})))return;
    const sid=S.story.id,part=+$('#animPart').value;
    try{
      await save();
      const result=await api(`/api/stories/${sid}/speech/split`,{method:'POST',body:{part}});
      if(S.story?.id===sid&&+$('#animPart').value===part&&editing()){install(result.draft);toast('Длинные реплики разбиты; изменённые реплики нужно озвучить заново','ok');}
    }catch(e){toast(e.message,'err');}
  };
  async function save(){
    const sid=S.story.id,part=+$('#animPart').value;
    const result=await api(`/api/stories/${sid}/speech/save`,{method:'POST',body:{part,cues:S.cues,assign:S.assign}});
    if(S.story?.id===sid){
      S.story.speechDrafts||={};S.story.speechDrafts[String(part)]=result.draft;
      const samePart=(S.story.animations||[]).filter(a=>a.part===part).map(a=>a.id);
      S.story.speechOutdated=[...(S.story.speechOutdated||[]).filter(id=>!samePart.includes(id)),...(S.story.animations||[]).filter(a=>a.part===part&&S.story.speechSnapshots?.[String(a.id)]&&S.story.speechSnapshots[String(a.id)]!==result.fingerprint).map(a=>a.id)];renderAnimSide();
    }
  }
  async function tts(cues,force){
    if(ttsRunning)return;const sid=S.story.id,part=+$('#animPart').value;
    ttsRunning=true;ttsStop=false;$('#btnCancelTts').hidden=false;busy($('#btnTts'),true,'Озвучиваю…');
    const label=`Озвучка ч.${part}`;let ok=false,interrupted=false;
    TaskStatus.progress('tts',label,0);
    try{
      await save();
      for(const [index,cue] of cues.entries()){
        if(ttsStop||S.story?.id!==sid||+$('#animPart').value!==part){interrupted=true;break;}
        const old=draft().tracks[cue.key];
        if(!force&&old?.text===cue.text&&old.voice===S.assign[cue.key]&&old.model===window.stageModel('tts'))continue;
        TaskStatus.progress('tts',`${label} ${index+1}/${cues.length}`,index/cues.length*100);
        const result=await api(`/api/stories/${sid}/speech/tts`,{method:'POST',body:{part,key:cue.key,model:window.stageModel('tts')}});
        if(S.story?.id===sid&&+$('#animPart').value===part)install(result.draft);
      }
      ok=!interrupted;
      toast(ttsStop?'Очередь озвучки остановлена':'Озвучка сохранена. Теперь можно создать анимацию под её темп.',ttsStop?'warn':'ok');
    }catch(e){toast(e.message,'err');}finally{ttsRunning=false;$('#btnCancelTts').hidden=true;busy($('#btnTts'),false);
      if(ok)TaskStatus.done('tts',`${label} готова`);else if(interrupted)TaskStatus.clear('tts');else TaskStatus.fail('tts',`${label}: ошибка`);}
  }
  function apply(value,fingerprint){
    if(!editing())return;install(value);
    const part=+$('#animPart').value;
    S.story.speechOutdated=[...(S.story.speechOutdated||[]).filter(id=>!(S.story.animations||[]).some(a=>a.id===id&&a.part===part)),...(S.story.animations||[]).filter(a=>a.part===part&&S.story.speechSnapshots?.[String(a.id)]&&S.story.speechSnapshots[String(a.id)]!==fingerprint).map(a=>a.id)];renderAnimSide();
  }
  window.speechWorkflow={editing,save,tts,update,apply,tracks:()=>Object.entries(draft().tracks).map(([key,t])=>({id:t.id,cueKey:key,voiceId:t.voice,stressed:t.text,duration:t.duration,ok:true}))};
  window.addEventListener('studio-context',update);$('#animPart').addEventListener('change',()=>{context='';update();});
})();
