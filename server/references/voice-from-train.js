// Extracted visual renderer only. No audio, keys, UI, or export.
const R=1;
const S=Math.sin,C=Math.cos,cl=(v,a=0,b=1)=>Math.min(b,Math.max(a,v)),sm=v=>{v=cl(v);return v*v*(3-2*v)},seg=(x,a,b)=>sm((x-a)/(b-a)),f=n=>+n.toFixed(1);
const text=(x,y,size,v,c='#e5dfcd',ex='')=>`<text x="${x}" y="${y}" fill="${c}" font-family="system-ui,sans-serif" font-size="${size}" ${ex}>${v}</text>`;

/* ---- физика поезда: едет до 5.2 с, тормозит до 7 с, дальше стоит ---- */
const pos=T=>{const u=cl(T-5.2,0,1.8);return Math.min(T,5.2)+u-u*u/3.6};
const spd=T=>T<5.2?1:cl(1-(T-5.2)/1.8);
const brk=T=>T<5.2?0:T<7?(T-5.2)/1.8:Math.exp(-(T-7)*1.4);
const lamp=T=>[12,27,35,47,48.5,51.5,54.5].some(k=>T>k&&T<k+.35&&S((T-k)*70)>-.2)?.25:.88+.12*S(T*3);

/* ---- улица: небо, луна, звёзды, три слоя леса с параллаксом, туман ---- */
function woods(T,off,y,h0,c,k,n=11){const P=n*61;let s='';for(let i=0;i<n;i++){const x=((i*61+(i*i%7)*9-off*k)%P+P)%P-50,h=h0+(i*37%40),w=R*S(T*1.2+i)*3;
s+=`<path d="M${f(x-h*.34)} ${y}L${f(x+w)} ${y-h}L${f(x+h*.34)} ${y}M${f(x-h*.26)} ${y-h*.4}L${f(x+w)} ${y-h*1.1}L${f(x+h*.26)} ${y-h*.4}" fill="${c}"/>`}return s}
function outside(T,off){
const st=Array.from({length:18},(_,i)=>`<circle cx="${(i*97+30)%450}" cy="${(i*53)%260+20}" r="${1+i%3*.4}" fill="#dfe6ee" opacity="${f(.35+.35*S(T*2.2+i*1.7))}"/>`).join('');
return `<rect width="450" height="800" fill="url(#sky)"/>${st}<circle cx="322" cy="187" r="86" fill="url(#glow)"/><circle cx="322" cy="187" r="54" fill="#c8cdb7"/><ellipse cx="${f((T*4*R+60)%600-100)}" cy="175" rx="120" ry="15" fill="#101a28" opacity=".7"/><path d="M0 304Q140 230 450 311V800H0" fill="#12222a"/>${woods(T,off,500,90,'#0f1f27',.25)}<ellipse cx="${f((T*7*R)%700-120)}" cy="520" rx="200" ry="22" fill="#8fa7b0" opacity=".07"/>${woods(T,off,560,140,'#112428',.55)}${woods(T,off,640,215,'#0a1619',1.1,9)}<ellipse cx="${f(560-(T*9*R)%700)}" cy="610" rx="220" ry="26" fill="#8fa7b0" opacity=".06"/>`}

