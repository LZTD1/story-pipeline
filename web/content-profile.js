'use strict';
(() => {
  const categories={whatif:'🌀 Что, если…',scifi:'🚀 Научная фантастика',comedy:'😂 Юмор и абсурд',adventure:'🧭 Приключения',education:'🧠 Познавательное объяснение',life:'🏠 Жизненная история',drama:'❤️ Драма и выбор',kind:'✨ Добрая история',fantasy:'🐉 Фэнтези и магия',detective:'🔎 Детектив и загадка',thriller:'⏱️ Триллер и выживание',horror:'👁️ Мистика и хоррор',interactive:'💬 Интерактивная история'};
  const tones={engaging:'Увлекательный',funny:'Смешной',serious:'Серьёзный',warm:'Тёплый',tense:'Тревожный',mixed:'Смешанный'};
  const delivery={you:'Обращение на «вы» («Вы…»)',me:'От первого лица («Я…»)',hero:'История героя (он/она)',explain:'Объяснение явления'};
  const panel=document.createElement('section');panel.className='studio-guide';
  const select=(id,label,values)=>`<label class="field"><span>${label}</span><select id="${id}">${Object.entries(values).map(([v,l])=>`<option value="${v}">${l}</option>`).join('')}</select></label>`;
  panel.innerHTML='<b>Направление истории — общее для всех частей</b><div class="studio-toolbar">'+select('contentCategory','Категория',categories)+select('contentTone','Тон',tones)+select('contentDelivery','Подача',delivery)+'</div><label class="field"><span>Тема / что, если…</span><textarea id="contentTopic" rows="2" placeholder="Например: вы умеете останавливать время на одну секунду"></textarea></label><button class="btn btn-primary" id="saveContentProfile">Сохранить направление</button><p id="contentProfileStatus" role="status"></p>';
  $('[data-panel="ideas"]').prepend(panel);
  const interactive=document.createElement('section');interactive.className='studio-guide';interactive.hidden=true;
  interactive.innerHTML='<h3>💬 Продолжение по комментариям</h3><p>Каждая часть заканчивается вопросом зрителям. Вставьте выбранный комментарий или итог голосования вручную: автоматического чтения соцсетей нет. Сначала утвердите предыдущую часть, затем создайте только следующую. Общая кнопка сценария создаёт три предварительных черновика.</p><label class="field"><span>Выбранный ответ зрителей / решение для продолжения</span><textarea id="interactiveAnswer" maxlength="2000" rows="3" placeholder="Зрители выбрали: открыть синюю дверь. Герой должен проверить, что за ней."></textarea></label><button class="btn btn-ghost" id="saveInteractiveAnswer">Сохранить ответ</button><div id="interactiveAnswerHistory"></div><label class="field"><span>Какую часть продолжить</span><select id="interactiveNextPart"><option value="2">Часть 2 — после утверждённой части 1</option><option value="3">Часть 3 — после утверждённой части 2</option><option value="1">Новый эпизод — после утверждённой части 3</option></select></label><button class="btn btn-primary" id="generateInteractiveNext">Создать только продолжение по ответам</button><p id="interactiveStatus" role="status"></p>';
  $('[data-panel="script"]').prepend(interactive);
  function renderInteractive(){
    interactive.hidden=$('#contentCategory').value!=='interactive';
    $('#interactiveAnswerHistory').innerHTML=(S.story?.interactiveFeedback||[]).slice(-5).map(x=>`<p>${esc(x.text)}</p>`).join('');
  }
  $('#contentCategory').addEventListener('change',renderInteractive);
  async function saveAnswer(){
    const text=$('#interactiveAnswer').value.trim();if(!text)return;
    const sid=S.story.id;
    const r=await api(`/api/stories/${sid}/interactive-feedback`,{method:'POST',body:{text}});
    if(S.story?.id!==sid)return;
    S.story.interactiveFeedback=r.feedback;$('#interactiveAnswer').value='';renderInteractive();
  }
  $('#saveInteractiveAnswer').onclick=async()=>{try{if(!S.story)throw Error('Сначала откройте историю');await saveAnswer();$('#interactiveStatus').textContent='Ответ сохранён и будет учтён при продолжении.';}catch(e){toast(e.message,'err');}};
  $('#generateInteractiveNext').onclick=async()=>{
    const button=$('#generateInteractiveNext');button.disabled=true;
    try{
      await save();await saveAnswer();
      const sid=S.story.id,targetPart=+$('#interactiveNextPart').value;
      const job=await api(`/api/stories/${sid}/script/generate`,{method:'POST',body:{topic:$('#topic').value.trim()||S.story.title,details:$('#scriptDetails').value.trim(),targetPart,model:window.stageModel?.('script')||S.settings.chatModel}});
      let current=job;
      while(['queued','running'].includes(current.status)){
        $('#interactiveStatus').textContent=current.message;
        await new Promise(resolve=>setTimeout(resolve,1800));
        const r=await api(`/api/stories/${sid}/script/jobs`);current=r.jobs.find(x=>x.id===job.id);if(!current)throw Error('Задача не найдена');
      }
      if(current.status!=='done')throw Error(current.message);
      if(S.story?.id===sid)await openStory(sid);
      $('#interactiveStatus').textContent='Продолжение сохранено новой версией. Проверьте и утвердите; старые сценарии и ролики не удалены.';
    }catch(e){$('#interactiveStatus').textContent=e.message;}finally{button.disabled=false;}
  };
  $('#genre').closest('label').hidden=true;
  let loaded=null,dirty=false;
  const value=()=>({category:$('#contentCategory').value,tone:$('#contentTone').value,delivery:$('#contentDelivery').value,topic:$('#contentTopic').value});
  function load(){
    if(!S.story||loaded===S.story.id)return;
    loaded=S.story.id;dirty=false;
    const p=S.story.contentProfile||{category:'whatif',tone:'engaging',delivery:'you',topic:''};
    for(const [id,key] of [['contentCategory','category'],['contentTone','tone'],['contentDelivery','delivery'],['contentTopic','topic']])$('#'+id).value=p[key];
    $('#interactiveAnswer').value='';renderInteractive();
    $('#contentProfileStatus').textContent=S.story.contentProfile?'✓ Направление сохранено. Оно действует для идей, всех частей и ИИ-правок.':'Выберите направление. При генерации оно сохранится автоматически. Старые идеи и сценарии не изменятся.';
  }
  panel.addEventListener('input',()=>{dirty=true;$('#contentProfileStatus').textContent='Есть изменения. Сохраните направление или нажмите «Сгенерировать идеи».';});
  async function save(){
    if(!S.story)throw Error('Сначала создайте историю');
    const result=await api(`/api/stories/${S.story.id}/content-profile`,{method:'POST',body:{profile:value()}});
    S.story.contentProfile=result.profile;dirty=false;$('#contentProfileStatus').textContent='✓ Сохранено для идей и всех частей сценария.';
  }
  $('#saveContentProfile').onclick=()=>save().catch(e=>toast(e.message,'err'));
  const generate=$('#btnGenIdeas').onclick;
  $('#btnGenIdeas').onclick=async()=>{try{await save();await generate();}catch(e){toast(e.message,'err');}};
  const script=$('#btnGenScript').onclick;
  $('#btnGenScript').onclick=async()=>{try{if(dirty||!S.story?.contentProfile)await save();await script();}catch(e){toast(e.message,'err');}};
  window.addEventListener('studio-context',load);load();
})();
