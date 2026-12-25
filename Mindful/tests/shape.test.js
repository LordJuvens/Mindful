/* H10: a pet that sits still sends its outline again when the window was made anew.
   Runs the real functions out of body.js with a made-up page. Run: node tests/shape.test.js */
const fs = require('fs'), path = require('path'), vm = require('vm'), assert = require('assert');
const source = fs.readFileSync(path.join(__dirname, '../frontend/sprites/body.js'), 'utf8').replace(/\r\n/g, '\n');
const grab = (name) => {
  const found = source.match(new RegExp(`^  function ${name}\\([\\s\\S]*?^  }$`, 'm'));
  assert.ok(found, `${name} is not in body.js`);
  return found[0];
};

function page() {
  const p = {
    window: { innerWidth: 4, innerHeight: 3, devicePixelRatio: 1 }, rigSvg: {}, inApp: () => true, trackHead() {}, paintPet() {}, paintUi() {},
    expression: () => 'neutral', headV: { x: 0, y: 0 }, LEAD_MS: 40, shapeBusy: false, lastShape: '', lastShapeAt: 0, cutCtx: null,
    fitOverlays() {}, senseEpoch: 0, sensePending: false, senseAgain: false, senseDelay: () => 800, scheduleSense() {}, sense: null, win: null, floorY: null, lastSwitches: null, asleep: false, ball: null, treat: null,
    time: 0, now: () => p.time, sent: [], works: true, answer: null,
    post: (url, body) => { p.sent.push([url, body]); return Promise.resolve({ ok: true, json: () => Promise.resolve({ ok: p.works }) }).then((r) => r.json()); },
    fetch: () => Promise.resolve({ json: () => Promise.resolve(p.answer) }),
  };
  const ctx = { setTransform() {}, clearRect() {}, getImageData: (x, y, w, h) => ({ data: p.mask || new Uint8ClampedArray(w * h * 4).fill(255) }) };
  p.cut = { width: 0, height: 0, getContext: () => ctx };
  vm.runInNewContext(['sameNumbers', 'sameShape', 'coveredRects', 'localPaintBounds', 'newPaintBounds', 'extendPaintBounds', 'readShapeRects', 'reportShape', 'pollSense'].map(grab).join('\n'), p);
  vm.runInNewContext('const originalJoin = Array.prototype.join; Array.prototype.join = function(...args) { joinCalls++; return originalJoin.apply(this,args); };', p);
  p.joinCalls = 0;
  // Positive control: prove instrumentation observes a real join in this VM.
  vm.runInNewContext("[1,2].join()", p); assert.strictEqual(p.joinCalls, 1); p.joinCalls = 0;
  p.frame = async (ms = 100) => { p.time += ms; p.reportShape(p.time); await new Promise(setImmediate); };
  p.poll = async (shaped) => { p.answer = { window: null, away: false, switches: 0, ...shaped }; p.pollSense(); await new Promise(setImmediate); };
  return p;
}

