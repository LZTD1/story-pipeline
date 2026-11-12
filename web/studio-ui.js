'use strict';
(() => {
  const stages={ideas:['Модель','#btnGenIdeas'],script:['Модель сценария','#btnGenScript'],style:['Модель стиля','#btnGenStyle'],legacyMotion:['Модель анимации','#btnGenAnim'],voices:['Модель распределения голосов','#btnAssign'],tts:['Fish Audio','#btnTts']};
  for(const [key,[label,target]] of Object.entries(stages)){
    const field=document.createElement('label');field.className='field stage-model';
    field.innerHTML=`<span>${label}</span><select data-ai="${key}"></select>`;
    $(target).before(field);
  }
  window.stageModel=key=>key?$(`[data-ai="${key}"]`)?.value||'':'';
  window.stageModelForPath=path=>{
    const key=path.includes('/studio/')?null:path.includes('/ideas/generate')?'ideas':/\/script\/(generate|refine)$/.test(path)?'script':path.endsWith('/anim/style')?'style':path.endsWith('/anim/start')?'legacyMotion':/\/anim\/\d+\/review$/.test(path)?'animationReview':path.endsWith('/voices/assign')?'voices':path.endsWith('/voices/tts')?'tts':null;
    return key?window.stageModel(key):'';
  };
  function models(){
    $$('[data-ai]').forEach(select=>{
      const key=select.dataset.ai,isTts=key==='tts',fallback=isTts?S.settings.fishModel:['ideas','script','style','voices'].includes(key)?S.settings.chatModel:S.settings.animModel;
      const saved=select.value||localStorage.getItem('studio-model-'+key)||fallback;
      const values=[...new Set([saved,fallback,...(isTts?(S.settings.fishModels||['s2.1-pro-free','s2.1-pro']):[...S.models,S.settings.chatModel,S.settings.animModel])].filter(Boolean))];
      select.innerHTML=values.map(v=>window.modelOption?window.modelOption(v,fallback):`<option value="${esc(v)}">${esc(v)}</option>`).join('');select.value=saved||values[0];
      select.onchange=()=>localStorage.setItem('studio-model-'+key,select.value);
    });
  }
  window.addEventListener('studio-models',models);models();
  // Стиль сохраняется сам после паузы в наборе — общий для всех частей.
  const styleNotice=document.createElement('p');styleNotice.className='muted';styleNotice.setAttribute('role','status');
  $('#styleText').closest('label').after(styleNotice);
  const styleSaved=saveIndicator(styleNotice,'styleSaved');
  function styleStatus(){styleNotice.textContent=S.story?.visualStyle?'Общий стиль для всех частей. Правки сохраняются автоматически.':'Укажите пожелания выше и нажмите «Придумать стиль». Полное описание ИИ напишет сам.';}
  let stylePending=null;
  async function saveStyle(){
    const job=stylePending;if(!job)return;clearTimeout(job.timer);stylePending=null;
    if(!job.text.trim())return styleSaved('error','стиль не может быть пустым');
    try{const r=await api(`/api/stories/${job.sid}/anim/style`,{method:'POST',body:{saveStyle:job.text}});if(S.story?.id===job.sid){S.story.visualStyle=r.style;if(!stylePending){styleStatus();styleSaved('saved');}}}
    catch(e){if(S.story?.id===job.sid)styleSaved('error',e.message);}
  }
  $('#styleText').addEventListener('input',()=>{
    if(!S.story)return;clearTimeout(stylePending?.timer);
    stylePending={sid:S.story.id,text:$('#styleText').value,timer:setTimeout(saveStyle,1200)};styleSaved('saving');
  });
  $('#styleText').addEventListener('blur',()=>{if(stylePending)saveStyle();});
  window.addEventListener('studio-context',()=>{if(stylePending&&stylePending.sid!==S.story?.id)saveStyle();else if(!stylePending)styleSaved('');});
  window.addEventListener('pagehide',()=>{const job=stylePending;if(!job||!job.text.trim())return;stylePending=null;
    fetch(`/api/stories/${job.sid}/anim/style`,{method:'POST',keepalive:true,headers:{'Content-Type':'application/json'},body:JSON.stringify({saveStyle:job.text})}).catch(()=>{});});
  window.addEventListener('studio-context',styleStatus);styleStatus();
  // The production workspace uses the single approved vector animation flow.
  // The former elements/skeleton mode is no longer rendered or offered here.
  $('#studioWorkspace').hidden=true;
  $('.studio-motion').hidden=true;
  let project=null,context='',assetId=null,versionId=null,pose={},polling=false,request=0,drag=null,subsDirty=false,subsCues=[];
  // Строки субтитров у каждого языка свои (cues — русские, cuesEn — английские), оформление общее.
  let subsLang='ru';const subsStore={ru:[],en:[]};
  const canvas=$('#studioCanvas'),g=canvas.getContext('2d');
  const endpoint=()=>`/api/stories/${S.story.id}/studio/${$('#animPart').value}`;
  const asset=()=>project?.assets.find(a=>a.id===assetId);
  const version=()=>asset()?.versions.find(v=>v.id===versionId);
  const taskBusy=()=>project?.tasks?.some(t=>['queued','running'].includes(t.status));
  const names={plan:'Планирование',asset:'Создание элемента',repair:'Исправление элемента',review:'Ревью элемента',motion:'Создание движения'};
  for(const [parent,id] of [['#studioWorkspace','studioGuide'],['.studio-motion','motionGuide']]){
    const box=document.createElement('section');box.id=id;box.className='studio-guide';box.setAttribute('aria-live','polite');$(parent).prepend(box);
  }
  const retry=document.createElement('button');retry.className='btn btn-primary';retry.textContent='Повторить создание движения';retry.hidden=true;$('#studioMotionStatus').after(retry);
  retry.onclick=()=>$('#studioMotion').click();
  function taskText(task){
    if(!task)return '';
    if(task.status==='error')return `${names[task.action]||'Операция'} не завершено. ${task.error?.startsWith('Expecting')?'ИИ вернул некорректный формат. Элементы не повреждены. Повторите операцию; можно выбрать другую модель.':task.error}`;
    if(task.status==='done')return `${names[task.action]||'Операция'}: готово.`;
    const seconds=task.createdAt?Math.max(0,Math.round((Date.now()-Date.parse(task.createdAt))/1000)):null;
    return `${task.phase||names[task.action]||'Обработка'} · ${task.model}${seconds!==null?' · прошло '+Math.floor(seconds/60)+' мин '+seconds%60+' с':''}. Ожидаем ответ ИИ; точный срок неизвестен. Можно перейти на другой шаг — задача продолжится.`;
  }
  async function refresh(){
    if(!S.story)return;
    if(subsPending&&subsPending.key!==endpoint())saveSubs();
    const key=endpoint(),seq=++request;
    try{
      const data=await api(key);if(seq!==request||endpoint()!==key)return;
      if(context!==key){context=key;assetId=null;versionId=null;pose={};subsDirty=false;subsSaved('');}
      project=data;drawUI();
      if(!subsDirty)fillSubs();
      applySubs();adoptTimeline();
    }catch(e){for(const id of ['studioStatus','studioMotionStatus'])$('#'+id).textContent='Не удалось обновить статус: '+e.message+'. Нажмите «Обновить»; это не означает остановку задачи.';}
  }
  function drawUI(){
    const filter=$('#studioFilter').value;
    const visible=project.assets.filter(a=>filter==='all'||filter==='pending'&&!a.approved||a.kind===filter);
    $('#studioAssets').innerHTML=visible.map(a=>`<button class="studio-asset ${assetId===a.id?'selected':''}" data-asset="${esc(a.id)}"><b>${esc(a.name)}</b><small>${({character:'Персонаж',location:'Локация',prop:'Предмет'})[a.kind]} · ${a.approved?'✓ Утверждён':a.versions.length?'Нужна проверка':'Не создан'}</small></button>`).join('')||'<p class="muted">Создайте план или измените фильтр.</p>';
    $$('#studioAssets [data-asset]').forEach(b=>b.onclick=()=>{assetId=b.dataset.asset;versionId=asset().versions.at(-1)?.id;pose={};drawUI();});
    $('#studioPlanView').innerHTML=(project.plan?.scenes||[]).map(s=>`<p><b>${s.start}–${s.end} с · ${esc(s.title)}</b><br>${esc(s.direction)}</p>`).join('')||'План ещё не создан.';
    const current=asset();if(current&&!current.versions.some(v=>v.id===versionId))versionId=current.versions.at(-1)?.id;
    $('#studioAssetTitle').textContent=current?.name||'Выберите элемент';
    $('#studioVersion').innerHTML=(current?.versions||[]).map((v,i)=>`<option value="${v.id}">v${i+1}${current.approved===v.id?' · утверждена':''} · ${esc(v.model)}</option>`).join('');
    $('#studioVersion').value=versionId||'';
    $('#studioApproval').textContent=current?.approved===versionId&&versionId?'Вы смотрите утверждённую версию.':'Новая версия не заменяет утверждённую до вашего подтверждения.';
    $('#studioReviewText').textContent=version()?.review?JSON.stringify(version().review,null,2):'Ревью не запускалось. Это проверка данных, не просмотр изображения.';
    const task=project.tasks?.[0];
    $('#studioStatus').textContent=task?taskText(task):'Начните с производственного плана.';
    const busy=taskBusy();
    for(const id of ['studioPlan','studioGenerate','studioRepair','studioReview','studioApprove','studioMotion','studioPublish'])$('#'+id).disabled=busy||(['studioGenerate','studioRepair','studioReview','studioApprove'].includes(id)&&!current)||(['studioRepair','studioReview','studioApprove'].includes(id)&&!version());
    const ready=project.assets.filter(a=>a.approved).length,stale=project.motion&&JSON.stringify(project.motion.assets)!==JSON.stringify(Object.fromEntries(project.assets.map(a=>[a.id,a.approved])));
    const mt=project.tasks?.find(t=>t.action==='motion');
    const pending=project.assets.filter(a=>!a.approved);
    const next=!project.plan?'Начните с кнопки «Создать план».':pending.length?`Следующий шаг: ${pending[0].versions.length?'проверьте и утвердите':'создайте'} «${pending[0].name}».`:!project.motion?'Все элементы утверждены. Перейдите к движению и нажмите «Создать движение».':stale?'Обновите движение: утверждённые элементы изменились.':'Посмотрите сборку, затем сохраните ролик новой версией и утвердите его для озвучки.';
    $('#studioGuide').innerHTML=`<b>Ваш следующий шаг</b><p>${esc(next)}</p><progress max="${project.assets.length||1}" value="${ready}"></progress><span> Утверждено ${ready} из ${project.assets.length}</span><button class="btn btn-ghost btn-sm" id="studioNext">${pending.length?'Открыть нужный элемент':'К движению →'}</button>`;
    $('#studioNext').onclick=()=>{if(pending.length){assetId=pending[0].id;versionId=pending[0].versions.at(-1)?.id;$('#studioFilter').value='all';drawUI();}else showStep(4);};
    $('#motionGuide').innerHTML=`<b>1. Создать движение → 2. Посмотреть сборку → 3. Сохранить ролик</b><p>${esc(next)}</p>`;
    const savedMotion=project.motion?`Сохранённая сборка доступна (${project.motion.model}). Нажмите «Предпросмотр сборки». Неудачная переделка её не удаляет.`:'';
    const draftCount=project.motionDraft?.scenes?.length||0;
    $('#studioMotionStatus').textContent=(mt?taskText(mt)+'\n':'')+(savedMotion?savedMotion+'\n':'')+(draftCount?`В новой попытке сохранено ${draftCount} сцен. Повтор с той же моделью и указаниями продолжит с места остановки.\n`:'')+`Утверждено ${ready}/${project.assets.length}. `+(pending.length?'Не готовы: '+pending.map(a=>a.name).join(', '):'Все элементы готовы к движению.');
    $('#studioMotionStatus').dataset.state=mt?.status||'idle';
    retry.hidden=mt?.status!=='error'||busy||!!pending.length;
    $('#studioMotion').textContent=busy?'Идёт работа…':project.motion?'Переделать движение':'Создать движение';
    $('#studioPreviewMotion').disabled=!project.motion;
    $('#studioMotion').disabled=busy||!project.assets.length||ready!==project.assets.length;
    $('#studioPublish').disabled=busy||!project.motion||!!stale;
    drawAsset();
  }
  function drawAsset(){
    g.setTransform(1,0,0,1,0,0);g.fillStyle='#111b2b';g.fillRect(0,0,540,960);
    const a=asset(),v=version();if(!a||!v)return;
    if(a.kind==='character'){
      g.save();g.translate(270,320);StudioRuntime.character(g,v.spec,pose,$('#studioSkeleton').checked);
      if($('#studioSkeleton').checked){for(const name of ['lowerArmL','lowerArmR','shinL','shinR']){const p=StudioRuntime.matrix(name,pose).transformPoint(new DOMPoint(0,StudioRuntime.bones[name][3]));g.beginPath();g.arc(p.x,p.y,9,0,7);g.fillStyle='#fff';g.fill();}}
      g.restore();
    }else{
      g.save();if(a.kind==='prop')g.translate(270,500);StudioRuntime.shapes(g,v.spec);g.restore();
      if($('#studioSkeleton').checked){for(const p of v.spec.anchors||[]){g.fillStyle='#39e6c1';g.beginPath();g.arc(p.x,p.y,5,0,7);g.fill();g.font='16px sans-serif';g.fillText(p.name,p.x+8,p.y);}}
    }
  }
  const controls=$('#studioPoseControls');
  for(const [name,label] of [['head','Голова'],['upperArmL','Левое плечо'],['lowerArmL','Левый локоть'],['upperArmR','Правое плечо'],['lowerArmR','Правый локоть'],['thighL','Левое бедро'],['shinL','Левое колено'],['thighR','Правое бедро'],['shinR','Правое колено']]){
    const l=document.createElement('label');l.className='field';l.innerHTML=`<span>${label}</span><input type="range" min="-100" max="100" value="0" data-bone="${name}">`;controls.append(l);
    l.querySelector('input').oninput=e=>{pose[name]=+e.target.value;drawAsset();};
  }
  canvas.onpointerdown=e=>{
    if(asset()?.kind!=='character')return;const r=canvas.getBoundingClientRect(),x=(e.clientX-r.left)*540/r.width-270,y=(e.clientY-r.top)*960/r.height-320;
    drag=['lowerArmL','lowerArmR','shinL','shinR'].find(name=>{const p=StudioRuntime.matrix(name,pose).transformPoint(new DOMPoint(0,StudioRuntime.bones[name][3]));return Math.hypot(p.x-x,p.y-y)<25;});if(drag)canvas.setPointerCapture(e.pointerId);
  };
  canvas.onpointermove=e=>{if(!drag)return;const r=canvas.getBoundingClientRect();StudioRuntime.ik(drag,(e.clientX-r.left)*540/r.width-270,(e.clientY-r.top)*960/r.height-320,pose);$$('[data-bone]').forEach(i=>i.value=pose[i.dataset.bone]||0);drawAsset();};
  canvas.onpointerup=canvas.onpointercancel=()=>drag=null;
  $('#studioResetPose').onclick=()=>{pose={};$$('[data-bone]').forEach(i=>i.value=0);drawAsset();};
  const testRow=document.createElement('div');testRow.className='row-btns';
  testRow.innerHTML='<button class="btn btn-ghost btn-sm" id="studioGesture">Тест жеста</button><button class="btn btn-ghost btn-sm" id="studioSit">Тест сидения</button><button class="btn btn-ghost btn-sm" id="studioBeforeAfter">До / после</button>';
  controls.before(testRow);
  $('#studioSit').onclick=()=>{pose={thighL:-85,shinL:85,thighR:-80,shinR:80};$$('[data-bone]').forEach(i=>i.value=pose[i.dataset.bone]||0);drawAsset();};
  $('#studioBeforeAfter').onclick=()=>{const a=asset();if(!a?.approved)return toast('Сначала утвердите исходную версию','warn');versionId=versionId===a.approved?a.versions.at(-1)?.id:a.approved;drawUI();};
  let gestureFrame=0;
  $('#studioGesture').onclick=()=>{
    cancelAnimationFrame(gestureFrame);const start=performance.now();
    const tick=now=>{const t=Math.min(1,(now-start)/2000),u=Math.sin(t*Math.PI);pose={upperArmR:-70*u,lowerArmR:-45*u,head:12*u};$$('[data-bone]').forEach(i=>i.value=pose[i.dataset.bone]||0);drawAsset();if(t<1)gestureFrame=requestAnimationFrame(tick);};
    gestureFrame=requestAnimationFrame(tick);
  };
  $('#studioSkeleton').onchange=drawAsset;$('#studioFilter').onchange=()=>project&&drawUI();
  $('#studioVersion').onchange=e=>{versionId=e.target.value;drawUI();};
  $('#studioApprovedVersion').onclick=()=>{if(asset()?.approved){versionId=asset().approved;drawUI();}};
  async function action(name,stage,extra={}){
    if(!S.story)return toast('Сначала выберите историю','err');
    const url=endpoint(),sid=S.story.id;
    try{
      for(const id of ['studioStatus','studioMotionStatus'])$('#'+id).textContent='Отправляем задачу…';
      if(name==='motion')$('#studioMotion').disabled=true;
      await api(url+'/'+name,{method:'POST',body:{model:window.stageModel(stage),asset:assetId,version:versionId,comment:$('#studioComment').value,...extra}});
      if(S.story?.id===sid&&endpoint()===url)await refresh();
    }catch(e){toast(e.message,'err',9000);for(const id of ['studioStatus','studioMotionStatus'])$('#'+id).textContent='Не удалось запустить: '+e.message;if(project)$('#studioMotion').disabled=taskBusy()||project.assets.some(a=>!a.approved);}
  }
  $('#studioPlan').onclick=async()=>{
    const replace=!!project?.assets.length;if(replace&&!(await uiConfirm('Новый план заменит рабочие элементы и движение этой части. Сохранённые ролики останутся.',{title:'Заменить план?',ok:'Заменить план'})))return;
    action('plan','studioPlan',{style:$('#styleText').value,confirmReplace:replace,animationReference:$('#btnUseReference').getAttribute('aria-pressed')==='true'?$('#animationReference').value:''});
  };
  $('#studioReload').onclick=refresh;
  $('#studioGenerate').onclick=()=>action('asset','studioAsset');
  $('#studioRepair').onclick=()=>action('repair','studioAsset');
  $('#studioReview').onclick=()=>action('review','studioReview');
  $('#studioApprove').onclick=()=>action('approve',null);
  $('#studioMotion').onclick=()=>action('motion','studioMotion',{comment:$('#studioMotionComment').value});
  async function motionPreview(){
    await refresh();if(!project?.motion)return toast('Сначала создайте движение','err');
    S.viewedAnimId=null;
    loadPreview(await apiText(endpoint()+'/preview'));
  }
  $('#studioPreviewMotion').onclick=()=>motionPreview().catch(e=>toast(e.message,'err'));
  $('#studioPublish').onclick=async()=>{
    try{const r=await api(endpoint()+'/publish',{method:'POST',body:{}});S.story=await api(`/api/stories/${S.story.id}`);renderAnimSide();await loadCurrentAnim(r.id);toast(`Ролик сохранён: v${r.version}`,'ok');}catch(e){toast(e.message,'err');}
  };
  // Reference belongs to production planning as well as the legacy workflow.
  $('#animationDetails').closest('label').after($('#btnUseReference').parentElement);
  const subsInputs=['subsEnabled','subsFont','subsSize','subsBottom','subsColor','subsBackground','subsBoxOpacity','subsOutlineColor','subsBox','subsOutline','subsBold'];
  const subtitleHelp=document.createElement('section');subtitleHelp.className='studio-guide';
  subtitleHelp.innerHTML='<b>Оформление</b><canvas id="subtitleSample" width="540" height="180" hidden></canvas><div class="row-btns"><button id="subtitleEnable" class="btn btn-primary">Включить субтитры</button><button id="subtitleSplit" class="btn btn-ghost">Разделить длинные строки</button></div>';
  $('.subtitle-settings').before(subtitleHelp);
  function renderSubtitleSample(){
    const ctx=$('#subtitleSample').getContext('2d');ctx.fillStyle='#162238';ctx.fillRect(0,0,540,180);
    const buffer=document.createElement('canvas');buffer.width=540;buffer.height=960;
    StudioRuntime.subtitles(buffer.getContext('2d'),{...subtitleSettings(),enabled:true,bottom:65,cues:[{start:0,end:1,text:'Так будут выглядеть ваши субтитры'}]},[],.5);
    ctx.drawImage(buffer,0,780,540,180,0,0,540,180);
  }
  function splitSubtitleCues(){
    const ctx=document.createElement('canvas').getContext('2d');ctx.font=StudioRuntime.subtitleFont({bold:$('#subsBold').checked,size:+$('#subsSize').value,font:$('#subsFont').value});
    subsCues=subsCues.flatMap(c=>{const parts=StudioRuntime.wrap(ctx,c.text,460),total=parts.reduce((n,s)=>n+s.length,0);let time=c.start;
      return parts.map((text,i)=>{const start=time;time=i===parts.length-1?c.end:time+(c.end-c.start)*text.length/Math.max(1,total);return {...c,start,end:time,text};});});
    cueEditor();subsChanged();
  }
  /* Строка субтитров помнит реплику (key), её текст (source) и тайминг (span), из которых собрана.
     Субтитры не зависят от «Текста для озвучки»: новая озвучка только сдвигает строки по времени,
     а заново из реплики строится лишь строка, чья реплика изменилась. */
  const lineText=t=>plainCue(t).replace(/\s+/g,' ').trim();
  const fromCues=cues=>cues.map(c=>({key:c.key,text:lineText(c.text),source:lineText(c.text),span:[c.start,c.end],start:c.start,end:c.end}));
  function mergeSubtitles(cues){
    const groups=new Map(),loose=[];let changed=false;
    for(const line of subsCues){if(line.key==null){loose.push(line);continue;}if(!groups.has(line.key))groups.set(line.key,[]);groups.get(line.key).push(line);}
    const out=[];
    for(const cue of cues){
      const text=lineText(cue.text),lines=groups.get(cue.key)||[];groups.delete(cue.key);
      const legacy=lines.length&&lines.every(l=>l.source===undefined);
      const same=lines.length&&(legacy?lineText(lines.map(l=>l.text).join(' '))===text:lines.every(l=>l.source===text));
      if(!same){out.push(...fromCues([cue]));changed=true;continue;}
      const from=Array.isArray(lines[0].span)?lines[0].span:[Math.min(...lines.map(l=>l.start)),Math.max(...lines.map(l=>l.end))];
      if(Math.abs(from[0]-cue.start)<.005&&Math.abs(from[1]-cue.end)<.005){
        for(const l of lines){out.push(l.span&&l.source!==undefined?l:{...l,source:text,span:[cue.start,cue.end]});if(!l.span||l.source===undefined)changed=true;}
        continue;
      }
      // Новая длина реплики: строки сдвигаются и растягиваются вместе с ней, ручные правки текста сохраняются.
      const k=(cue.end-cue.start)/Math.max(.01,from[1]-from[0]),at=t=>Math.max(0,+(cue.start+(t-from[0])*k).toFixed(3));
      for(const l of lines){const start=at(l.start);out.push({...l,source:text,span:[cue.start,cue.end],start,end:Math.max(start+.05,at(l.end))});}
      changed=true;
    }
    if(groups.size)changed=true; // строки удалённых реплик уходят вместе с ними
    if(!changed)return false;
    subsCues=[...out,...loose].sort((a,b)=>a.start-b.start);
    return true;
  }
  $('#subtitleEnable').onclick=()=>{if(!subsCues.length)subsCues=fromCues(S.cues);$('#subsEnabled').checked=true;splitSubtitleCues();$('#subsStatus').textContent=subsCues.length?'Субтитры включены. Нажмите ▶ у строки или запустите плеер, чтобы проверить.':'В текущем плеере нет реплик. Сначала откройте готовый ролик на шаге «Анимация».';};
  $('#subtitleSplit').onclick=splitSubtitleCues;
  function savedSubtitles(){subsStore[subsLang]=subsCues;return {...subtitleSettings(),cues:subsStore.ru,cuesEn:subsStore.en};}
  function subtitleSettings(){return {enabled:$('#subsEnabled').checked,font:$('#subsFont').value,size:+$('#subsSize').value,bottom:+$('#subsBottom').value,color:$('#subsColor').value,background:$('#subsBackground').value,boxOpacity:+$('#subsBoxOpacity').value,outlineColor:$('#subsOutlineColor').value,box:$('#subsBox').checked,outline:$('#subsOutline').checked,bold:$('#subsBold').checked,cues:subsCues};}
  function installSubtitleLayer(){
    const w=previewWindow();if(!w?.STA_RENDER||w.__subtitleLayer)return;
    const c=w.canvas;if(!c)return;
    const original=w.STA_RENDER.bind(w),nativeSetter=w.STA_SET_SUBTITLES?.bind(w);
    const overlay=document.createElement('canvas');overlay.width=540;overlay.height=960;
    nativeSetter?.({enabled:false});
    w.__subtitleLayer={settings:subtitleSettings()};
    w.STA_SET_SUBTITLES=s=>{w.__subtitleLayer.settings=s;nativeSetter?.({enabled:false});};
    w.STA_RENDER=t=>{original(t);const ctx=c.getContext('2d');ctx.save();ctx.setTransform(c.width/540,0,0,c.height/960,0,0);
      // Shared renderer expects the canonical 540×960 canvas.
      overlay.getContext('2d').clearRect(0,0,540,960);
      StudioRuntime.subtitles(overlay.getContext('2d'),w.__subtitleLayer.settings,S.cues,t);
      ctx.drawImage(overlay,0,0);ctx.restore();};
  }
  function applySubs(){installSubtitleLayer();const w=previewWindow();if(w?.STA_SET_SUBTITLES){w.STA_SET_SUBTITLES(subtitleSettings());w.STA_RENDER(+$('#seek').value);}renderSubtitleSample();showBoxOpacity();window.dispatchEvent(new CustomEvent('subtitles-status'));}
  function showBoxOpacity(){$('#subsBoxOpacityValue').textContent=Math.round(+$('#subsBoxOpacity').value*100)+'%';$('#subsBoxOpacity').disabled=!$('#subsBox').checked;}
  window.subtitleStatus=()=>({loaded:!!S.story&&!!project&&context===endpoint(),enabled:$('#subsEnabled').checked,lines:subsCues.length});
  function cueEditor(){
    $('#subsCues').innerHTML=subsCues.map((c,i)=>`<div class="subtitle-cue"><span class="tiny muted">${String(i+1).padStart(2,'0')}</span><input aria-label="Текст ${i+1}" value="${esc(c.text)}" data-index="${i}" data-key="text"><label class="field"><span>Начало, с</span><input aria-label="Начало ${i+1}" type="number" min="0" step="0.05" value="${Number(c.start).toFixed(2)}" data-index="${i}" data-key="start"></label><label class="field"><span>Конец, с</span><input aria-label="Конец ${i+1}" type="number" min="0" step="0.05" value="${Number(c.end).toFixed(2)}" data-index="${i}" data-key="end"></label><button class="btn btn-ghost btn-sm" data-cue-preview="${i}">▶</button></div>`).join('');
    $$('#subsCues [data-cue-preview]').forEach(b=>b.onclick=()=>{const c=subsCues[+b.dataset.cuePreview];$('#seek').value=(c.start+c.end)/2;applySubs();});
    $$('#subsCues input').forEach(i=>i.oninput=()=>{subsCues[+i.dataset.index][i.dataset.key]=i.dataset.key==='text'?i.value:+i.value;subsChanged();});
  }
  function fillSubs(){
    const s=project?.subtitles||{};
    for(const [id,key,fallback] of [['subsEnabled','enabled',false],['subsFont','font','sans-serif'],['subsSize','size',26],['subsBottom','bottom',150],['subsColor','color','#ffffff'],['subsBackground','background','#080d19'],['subsBoxOpacity','boxOpacity',.85],['subsOutlineColor','outlineColor','#000000'],['subsBox','box',true],['subsOutline','outline',true],['subsBold','bold',true]]){
      const el=$('#'+id);el[el.type==='checkbox'?'checked':'value']=s[key]??fallback;
    }subsStore.ru=s.cues||[];subsStore.en=s.cuesEn||[];subsLang=S.lang==='en'?'en':'ru';subsCues=subsStore[subsLang].length?subsStore[subsLang]:fromCues(S.cues);cueEditor();renderSubtitleSample();showBoxOpacity();
  }
  subsInputs.forEach(id=>$('#'+id).oninput=()=>subsChanged());
  $('#subsFromCues').onclick=()=>{subsCues=fromCues(S.cues);splitSubtitleCues();};
  // Автосохранение оформления и строк субтитров (без кнопки «Сохранить»).
  $('#subsSave').hidden=true;
  const subsSaved=saveIndicator($('#subsSave'),'subsSaved');
  let subsPending=null;
  function subsChanged(){
    subsDirty=true;applySubs();
    if(!S.story)return;
    clearTimeout(subsPending?.timer);
    subsPending={key:endpoint(),body:{subtitles:structuredClone(savedSubtitles())},timer:setTimeout(saveSubs,900)};
    subsSaved('saving');
  }
  async function saveSubs(){
    const job=subsPending;if(!job)return;clearTimeout(job.timer);subsPending=null;
    try{
      await api(job.key+'/subtitles',{method:'POST',body:job.body});
      if(project&&context===job.key)project.subtitles=job.body.subtitles;
      if(context===job.key&&!subsPending){subsDirty=false;subsSaved('saved');}
    }catch(e){if(context===job.key)subsSaved('error',e.message);}
  }
  window.addEventListener('pagehide',()=>{const job=subsPending;if(!job)return;subsPending=null;
    fetch(job.key+'/subtitles',{method:'POST',keepalive:true,headers:{'Content-Type':'application/json'},body:JSON.stringify(job.body)}).catch(()=>{});});
  // Встроенный шрифт субтитров грузится асинхронно: после загрузки перерисовываем кадр и образец.
  window.addEventListener('story-fonts-ready',()=>{renderSubtitleSample();const w=previewWindow();if(w?.STA_RENDER)w.STA_RENDER(+$('#seek').value);});
  StudioRuntime.loadFonts(document);
  window.addEventListener('studio-player-ready',()=>{if(project&&context===endpoint()){if(!subsCues.length)subsCues=fromCues(S.cues);
    // Английские строки следуют за переводом реплик: строка, чья реплика переведена заново, собирается снова.
    else if(subsLang==='en'&&mergeSubtitles(S.cues)){cueEditor();subsChanged();return;}
    cueEditor();applySubs();}});
  window.addEventListener('speech-language-change',()=>{
    const lang=S.lang==='en'?'en':'ru';if(lang===subsLang)return;
    subsStore[subsLang]=subsCues;subsLang=lang;subsCues=subsStore[lang]||[];timeline=null;
    if(project&&context===endpoint()){cueEditor();renderSubtitleSample();}
  });
  // Тайминги озвучки могут прийти раньше проекта субтитров — тогда применяем их после загрузки.
  let timeline=null;
  function adoptTimeline(){
    if(!timeline||!S.story||!project||context!==endpoint()||timeline.key!==context||(timeline.lang||'ru')!==subsLang)return;
    const cues=timeline.cues;timeline=null;
    if(!subsCues.length){subsCues=fromCues(cues);cueEditor();applySubs();return;}
    // Сохраняем только реальные изменения: сдвиг под новую озвучку или новую строку изменённой реплики.
    if(mergeSubtitles(cues)){cueEditor();subsChanged();$('#subsStatus').textContent='Субтитры подстроены под текущую озвучку.';}
    else applySubs();
  }
  window.addEventListener('audio-timeline-ready',e=>{if(!S.story)return;timeline={key:endpoint(),lang:S.lang,cues:structuredClone(e.detail.cues)};adoptTimeline();});
  // Subtitles are drawn by the shared player on the video/audio steps too, so
  // the studio project must be loaded there, not only on the subtitle step.
  window.addEventListener('studio-context',()=>{if([3,4,7,8,9].includes(S.step)||(S.story&&context!==endpoint()))refresh();});
  $('#animPart').addEventListener('change',()=>{if(subsPending)saveSubs();subsDirty=false;refresh();});
  setInterval(async()=>{if(polling||!S.story||!taskBusy())return;polling=true;try{await refresh();}finally{polling=false;}},3000);
  if(S.story)refresh();
})();
