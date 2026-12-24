/* Model-free scheduler checks; executes real extracted functions with a fake clock/page. */
const fs = require('fs'), path = require('path'), vm = require('vm'), assert = require('assert');
const source = fs.readFileSync(path.join(__dirname, '../frontend/sprites/body.js'), 'utf8').replace(/\r\n/g, '\n');
const grab = name => { const m = source.match(new RegExp(`^  function ${name}\\([\\s\\S]*?^  }$`, 'm')); assert.ok(m, name); return m[0]; };
const prime = (p, names) => vm.runInNewContext(names.map(grab).join('\n'), p);
const settle = () => new Promise(setImmediate);
function framePage() {
  const p = { document:{hidden:false}, last:0, steps:[], raf:0, requestAnimationFrame:()=>p.raf++,
    clamp:(v,a,b)=>Math.max(a,Math.min(v,b)), hostNear:false, barPinned:false, host:{}, drag:null, falling:false,
    roamTarget:null,treat:null,ball:null,jy:0,jvy:0,wobbleAt:-1e9,squashAt:-1e9,localMouse:null,visualUntil:0,blinkUntil:0,happyUntil:0,startledUntil:0,eatUntil:0,
    isThinking:()=>false,chatPanelOpen:false,engine:{state:'idle'}, refreshRig(){}, stepGaze(){},stepRoam(){},stepTreat(){},stepBall(){},stepMood(){},stepSoma(){},
    applyRig:(t,dt)=>p.steps.push({t,dt}),reportShape(){} };
  prime(p,['activeBody','frame']); return p;
}
function sensePage() {
  const p = { document:{hidden:false,querySelector:()=>null}, sense:{}, senseEpoch:0, sensePending:false,senseAgain:false,senseTimer:null, timers:[], fetches:0, resolves:[], rejects:[],
    activeBody:()=>false, now:()=>0, fitOverlays(){}, clearTimeout(){}, setTimeout:(f,n)=>{p.timers.push(n);return p.timers.length;},
    fetch:()=>{p.fetches++;return new Promise((resolve,reject)=>{p.resolves.push(()=>resolve({json:()=>Promise.resolve({window:null,away:false,switches:0,shaped:false})}));p.rejects.push(reject)});},
    lastShape:'old',lastSwitches:null,asleep:false,ball:null,treat:null,win:null };
  prime(p,['senseDelay','scheduleSense','wakeSense','pollSense']); return p;
}
(async()=> {
  let p=framePage(); for(let n=1;n<=60;n++)p.frame(n*1000/60);
  assert.strictEqual(p.steps.length,30); assert.strictEqual(p.raf,60); assert.ok(p.steps.every(x=>Math.abs(x.dt-1/30)<1e-8));
  p=framePage(); for(let n=1;n<=120;n++)p.frame(n*1000/120); assert.strictEqual(p.steps.length,30);
  p=framePage(); p.frame(1000/60); assert.strictEqual(p.steps.length,0); p.hostNear=true; p.frame(2000/60); assert.strictEqual(p.steps.length,1);
  for(let n=3;n<=60;n++)p.frame(n*1000/60); assert.strictEqual(p.steps.length,59);
  p=framePage(); for (const [k,v] of [['drag',{}],['falling',true],['roamTarget',100],['treat',{}],['ball',{}],['jy',2],['localMouse',{at:10}],['visualUntil',140],['blinkUntil',120],['chatPanelOpen',true]]) {
    const old=p[k];p[k]=v;assert.ok(p.activeBody(20),k);p[k]=old;
  }
  p.engine.state='talking';assert.ok(p.activeBody(20));p.engine.state='idle';assert.ok(!p.activeBody(20));
  p.document.hidden=true;p.frame(5000);assert.strictEqual(p.steps.length,0);p.document.hidden=false;p.hostNear=true;p.frame(5016);assert.ok(p.steps[0].dt<.02);
  p=sensePage();p.pollSense();p.pollSense();p.wakeSense();await settle();assert.strictEqual(p.fetches,1);p.resolves[0]();await settle();assert.strictEqual(p.sensePending,false);assert.strictEqual(p.lastShape,'');assert.strictEqual(p.timers.at(-1),0);
  p.pollSense();await settle();p.rejects[1](Error('synthetic'));await settle();assert.strictEqual(p.sensePending,false);assert.strictEqual(p.timers.at(-1),800);
  p.document.hidden=true;assert.strictEqual(p.senseDelay(),1500);p.document.hidden=false;p.activeBody=()=>true;assert.strictEqual(p.senseDelay(),300);
  p.activeBody=()=>false;p.document.querySelector=()=>({});assert.strictEqual(p.senseDelay(),300);
  p=sensePage();p.pollSense();await settle();p.senseEpoch++;p.wakeSense();p.resolves[0]();await settle();assert.strictEqual(p.lastShape,'old');assert.strictEqual(p.timers.at(-1),0);
  const v={document:{hidden:true},engine:{paused:false,lastFrame:0},senseEpoch:0,last:0,now:()=>9000,lastShape:'old',wakeSense:()=>v.woke=true};
  prime(v,['onVisibility']);v.onVisibility();assert.strictEqual(v.engine.paused,false);assert.strictEqual(v.last,9000);assert.strictEqual(v.engine.lastFrame,9000);
  v.engine.paused=true;v.document.hidden=false;v.onVisibility();assert.ok(v.engine.paused&&v.woke);assert.strictEqual(v.lastShape,'');assert.strictEqual(v.senseEpoch,2);
  const engineSource=fs.readFileSync(path.join(__dirname,'../frontend/sprites/sprite_engine.js'),'utf8').replace(/\r\n/g,'\n');
  const tick=engineSource.match(/^    _rafTick\([\s\S]*?^    }$/m)[0];
  const q={document:{hidden:true},requestAnimationFrame:()=>q.queued++,queued:0};
  vm.runInNewContext('const holder={'+tick+'};this.tick=holder._rafTick;',q);
  const o={_running:true,paused:false,lastFrame:0,_advance:()=>o.advance++, _render:()=>o.render++,advance:0,render:0};
  q.tick.call(o,8000);assert.strictEqual(o.advance,0);assert.strictEqual(o.render,0);assert.strictEqual(o.lastFrame,8000);o.paused=true;q.document.hidden=false;q.tick.call(o,8016);assert.strictEqual(o.advance,0);assert.strictEqual(o.render,1);assert.ok(o.paused);
  console.log('Body cadence, activity/hidden timing, and single-flight polling checks passed.');
})().catch(e=>{console.error(e);process.exitCode=1;});
