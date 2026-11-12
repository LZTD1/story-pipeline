'use strict';
(() => {
  let revision=0;
  // Decoded music/effects stems live in the parent page, so reloading the
  // player iframe or switching steps never downloads and decodes them again.
  const AUDIO_CACHE=window.__studioAudioCache||(window.__studioAudioCache=new Map());
  let notifyTimer=0;
  function notifyAudio(){if(notifyTimer)return;notifyTimer=setTimeout(()=>{notifyTimer=0;window.dispatchEvent(new CustomEvent('scene-audio-status',{detail:sceneAudioStatus()}));},60);}
  async function download(url,entry){
    const r=await fetch(url);if(!r.ok)throw Error(`HTTP ${r.status}`);
    const total=+r.headers.get('Content-Length')||0;if(!r.body||!total)return r.arrayBuffer();
    const reader=r.body.getReader(),chunks=[];let received=0;
    for(;;){const {done,value}=await reader.read();if(done)break;chunks.push(value);received+=value.length;const progress=Math.min(1,received/total);if(progress-entry.progress>=.02){entry.progress=progress;notifyAudio();}}
    const data=new Uint8Array(received);let offset=0;for(const chunk of chunks){data.set(chunk,offset);offset+=chunk.length;}return data.buffer;
  }
  function audioEntry(url){
    let entry=AUDIO_CACHE.get(url);if(entry&&entry.state!=='error')return entry;
    entry={state:'loading',progress:0,error:''};AUDIO_CACHE.set(url,entry);notifyAudio();
    entry.promise=(async()=>{try{const bytes=await download(url,entry);entry.state='decoding';entry.progress=1;notifyAudio();
      const decoder=window.__studioAudioDecoder||(window.__studioAudioDecoder=new OfflineAudioContext(2,1,48000));
      const buffer=await decoder.decodeAudioData(bytes);entry.state='ready';return buffer;}
      catch(e){entry.state='error';entry.error=e.message||String(e);throw e;}
      finally{notifyAudio();}})();
    entry.promise.catch(()=>{});
    for(const key of [...AUDIO_CACHE.keys()]){if(AUDIO_CACHE.size<=4)break;if(key!==url&&AUDIO_CACHE.get(key).state!=='loading')AUDIO_CACHE.delete(key);}
    return entry;
  }
  // Клипы звуковых эффектов v2 (ElevenLabs / Freesound / встроенный синтез): маленькие файлы, свой кэш побольше.
  const CLIP_CACHE=window.__studioClipCache||(window.__studioClipCache=new Map());
  const isClipEffect=e=>!!e&&!e.layers&&!e.type&&!!(e.source?.preview||e.source?.clip);
  // Короткую подложку браузер зацикливает: берём WAV — у MP3 есть паузы кодека на стыках петли.
  const clipUrl=e=>{const s=e?.source||{};return (e?.kind==='ambience'&&s.clip&&(+s.length||0)<=40?s.clip:s.preview)||s.clip||'';};
  window.sfxClipUrl=clipUrl;
  function clipEntry(url){
    let entry=CLIP_CACHE.get(url);
    if(entry&&entry.state!=='error'){CLIP_CACHE.delete(url);CLIP_CACHE.set(url,entry);return entry;}
    entry={state:'loading',buffer:null,error:''};CLIP_CACHE.set(url,entry);notifyAudio();
    entry.promise=(async()=>{try{const r=await fetch(url);if(!r.ok)throw Error(`HTTP ${r.status}`);
      const decoder=window.__studioAudioDecoder||(window.__studioAudioDecoder=new OfflineAudioContext(2,1,48000));
      entry.buffer=await decoder.decodeAudioData(await r.arrayBuffer());entry.state='ready';return entry.buffer;}
      catch(e){entry.state='error';entry.error=e.message||String(e);throw e;}
      finally{notifyAudio();}})();
    entry.promise.catch(()=>{});
    for(const key of [...CLIP_CACHE.keys()]){if(CLIP_CACHE.size<=240)break;if(key!==url&&CLIP_CACHE.get(key).state!=='loading')CLIP_CACHE.delete(key);}
    return entry;
  }
  window.sfxClipBuffer=e=>CLIP_CACHE.get(clipUrl(e))?.buffer||null;
  function stemState(url,fallback){if(!url)return {state:fallback};const entry=AUDIO_CACHE.get(url);return entry?{state:entry.state==='decoding'?'loading':entry.state,progress:entry.progress,error:entry.error}:{state:'loading',progress:0};}
  function sceneAudioStatus(){
    const project=window.audioProject?.()||{},track=project.variants?.find(v=>v.id===project.selected),count=(project.effects||[]).length;
    const music={...stemState(track?.audioUrl&&(track.previewUrl||track.audioUrl),track?'ready':'none'),name:track?.name||''};
    const clips=(project.effects||[]).filter(isClipEffect);
    let effects;
    if(!project.stems?.effectsUrl&&clips.length){
      // Ошибка одного клипа не блокирует запуск: этот эффект просто не прозвучит.
      const states=clips.map(e=>CLIP_CACHE.get(clipUrl(e))?.state||'loading');
      effects={state:states.some(x=>x==='loading')?'loading':'ready',count,failed:states.filter(x=>x==='error').length};
    }else effects={...stemState(project.stems?.effectsUrl,count?'ready':'none'),count};
    return {music,effects,pending:[music.state,effects.state].some(x=>x==='loading'||x==='error')};
  }
  window.sceneAudioStatus=sceneAudioStatus;
  /* Озвучка реплик: декодированные дорожки хранятся на странице, поэтому перезагрузка плеера
     не скачивает их заново; загрузка идёт небольшими порциями и повторяется при сбое сети. */
  const VOICE_CACHE=window.__studioVoiceCache||(window.__studioVoiceCache=new Map());
  function voiceBuffer(sid,track){
    const key=`${sid}:${track.id}:${track.bytes||0}`;let entry=VOICE_CACHE.get(key);if(entry)return entry;
    entry=(async()=>{
      let last;
      for(let attempt=0;attempt<3;attempt++){
        try{
          const r=await fetch(`/api/stories/${sid}/voices/audio/${track.id}`);if(!r.ok)throw Error(`HTTP ${r.status}`);
          const decoder=window.__studioAudioDecoder||(window.__studioAudioDecoder=new OfflineAudioContext(2,1,48000));
          return await decoder.decodeAudioData(await r.arrayBuffer());
        }catch(e){last=e;await new Promise(resolve=>setTimeout(resolve,400*(attempt+1)));}
      }
      throw last||Error('озвучка не загрузилась');
    })();
    entry.catch(()=>VOICE_CACHE.delete(key));
    for(const old of [...VOICE_CACHE.keys()]){if(VOICE_CACHE.size<=400)break;if(old!==key)VOICE_CACHE.delete(old);}
    VOICE_CACHE.set(key,entry);return entry;
  }
  async function loadVoices(sid,tracks,progress){
    const buffers=new Map();let next=0,done=0;
    const worker=async()=>{while(next<tracks.length){const tr=tracks[next++];buffers.set(tr.cueKey,await voiceBuffer(sid,tr));progress(++done,tracks.length);}};
    await Promise.all(Array.from({length:Math.min(6,tracks.length)},worker));
    return buffers;
  }
  window.addEventListener('studio-player-ready',()=>{
    window.voicePlayback?.dispose?.();window.voicePlayback=null;
    if(window.speechWorkflow?.editing())return;
    const w=previewWindow();
    if(!w?.STA_RENDER)return;
    installSound(w);
    // STA_TIMELINE_FINAL: тайминг реплик окончательный (озвучки нет или ролик уже подогнан под неё) —
    // к репликам можно привязывать звуковые эффекты.
    w.STA_TIMELINE_FINAL=false;
    const original=S.cues.map(c=>({...c})),duration=Number(w.STA_DURATION)||Number($('#seek').max),baseRender=w.STA_RENDER.bind(w);
    const tracks=(S.story?.voiceTracks||[]).filter(t=>t.ok&&t.animId===S.viewedAnimId&&trackLang(t)===S.lang&&S.assign[t.cueKey]===t.voiceId);
    if(!tracks.length){w.STA_TIMELINE_FINAL=true;return;}
    const note=text=>window.setPreviewVoiceNote?.(text);
    async function run(){
      const token=++revision,sid=S.story.id;
      w.STA_TIMELINE_PENDING=true;w.STA_TIMELINE_ERROR=false;w.STA_TIMELINE_ERROR_TEXT='';
      $('#renderStatus').textContent=`Подгоняем анимацию под голос… Скорость речи ${String(S.story?.voiceSpeeds?.[langKey(S.viewedAnimId)]||1).replace('.',',')}×`;
      let ctx=null,retained=false;
      try{
        const buffers=await loadVoices(sid,tracks,(done,total)=>{if(token===revision&&previewWindow()===w&&done<total)note(`Загружается озвучка: ${done} из ${total}`);});
        if(token!==revision||previewWindow()!==w)return false;
        const lengths=new Map([...buffers].map(([key,buffer])=>[key,buffer.duration]));
        ctx=new AudioContext();
        const aid=langKey(S.viewedAnimId),plan=S.story?.speechTimelines?.[aid];
        let shift=0,segments=[],cues;
        if(plan?.cues?.length&&Array.isArray(plan.map)&&Number(plan.duration)>0){
          // Ролик собран под прежнюю озвучку; сервер перенёс новую и посчитал карту времени:
          // каждая сцена растягивается или сжимается под новую длину своей реплики.
          const byKey=new Map(original.map(c=>[c.key,c]));
          cues=plan.cues.map(c=>({...byKey.get(c.key),key:c.key,start:c.start,end:c.end,text:byKey.get(c.key)?.text??c.text}));
          segments=plan.map.map(m=>({oldStart:+m.oldStart,oldEnd:+m.oldEnd,start:+m.start,end:+m.end}));
          shift=Number(plan.duration)-duration;
        }else{
          const fixed=!!S.story?.speechSnapshots?.[aid];
          cues=original.map(c=>{
            // Ролик под готовую озвучку уже учитывает длину реплик; растягиваем, только если звук всё же длиннее.
            const span=Math.max(.01,c.end-c.start),length=lengths.get(c.key)||0,newSpan=fixed?(length>span+.05?length+.05:span):Math.max(span,length+.12);
            const start=c.start+shift,end=start+newSpan;segments.push({oldStart:c.start,oldEnd:c.end,start,end});shift+=newSpan-span;
            return {...c,start,end};
          });
        }
        const oldTime=t=>{let offset=0;for(const s of segments){if(t<s.start)return t-offset;if(t<s.end)return s.oldStart+(t-s.start)*(s.oldEnd-s.oldStart)/(s.end-s.start);offset=s.end-s.oldEnd;}return t-offset;};
        // Retiming sits below the subtitle overlay so subtitles use real audio time.
        const layer=w.__subtitleLayer;
        if(layer){layer.settings={...layer.settings,cues};}
        w.STA_RENDER=t=>{
          const enabled=layer?.settings.enabled;if(layer)layer.settings.enabled=false;
          try{baseRender(oldTime(t));}finally{if(layer)layer.settings.enabled=enabled;}
          if(layer){const c=w.canvas;if(c)StudioRuntime.subtitles(c.getContext('2d'),layer.settings,cues,t);}
        };
        S.cues=cues;w.STA_CUES=()=>cues;w.STA_DURATION=duration+shift;$('#seek').max=duration+shift;
        w.STA_TIME_MAP=segments;
        let nodes=[],base=null,position=0,stalled=0;
        const pause=()=>{for(const {node} of nodes){try{node.stop();}catch{}}nodes=[];base=null;};
        const setVolumes=()=>{for(const item of nodes)item.gain.gain.value=effectiveCueVolume(item.key);};
        const audio=ctx;
        window.voicePlayback={ready:()=>previewWindow()===w,
          // Если браузер не запустил звук (нет устройства вывода, запрет автозапуска), часы аудио стоят.
          // Тогда время отдаёт обычный таймер: ролик идёт без звука, а не замирает на первом кадре.
          time:()=>{
            if(base===null)return null;
            if(audio.state==='running'){stalled=0;return position+audio.currentTime-base;}
            if(!stalled)stalled=performance.now();
            if(performance.now()-stalled>600){base=null;$('#renderStatus').textContent='Браузер не запустил звук — ролик идёт без озвучки. Проверьте устройство вывода и нажмите ▶ ещё раз.';}
            return null;
          },
          pause,setVolumes,dispose:()=>{pause();audio.close().catch(()=>{});},
          sync:(t,force)=>{
            if(!playing){pause();return;}
            if(base!==null&&!force)return;
            if(!force&&stalled&&performance.now()-stalled<1500)return;      // звук не идёт: не пересоздаём узлы каждый кадр
            pause();position=t;base=audio.currentTime;stalled=0;
            // Schedule every utterance against the same audio clock. No per-frame
            // HTMLAudio.play()/seek calls or asynchronous media startup drift.
            for(const cue of cues){const buffer=buffers.get(cue.key);if(!buffer||cue.start+buffer.duration<=t)continue;
              const node=audio.createBufferSource(),gain=audio.createGain();node.buffer=buffer;node.playbackRate.value=1;gain.gain.value=effectiveCueVolume(cue.key);node.connect(gain);gain.connect(audio.destination);
              node.start(base+Math.max(0,cue.start-t),Math.max(0,t-cue.start));nodes.push({node,gain,key:cue.key});
            }
            audio.resume().catch(e=>{$('#renderStatus').textContent='Не удалось включить аудио: '+e.message;});
          }};
        retained=true;w.STA_TIMELINE_FINAL=true;
        window.dispatchEvent(new CustomEvent('audio-timeline-ready',{detail:{cues}}));
        syncCues();renderCueList();
        $('#renderStatus').textContent=`Анимация подогнана под голос · ролик ${clockTime(duration+shift)}`;
        note('');
        return true;
      }catch(e){
        if(token===revision&&previewWindow()===w){
          w.STA_TIMELINE_ERROR=true;w.STA_TIMELINE_ERROR_TEXT=e.message||String(e);
          $('#renderStatus').textContent='Не удалось подстроить таймлайн: '+w.STA_TIMELINE_ERROR_TEXT;
          note('Озвучка не загрузилась: '+w.STA_TIMELINE_ERROR_TEXT+'. Нажмите ▶ — попробуем ещё раз.');
        }
        return false;
      }finally{
        w.STA_TIMELINE_PENDING=false;window.dispatchEvent(new CustomEvent('subtitles-status'));
        if(!retained&&ctx)ctx.close().catch(()=>{});
      }
    }
    w.STA_TIMELINE_RETRY=()=>(w.STA_TIMELINE_READY=run());
    w.STA_TIMELINE_READY=run();
  });
  function installSound(w){
    if(w.STA_AUDIO){w.STA_AUDIO.pause?.();}
    let ctx,dest,music,effects,nodes=[],monitor,ownsContext=true,stemBuffers=new Map(),playbackRevision=0,closed=false;let volumes={music:.25,effects:.5};
    const pause=()=>{playbackRevision++;for(const n of nodes){try{n.stop();}catch{}}nodes=[];};
    function init(){if(ctx||closed)return;ctx=new AudioContext();ownsContext=true;connect();}
    function connect(target){dest=target||ctx.createMediaStreamDestination();music=ctx.createGain();effects=ctx.createGain();monitor=ctx.createGain();monitor.gain.value=target?0:1;monitor.connect(ctx.destination);for(const gain of [music,effects]){gain.connect(monitor);gain.connect(dest);}setVolumes(volumes);}
    const synthesized=new Map();
    async function loadEffects(){const config=window.audioProject?.()||{};
      await Promise.all((config.effects||[]).filter(isClipEffect).map(e=>clipEntry(clipUrl(e)).promise.catch(error=>console.warn('SFX clip:',e.name,error))));
      await Promise.all((config.effects||[]).filter(e=>e.layers).map(async e=>{const key=JSON.stringify(e);if(!synthesized.has(key))synthesized.set(key,StudioSoundSynth.render(e));try{await synthesized.get(key);}catch(error){synthesized.delete(key);throw error;}}));}
    function stemUrls(){const project=window.audioProject?.()||{};const urls=[];const track=project.variants?.find(v=>v.id===project.selected);if(track?.audioUrl)urls.push(['music',track.previewUrl||track.audioUrl]);if(project.stems?.effectsUrl)urls.push(['effects',project.stems.effectsUrl]);return urls;}
    async function loadStems(){const urls=stemUrls();for(const key of ['music','effects'])if(!urls.some(([k])=>k===key))stemBuffers.delete(key);await Promise.all(urls.map(async([key,url])=>{try{stemBuffers.set(key,await audioEntry(url).promise);}catch(e){stemBuffers.delete(key);throw e;}}));}
    const preload=()=>Promise.all([loadStems(),loadEffects()]).finally(notifyAudio);
    async function prepareExport(context,target){pause();if(ctx&&ownsContext){try{ctx.close().catch(()=>{});}catch{}}ctx=context;ownsContext=false;connect(target);await loadStems();await loadEffects();}
    function finishExport(){pause();ctx=null;dest=null;music=null;effects=null;monitor=null;ownsContext=true;}
    function setVolumes(v){volumes={...volumes,...v};if(ctx){music.gain.setValueAtTime(volumes.music,ctx.currentTime);effects.gain.setValueAtTime(volumes.effects,ctx.currentTime);}}
    async function play(t=0,options={}){init();if(!ctx)return;ctx.resume().catch(()=>{});pause();const revision=playbackRevision;await loadStems();await loadEffects();if(revision!==playbackRevision)return;if(playing&&options.startAt==null)t=+$('#seek').value;const now=options.startAt??ctx.currentTime;
      const config=window.audioProject?.()||{},track=config.variants?.find(v=>v.id===config.selected);
      const total=Number(w.STA_DURATION)||60;
        if(stemBuffers.has('music')){const source=ctx.createBufferSource(),gain=ctx.createGain(),buffer=stemBuffers.get('music');if(t<buffer.duration){source.buffer=buffer;gain.gain.value=1;source.connect(gain);gain.connect(music);source.start(now,Math.max(0,t));nodes.push(source);}
       }else if(track?.notes){for(const note of track.notes){if(note.time+note.duration<=t||note.time>=total)continue;
        const offset=Math.max(0,t-note.time),length=note.duration-offset,start=now+Math.max(0,note.time-t),o=ctx.createOscillator(),gain=ctx.createGain();
        o.type=note.wave;o.frequency.value=note.frequency;gain.gain.setValueAtTime(0,start);gain.gain.linearRampToValueAtTime(note.volume,start+Math.min(.03,length/3));gain.gain.linearRampToValueAtTime(0,start+length);o.connect(gain);gain.connect(music);o.start(start);o.stop(start+length);nodes.push(o);
      }}else if(track){const roots={calm:130.81,warm:146.83,tense:110,space:82.41},root=(roots[track.mood]||110)*Math.pow(2,(track.seed%5)/12);
        for(let at=Math.floor(t/2)*2;at<total;at+=2){const start=now+Math.max(0,at-t),length=Math.min(2,total-Math.max(t,at));if(length<=0)continue;
          for(const ratio of [1,1.5,track.mood==='tense'?1.189:1.26]){const o=ctx.createOscillator(),gain=ctx.createGain();o.type='sine';o.frequency.value=root*ratio*(1+((Math.floor(at/8)+track.seed)%3)*.125);gain.gain.setValueAtTime(0,start);gain.gain.linearRampToValueAtTime(.018,start+.1);gain.gain.linearRampToValueAtTime(0,start+length);o.connect(gain);gain.connect(music);o.start(start);o.stop(start+length);nodes.push(o);}}}
       if(stemBuffers.has('effects')){const source=ctx.createBufferSource(),gain=ctx.createGain(),buffer=stemBuffers.get('effects');source.buffer=buffer;gain.gain.value=1;source.connect(gain);gain.connect(effects);source.start(now,Math.max(0,t),Math.max(.01,buffer.duration-t));nodes.push(source);
        }else for(const effect of config.effects||[]){const length=effect.duration||.5;if(effect.time+length<=t||effect.time>=total)continue;
         if(effect.layers){const source=ctx.createBufferSource();source.buffer=await synthesized.get(JSON.stringify(effect));source.connect(effects);source.start(now+Math.max(0,effect.time-t),Math.max(0,t-effect.time));nodes.push(source);continue;}
         if(!effect.type){if(isClipEffect(effect))scheduleClip(effect,t,now,total);continue;}
        const start=now+Math.max(0,effect.time-t),remaining=length-Math.max(0,t-effect.time),gain=ctx.createGain();gain.gain.setValueAtTime(.12*(effect.volume??1),start);gain.gain.exponentialRampToValueAtTime(.0001,start+remaining);gain.connect(effects);
        let source;if(['wind','hit','step'].includes(effect.type)){const buffer=ctx.createBuffer(1,Math.ceil(ctx.sampleRate*remaining),ctx.sampleRate),data=buffer.getChannelData(0);let seed=effect.id||1;for(let i=0;i<data.length;i++){seed=(seed*1664525+1013904223)>>>0;data[i]=(seed/4294967296*2-1)*.6;}source=ctx.createBufferSource();source.buffer=buffer;}else{source=ctx.createOscillator();source.type='sine';source.frequency.setValueAtTime(effect.type==='bell'?880:220,start);source.frequency.exponentialRampToValueAtTime(effect.type==='bell'?660:70,start+remaining);}source.connect(gain);source.start(start);source.stop(start+remaining);nodes.push(source);}
    }
    function scheduleClip(effect,t,now,total){
      // Клип эффекта на общих аудиочасах: громкость = нормировка клипа × громкость эффекта, фейды и панорама как в экспорте.
      const buffer=CLIP_CACHE.get(clipUrl(effect))?.buffer;if(!buffer)return;
      const time=Number(effect.time)||0,length=Math.min(Number(effect.duration)||.5,total-time),skip=Math.max(0,t-time);
      if(length<=.02||skip>=length)return;
      const loop=effect.kind==='ambience'&&buffer.duration+.01<length;
      if(!loop&&skip>=buffer.duration)return;
      const node=ctx.createBufferSource(),gain=ctx.createGain(),pan=ctx.createStereoPanner?ctx.createStereoPanner():null;
      node.buffer=buffer;node.loop=loop;
      const peak=Math.max(0,(Number(effect.source.gain)||1)*(effect.volume??.5));
      const fadeIn=Math.min(Number(effect.fadeIn)||0,length/2),fadeOut=Math.min(Number(effect.fadeOut)||0,length/2);
      const level=x=>peak*Math.min(1,fadeIn>0?x/fadeIn:1,fadeOut>0?(length-x)/fadeOut:1);
      const start=now+Math.max(0,time-t),end=start+(length-skip);
      gain.gain.setValueAtTime(level(skip),start);
      if(fadeIn>0&&skip<fadeIn)gain.gain.linearRampToValueAtTime(level(fadeIn),start+(fadeIn-skip));
      if(fadeOut>0){const from=length-fadeOut;if(skip<from)gain.gain.setValueAtTime(level(from),start+(from-skip));gain.gain.linearRampToValueAtTime(0,end);}
      node.connect(gain);
      if(pan){pan.pan.value=Math.max(-1,Math.min(1,Number(effect.pan)||0));gain.connect(pan);pan.connect(effects);}else gain.connect(effects);
      node.start(start,loop?skip%buffer.duration:skip);node.stop(end);nodes.push(node);
    }
    // Каждая перезагрузка плеера создавала новый AudioContext и не закрывала старый: за долгий сеанс
    // браузер исчерпывал звуковые устройства. Плеер закрывает контекст при выгрузке ролика.
    const close=()=>{pause();closed=true;if(ctx&&ownsContext){try{ctx.close().catch(()=>{});}catch{}}ctx=null;};
    w.STA_AUDIO={close,play,pause,preload,ready:preload,pending:()=>sceneAudioStatus().pending,unlock:()=>{init();ctx?.resume().catch(()=>{});},prepareExport,finishExport,seek:t=>{if(playing)return play(t);pause();},setVolumes,get stream(){return dest?.stream;},diagnostics:()=>({state:ctx?.state,musicVolume:volumes.music,effectsVolume:volumes.effects,musicLoaded:stemBuffers.has('music'),nodes:nodes.length})};
    updateSceneAudio();$('#sceneAudioHint').textContent='Музыка и эффекты добавляются только во вкладке «Аудио». Без выбранной дорожки музыка не звучит.';
    // Контекст звука создаётся при первом воспроизведении, а не при каждой загрузке плеера.
    window.setTimeout(()=>{if(previewWindow()===w)preload().catch(e=>console.warn('Audio preload:',e));},0);
  }
})();