/* ---- человек: пропорции фиксированы, руки на IK, дыхание, моргание, речь ---- */
/* limb: sd выбирает сторону локтя. Ось Y вниз: левая на экране рука sd=1, правая sd=-1 — локти вниз и наружу. */
const LOOK={max:{h:'#1e232b',sk:'#c89d84',top:'#526b6e',bot:'#273240'},bro:{h:'#3b2f26',sk:'#d0a58b',top:'#8a7b52',bot:'#2f3a47'},cond:{h:'#2b2224',sk:'#d1ab96',top:'#344f59',bot:'#26363f',f:1},mom:{h:'#3a2a2a',sk:'#c9a089',top:'#a3614d',bot:'#3a3140',f:1,long:1}};
function limb(sx,sy,hx,hy,a,b,sd,col,w){const dx=hx-sx,dy=hy-sy,d=Math.min(Math.hypot(dx,dy),a+b-1)||1,an=Math.atan2(dy,dx),k=Math.acos(cl((a*a+d*d-b*b)/(2*a*d),-1,1)),e=an+sd*k,ex=sx+a*C(e),ey=sy+a*S(e),x=sx+d*C(an),y=sy+d*S(an);
return[`<path d="M${f(sx)} ${f(sy)}L${f(ex)} ${f(ey)}L${f(x)} ${f(y)}" fill="none" stroke="${col}" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round"/>`,x,y]}
function P(T,o){
const L=LOOK[o.k],ph=o.ph||0,sk=o.pale?'#dccfb6':L.sk,b=R*S(T*2.2+ph)*1.6,bl=(o.shut||(T+ph*1.7)%3.9<.13)?1:0,
mo=o.talk?.15+.85*Math.abs(S(T*13+ph)*S(T*5+ph)):(o.mo||0),lx=o.lx||0,br=o.br||0,H=o.hand||[-52,-132,52,-132],
A=limb(-40,-250,H[0],H[1],64,58,1,L.top,22),B=limb(40,-250,H[2],H[3],64,58,-1,L.top,22),
hand=p=>`<circle cx="${f(p[1])}" cy="${f(p[2])}" r="10" fill="${sk}"/>`,
legs=o.legs===0?'':(L.f?`<path d="M-17 -64V-12M17 -64V-12" stroke="#1c2630" stroke-width="19" stroke-linecap="round"/><path d="M-36 -146L-48 -60Q0 -48 48 -60L36 -146Z" fill="${L.bot}"/>`:`<path d="M-17 -148L-18 -14M17 -148L18 -14" stroke="${L.bot}" stroke-width="28" stroke-linecap="round"/>`)+'<rect x="-34" y="-13" width="30" height="13" rx="6" fill="#0f141a"/><rect x="4" y="-13" width="30" height="13" rx="6" fill="#0f141a"/>',
back=L.long?`<path d="M-31 -296Q-42 -236 -26 -224H26Q42 -236 31 -296Z" fill="${L.h}"/>`:(o.k==='cond'?`<ellipse cy="-276" rx="19" ry="12" fill="${L.h}"/>`:''),
eye=x=>`<ellipse cx="${x}" cy="-300" rx="6" ry="${bl?.8:5.2}" fill="#ece6d6"/>`+(bl?'':`<circle cx="${x+lx}" cy="-300" r="2.8" fill="#1b2128"/>`),
mouth=mo>.05?`<ellipse cy="-283" rx="${f(5+mo*2)}" ry="${f(1+mo*5)}" fill="#5a2d2b"/>`:`<path d="M-6 -283Q0 ${o.sad?-286:-280} 6 -283" stroke="#6a4540" stroke-width="2.2" fill="none" stroke-linecap="round"/>`,
hat=o.k==='cond'?`<path d="M-27 -322Q-28 -344 0 -345Q28 -344 27 -322Z" fill="#263e4c"/><rect x="-30" y="-327" width="60" height="8" rx="3" fill="#a6adb0"/><circle cy="-337" r="4" fill="#d4b479"/>`:'',
extra=o.k==='cond'?`<path d="M-14 -262L0 -238L14 -262Z" fill="#c4524a"/><circle cy="-218" r="3" fill="#d4b479"/><circle cy="-196" r="3" fill="#d4b479"/>`:o.k==='mom'?`<path d="M0 -262V-142" stroke="#0004" stroke-width="3"/>`:`<path d="M-14 -262Q0 -246 14 -262" stroke="#0005" stroke-width="3" fill="none"/>`,
head=`<g transform="translate(0 ${f(o.hy||0)}) rotate(${o.hd||0} 0 -268)"><rect x="-9" y="-276" width="18" height="22" fill="${sk}"/><ellipse cy="-298" rx="24" ry="28" fill="${sk}"/><circle cx="-24" cy="-296" r="5" fill="${sk}"/><circle cx="24" cy="-296" r="5" fill="${sk}"/><path d="M-26 -300Q-31 -335 0 -335Q31 -335 26 -300Q22 -318 4 -319Q-14 -320 -26 -300Z" fill="${L.h}"/>${eye(-10)}${eye(10)}<path d="M-18 ${-309-br*2}L-4 ${-311-br*5}M18 ${-309-br*2}L4 ${-311-br*5}" stroke="${L.h}" stroke-width="3" stroke-linecap="round"/><path d="M0 -296L-3 -288H3" stroke="#0003" stroke-width="2" fill="none"/>${mouth}${hat}</g>`,
torso=`<path d="M-45 -246Q-45 -262 -28 -262H28Q45 -262 45 -246L38 -142Q0 -134 -38 -142Z" fill="${L.top}"/>`;
return `<g transform="translate(${f(o.x+(o.dx||0))} ${f(o.y)}) scale(${o.s||1})">${legs}<g transform="translate(0 ${f(-b)}) rotate(${o.lean||0} 0 -145)">${back}${torso}${extra}${head}${A[0]}${B[0]}${hand(A)}${hand(B)}${o.item?o.item(B[1],B[2]):''}</g></g>`}
const radio=(x,y)=>`<g transform="translate(${f(x)} ${f(y)})"><path d="M5 -34V-54" stroke="#2a323b" stroke-width="3"/><rect x="-10" y="-34" width="20" height="38" rx="4" fill="#0f151b" stroke="#394551" stroke-width="2"/><rect x="-6" y="-28" width="12" height="9" fill="#1a232b"/><circle cy="-10" r="2.5" fill="#4a2624"/></g>`;

