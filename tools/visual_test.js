/* The visual contract, without a browser: node tools/visual_test.js */
const assert = require('assert'), fs = require('fs'), path = require('path'), vm = require('vm');
const dir = path.join(__dirname, '..', 'Mindful', 'frontend');
const box = () => ({ left: 0, top: 0, right: 96, bottom: 96, width: 96, height: 96 });
const element = () => ({ style: { setProperty() {} }, dataset: {}, classList: { add() {}, remove() {}, toggle() {} }, children: [],
  appendChild(c) { c.parentElement = this; this.children.push(c); return c; }, append() {}, remove() {}, setAttribute() {}, removeAttribute() {},
  querySelector() { return element(); }, querySelectorAll() { return []; }, getBoundingClientRect: box, insertAdjacentHTML() {}, addEventListener() {} });
const g = { console, Math, Date, isFinite, performance: { now: () => 0 }, setTimeout() {}, setInterval() {}, clearTimeout() {},
  document: Object.assign(element(), { documentElement: element(), head: element(), body: element(), createElement: element, createElementNS: element }) };
g.window = g; vm.createContext(g);
for (const f of ['sprites/species.js', 'sprites/creatures.js', 'soma.js', 'visuals/soma_fx.js']) vm.runInContext(fs.readFileSync(path.join(dir, f), 'utf8'), g, f);
const S = g.MindfulSoma, V = g.MindfulVisuals || {};

// Signals: smoothing, heartbeat, moments delivered once, restart of the ids.
let beats = 0; const seen = [];
S.on('beat', () => beats++); S.on('*', (m) => seen.push(m.kind));
const snap = (o) => Object.assign({ live: true, feeling: 'calm', pulse: 60, arousal: 0, moments: [] }, o);
S.feed(snap({ moments: [{ id: 1, kind: 'wake', strength: 1, age: 900 }] }));
assert.deepStrictEqual(seen, [], 'old moments are not replayed');
S.feed(snap({ moments: [{ id: 1, kind: 'wake', age: 900 }, { id: 2, kind: 'flinch', strength: 1, age: 1 }] }));
S.feed(snap({ moments: [{ id: 2, kind: 'flinch', strength: 1, age: 3 }] }));
assert.deepStrictEqual(seen, ['flinch'], 'a moment is told once');
S.feed(snap({ moments: [{ id: 1, kind: 'limb', strength: 1, age: 1 }] }));
assert.deepStrictEqual(seen, ['flinch', 'limb'], 'ids may start again');
for (let i = 0; i < 600; i++) S.step(1 / 60, i * 16);
assert(beats >= 9 && beats <= 11, `60 a minute gives about 10 beats in 10 s, not ${beats}`);

// Visuals: every feeling and moment, at the extremes, must give usable numbers.
if (V.init) V.init({ host: element(), layer: element() });
let t = 1e4;
for (const feeling of S.FEELINGS) for (const x of [0, 0.5, 1]) for (const quiet of [false, true]) for (const egg of [false, true]) {
  S.feed(snap({ feeling, quiet, effort: x, heat: x, fog: x, crowding: x, flow: x, energy: x, tension: x, arousal: x, valence: x * 2 - 1, pulse: 44 + x * 106 }));
  S.KINDS.forEach((k) => S.emit(k, x, 'test'));
  for (let i = 0; i < 20; i++) {
    t += 50; S.step(0.05, t);
    const p = V.pose ? V.pose(S.now) : {};
    for (const [k, v] of Object.entries(p)) assert(Number.isFinite(v), `pose ${k} is ${v} (${feeling})`);
    if (p.sx != null) assert(p.sx > 0.7 && p.sx < 1.3 && p.sy > 0.7 && p.sy < 1.3, `pose too strong (${feeling})`);
    if (V.frame) V.frame(t, 0.05, S.now, { svg: element(), body: element(), egg });
  }
}
// Every creature keeps its rig.
for (const sp of g.MINDFUL_CREATURES.species) for (let st = 1; st <= 5; st++) {
  const svg = g.MINDFUL_SPRITES[`${sp}_s${st}`];
  for (const part of ['rig-body', 'rig-eyes', 'rig-pupils', 'rig-lids', 'data-ex', 'data-ey', 'data-er', 'data-my']) assert(svg.includes(part), `${sp}_s${st} lost ${part}`);
}
console.log('visual contract OK');
