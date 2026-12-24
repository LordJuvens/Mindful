/* Checks the avatar art without a browser. Run: node tests/avatars.test.js */
const fs = require('fs'), path = require('path'), vm = require('vm'), assert = require('assert');
const root = path.join(__dirname, '..'), read = (p) => fs.readFileSync(path.join(root, p), 'utf8');

const window = {};
['frontend/sprites/species.js', 'frontend/sprites/avatars.js'].forEach((f) => vm.runInNewContext(read(f), { window }, { filename: f }));
new vm.Script(read('frontend/sprites/body.js'), { filename: 'body.js' });      // syntax only: it needs a page to run

const { MINDFUL_SPRITES: sprites, MINDFUL_CREATURES: creatures, MINDFUL_PERSONALITIES: moves, MINDFUL_SPECIES_META: meta, MindfulRig: Rig } = window;
const tests = {
  'the page and Python know the same species'() {
    const registry = read('mindful/core/species.py').split('SPECIES: dict')[1].split('# Default / fallback')[0];
    const python = Array.from(registry.matchAll(/^    "([a-z]+)": \{\r?$/gm), (m) => m[1]).sort();
    assert.deepStrictEqual(Array.from(creatures.species).sort(), python);
    assert.strictEqual(python.length, 11);
  },
  'every species has a label and its own way of moving'() {
    creatures.species.forEach((s) => {
      assert.ok(meta[s] && meta[s].label, `${s} has no label`);
      assert.ok(moves[s] && moves[s].walkSpeed > 0, `${s} has no personality`);
    });
  },
  'every form is well-formed'() {
    const keys = ['egg'].concat(...creatures.species.map((s) => [1, 2, 3, 4, 5].map((n) => `${s}_s${n}`)));
    keys.forEach((k) => {
      const svg = sprites[k];
      assert.ok(svg, `${k} is missing`);
      assert.ok(!/undefined|NaN|\[object/.test(svg), `${k} contains a bad value`);
      const stack = [];
      for (const [, close, tag, self] of svg.matchAll(/<(\/?)([a-zA-Z]+)[^>]*?(\/?)>/g)) {
        if (close) assert.strictEqual(stack.pop(), tag, `${k}: tags do not match`);
        else if (!self) stack.push(tag);
      }
      assert.strictEqual(stack.length, 0, `${k}: unclosed ${stack}`);
      const ids = Array.from(svg.matchAll(/ id="([^"]+)"/g), (m) => m[1]);
      assert.strictEqual(new Set(ids).size, ids.length, `${k}: repeated id`);
      for (const [, id] of svg.matchAll(/url\(#([^)]+)\)/g)) assert.ok(ids.includes(id), `${k}: ${id} does not exist`);
      assert.ok(svg.includes('data-sil'), `${k} has no outline for the window`);
      assert.ok(svg.includes('rig-core'), `${k} has no soul crystal`);
    });
  },
  'every creature can blink, look and gesture'() {
    creatures.species.forEach((s) => {
      const svg = sprites[`${s}_s4`], count = (c) => svg.split(`class="${c}"`).length - 1;
      assert.strictEqual(count('rig-lidskin'), 2, s);
      assert.strictEqual(count('rig-pupils'), 2, s);
      assert.strictEqual(svg.split('data-k="arm"').length - 1, 2, s);
    });
  },
  'each life stage looks different'() {
    creatures.species.forEach((s) => {
      const drawings = [1, 2, 3, 4, 5].map((n) => sprites[`${s}_s${n}`].replace(new RegExp(`mf-${s}\\d`, 'g'), 'mf').replace(/scale\(0?\.?\d+\) translate\(-60 -112\)/, ''));
      assert.strictEqual(new Set(drawings).size, 5, `${s} has two identical stages`);
    });
  },
  'every mood gives a full set of angles'() {
    ['neutral', 'happy', 'air', 'think', 'startled', 'sad', 'eating', 'asleep'].forEach((m) => {
      const g = Rig.gesture(m, 1234, false);
      ['armL', 'armR', 'earL', 'earR', 'tail', 'wing', 'brow', 'browUp'].forEach((k) => assert.ok(Number.isFinite(g[k]), `${m}.${k}`));
      assert.ok(!/undefined|NaN/.test(Rig.mouthPath('w', m, 74, 0)));
    });
  },
  'each species has its own face and body language'() {
    const faces = creatures.species.map((s) => ['ex', 'er', 'ry', 'lid', 'mouth'].map((k) => sprites[`${s}_s4`].match(new RegExp(`data-${k}="([^"]*)"`))[1]).join());
    assert.strictEqual(new Set(faces).size, faces.length, 'two species share a face');
    const airs = creatures.species.map((s) => JSON.stringify(Rig.gesture('air', 1234, false, s)));
    assert.strictEqual(new Set(airs).size, airs.length, 'two species leap in the same way');
    creatures.species.forEach((s) => ['neutral', 'happy', 'air', 'think', 'startled', 'sad', 'eating', 'asleep'].forEach((m) => [0, 100, 3150, 5700].forEach((t) => {
      const g = Rig.gesture(m, t, false, s);
      Object.keys(g).forEach((k) => assert.ok(Number.isFinite(g[k]) || (k === 'lid' && g[k] === null), `${s} ${m}.${k}`));
    })));
  },
  'a calm pet holds still at rest'() {
    creatures.species.forEach((s) => assert.deepStrictEqual(Rig.gesture('neutral', 100, true, s), Rig.gesture('neutral', 3150, true, s), s));
  },
  'duskwing never folds its wings over its face'() {
    ['neutral', 'happy', 'air', 'think', 'startled', 'eating'].forEach((m) => {
      for (let t = 0; t < 6000; t += 37) {
        const g = Rig.gesture(m, t, false, 'duskwing');
        assert.ok(Math.max(Math.abs(g.armL), Math.abs(g.armR)) <= 30, `${m} at ${t}`);
      }
    });
  },
  'the eyes get smaller with age'() {
    creatures.species.forEach((s) => {
      const er = [1, 2, 3, 4, 5].map((n) => +sprites[`${s}_s${n}`].match(/data-er="([^"]*)"/)[1]);
      er.slice(1).forEach((v, i) => assert.ok(v < er[i], `${s} stage ${i + 2}`));
    });
  },
  'unknown species fall back to the egg'() {
    assert.strictEqual(window.spriteKeyFor('dragon', 3), 'egg');
    assert.strictEqual(window.spriteKeyFor('moonhare', 0), 'egg');
    assert.strictEqual(window.spriteKeyFor('moonhare', 9), 'moonhare_s5');
  },
};
let failed = 0;
Object.entries(tests).forEach(([name, fn]) => {
  try { fn(); console.log('  ok   ' + name); } catch (e) { failed++; console.log('  FAIL ' + name + '\n       ' + e.message); }
});
console.log(failed ? `\n${failed} failed.` : '\nAll passed.');
process.exitCode = failed ? 1 : 0;