/* ---- купе ---- */
function room(T,door=0){
const off=pos(T)*70,sw=R*(S(T*1.7)*3+(T>7?Math.exp(-(T-7))*S((T-7)*9)*14:0)),sp=R*(S(T*40)*5*spd(T)+(T>7?Math.exp(-(T-7)*2)*S(T*25)*8:0)),k=lamp(T);
return `<rect x="-30" y="-30" width="510" height="860" fill="#1d2a34"/><rect x="-30" y="-30" width="510" height="110" fill="#141d26"/>
<rect x="-30" y="440" width="510" height="190" fill="#26363c"/><path d="M-30 440H480" stroke="#4a5b60" stroke-width="5"/>
<rect x="-30" y="620" width="510" height="220" fill="#101a22"/><path d="M70 650H380L410 760H40Z" fill="#35282e"/><path d="M95 668H355M80 700H370" stroke="#4d3a3d" stroke-width="3"/>
<rect x="40" y="150" width="175" height="215" fill="#0b1520"/><g clip-path="url(#win)"><g transform="translate(40 150) scale(.53) translate(-60 -120)">${outside(T,off)}</g></g>
<path d="M50 160H110L62 360H50Z" fill="#fff" opacity=".05"/><rect x="40" y="150" width="175" height="215" rx="14" fill="none" stroke="#6a7774" stroke-width="8"/><path d="M127 150V365" stroke="#6a7774" stroke-width="5"/>
<path d="M34 144H92Q${f(84+sw)} 250 ${f(94+sw*1.5)} 372H34Z" fill="#5b3a3c"/><path d="M221 144H165Q${f(172-sw)} 250 ${f(160-sw*1.5)} 372H221Z" fill="#5b3a3c"/>
<rect x="28" y="366" width="200" height="12" rx="3" fill="#8a6a50"/><g transform="translate(150 366)"><path d="M2 -30L${f(8+sp*.4)} -54" stroke="#d6d6cc" stroke-width="2.5" stroke-linecap="round"/><path d="M-10 -6l2 -24h16l2 24z" fill="#8a4a24"/><path d="M-14 0l3 -34h22l3 34z" fill="none" stroke="#b6a07a" stroke-width="3"/></g>
<rect x="150" y="88" width="150" height="9" rx="4" fill="#cfc9a2" opacity="${f(k)}"/><path d="M160 97L40 560H410L290 97Z" fill="#d8d9b3" opacity="${f(.05*k)}"/>
<rect x="-30" y="486" width="265" height="20" rx="8" fill="#d0cdb8"/><rect x="-30" y="500" width="265" height="120" fill="#3b2f2d"/><rect x="-10" y="458" width="95" height="34" rx="14" fill="#cfd0bd"/><path d="M70 490Q150 478 235 490V522H70Z" fill="#4a6e72"/>
<rect x="253" y="144" width="176" height="406" fill="#0a1017"/><rect x="266" y="160" width="150" height="390" fill="#0e1822"/><rect x="${f(300+S(T*.7)*60)}" y="160" width="26" height="390" fill="#9fc3d8" opacity="${f(.05+.04*S(T*17)*R)}"/>
<g transform="translate(${f(door*176)} 0)"><rect x="253" y="144" width="176" height="406" fill="#111b24" stroke="#4c5b64" stroke-width="7"/><rect x="274" y="176" width="133" height="135" fill="#071018" stroke="#2c3a44" stroke-width="3"/><rect x="393" y="363" width="9" height="49" rx="3" fill="#b4b6a4"/></g>`}
const blanket=x=>`<path d="M${x} 506Q130 486 235 500V560H${x}Z" fill="#4a6e72"/><path d="M${x+20} 520Q130 508 235 518" stroke="#6b9096" stroke-width="3" fill="none"/>`;

