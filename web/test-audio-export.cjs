const vm=require('node:vm'),fs=require('node:fs'),assert=require('node:assert/strict');
const events={},connections=[],started=[];
function node(){return {gain:{value:1,setValueAtTime(){},linearRampToValueAtTime(){},exponentialRampToValueAtTime(){}},frequency:{value:0,setValueAtTime(){},exponentialRampToValueAtTime(){}},connect(to){connections.push([this,to]);},start(t){started.push(t);},stop(){}};}
class Context{
  constructor(){this.currentTime=10;this.destination={speaker:true};this.sampleRate=100;}
  createGain(){return node();}createOscillator(){return node();}
  createMediaStreamDestination(){return {stream:{}};}async resume(){}async close(){}
}
const w={STA_RENDER(){},STA_DURATION:20};
const runtime={window:{setTimeout(){},addEventListener:(k,f)=>events[k]=f,audioProject:()=>({selected:'v',variants:[{id:'v',notes:[{time:0,duration:2,frequency:220,volume:.03,wave:'sine'}]}],effects:[{id:1,type:'bell',time:3,duration:1,volume:.5}]})},
  frame:()=>({contentWindow:w}),S:{cues:[],story:{voiceTracks:[]}},AudioContext:Context,updateSceneAudio(){},playing:false,$:()=>({value:0,textContent:'',max:20})};
vm.runInNewContext(fs.readFileSync(__dirname+'/audio-timeline.js','utf8'),runtime);
(async()=>{
  await events['studio-player-ready']();
  const ctx=new Context(),dest=ctx.createMediaStreamDestination();
  await w.STA_AUDIO.prepareExport(ctx,dest);
  w.STA_AUDIO.setVolumes({music:.2,effects:.7});
  await w.STA_AUDIO.play(0,{startAt:11});
  assert.deepEqual(started,[11,14]);
  assert.equal(connections.filter(([,to])=>to===dest).length,2,'Both music and effects reach recording destination');
  const monitor=connections.find(([,to])=>to===ctx.destination)[0];
  assert.equal(monitor.gain.value,0,'Export monitoring does not double preview volume');
  w.STA_AUDIO.finishExport();
 // A suspended AudioContext must never block the visual export.
 class StuckContext extends Context { resume(){return new Promise(()=>{});} }
 const stuck=new StuckContext();
 await w.STA_AUDIO.prepareExport(stuck,stuck.createMediaStreamDestination());
 await Promise.race([w.STA_AUDIO.play(0,{startAt:11}),new Promise((_,reject)=>setTimeout(()=>reject(Error('play blocked by suspended audio')),80))]);
 w.STA_AUDIO.finishExport();
  console.log('Audio export: common destination, shared clock, muted monitoring and non-blocking suspended context passed');
})().catch(e=>{console.error(e);process.exitCode=1;});
