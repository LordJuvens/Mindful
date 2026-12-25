const fs=require("fs"),path=require("path");
// Source-only headless fixture generator. Use exact baseline 1f5ba4d Mindful root and candidate Mindful root, plus an output HTML path outside live projects. Open the generated page only in a disposable offline headless Chromium profile. The result is synthetic mask/byte/timing JSON, not actual desktop composition.
const [baselineRoot,candidateRoot,out]=process.argv.slice(2);
if (!baselineRoot || !candidateRoot || !out) throw Error("usage: node shape_canvas_probe.js BASELINE_ROOT CANDIDATE_ROOT OUTPUT_HTML");
const read=(root,p)=>fs.readFileSync(path.join(root,p),"utf8").replace(/\r\n/g,"\n");
const old=read(baselineRoot,"frontend/sprites/body.js"), next=read(candidateRoot,"frontend/sprites/body.js");
const grab=(src,name)=>{const m=src.match(new RegExp("^  function "+name+"\\([\\s\\S]*?^  }$","m"));if(!m)throw Error(name);return m[0]};
const common=["shapePath","silhouette","paintPet","corners","paintUi","sameNumbers","coveredRects","shown"];
const extra=["localPaintBounds","newPaintBounds","extendPaintBounds","readShapeRects"];
function build(src,opt){return "(()=>{const clamp=(v,a,b)=>Math.max(a,Math.min(v,b)),LEAD_MS=40,CUT_UI=['#speech-bubble.visible','#care-bar','#mf-notice','#chat-panel','.side-panel','#growth-toast','.soma-solid','#monologue-panel','#xp-mini','.modal-overlay','.mf-emote','.mf-treat','.mf-ball'];let sil=[],silSvg=null,rigSvg=null,headAt=null,headV={x:0,y:0};\n"+common.concat(opt?extra:[]).map(n=>grab(src,n)).join("\n")+"\nreturn {set(svg,v){rigSvg=svg;headV=v},draw(ctx,w,h,k){ctx.setTransform(1,0,0,1,0,0);ctx.clearRect(0,0,w,h);ctx.lineJoin=ctx.lineCap='round';"+(opt?"const b=newPaintBounds();paintPet(ctx,k,b);paintUi(ctx,k,b);return readShapeRects(ctx,w,h,b);":"paintPet(ctx,k);paintUi(ctx,k);return coveredRects(new Uint32Array(ctx.getImageData(0,0,w,h).data.buffer),w,h);")+"}}})()"}
const harness=`
const old=${build(old,false)},candidate=${build(next,true)};
const S=window.MINDFUL_SPRITES,Rig=window.MindfulRig,host=document.getElementById('host'),panel=document.getElementById('chat-panel'),bubble=document.getElementById('speech-bubble');
const names=['egg',...window.MINDFUL_CREATURES.species.flatMap(s=>[1,2,3,4,5].map(n=>s+'_s'+n))];
const moods=['neutral','happy','air','think','startled','sad','eating','asleep'];
let total={cases:0,forms:names.length,oldMs:0,newMs:0,oldBytes:0,newBytes:0,oldReads:0,newReads:0,fallback:0,mismatch:0,oldEmpty:0};
let failures=[], runs=[], runIndex=0; const orders=[false,true,true,false];
function make(){
 const c=document.createElement('canvas'),ctx=c.getContext('2d',{willReadFrequently:true}),read=ctx.getImageData.bind(ctx),stat={bytes:0,reads:0,forced:false};
 ctx.getImageData=(x,y,w,h)=>{stat.reads++;stat.bytes+=w*h*4;if(stat.forced&&(x||y)){stat.forced=false;throw Error('mock ROI read failure')}return read(x,y,w,h);};
 return {c,ctx,stat};
}
const a=make(),b=make();
function measure(obj,p,w,h,k,force){
 if(obj.c.width!==w||obj.c.height!==h){obj.c.width=w;obj.c.height=h;}
 obj.stat.bytes=0;obj.stat.reads=0;obj.stat.forced=force;
 const t=performance.now(),rects=p.draw(obj.ctx,w,h,k),dt=performance.now()-t;
 return {rects,ms:dt,bytes:obj.stat.bytes,reads:obj.stat.reads};
}
function pair(label,svg,v,k,w,h,force=false){
 old.set(svg,v);candidate.set(svg,v);
 let A,B;if(orders[runIndex]){B=measure(b,candidate,w,h,k,force);A=measure(a,old,w,h,k,false);}else{A=measure(a,old,w,h,k,false);B=measure(b,candidate,w,h,k,force);}
 if(JSON.stringify(A.rects)!==JSON.stringify(B.rects)){total.mismatch++;failures.push({label,old:A.rects.length,new:B.rects.length});}
 total.cases++;total.oldMs+=A.ms;total.newMs+=B.ms;total.oldBytes+=A.bytes;total.newBytes+=B.bytes;total.oldReads+=A.reads;total.newReads+=B.reads;if(B.bytes>=A.bytes)total.fallback++;if(!A.rects.length)total.oldEmpty++;
}
try{
 for(runIndex=0;runIndex<4;runIndex++){ total={cases:0,forms:names.length,oldMs:0,newMs:0,oldBytes:0,newBytes:0,oldReads:0,newReads:0,fallback:0,mismatch:0,oldEmpty:0}; for(let ni=0;ni<names.length;ni++){
  const name=names[ni];host.innerHTML=S[name];const svg=host.querySelector('svg'),rig=Rig.bind(svg);
  for(let mi=0;mi<moods.length;mi++){
   const mood=moods[mi],t=mi*317+ni*33;
   if(name!=='egg'){Rig.apply(rig,Rig.gesture(mood,t,false,rig.species),.016,mi%2);svg.querySelector('.rig-body').setAttribute('transform', 'translate(0 '+(mi%3===0?-14:0)+') rotate('+(mi%2?7:-5)+' 60 60) scale(1.05 .94)');}
   const positions=[[100,85],[8,20],[-45,-35],[230,170],[310,220],[500,400],[100,80],[90,90]];
   host.style.left=positions[mi][0]+'px';host.style.top=positions[mi][1]+'px';host.style.transform='rotate('+(mi%2?12:-9)+'deg) scale('+(mi%3===0?.8:1.12)+')';
   panel.style.display=mi===3?'block':'none';bubble.classList.toggle('visible',mi===4);bubble.style.display=mi===4?'block':'none';
   const v=[{x:0,y:0},{x:.05,y:-.04},{x:.35,y:0},{x:-.4,y:.3},{x:0,y:-.35},{x:0,y:0},{x:.2,y:.2},{x:-.06,y:0}][mi];
   for(const k of [1,1.25,1.5,2]){const w=Math.round((mi===3?600:360)*k),h=Math.round((mi===3?420:260)*k);pair(name+' '+mood+' '+k,svg,v,k,w,h);}
  }
 }
 // Force unknown local bbox on a fresh actual form, and force a cropped readback failure.
 panel.style.display='none';bubble.style.display='none';host.style.left='100px';host.style.top='80px';host.style.transform='none';host.innerHTML=S[names[1]];
 const svg=host.querySelector('svg'),node=svg.querySelector('[data-sil]');node.getBBox=()=>{throw Error('mock unavailable bbox')};pair('unknown geometry fallback',svg,{x:0,y:0},1,360,260);
 host.innerHTML=S[names[2]];const svg2=host.querySelector('svg');pair('forced partial-read error fallback',svg2,{x:0,y:0},1,360,260,true);
 // Adversarial public shapes: CSS override changes getBBox but not Path2D
 // supplied by the attribute, plus hidden, malformed and extreme stroke.
 const custom=(markup,label,v,k=1)=>{
   host.innerHTML='<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">'+markup+'</svg>';
   pair(label,host.querySelector('svg'),v,k,Math.round(360*k),Math.round(260*k));
 };
 custom('<path data-sil="" d="M5 5 H110 V110 H5 Z" style="d:path(&quot;M 1 1 L 2 1 L 2 2 Z&quot;)" fill="black"/>','CSS d override', {x:.35,y:-.35});
 custom('<path data-sil="" d="M4 4 H100 V100 H4 Z" style="display:none" fill="black"/>','CSS hidden path', {x:0,y:0});
 custom('<rect data-sil="" x="2" y="3" width="100" height="70" rx="8" style="width:2px;height:2px" fill="black"/>','CSS primitive override',{x:.2,y:.2});
 custom('<g transform="matrix(-1 .35 .6 1 100 0)"><path data-sil="line" d="M10 60 H110" fill="none" stroke="black" stroke-width="24" stroke-linejoin="miter"/></g>','degenerate line skew mirror extreme stroke',{x:-.4,y:.4},2);
 custom('<path data-sil="" d="M5 5 H110 V110 H5 Z M20 20 H90 V90 H20 Z" fill="black"/>','disjoint subpaths',{x:-.4,y:-.4},1.5);
 host.innerHTML='<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128"><path data-sil="" d="M5 5 H110 V110 H5 Z" fill="black"/></svg>';
 host.querySelector('path').getBBox=()=>({x:NaN,y:0,width:1,height:1});
 pair('malformed bbox',host.querySelector('svg'),{x:.35,y:0},1,360,260);
 runs.push(total); } document.getElementById('result').textContent=JSON.stringify({runs,failures});
}catch(e){document.getElementById('result').textContent=JSON.stringify({error:String(e),stack:String(e.stack),total,failures})}
`;
const html='<!doctype html><meta charset="utf-8"><style>body{margin:0} #host{position:absolute;width:128px;height:128px} #host svg{width:100%;height:100%;overflow:visible;display:block} #chat-panel{position:absolute;left:205px;top:30px;width:210px;height:155px;border-radius:20px 8px 10% 12px;display:none} #speech-bubble{position:absolute;left:80px;top:28px;width:180px;height:52px;border-radius:30px 15px 20px 6px;display:none}</style><div id="host"></div><div id="chat-panel"></div><div id="speech-bubble"></div><pre id="result">pending</pre><script>'+read(candidateRoot,'frontend/sprites/species.js')+'</script><script>'+read(candidateRoot,'frontend/sprites/avatars.js')+'</script><script>'+harness+'</script>';
fs.writeFileSync(out,html);