/* ---- дверь хвоста ---- */
function tail(T,o={}){
const sh=R*(o.shake||0)*S(T*60)*2,g=o.glow??(.35+.25*S(T*2.3)),px=225+R*S(T*1.5)*30;
return `<rect width="450" height="800" fill="#111c26"/><path d="M30 0v800M420 0v800" stroke="#283947" stroke-width="4"/><g transform="translate(${f(sh)} 0)">
<rect x="78" y="152" width="294" height="460" fill="#27343e" stroke="#56646a" stroke-width="8"/><rect x="106" y="184" width="238" height="197" rx="65" fill="#080e17" stroke="#718078" stroke-width="3"/>
<path d="M225 184L${f(px)} 296" stroke="#34434c" stroke-width="2"/><circle cx="${f(px)}" cy="304" r="44" fill="#c9b27a" opacity="${f(.08*(g+.4))}"/><circle cx="${f(px)}" cy="304" r="7" fill="#d8c286" opacity="${f(.5+.4*S(T*9)*R)}"/>
<g transform="rotate(${f(o.hr||0)} 315 471)"><rect x="309" y="437" width="12" height="69" rx="5" fill="#b3b8a7"/><path d="M315 453h-36" stroke="#b3b8a7" stroke-width="9" stroke-linecap="round"/></g>
<rect x="168" y="110" width="114" height="25" fill="#673c3a" opacity="${o.sign??1}"/>${text(225,128,12,'ХВОСТ ПОЕЗДА','#deaaa0','text-anchor="middle"')}
<path d="M87 609h276" stroke="#bc5c4b" stroke-width="3" opacity="${f(g)}"/><path d="M87 612L40 800H410L363 612Z" fill="#bc5c4b" opacity="${f(g*.12)}"/></g>`}
const wave=(y,T,amp,n=24)=>`<g stroke="#d6957d" stroke-width="3" stroke-linecap="round" opacity=".75">${Array.from({length:n},(_,i)=>{const h=3+amp*Math.abs(S(i*.9+T*9))*(.6+.4*S(i*.4-T*2.3))*34;return`<path d="M${108+i*10} ${f(y-h)}v${f(h*2)}"/>`}).join('')}</g>`;

/* ---- сцена снаружи ---- */
function forest(T){
const off=pos(T)*70,tilt=-brk(T)*R*1.1,ang=pos(T)*150,
sl=Array.from({length:13},(_,i)=>`<rect x="${f(((i*44-off*1.7)%572+572)%572-60)}" y="566" width="22" height="10" fill="#1d2a30"/>`).join(''),
wheel=c=>`<circle cx="${c}" cy="548" r="16" fill="#080f16"/><path d="M${c-13} 548H${c+13}M${c} 535V561" stroke="#33454f" stroke-width="3" transform="rotate(${f(ang)} ${c} 548)"/>`,
win=[5,82,159,236].map((x,i)=>`<rect x="${x}" y="430" width="54" height="43" rx="6" fill="#18252e"/><rect x="${x+3}" y="433" width="48" height="37" rx="4" fill="#e3b86a" opacity="${i===2?.08:f(.5+.12*S(T*7+i*2))}"/><path d="M${x+27} 431v41" stroke="#71817d" stroke-width="3"/>`).join(''),
sp=T>5.4&&T<7.6?Array.from({length:12},(_,i)=>{const u=((T-5.4)*2.2+i*.173)%1,c=i%2?290:35;return`<circle cx="${f(c-u*(30+i*7))}" cy="${f(552-22*u+60*u*u)}" r="${f(1.8*(1-u))}" fill="#ffb36b"/>`}).join(''):'',
ti=seg(T,.4,1.4)*(1-seg(T,4.4,5.4));
return outside(T,off)+`<path d="M0 565H450M0 576H450" stroke="#637474" stroke-width="3"/>${sl}<g transform="rotate(${f(tilt)} 200 548)"><rect x="-35" y="405" width="405" height="138" rx="9" fill="#506967"/><path d="M-35 506h405" stroke="#b8aa85" stroke-width="6"/><path d="M-35 405h405" stroke="#83918a" stroke-width="10"/>${win}<rect x="311" y="420" width="40" height="121" rx="4" fill="#263d43"/><circle cx="359" cy="494" r="12" fill="#e1785e" opacity="${f(.12+.1*S(T*4))}"/><circle cx="359" cy="494" r="5" fill="#e1785e" opacity="${f(.6+.4*S(T*4))}"/>${wheel(35)}${wheel(290)}</g>${sp}
<g opacity="${f(ti)}" transform="translate(0 ${f(-T*1.5*R)})">${text(40,140,12,'НОЧНЫЕ ИСТОРИИ','#a5b4ac','letter-spacing="4"')}${text(38,221,41,'ПОСЛЕДНИЙ')}${text(38,268,41,'ВАГОН')}</g>`}