// Exact frozen string-key oracle; count the joins eliminated by the candidate.
function oldCoveredRects(pixels,w,h) {
  const out=[]; let band=[],bandKey=null,joins=0;
  for(let y=0;y<h;y++) {
    const row=[],o=y*w;let x=0;
    while(x<w) {while(x<w && !(pixels[o+x]>>>31))x++;if(x>=w)break;const from=x;while(x<w && pixels[o+x]>>>31)x++;row.push(from,x);}
    const key=row.join();joins++;
    if(key===bandKey){band.forEach(r=>{r[3]=y+1;});continue;}
    band=[];bandKey=key;
    for(let i=0;i<row.length;i+=2){const r=[row[i],y,row[i+1],y+1];band.push(r);out.push(r);}
  }
  return {out,joins};
}
const tests = {
  async 'numeric rows match original spans and alpha threshold exactly'() {
    const p=page(); let cases=0,oldJoins=0;
    const compare=(w,h,alphas)=>{
      const pixels=Uint32Array.from(alphas,a=>(a<<24)|0x00ffffff);
      const expected=oldCoveredRects(pixels,w,h);
      assert.strictEqual(JSON.stringify(p.coveredRects(pixels,w,h)),JSON.stringify(expected.out));
      cases++;oldJoins+=expected.joins;
    };
    compare(0,0,[]);compare(4,3,Array(12).fill(0));compare(4,3,Array(12).fill(255));
    compare(4,4,[128,0,127,255,128,0,127,255,0,255,255,0,128,0,0,128]);
    // Exhaustive binary patterns on a small mask, plus seeded varied alpha and larger corners/runs.
    for(let bits=0;bits<512;bits++)compare(3,3,Array.from({length:9},(_,i)=>(bits>>i)&1?128:127));
    let seed=123456;
    for(let n=0;n<200;n++) { const w=1+n%33,h=1+(n*7)%29;
      compare(w,h,Array.from({length:w*h},()=>{seed=(Math.imul(seed,1664525)+1013904223)>>>0;return seed>>>24;})); }
    assert.strictEqual(p.joinCalls,0); assert.ok(oldJoins>0);
    console.log(`  parity: ${cases} masks, old row joins ${oldJoins}, candidate joins ${p.joinCalls}`);
  },
  async 'ROI remaps exact spans and preserves full fallback semantics'() {
    const p = page(), w=20,h=18; let pixels=new Uint32Array(w*h), calls=[];
    const ctx={getImageData(x,y,rw,rh){
      calls.push([x,y,rw,rh]);
      const data=new Uint32Array(rw*rh);
      for(let j=0;j<rh;j++) data.set(pixels.subarray((y+j)*w+x,(y+j)*w+x+rw),j*rw);
      return {data};
    }};
    const cmp=(bounds,expectedCalls) => {
      calls=[];
      assert.strictEqual(JSON.stringify(p.readShapeRects(ctx,w,h,bounds)),JSON.stringify(oldCoveredRects(pixels,w,h).out));
      assert.strictEqual(JSON.stringify(calls),JSON.stringify(expectedCalls));
    };
    pixels[5*w+8]=0x80000000; pixels[6*w+9]=0xff000000;
    cmp({valid:true,x0:8,y0:5,x1:10,y1:7},[[5,2,8,8]]);
    pixels.fill(0);pixels[0]=0xff000000;
    cmp({valid:true,x0:-5,y0:-6,x1:1,y1:1},[[0,0,4,4]]);
    pixels.fill(0);pixels[w-1]=0xff000000;
    cmp({valid:true,x0:19,y0:-2,x1:25,y1:1},[[16,0,4,4]]);
    pixels.fill(0);pixels[(h-1)*w]=0xff000000;
    cmp({valid:true,x0:-2,y0:17,x1:1,y1:22},[[0,14,4,4]]);
    pixels.fill(0);pixels[w*h-1]=0xff000000;
    cmp({valid:true,x0:19,y0:17,x1:30,y1:25},[[16,14,4,4]]);
    for(const bounds of [null,{valid:false},{valid:true,x0:NaN,y0:0,x1:1,y1:1},{valid:true,x0:99,y0:99,x1:100,y1:100},{valid:true,x0:0,y0:0,x1:w,y1:h}])
      cmp(bounds,[[0,0,w,h]]);
    // An empty crop is not proof of an empty full canvas.
    cmp({valid:true,x0:4,y0:4,x1:5,y1:5},[[1,1,7,7],[0,0,w,h]]);
    const good=ctx.getImageData; ctx.getImageData=(x,y,rw,rh)=>{
      if(x||y){calls.push([x,y,rw,rh]);throw Error('ROI unavailable');}
      return good(x,y,rw,rh);
    };
    cmp({valid:true,x0:19,y0:17,x1:30,y1:25},[[16,14,4,4],[0,0,w,h]]);
    // Failure in a full fallback remains a failure, never an extra retry.
    calls=[];ctx.getImageData=(x,y,rw,rh)=>{calls.push([x,y,rw,rh]);if(x||y)return {data:new Uint32Array(rw*rh)};throw Error('full unavailable')};
    assert.throws(()=>p.readShapeRects(ctx,w,h,{valid:true,x0:4,y0:4,x1:5,y1:5}),/full unavailable/);
    assert.strictEqual(JSON.stringify(calls),JSON.stringify([[1,1,7,7],[0,0,w,h]]));
  },
  async 'local geometry and affine stroke bounds fail closed'() {
    const p=page(), el=(tagName,attrs)=>({tagName,getAttribute:(a)=>attrs[a]??null,getBBox(){throw Error('CSS geometry must not be used for primitives')}});
    assert.strictEqual(JSON.stringify(p.localPaintBounds(el('rect',{x:3,y:4,width:15,height:20}))),JSON.stringify([3,4,18,24]));
    assert.strictEqual(JSON.stringify(p.localPaintBounds(el('ellipse',{cx:6,cy:7,rx:4,ry:8}))),JSON.stringify([2,-1,10,15]));
    assert.strictEqual(JSON.stringify(p.localPaintBounds(el('circle',{cx:5,cy:6,r:2}))),JSON.stringify([3,4,7,8]));
    assert.strictEqual(p.localPaintBounds(el('rect',{width:-1,height:3})),null);
    assert.strictEqual(p.localPaintBounds(el('circle',{r:0})),null);
    const path=el('path',{d:'M0 0 L10 3'});
    path.getBBox=()=>({x:0,y:0,width:10,height:3});
    p.document={createElementNS:()=>({style:{setProperty(){},getPropertyValue(){return 'path("M 0 0 L 10 3")'}}})};
    p.getComputedStyle=()=>({d:'path("M 0 0 L 10 3")',display:'inline'});
    assert.strictEqual(JSON.stringify(p.localPaintBounds(path)),JSON.stringify([0,0,10,3]));
    p.getComputedStyle=()=>({d:'path("M 0 0 L 1 1")',display:'inline'});
    assert.strictEqual(p.localPaintBounds(path),null);
    p.getComputedStyle=()=>({d:'path("M 0 0 L 10 3")',display:'none'});
    assert.strictEqual(p.localPaintBounds(path),null);
    p.getComputedStyle=()=>({d:'path("M 0 0 L 10 3")',display:'inline'});
    for(const r of [{x:0,y:0,width:0,height:0},{x:0,y:0,width:-1,height:1},{x:NaN,y:0,width:1,height:1}]){
      path.getBBox=()=>r;assert.strictEqual(p.localPaintBounds(path),null);
    }
    const b=p.newPaintBounds();p.extendPaintBounds(b,[0,0,10,0],{a:-1,b:2,c:3,d:1,e:20,f:10},1.5,-4,5,8);
    assert.strictEqual(JSON.stringify(b),JSON.stringify({valid:true,x0:-15,y0:-3,x1:54,y1:70.5}));
    for(const [box,m,stroke] of [[null,{a:1,b:0,c:0,d:1,e:0,f:0},1],[[0,0,1,1],{a:Infinity,b:0,c:0,d:1,e:0,f:0},1],[[0,0,1,1],{a:1,b:0,c:0,d:1,e:0,f:0},-1]]){
      const q=p.newPaintBounds();p.extendPaintBounds(q,box,m,1,0,0,stroke);assert.strictEqual(q.valid,false);
    }
  },
  async 'a pet that sits still sends its outline once'() {
    const p = page();
    for (let i = 0; i < 5; i++) await p.frame();
    assert.strictEqual(p.sent.length, 1);
    assert.strictEqual(p.joinCalls, 0);
    assert.strictEqual(JSON.stringify(p.sent[0]), JSON.stringify(['/api/window/shape', { rects: [[0, 0, 4, 3]], inner_w: 4, inner_h: 3 }]));
  },
  async 'empty, changed and resized masks keep exact native update semantics'() {
    const p = page();
    p.mask = new Uint8ClampedArray(4 * 3 * 4);
    await p.frame(); assert.strictEqual(p.sent.length, 0);
    p.mask[3] = 127; await p.frame(); assert.strictEqual(p.sent.length, 0);
    p.mask[3] = 128; await p.frame(); assert.strictEqual(p.sent.length, 1);
    await p.frame(); assert.strictEqual(p.sent.length, 1);
    p.mask[7] = 255; await p.frame(); assert.strictEqual(p.sent.length, 2);
    p.window.innerWidth = 5; p.mask = new Uint8ClampedArray(5 * 3 * 4); p.mask[3] = 128; p.mask[7] = 255;
    await p.frame(); assert.strictEqual(p.sent.length, 3);
    assert.strictEqual(JSON.stringify(p.sent.at(-1)), JSON.stringify(['/api/window/shape', {rects:[[0,0,2,1]],inner_w:5,inner_h:3}]));
    assert.strictEqual(p.joinCalls, 0);
  },
  async 'and once more when the window lost it'() {
    const p = page();
    await p.frame();
    await p.poll({ shaped: false });
    for (let i = 0; i < 5; i++) await p.frame();
    assert.strictEqual(p.sent.length, 2);
    assert.deepStrictEqual(p.sent[1], p.sent[0]);
  },
  async 'nothing extra when it has it, or when that is not known'() {
    const p = page();
    await p.frame();
    for (const known of [{ shaped: true }, { shaped: null }, {}]) { await p.poll(known); await p.frame(); }
    assert.strictEqual(p.sent.length, 1);
  },
  async 'what failed is tried again after a while'() {
    const p = page();
    p.works = false;
    await p.frame();
    await p.frame(100);
    assert.strictEqual(p.sent.length, 1);
    p.works = true;
    await p.frame(600);
    await p.frame();
    assert.strictEqual(p.sent.length, 2);
  },
};

(async () => {
  let failed = 0;
  for (const [name, fn] of Object.entries(tests)) {
    try { await fn(); console.log('  ok   ' + name); } catch (e) { failed++; console.log('  FAIL ' + name + '\n       ' + e.message); }
  }
  console.log(failed ? `\n${failed} failed.` : '\nAll passed.');
  process.exitCode = failed ? 1 : 0;
})();
