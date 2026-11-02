const assert=require('node:assert/strict');
const runtime=require('./studio-runtime.js');
const g={measureText:s=>({width:s.length*12}),save(){},restore(){},fillRect(){},strokeText(){},fillText(text,x,y){this.lines.push({text,x,y});},lines:[]};
const chunks=runtime.wrap(g,'Очень длинная реплика должна последовательно показываться одной строкой',100);
assert(chunks.length>1);assert(chunks.every(s=>g.measureText(s).width<=100));
assert(runtime.wrap(g,'один два три четыре пять шесть семь восемь девять',10000).every(s=>s.split(/\s+/).length<=7));
runtime.subtitles(g,{enabled:true,size:26,bottom:65},[{start:0,end:10,text:'Один два три четыре пять шесть семь восемь девять десять'}],5);
assert.equal(g.lines.length,1);assert.equal(g.lines[0].y,895);
// Subtitle box opacity: default 85%, adjustable, clamped to 0..1.
const alphaOf=settings=>{const seen=[];const h={...g,lines:[],set globalAlpha(v){this._a=v;},get globalAlpha(){return this._a;},fillRect(){seen.push(this._a);}};runtime.subtitles(h,{enabled:true,box:true,...settings},[{start:0,end:1,text:'Текст'}],.5);return seen[0];};
assert.equal(alphaOf({}),.85);assert.equal(alphaOf({boxOpacity:.3}),.3);assert.equal(alphaOf({boxOpacity:0}),0);assert.equal(alphaOf({boxOpacity:5}),1);
const state=runtime.poseAt([{t:0,pose:{head:0},dx:0},{t:2,pose:{head:60},dx:20}],1);
assert.equal(state.pose.head,30);assert.equal(state.dx,10);
assert.equal(runtime.poseAt([{t:0,pose:{head:20}}],10).pose.head,20);
console.log('Studio runtime: single-line subtitles and deterministic interpolation passed');
