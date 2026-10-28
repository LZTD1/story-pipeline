'use strict';
(() => {
  let watching = false, current = null;
  const key = () => S.story && `offline-export:${S.story.id}:${S.viewedAnimId}`;
  const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
  const terminal = job => ['done', 'error', 'cancelled', 'interrupted'].includes(job.status);
  function show(job) {
    current = job;
    $('#renderStatus').textContent = job.message;
    $('#renderBar').style.width = `${job.status === 'done' ? 100 : Math.min(95, job.completedFrames / job.totalFrames * 90)}%`;
    $('#btnStopRender').disabled = terminal(job);
    $('#btnRender').disabled = !terminal(job);
    $('#btnResumeRender').hidden = !['error', 'cancelled', 'interrupted'].includes(job.status);
    if (job.status === 'done') {
      const link = $('#exportDownload');
      link.href = job.url; link.download = job.filename; link.hidden = false;
      $('#exportPreview').src = job.url; $('#exportPreview').hidden = false;
    }
  }
  async function watch(sid, aid, jid) {
    if (watching) return;
    watching = true;
    try {
      while (S.story?.id === sid && S.viewedAnimId === aid) {
        const job = await api(`/api/stories/${sid}/exports/${jid}`);
        show(job);
        if (terminal(job)) {
          if (job.status === 'done') toast('MP4 готов: 1080×1920, 60 FPS. Нажмите «Скачать».', 'ok', 7000);
          return;
        }
        await delay(1500);
      }
    } catch (e) {
      $('#renderStatus').textContent = `Не удалось получить статус: ${e.message}. Экспорт продолжает работать на сервере.`;
      $('#btnRender').disabled = false;
    } finally { watching = false; }
  }
  $('#btnRender').textContent = 'Экспорт MP4 · 1080p60';
  $('#btnRender').onclick = async () => {
    if (!S.story || !S.viewedAnimId || !S.animHtml) return toast('Откройте сохранённую анимацию', 'warn');
    const w = frame().contentWindow;
    if (!w || typeof w.STA_RENDER !== 'function' || w.STA_TIMELINE_PENDING || w.STA_TIMELINE_ERROR) {
      return toast('Дождитесь готовности анимации и синхронизации речи', 'warn');
    }
    if (watching) return;
    const sid = S.story.id, aid = S.viewedAnimId;
    playing = false; cancelAnimationFrame(rafId); stopPreviewAudio(); w.STA_AUDIO?.pause?.();
    $('#btnPlay').textContent = '▶';
    $('#btnRender').disabled = true;
    try {
      const saved = localStorage.getItem(key());
      if (saved) {
        const previous = await api(`/api/stories/${sid}/exports/${saved}`).catch(() => null);
        if (previous && !terminal(previous)) { await watch(sid, aid, saved); return; }
      }
      const tracks = {}, voiceVolumes = {};
      for (const cue of S.cues) {
        const track = (S.story.voiceTracks || []).find(t => t.ok && t.animId === aid && t.cueKey === cue.key && t.voiceId === S.assign[cue.key]);
        if (track) tracks[cue.key] = track.id;
        voiceVolumes[cue.key] = effectiveCueVolume(cue.key);
      }
      const audioProject = structuredClone(window.audioProject?.() || {});
      audioProject.musicVolume = +$('#musicVolume').value;
      audioProject.effectsVolume = +$('#effectsVolume').value;
      const job = await api(`/api/stories/${sid}/exports`, {method: 'POST', body: {
        animationId: aid, duration: +$('#seek').max, cues: S.cues, timeMap: w.STA_TIME_MAP || [],
        subtitles: w.__subtitleLayer?.settings || {enabled:false}, tracks, voiceVolumes, audioProject,
      }});
      localStorage.setItem(`offline-export:${sid}:${aid}`, job.id);
      $('#exportDownload').hidden = true; $('#exportPreview').hidden = true;
      await watch(sid, aid, job.id);
    } catch (e) {
      $('#renderStatus').textContent = 'Экспорт не запущен: ' + e.message;
      $('#btnRender').disabled = false;
      toast(e.message, 'err', 9000);
    }
  };
  $('#btnStopRender').textContent = 'Отменить экспорт';
  $('#btnStopRender').onclick = async () => {
    if (!current) return;
    try { show(await api(`/api/stories/${current.storyId}/exports/${current.id}/cancel`, {method:'POST'})); }
    catch (e) { toast(e.message, 'err'); }
  };
  const resume = document.createElement('button');
  resume.id = 'btnResumeRender'; resume.className = 'btn btn-ghost'; resume.hidden = true;
  resume.textContent = 'Продолжить с готовых фрагментов';
  $('#btnStopRender').after(resume);
  resume.onclick = async () => {
    if (!current || watching) return;
    try {
      const job = await api(`/api/stories/${current.storyId}/exports/${current.id}/resume`, {method:'POST'});
      await watch(job.storyId, job.animationId, job.id);
    } catch(e) { toast(e.message, 'err'); }
  };
  window.addEventListener('studio-player-ready', async () => {
    // Wait for the previous context's poll to exit before restoring a saved job.
    const sid = S.story?.id, aid = S.viewedAnimId, jid = key() && localStorage.getItem(key());
    while (watching) await delay(100);
    if (jid && S.story?.id === sid && S.viewedAnimId === aid) await watch(sid, aid, jid);
  });
  window.addEventListener('audio-timeline-ready', () => {
    if (current && current.storyId === S.story?.id && current.animationId === S.viewedAnimId) {
      setTimeout(() => show(current), 0);
    }
  });
})();
