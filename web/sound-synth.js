'use strict';
// Shared by preview and headless Chromium export. No model-authored code.
globalThis.StudioSoundSynth = {
  async render(effect, rate=44100) {
    const length=Math.max(1,Math.ceil(effect.duration*rate));
    const ctx=new OfflineAudioContext(2,length,rate);
    const layers=effect.layers||[];
    const scale=.85*(effect.volume??1)/Math.max(1,layers.reduce((sum,l)=>sum+(l.gain??.2),0));
    for(let index=0;index<layers.length;index++){
      const l=layers[index],at=l.offset||0,duration=l.duration??effect.duration,end=Math.min(effect.duration,at+duration);
      if(end<=at)continue;
      let source;
      if(l.source==='noise'){
        const buffer=ctx.createBuffer(1,Math.ceil(duration*rate),rate),data=buffer.getChannelData(0);
        let seed=((Number(effect.id)||1)+index*7919)>>>0;
        for(let i=0;i<data.length;i++){seed=(Math.imul(seed,1664525)+1013904223)>>>0;data[i]=seed/2147483648-1;}
        source=ctx.createBufferSource();source.buffer=buffer;
      }else{
        source=ctx.createOscillator();source.type=l.source;
        source.frequency.setValueAtTime(l.frequency??220,at);
        source.frequency.exponentialRampToValueAtTime(l.endFrequency??l.frequency??220,end);
      }
      const filter=ctx.createBiquadFilter();filter.type='lowpass';filter.frequency.value=l.lowpass??12000;
      const gain=ctx.createGain(),pan=ctx.createStereoPanner();pan.pan.value=l.pan??0;
      const peak=scale*(l.gain??.2),attack=Math.min(l.attack??.01,(end-at)/2),release=Math.min(l.release??.2,(end-at)-attack);
      gain.gain.setValueAtTime(0,at);gain.gain.linearRampToValueAtTime(peak,at+attack);
      gain.gain.setValueAtTime(peak,end-release);gain.gain.linearRampToValueAtTime(0,end);
      source.connect(filter);filter.connect(gain);gain.connect(pan);pan.connect(ctx.destination);
      if(l.modDepth&&l.modRate){
        const mod=ctx.createOscillator(),depth=ctx.createGain(),amp=ctx.createGain();
        // Insert amplitude modulation before the envelope so the attack remains intact.
        filter.disconnect();filter.connect(amp);amp.connect(gain);
        amp.gain.value=1-l.modDepth/2;depth.gain.value=l.modDepth/2;
        mod.frequency.value=l.modRate;mod.connect(depth);depth.connect(amp.gain);mod.start(at);mod.stop(end);
      }
      if(l.echo){
        for(let repeat=1;repeat<=3;repeat++){
          const delay=ctx.createDelay(3),wet=ctx.createGain();delay.delayTime.value=(l.echoDelay??.12)*repeat;
          wet.gain.value=l.echo**repeat;pan.connect(delay);delay.connect(wet);wet.connect(ctx.destination);
        }
      }
      source.start(at);source.stop(end);
    }
    const buffer=await ctx.startRendering();
    let peak=0;for(let channel=0;channel<2;channel++)for(const sample of buffer.getChannelData(channel))peak=Math.max(peak,Math.abs(sample));
    if(peak>.95)for(let channel=0;channel<2;channel++){const data=buffer.getChannelData(channel);for(let i=0;i<data.length;i++)data[i]*=.95/peak;}
    return buffer;
  }
};