/* ---- кадр ---- */
const rooms=['wake','window','speaker','conductor','close','question','nod','warning','mother','child'];
function renderReference(t,kind,L,D,art){
const T=t;
const Sx=R*S(T*31)*(.8*spd(T)+brk(T)*4),Sy=R*S(T*23+1)*(.5*spd(T)+brk(T)*3);
const mx=e=>P(T,{k:'max',x:135,y:640,s:.95,...e}),dim=(c,o)=>`<rect width="450" height="800" fill="${c}" opacity="${o}"/>`;
let sc='',fx=225,fy=400,zm=.08;
switch(kind){
case'forest':sc=forest(T);zm=.05;break;
case'wake':{const lean=-80*(1-seg(T,7.05,7.9))+9*S(Math.PI*cl((T-7.3)/1.3));
sc=room(T)+P(T,{k:'max',x:165,y:640,s:.85,legs:0,lean,shut:T<7.15,br:T>7.4?.8:0,mo:T>7.4?.3:0,hand:[-48,-140,48,-140]})+blanket(lean<-30?100:70);fx=165;fy=480;zm=.12;break}
case'window':sc=room(T)+P(T,{k:'max',x:255,y:640,s:.9,lx:-3,hd:-6,br:.6,hand:[-70,-215,50,-135]});fx=140;fy=270;zm=.28;break;
case'phone':{const g=(T*.9%1)<.08,dg=g?'0?:?7':'03:17',col=Math.floor(T*2)%2?'#e3e5d2':'#7a8a8a',tr=R*S(T*9)*.8,ok=(T*1.5%1)<.6?1:.25;
const fin=[0,1,2,3].map(k=>`<rect x="${292}" y="${300+k*45}" width="48" height="34" rx="16" fill="#b8937d"/>`).join('');
sc=`<rect width="450" height="800" fill="#080d15"/><circle cx="225" cy="380" r="300" fill="url(#glow)" opacity="${f(.6+.2*S(T*5)*R)}"/><g transform="translate(${f(tr)} ${f(-tr)}) rotate(-7 225 390)"><path d="M118 700Q112 480 160 440H300Q345 480 342 700Z" fill="#b8937d"/><path d="M112 340Q96 420 128 470L170 440Z" fill="#c4a08a"/><rect x="143" y="217" width="166" height="304" rx="22" fill="#0a141e" stroke="#758681" stroke-width="5"/><rect x="159" y="235" width="134" height="263" rx="10" fill="#273e4b"/>${text(226,341,36,dg,col,'text-anchor="middle" font-weight="700"')}${text(226,374,11,'НЕТ СЕТИ','#bd9783','text-anchor="middle"')}<g opacity="${ok}" stroke="#d96b5e" stroke-width="3" stroke-linecap="round"><path d="M200 420l10 10M210 420l-10 10"/></g><path d="M222 436v-6M230 436v-12M238 436v-18" stroke="#5f7279" stroke-width="4" stroke-linecap="round"/><path d="M207 257h37" stroke="#0b1721" stroke-width="5"/>${fin}</g>`;zm=.06;break}
case'speaker':{const am=(seg(T,14.6,15.4)*.35+seg(T,16,16.3)*.65)*(T>=16?.5+.5*Math.abs(S(T*7.3)*S(T*3.1+1)):1),ring=[0,1,2].map(k=>{const u=(T*.8+k/3)%1;return`<circle cx="225" cy="337" r="${f(60+u*190)}" fill="none" stroke="#d6957d" stroke-width="2" opacity="${f((1-u)*.35*(am>0?1:0))}"/>`}).join('');
sc=room(T)+dim('#0d151d',.75)+ring+`<rect x="68" y="240" width="314" height="193" rx="12" fill="#566865" stroke="#84918a" stroke-width="4"/>${Array.from({length:8},(_,i)=>`<path d="M110 ${273+i*17}h230" stroke="#202e37" stroke-width="6"/>`).join('')}<circle cx="355" cy="258" r="4" fill="#e1553f" opacity="${f(.4+.6*Math.abs(S(T*6)))}"/>${wave(485,T,am)}`;fx=225;fy=340;break}
case'conductor':{const x=330+(1-seg(L,0,.9))*70;
sc=room(T,1)+mx({lx:3,br:.7,hand:[-52,-132,50,-135]})+P(T,{k:'cond',x,y:640,s:.95,item:radio,hd:-3,hand:[-52,-132,28,-205]});fx=330;fy=430;zm=.2;break}
case'close':{const d=T<24.4?1:1-seg(T,24.4,25.6),x=330-seg(T,25.6,27)*30;
sc=room(T,d)+mx({lx:3,br:.5})+P(T,{k:'cond',x,y:640,s:.95,talk:T>25.7,hd:-3,hand:T<25.5?[-52,-132,84,-215]:[-52,-132,52,-132]});fx=300;fy=380;break}
case'question':sc=room(T)+mx({lx:3,br:.8})+P(T,{k:'cond',x:295,y:640,s:.95,talk:true,br:.5,lean:-4,hand:[-20,-200,20,-200]});fx=300;fy=330;zm=.2;break;
case'nod':case'warning':{const nd=kind==='nod'&&T>29.3&&T<30.6?Math.abs(S((T-29.3)*7))*9:(kind==='warning'?Math.abs(S(T*3))*3:0);
sc=room(T)+mx({lx:3,br:.8,hy:nd,hd:nd/3})+P(T,{k:'cond',x:295,y:640,s:.95,pale:T>29.7,dx:R*S(T*45)*1.2,talk:kind==='warning',br:.9,sad:true,hand:kind==='nod'?[-20,-205,20,-205]:[-30,-205,100,-262]});fx=300;fy=340;zm=.15;break}
case'cry':sc=tail(T,{shake:.8,sign:.6+.4*S(T*8)})+wave(555,T,.6+.4*Math.abs(S(T*2.4)));zm=.1;break;
case'mother':{const x=320+seg(T,40,41)*60,y=640+(1-seg(T,38,38.45))*80-S(Math.PI*cl((T-38.3)/.4))*14;
sc=room(T,1)+P(T,{k:'max',x:165,y:640,s:.85,legs:0,lx:3,br:.6,hand:[-48,-140,48,-140]})+blanket(70)+P(T,{k:'mom',x,y,s:.95,talk:T<40.2,br:1,sad:true,hand:T<40?[-18,-250,18,-250]:[-18,-250,95,-235]});fx=320;fy=380;break}
case'handle':{const hx=318+(1-seg(T,41,41.9))*110,hr=T<42.3?0:40*seg(T,42.3,42.7)+(T>42.7?R*S(T*40)*3:0),sh=T>42.7?.5:0,
ar=limb(560,300,hx,472,230,230,-1,'#a3614d',52);
sc=tail(T,{hr,shake:sh,glow:.3})+ar[0]+`<circle cx="${f(ar[1])}" cy="${f(ar[2])}" r="26" fill="#c9a089"/>`;fx=315;fy=470;zm=.15;break}
case'child':{const bt=R*S(T*1.9)*3;
sc=room(T)+dim('#0b1721',.55)+`<rect x="32" y="348" width="386" height="166" rx="10" fill="#47686c"/><rect x="51" y="365" width="108" height="74" rx="24" fill="#c1c3ad"/><ellipse cx="114" cy="389" rx="31" ry="34" fill="#382b2e"/><ellipse cx="117" cy="400" rx="25" ry="24" fill="#d3ac91"/><circle cx="104" cy="408" r="6" fill="#e0958a" opacity=".35"/><path d="M104 399q6 7 13 0m7 1q5 5 10 -1" stroke="#6a4a45" stroke-width="2" fill="none"/><path d="M143 409Q220 ${f(339+bt)} 386 394V484H139Z" fill="#a2aa91"/><path d="M174 416q54 -35 104 -20M189 433q67 -25 121 -14" stroke="#7b8b7d" stroke-width="3" fill="none"/><circle cx="168" cy="${f(420+bt*.5)}" r="14" fill="#8b6a52"/><circle cx="160" cy="${f(410+bt*.5)}" r="5" fill="#8b6a52"/><path d="M20 519h410" stroke="#ae9a7d" stroke-width="12"/><path d="M60 340l260 190" stroke="#cfe0ea" stroke-width="40" opacity="${f(.04+.03*S(T*1.3))}"/>`;fx=117;fy=400;zm=.35;break}
case'silence':sc=tail(T,{glow:.05*(1-seg(L,0,1.2)),sign:.5})+dim('#05080d',.1+.5*seg(L,0,1.5));zm=.2;break;
case'voice':sc=tail(T,{shake:.4*seg(T,51.5,52),hr:R*S(T*7)*4*seg(T,51.5,52)})+wave(555,T,.5+.5*Math.abs(S(T*6.1)*S(T*2.7)));zm=.12;break;
case'memory':{const gone=seg(T,55.4,56.6),fall=seg(T,56.2,57)*40,g=R*S(T*50)*.03;
sc=`<rect width="450" height="800" fill="#111923"/><g transform="translate(0 ${f(fall)}) rotate(${f(-6+R*S(T*1.4)*1.2)} 225 340)"><rect x="78" y="164" width="294" height="340" fill="#bbb7a5"/><rect x="92" y="179" width="266" height="273" fill="#536361"/><g opacity="${f(1-gone)}">${P(T,{k:'bro',x:158,y:440,s:.5,ph:1,hand:[-52,-132,40,-170]})}</g>${P(T,{k:'max',x:290,y:440,s:.5,pale:true,sad:true})}<rect x="92" y="179" width="266" height="273" fill="#8a6a40" opacity="${f(.28+g)}"/>${text(225,482,15,'ТРИ ГОДА НАЗАД','#404e50','text-anchor="middle"')}</g>`;zm=.05;break}
default:{const hr=35*seg(T,57.5,59.5);
sc=tail(T,{hr,glow:.2+.2*S(T*5)})+dim('#070c14',.85)+`<g text-anchor="middle">${[[57.3,251,12,'ПРОДОЛЖЕНИЕ СЛЕДУЕТ','#b37c65','letter-spacing="3"'],[58,315,21,'ЧАСТЬ 2','#bfc5b9',''],[58.6,377,37,'НЕ ОТВЕЧАЙТЕ','#eee7d7','font-weight="800"'],[59.2,426,45,'ЕМУ','#d98971','font-weight="800"']].map(([s,y,z2,v,c,e])=>`<g opacity="${f(seg(T,s,s+.6))}" transform="translate(0 ${f((1-seg(T,s,s+.6))*10)})">${text(225,y,z2,v,c,e)}</g>`).join('')}</g>`;zm=.04}}
const zz=1.03+zm*cl(L/D)*R,cam=`translate(${fx} ${fy}) scale(${f(zz)}) translate(${-fx} ${-fy}) translate(${f(Sx)} ${f(Sy)})`;
const dust=Array.from({length:16},(_,k)=>`<circle cx="${f((k*83+R*T*(3+k%3*2))%450)}" cy="${f(((k*131-R*T*(5+k%4*3))%800+800)%800)}" r="${.8+k%3*.5}" fill="#cfd8d0" opacity="${f(.12+.1*S(T*1.5+k))}"/>`).join('');
art.innerHTML=`<defs><linearGradient id="sky" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#0e1626"/><stop offset=".6" stop-color="#17283a"/></linearGradient><radialGradient id="glow"><stop offset="0" stop-color="#9fc3d8" stop-opacity=".35"/><stop offset="1" stop-color="#9fc3d8" stop-opacity="0"/></radialGradient><clipPath id="win"><rect x="40" y="150" width="175" height="215" rx="14"/></clipPath></defs><g transform="${cam}">${sc}</g>${rooms.includes(kind)?dim('#000',f((1-lamp(T))*.5)):''}${dust}${dim('#000',f(1-seg(L,0,.45)))}`;
}
