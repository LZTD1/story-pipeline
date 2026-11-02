'use strict';
// Explicit workspace containers keep the shared player mounted while stages change.
(() => {
  const style=document.querySelector('#styleEditor');
  const direction=document.createElement('section');direction.className='style-direction';
  const result=document.createElement('section');result.className='style-result';
  direction.append(document.querySelector('#styleNotes').closest('label'));
  const model=document.querySelector('[data-ai="style"]');if(model)direction.append(model.closest('label'));
  direction.append(document.querySelector('#btnGenStyle'));
  result.append(document.querySelector('#styleText').closest('label'));
  for(const child of [...style.children])result.append(child);
  style.append(direction,result);
  const subtitles=document.querySelector('[data-panel="subtitles"]');
  const settings=document.createElement('div');settings.className='subtitle-controls';
  subtitles.querySelector('#subtitlePlayerSlot').after(settings);
  for(const child of [...subtitles.children]){
    if(child!==settings && !child.classList.contains('panel-head') && child.id!=='subtitlePlayerSlot')settings.append(child);
  }
  const render=document.querySelector('[data-panel="render"]');
  render.classList.add('export-screen');
  render.querySelector('h2').textContent='Соберите готовое видео';
  const layout=document.createElement('div');layout.className='export-layout';
  const preview=document.createElement('section');preview.className='export-player-card';
  const sidebar=document.createElement('div');sidebar.className='export-sidebar';
  const slot=render.querySelector('#finalPlayerSlot');
  const mixer=render.querySelector('.card');
  const actions=render.querySelector('.render-box');
  const checklist=document.createElement('section');checklist.className='card export-checklist';
  const file=document.createElement('section');file.className='card export-file';
  file.innerHTML='<h3>Параметры файла</h3><div class="export-setting"><span>Формат</span><strong>MP4</strong></div><div class="export-setting"><span>Разрешение</span><strong>1080 × 1920</strong></div><div class="export-setting"><span>Частота кадров</span><strong>60 FPS</strong></div>';
  const mixDetails=document.createElement('details');mixDetails.className='export-mix';
  const mixSummary=document.createElement('summary');mixSummary.textContent='Громкость и микшер';mixDetails.append(mixSummary,mixer);
  layout.append(preview,sidebar);preview.append(slot);sidebar.append(checklist,file,mixDetails);file.append(actions);render.append(layout);
  function readiness(){
    const part=String(document.querySelector('#animPart').value);
    const approved=(S.story?.revisions?.[part]||[]).some(r=>r.isFinal);
    const animation=!!S.viewedAnimId;
    const voiced=S.cues.length>0&&S.cues.every(c=>(S.story?.voiceTracks||[]).some(t=>t.animId===S.viewedAnimId&&t.cueKey===c.key&&t.voiceId===S.assign[c.key]&&t.ok));
    checklist.innerHTML='<h3>Проверка перед экспортом</h3>'+[['Сценарий утверждён',approved],['Анимация сохранена',animation],['Озвучка готова',voiced]].map(([label,ready])=>`<div class="export-check"><span>${label}</span><b class="${ready?'ready':''}">${ready?'✓':'—'}</b></div>`).join('')+'<div class="export-check"><span>Субтитры</span><span class="muted tiny">по желанию</span></div><div class="export-check"><span>Музыка и эффекты</span><span class="muted tiny">по желанию</span></div>';
  }
  window.addEventListener('studio-context',readiness);window.addEventListener('studio-player-ready',readiness);readiness();
  const cues=document.querySelector('[data-panel="cues"] #cuesCard');
  if(cues){
    const controls=document.createElement('div');controls.className='narrator-controls';
    const field=document.createElement('label');field.className='field';field.innerHTML='<span>Один голос для всех реплик</span>';
    const select=document.createElement('select');select.setAttribute('aria-label','Общий диктор');field.append(select);
    const apply=document.createElement('button');apply.className='btn btn-ghost';apply.textContent='Применить ко всем';controls.append(field,apply);controls.insertAdjacentHTML('beforeend',voiceSpeedControl());cues.prepend(controls);syncVoiceSpeed();
    const fill=()=>{const selected=select.value;select.innerHTML=S.voices.map(v=>`<option value="${esc(v.id)}">${esc(v.name)}</option>`).join('');if(S.voices.some(v=>v.id===selected))select.value=selected;};
    window.addEventListener('studio-context',fill);fill();
    apply.onclick=async()=>{if(ttsRunning)return toast('Остановите озвучку перед сменой голоса','warn');if(!select.value)return;S.assign=Object.fromEntries(S.cues.map(c=>[c.key,select.value]));try{await saveVoiceAssignments();renderCueList();renderVoiceTable();toast('Голос применён ко всем репликам','ok');}catch(e){toast(e.message,'err');}};
  }
})();
