/* Shared deterministic renderer: editor, preview and exported standalone HTML. */
'use strict';
const StudioRuntime = (() => {
  const bones = {
    torso: [null,0,0,110], head:['torso',0,-12,0],
    upperArmL:['torso',-38,15,65], lowerArmL:['upperArmL',0,65,60],
    upperArmR:['torso',38,15,65], lowerArmR:['upperArmR',0,65,60],
    thighL:['torso',-20,110,85], shinL:['thighL',0,85,80],
    thighR:['torso',20,110,85], shinR:['thighR',0,85,80],
  };
  const clamp=(x,a,b)=>Math.max(a,Math.min(b,x));
  function matrix(name,pose,cache={}) {
    if(cache[name])return cache[name];
    const [parent,x,y]=bones[name], m=parent?matrix(parent,pose,cache).translate(x,y):new DOMMatrix();
    return cache[name]=m.rotate(clamp(Number(pose[name])||0,-100,100));
  }
  function shapes(g,spec,bone=null) {
    for(const s of spec.shapes||[]) {
      if(bone && s.bone!==bone)continue;
      g.save();g.fillStyle=s.fill||'#718096';g.strokeStyle=s.stroke||'transparent';g.lineWidth=s.strokeWidth??1;g.globalAlpha=s.opacity??1;
      let path;
      if(s.type==='path')path=new Path2D(s.d);
      else {path=new Path2D();if(s.type==='ellipse')path.ellipse(s.x,s.y,s.rx,s.ry,0,0,Math.PI*2);else path.rect(s.x,s.y,s.w,s.h);}
      if(s.fill!=='none')g.fill(path);if(s.stroke&&s.stroke!=='none')g.stroke(path);g.restore();
    }
  }
  function character(g,spec,pose={},skeleton=false) {
    const cache={};
    for(const name of ['upperArmL','lowerArmL','thighL','shinL','thighR','shinR','torso','head','upperArmR','lowerArmR']) {
      const m=matrix(name,pose,cache);g.save();g.transform(m.a,m.b,m.c,m.d,m.e,m.f);
      shapes(g,spec,name);
      if(skeleton){g.strokeStyle='#39e6c1';g.lineWidth=2;g.beginPath();g.moveTo(0,0);g.lineTo(0,bones[name][3]);g.stroke();g.fillStyle='#fff';g.beginPath();g.arc(0,0,4,0,7);g.fill();}
      g.restore();
    }
  }
  function poseAt(keys,t) {
    let a=keys[0]||{},b=a;
    for(const k of keys){if(k.t<=t)a=k;else{b=k;break;}b=a;}
    let u=b.t>a.t?clamp((t-a.t)/(b.t-a.t),0,1):0;u=u*u*(3-2*u);
    const mix=(x,y)=>(x||0)+((y||0)-(x||0))*u,pose={};
    for(const name of Object.keys(bones))pose[name]=mix(a.pose?.[name],b.pose?.[name]);
    return {pose,dx:mix(a.dx,b.dx),dy:mix(a.dy,b.dy)};
  }
  // Встроенные шрифты субтитров: одинаковый перенос строк в превью, на сервере и на ПК.
  const FONTS=[['Story Sans',500,'story-sans-500.woff'],['Story Sans',700,'story-sans-700.woff'],['Story Serif',500,'story-serif-500.woff'],['Story Serif',700,'story-serif-700.woff']];
  const fontsLoading=new WeakMap();
  function loadFonts(doc=globalThis.document){
    const Face=doc?.defaultView?.FontFace;
    if(!doc?.fonts||!Face||!globalThis.location?.href)return Promise.resolve([]);
    if(!fontsLoading.has(doc)){
      const base=new URL('/fonts/',globalThis.location.href).href;
      const faces=FONTS.map(([family,weight,file])=>new Face(family,`url("${base}${file}") format("woff")`,{weight:String(weight),display:'block'}));
      faces.forEach(face=>doc.fonts.add(face));
      fontsLoading.set(doc,Promise.allSettled(faces.map(face=>face.load())).then(result=>{globalThis.dispatchEvent?.(new Event('story-fonts-ready'));return result;}));
    }
    return fontsLoading.get(doc);
  }
  const subtitleFont=settings=>`${settings.bold?'700':'500'} ${settings.size||26}px ${settings.font==='serif'?'"Story Serif", serif':'"Story Sans", sans-serif'}`;
  function version(asset,id){return asset?.versions.find(v=>v.id===(id||asset.approved));}
  function wrap(g,text,width){
    const out=[];let current='';
    for(const word of text.trim().split(/\s+/)){
      if(g.measureText(word).width>width){
        if(current){out.push(current);current='';}
        let chunk='';for(const ch of word){if(g.measureText(chunk+ch).width>width&&chunk){out.push(chunk);chunk='';}chunk+=ch;}current=chunk;
      }else if(current&&(current.split(/\s+/).length>=7||g.measureText(current+' '+word).width>width)){out.push(current);current=word;}else current+=(current?' ':'')+word;
    }if(current)out.push(current);return out;
  }
  function subtitles(g,settings,cues,t){
    if(!settings?.enabled)return;
    const c=(settings.cues||cues||[]).find(c=>t>=c.start&&t<c.end);if(!c)return;
    g.save();g.setTransform?.(1,0,0,1,0,0);g.globalAlpha=1;g.filter='none';g.shadowBlur=0;const doc=g.canvas?.ownerDocument;if(doc)loadFonts(doc);g.font=subtitleFont(settings);
    const parts=wrap(g,c.text,460),weights=parts.map(s=>s.length),total=weights.reduce((a,b)=>a+b,0);
    let position=clamp((t-c.start)/(c.end-c.start),0,.999999)*total,index=0;
    while(index<weights.length-1&&position>=weights[index])position-=weights[index++];
    const text=parts[index]||'',y=960-(settings.bottom||65),w=g.measureText(text).width;
    if(settings.box){g.fillStyle=settings.background||'#080d19';g.globalAlpha=Number.isFinite(+settings.boxOpacity)&&settings.boxOpacity!==null&&settings.boxOpacity!==''?clamp(+settings.boxOpacity,0,1):.85;g.fillRect(270-w/2-12,y-(settings.size||26)-8,w+24,(settings.size||26)+20);g.globalAlpha=1;}
    g.textAlign='center';g.textBaseline='bottom';g.lineJoin='round';
    if(settings.outline){g.strokeStyle=settings.outlineColor||'#000000';g.lineWidth=4;g.strokeText(text,270,y);}
    g.fillStyle=settings.color||'#ffffff';g.fillText(text,270,y);g.restore();
  }
  function render(g,project,time){
    const t=clamp(Number(time)||0,0,project.duration-.00001),plan=project.plan?.scenes||[];
    let index=plan.findIndex(s=>t>=s.start&&t<s.end);if(index<0)index=0;
    const scene=project.motion?.data.scenes[index],assets=Object.fromEntries(project.assets.map(a=>[a.id,a])),snapshot=project.motion?.assets||{};
    g.setTransform(1,0,0,1,0,0);g.clearRect(0,0,540,960);g.fillStyle='#101827';g.fillRect(0,0,540,960);
    if(scene){
      const loc=version(assets[scene.location],snapshot[scene.location])?.spec;
      if(loc)shapes(g,loc);
      const local=t-plan[index].start,roots={};
      for(const actor of scene.actors||[]){
        const asset=assets[actor.asset];if(!asset)continue;
        const spec=version(asset,snapshot[actor.asset])?.spec;if(!spec)continue;
        const state=poseAt(actor.keys,local),anchor=loc?.anchors?.find(a=>a.name===actor.anchor);
        let m=new DOMMatrix().translate((anchor?.x??actor.x)+state.dx,(anchor?.y??actor.y)+state.dy).scale(actor.scale||1);
        if(asset.kind==='character')m=m.translate(0,-275);
        if(!actor.parent)roots[actor.asset]={m,pose:state.pose};
      }
      const actors=[...(scene.actors||[])].sort((a,b)=>Number(!!a.parent)-Number(!!b.parent));
      for(const actor of actors){
        const asset=assets[actor.asset],spec=version(asset,snapshot[actor.asset])?.spec;if(!spec)continue;
        const state=poseAt(actor.keys,local);let m=roots[actor.asset]?.m;
        if(actor.parent){const root=roots[actor.parent.asset];if(!root)continue;const bone=actor.parent.bone;
          m=root.m.multiply(matrix(bone,root.pose)).translate(0,bones[bone][3]).translate(actor.x+state.dx,actor.y+state.dy).scale(actor.scale||1);}
        if(!m)continue;
        g.save();g.transform(m.a,m.b,m.c,m.d,m.e,m.f);
        if(asset.kind==='character')character(g,spec,state.pose);else shapes(g,spec);g.restore();
      }
    }
    subtitles(g,project.subtitles,project.cues,t);
  }
  function ik(name,x,y,pose){
    const arm=name.startsWith('lowerArm'),left=name.endsWith('L'),upper=(arm?'upperArm':'thigh')+(left?'L':'R'),lower=(arm?'lowerArm':'shin')+(left?'L':'R');
    const root=matrix('torso',pose),local=root.inverse().transformPoint(new DOMPoint(x,y)),sx=arm?(left?-38:38):(left?-20:20),sy=arm?15:110;
    const dx=local.x-sx,dy=local.y-sy,a=arm?65:85,b=arm?60:80,d=clamp(Math.hypot(dx,dy),1,a+b-.001);
    const theta=Math.atan2(dy,dx),alpha=Math.acos(clamp((a*a+d*d-b*b)/(2*a*d),-1,1)),bend=arm?(left?1:-1):1;
    const first=theta-bend*alpha,elbow=Math.acos(clamp((d*d-a*a-b*b)/(2*a*b),-1,1))*bend;
    pose[upper]=clamp(first*180/Math.PI-90,-100,100);pose[lower]=clamp(elbow*180/Math.PI,-100,100);
  }
  return {bones,matrix,shapes,character,poseAt,version,render,subtitles,ik,wrap,loadFonts,subtitleFont};
})();
if(typeof module!=='undefined')module.exports=StudioRuntime;
