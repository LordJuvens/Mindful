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
  vm.runInNewContext(['sameNumbers', 'sameShape', 'coveredRects', 'reportShape', 'pollSense'].map(grab).join('\n'), p);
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
