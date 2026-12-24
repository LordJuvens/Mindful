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
  const ctx = { setTransform() {}, clearRect() {}, getImageData: (x, y, w, h) => ({ data: new Uint8ClampedArray(w * h * 4).fill(255) }) };
  p.cut = { width: 0, height: 0, getContext: () => ctx };
  vm.runInNewContext(['coveredRects', 'reportShape', 'pollSense'].map(grab).join('\n'), p);
  p.frame = async (ms = 100) => { p.time += ms; p.reportShape(p.time); await new Promise(setImmediate); };
  p.poll = async (shaped) => { p.answer = { window: null, away: false, switches: 0, ...shaped }; p.pollSense(); await new Promise(setImmediate); };
  return p;
}

const tests = {
  async 'a pet that sits still sends its outline once'() {
    const p = page();
    for (let i = 0; i < 5; i++) await p.frame();
    assert.strictEqual(p.sent.length, 1);
    assert.strictEqual(JSON.stringify(p.sent[0]), JSON.stringify(['/api/window/shape', { rects: [[0, 0, 4, 3]], inner_w: 4, inner_h: 3 }]));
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
