/* The pretend desktop (frontend/mock_nest.html), with a made-up store, clock, frames
   and game. No browser and no window. Run: node tests/test_mock_nest.js */
const fs = require('fs'), path = require('path'), vm = require('vm'), assert = require('assert');
const root = path.join(__dirname, '..'), read = (p) => fs.readFileSync(path.join(root, p), 'utf8');
const Mock = require('../frontend/visuals/mock_nest.js');
const { KEY, IDS, LAYOUTS, COLS, ROWS, FRAME, slots, door, fresh, valid } = Mock;

const art = {};
['species', 'avatars'].forEach((f) => vm.runInNewContext(read(`frontend/sprites/${f}.js`), { window: art }, { filename: `${f}.js` }));
const SPECIES = Array.from(art.MINDFUL_CREATURES.species);

/* text: what is stored already. */
function world(text = null, gaming = 'no') {
  const w = { text, writes: 0, asked: 0, clock: 1000, game: gaming, hidden: false, drawn: [], pending: new Map(), readFails: false, writeFails: false, writeLost: false };
  w.store = {
    getItem(k) { assert.strictEqual(k, KEY); if (w.readFails) throw new Error('refused'); return w.text; },
    setItem(k, t) {
      assert.strictEqual(k, KEY);
      if (w.writeFails) throw new Error('full');
      if (w.writeLost) return;
      w.text = String(t); w.writes += 1;
      assert.ok(valid(JSON.parse(w.text), SPECIES), 'stored something that makes no sense');
    },
  };
  w.nest = Mock.createNest({
    store: w.store, species: SPECIES,
    gaming: () => (typeof w.game === 'function' ? w.game() : w.game),
    hidden: () => w.hidden, now: () => w.clock,
    frame: (f) => { w.asked += 1; w.pending.set(w.asked, f); return w.asked; },
    cancelFrame: (n) => w.pending.delete(n),
    draw: (view) => w.drawn.push({ at: w.clock, view }),
  });
  /* Let time pass at 60 Hz until nothing is asked for any more, or until() says so. */
  w.run = (until = () => false) => {
    for (let n = 0; n < 5000; n += 1) {
      if (!w.pending.size || until()) return w;
      w.clock += 1000 / 60;
      const now = Array.from(w.pending.values());
      w.pending.clear();
      now.forEach((f) => f());
    }
    return assert.fail('it never ends');
  };
  w.kept = () => JSON.parse(w.text);
  w.tile = (id) => w.nest.view().tiles.find((t) => t.id === id);
  w.carried = () => w.nest.view().tiles.find((t) => t.carried);
  w.places = () => Object.fromEntries(w.nest.view().tiles.map((t) => [t.id, [t.x, t.y]]));
  return w;
}
const START = world().places();
const why = (result, reason) => assert.deepStrictEqual(result, { ok: false, why: reason });
const built = (w) => { assert.ok(w.nest.build().ok); w.run(); assert.strictEqual(w.nest.view().note, 'built'); return w; };
const still = (w) => assert.strictEqual(w.pending.size, 0, 'it still asks for frames');

const tests = {
  'twelve places, all inside'() {
    assert.strictEqual(LAYOUTS.length, 12);
    assert.strictEqual(new Set(LAYOUTS.map((h) => `${h.x} ${h.y}`)).size, 12);
    LAYOUTS.forEach((h) => assert.ok(h.x >= 0 && h.x + 4 <= COLS && h.y >= 0 && h.y + 3 <= ROWS));
  },
  'it builds a house and moves in'() {
    const w = built(world()), s = w.kept(), h = LAYOUTS[s.house];
    assert.deepStrictEqual(Object.values(w.places()).sort(), slots(h).sort());
    assert.deepStrictEqual(w.nest.view().at, door(h));
    assert.deepStrictEqual([w.writes, s.last.done, s.last.moves.length, w.nest.view().planks.length], [5, true, 4, 0]);
    assert.strictEqual(w.nest.view().mood, 'happy');
    still(w);
    why(w.nest.build(), 'built');
    still(w);
    const again = world(w.text);                              // as after closing the page
    assert.deepStrictEqual([again.places(), again.nest.view().at, again.asked], [w.places(), door(h), 0]);
  },
  'whatever is pinned never moves'() {
    for (let mask = 0; mask < 16; mask += 1) {
      const w = world(), pinned = IDS.filter((id, i) => mask & (1 << i));
      pinned.forEach((id) => assert.ok(w.nest.pin(id, true).ok));
      if (mask === 15) { why(w.nest.build(), 'noroom'); still(w); continue; }
      w.drawn.length = 0;
      built(w);
      w.drawn.forEach(({ view }) => pinned.forEach((id) => {
        const t = view.tiles.find((x) => x.id === id);
        assert.deepStrictEqual([[t.x, t.y], t.pin, t.carried], [START[id], true, false]);
      }));
      assert.strictEqual(w.nest.view().planks.length, pinned.length);
    }
  },
  'it builds around a pin, or uses it as a wall'() {
    for (let x = 0; x < COLS; x += 1) for (let y = 0; y < ROWS; y += 1) {
      const w = world();
      w.nest.move('books', x, y);                             // refused where another folder lies
      const place = w.places().books;
      w.nest.pin('books', true);
      built(w);
      assert.deepStrictEqual(w.places().books, place);
      const h = w.nest.view().house, inside = place[0] >= h.x && place[0] < h.x + 4 && place[1] >= h.y && place[1] < h.y + 3;
      assert.ok(!inside || slots(h).some((s) => s[0] === place[0] && s[1] === place[1]));
    }
  },
  'a pin is stored before it is shown, and stays'() {
    const w = world(), set = w.store.setItem;
    w.store.setItem = (k, t) => { assert.strictEqual(w.tile('music').pin, false); assert.ok(!w.drawn.some((d) => d.view.tiles.some((x) => x.pin))); set(k, t); };
    assert.ok(w.nest.pin('music', true).ok);
    assert.ok(w.tile('music').pin && world(w.text).tile('music').pin);
  },
  'a pin that cannot be stored is not shown, and nothing moves'() {
    ['writeFails', 'writeLost', 'readFails'].forEach((how) => {
      const w = world();
      w[how] = true;
      why(w.nest.pin('music', true), 'storage');
      assert.strictEqual(w.tile('music').pin, false);
      w[how] = false;
      [w.nest.build(), w.nest.undo(), w.nest.move('books', 5, 5), w.nest.pin('music', true), w.nest.setSpecies(SPECIES[1]), w.nest.reset()].forEach((r) => why(r, 'storage'));
      still(w);
      assert.ok(w.nest.reload().ok);
      assert.ok(w.nest.pin('music', true).ok);
    });
  },
  'pinned while it is carried'() {
    const w = world();
    w.nest.build();
    w.run(w.carried);
    const { id } = w.carried();
    assert.ok(w.nest.pin(id, true).ok);
    assert.deepStrictEqual([w.places()[id], w.carried()], [START[id], undefined]);
    w.run();
    assert.deepStrictEqual([w.places()[id], w.nest.view().note], [START[id], 'built']);
    assert.strictEqual(w.kept().last.moves.length, 3);
  },
  'the last loose one is pinned while it is carried'() {
    const w = world();
    IDS.slice(1).forEach((id) => w.nest.pin(id, true));
    w.nest.build();
    w.run(w.carried);
    w.nest.pin(IDS[0], true);
    still(w);
    assert.deepStrictEqual([w.places(), w.nest.view().note, w.nest.view().moving], [START, 'noroom', false]);
  },
  'without certainty that there is no game it does not begin'() {
    const broken = () => { throw new Error('cannot see'); };
    ['yes', 'unknown', undefined, null, true, 'NO', broken].forEach((game) => {
      const w = world(null, 'no');
      w.game = game;
      assert.deepStrictEqual(w.nest.build(), { ok: true, why: 'waiting' });
      assert.deepStrictEqual([w.asked, w.writes, w.places()], [0, 0, START]);
      w.nest.look();
      assert.strictEqual(w.asked, 0);
      why(w.nest.build(), 'waiting');
      w.game = 'no';
      w.nest.look();
      w.run();
      assert.strictEqual(w.nest.view().note, 'built');
    });
  },
  'a game starts, or the page is hidden, at any moment'() {
    const length = (() => { const w = world(); w.nest.build(); w.run(); return w.asked; })();
    for (let when = 1; when < length; when += 7) ['yes', 'unknown', 'hidden'].forEach((what) => {
      const w = world();
      w.nest.build();
      w.run(() => w.asked > when);
      const text = w.text, asked = w.asked;
      if (what === 'hidden') w.hidden = true; else w.game = what;
      if (when % 2) w.nest.look(); else w.run();              // told, or found at the next frame
      still(w);
      assert.deepStrictEqual([w.text, w.asked, w.carried(), w.nest.view().moving], [text, asked, undefined, false]);
      const kept = text === null ? START : Object.fromEntries(IDS.map((id) => [id, [w.kept().tiles[id].x, w.kept().tiles[id].y]]));
      assert.deepStrictEqual(w.places(), kept);
      w.hidden = false;
      w.game = 'no';
      w.nest.look();
      w.run();
      assert.strictEqual(w.nest.view().note, 'built');
    });
  },
  'a game starts just before a folder is put down'() {
    const w = world();
    let asked = null;
    w.game = () => {                                          // the second question at one moment is the last one
      const second = asked === w.clock;
      asked = w.clock;
      return second ? 'yes' : 'no';
    };
    w.nest.build();
    w.run();
    assert.deepStrictEqual([w.writes, w.places(), w.nest.view().note], [0, START, 'waiting']);
    assert.ok(w.drawn.some((d) => d.view.tiles.some((t) => t.carried)));         // it did get that far
    still(w);
  },
  'undo'() {
    const w = built(world()), asked = w.asked;
    assert.deepStrictEqual(w.nest.undo(), { ok: true, why: 'undone' });
    assert.deepStrictEqual([w.places(), w.kept().house, w.kept().last, w.asked], [START, null, null, asked]);
    why(w.nest.undo(), 'nothing');
    why(world().nest.undo(), 'nothing');
  },
  'undo during a game, without frames'() {
    ['yes', 'unknown'].forEach((game) => {
      const w = world(built(world()).text, game);
      assert.ok(w.nest.undo().ok);
      assert.deepStrictEqual([w.places(), w.asked], [START, 0]);
    });
  },
  'undo leaves a pin and its folder alone until the pin is off'() {
    const w = built(world()), there = w.places().stars;
    w.nest.pin('stars', true);
    assert.deepStrictEqual(w.nest.undo(), { ok: true, why: 'undonepart' });
    assert.deepStrictEqual([w.places(), w.tile('stars').pin], [{ ...START, stars: there }, true]);
    why(w.nest.undo(), 'ispinned');
    const later = world(w.text);
    later.nest.pin('stars', false);
    assert.ok(later.nest.undo().ok);
    assert.deepStrictEqual(later.places(), START);
  },
  'undo leaves what the owner moved since'() {
    const w = built(world());
    assert.ok(w.nest.move('books', 0, 0).ok);
    assert.ok(w.nest.undo().ok);
    assert.deepStrictEqual(w.places(), { ...START, books: [0, 0] });
  },
  'undo with something in the way moves nothing at all'() {
    const w = built(world());
    assert.ok(w.nest.move('books', ...START.music).ok);
    const text = w.text, places = w.places();
    why(w.nest.undo(), 'collision');
    assert.deepStrictEqual([w.text, w.places()], [text, places]);
    w.nest.move('books', 0, 0);
    assert.ok(w.nest.undo().ok);
  },
  'undo halfway'() {
    const w = world();
    w.nest.build();
    w.run(() => w.writes === 2 && w.carried());
    assert.ok(w.nest.undo().ok);
    still(w);
    assert.deepStrictEqual([w.places(), w.nest.view().moving], [START, false]);
  },
  'closed at any moment, and then finished'() {
    const first = world(), texts = [];
    first.nest.build();
    first.run(() => { texts.push(first.text); return false; });
    Array.from(new Set(texts)).forEach((text) => {
      const w = world(text);
      still(w);                                               // it doesn't go on by itself
      w.nest.build();
      w.run();
      assert.ok(w.nest.undo().ok);                            // and undo knows both halves
      assert.deepStrictEqual(w.places(), START);
    });
  },
  'what is stored makes no sense'() {
    const change = (f) => { const s = fresh(SPECIES[0]); f(s); return JSON.stringify(s); };
    const move = (m) => change((s) => { s.last = { done: true, moves: [].concat(m) }; }), good = { id: 'books', from: [1, 1], to: [2, 2] };
    assert.strictEqual(world(move(good)).nest.view().problem, null);
    ['', 'x', 'null', '[]', '{}', '5', change((s) => { s.v = 2; }), change((s) => { s.species = 'cat'; }), change((s) => { delete s.last; }), change((s) => { s.more = 1; }),
      change((s) => { delete s.tiles.books; }), change((s) => { s.tiles.more = s.tiles.books; }), change((s) => { delete s.tiles.books.pin; }),
      change((s) => { s.tiles.books.pin = 'true'; }), change((s) => { s.tiles.books.x = 1.5; }), change((s) => { s.tiles.books.x = '1'; }),
      change((s) => { s.tiles.books.y = ROWS; }), change((s) => { s.tiles.books.x = -1; }), change((s) => { s.tiles.books = { x: 10, y: 1, pin: false }; }),
      change((s) => { s.house = 12; }), change((s) => { s.house = -1; }), change((s) => { s.house = '0'; }),
      change((s) => { s.house = 0; s.tiles.books.x = LAYOUTS[0].x + 1; s.tiles.books.y = LAYOUTS[0].y + 1; }),
      move({ ...good, id: 'cat' }), move({ ...good, to: [99, 0] }), move({ ...good, from: 5 }), move([good, good]), change((s) => { s.last = { done: 1, moves: [] }; }),
    ].forEach((text) => {
      const w = world(text);
      assert.strictEqual(w.nest.view().problem, 'damaged', text);
      [w.nest.build(), w.nest.undo(), w.nest.move('books', 5, 5), w.nest.pin('books', false), w.nest.setSpecies(SPECIES[1])].forEach((r) => why(r, 'damaged'));
      assert.deepStrictEqual([w.text, w.writes, w.asked], [text, 0, 0]);
      assert.ok(w.nest.reset().ok);                           // only the owner does this
      assert.deepStrictEqual([w.nest.view().problem, w.places()], [null, START]);
      built(w);
    });
  },
  'reset is only for that'() {
    const w = world();
    w.nest.pin('books', true);
    why(w.nest.reset(), 'nothing');
    assert.ok(w.tile('books').pin);
    const bad = world('x');
    bad.writeFails = true;
    why(bad.nest.reset(), 'storage');
    assert.strictEqual(bad.nest.view().problem, 'storage');
  },
  'a step that cannot be stored did not happen'() {
    ['writeFails', 'writeLost'].forEach((how) => {
      const w = world();
      w.nest.build();
      w.run(() => w.writes === 1 && w.carried());
      const { tiles } = w.kept();
      w[how] = true;
      w.run();
      still(w);
      assert.deepStrictEqual([w.nest.view().problem, w.nest.view().moving, w.carried()], ['storage', false, undefined]);
      IDS.forEach((id) => assert.deepStrictEqual(w.places()[id], [tiles[id].x, tiles[id].y]));
    });
  },
  'another page pinned something meanwhile'() {
    const w = world();
    w.nest.build();
    w.run(w.carried);
    const { id } = w.carried(), other = world(w.text);
    other.nest.pin(id, true);
    w.text = other.text;
    w.run();
    still(w);
    assert.deepStrictEqual([w.nest.view().problem, w.text], ['changed', other.text]);
    assert.ok(w.nest.reload().ok);
    assert.ok(w.tile(id).pin);
    built(w);
    assert.deepStrictEqual(w.places()[id], START[id]);
  },
  'what the owner moves by hand'() {
    const w = world(null, 'yes');                             // also during a game
    [[12, 0], [-1, 0], [0, 6], [0, -1], [1.5, 0], [NaN, 0], ['1', 0], [undefined, 0]].forEach((p) => why(w.nest.move('books', ...p), 'outside'));
    why(w.nest.move('books', ...START.stars), 'taken');
    why(w.nest.move('cat', 0, 0), 'unknown');
    why(w.nest.pin('cat', true), 'unknown');
    why(w.nest.pin('books', 1), 'unknown');
    assert.deepStrictEqual([w.writes, w.places()], [0, START]);
    assert.ok(w.nest.move('books', 5, 5).ok);
    assert.deepStrictEqual(world(w.text).places().books, [5, 5]);
    w.nest.pin('books', true);
    why(w.nest.move('books', 6, 5), 'ispinned');
    assert.strictEqual(w.asked, 0);
  },
  'the owner puts a folder where it is building'() {
    for (let n = 0; n < 4; n += 1) {
      const w = world();
      w.nest.build();
      w.run(() => w.writes === 1 && w.carried());
      const { id } = w.carried(), site = w.nest.view().site, places = w.places();
      const free = slots(site).filter((s) => !IDS.some((i) => i !== id && places[i][0] === s[0] && places[i][1] === s[1]));
      const other = IDS.filter((i) => i !== id)[n % 3];
      w.nest.move(other, ...free[n % free.length]);
      w.run();
      assert.strictEqual(w.nest.view().note, 'built');        // valid() in the store sees any overlap
    }
  },
  'while the owner has a folder in hand the companion waits'() {
    const letGo = {
      moved: (w, id) => assert.ok(w.nest.move(id, 0, 0).ok),
      'on another folder': (w, id) => why(w.nest.move(id, ...w.places()[IDS.find((i) => i !== id)]), 'taken'),
      cancelled: () => {},
    };
    Object.entries(letGo).forEach(([how, put]) => ['no', 'yes', 'unknown', 'hidden'].forEach((then) => {
      const w = world();
      w.nest.build();
      w.run(() => w.writes === 1 && w.carried());
      const { id } = w.carried(), text = w.text, asked = w.asked;
      w.nest.hold(true);
      still(w);
      assert.deepStrictEqual([w.carried(), w.nest.view().note], [undefined, 'held']);
      w.clock += 60000;
      w.nest.look();                                          // also when something else changes
      w.run();
      assert.deepStrictEqual([w.text, w.asked], [text, asked]);
      if (then === 'hidden') w.hidden = true; else w.game = then;
      put(w, id);
      still(w);
      if (how !== 'moved') assert.strictEqual(w.text, text);
      w.nest.hold(false);
      if (then !== 'no') { still(w); w.hidden = false; w.game = 'no'; w.nest.look(); }
      w.run();
      assert.strictEqual(w.nest.view().note, 'built', `${how} ${then}`);
    }));
    const w = world();                                        // and it doesn't begin then either
    w.nest.hold(true);
    assert.deepStrictEqual(w.nest.build(), { ok: true, why: 'held' });
    assert.strictEqual(w.asked, 0);
    w.nest.hold(false);
    w.run();
    assert.strictEqual(w.nest.view().note, 'built');
  },
  'taking a wall away ends the house'() {
    const w = built(world());
    w.nest.move('music', 0, 0);
    assert.deepStrictEqual([w.nest.view().house, w.kept().house], [null, null]);
  },
  'at most 30 drawings a second, and none at rest'() {
    const w = world();
    assert.strictEqual(w.asked, 0);
    w.nest.build();
    w.run();
    const times = Array.from(new Set(w.drawn.map((d) => d.at)));
    assert.ok(times.length > 50);
    times.slice(1).forEach((t, i) => assert.ok(t - times[i] >= FRAME - 1e-6, `${t - times[i]} ms`));
    const asked = w.asked;
    w.nest.look();
    w.nest.pin('books', true);
    w.nest.move('music', 0, 0);
    assert.strictEqual(w.asked, asked);
    still(w);
  },
  'all eleven species'() {
    assert.strictEqual(SPECIES.length, 11);
    SPECIES.forEach((s) => {
      assert.ok(art.MINDFUL_SPRITES[`${s}_s4`] && art.MINDFUL_SPECIES_META[s].label, s);
      const w = world();
      assert.ok(w.nest.setSpecies(s).ok);
      built(w);
      assert.strictEqual(world(w.text).nest.view().species, s);
      ['neutral', 'air', 'happy'].forEach((mood) => Object.entries(art.MindfulRig.gesture(mood, 500, false, s)).forEach(([k, v]) => assert.ok(v === null || Number.isFinite(v), `${s} ${mood} ${k}`)));
    });
    why(world().nest.setSpecies('cat'), 'unknown');
  },
  'it touches nothing outside'() {
    const outside = ['fetch', 'XMLHttpRequest', 'WebSocket', 'EventSource', 'navigator', 'document', 'localStorage', 'pywebview', 'setInterval', 'setTimeout', 'requestAnimationFrame', 'Worker'];
    const trap = (o) => { outside.forEach((n) => Object.defineProperty(o, n, { get() { throw new Error(`it used ${n}`); } })); return o; };
    const page = trap({}), code = read('frontend/visuals/mock_nest.js');
    vm.runInNewContext(code, trap({ window: page }), { filename: 'mock_nest.js' });
    let text = null, clock = 0, next = null;
    const nest = page.MockNest.createNest({
      store: { getItem: () => text, setItem: (k, t) => { text = t; } }, species: SPECIES, gaming: () => 'no', hidden: () => false,
      now: () => clock, frame: (f) => { next = f; return 1; }, cancelFrame: () => { next = null; }, draw() {},
    });
    nest.pin('books', true);
    nest.build();
    for (let n = 0; next && n < 5000; n += 1) { const f = next; next = null; clock += 20; f(); }
    assert.strictEqual(nest.view().note, 'built');
    assert.ok(nest.undo().ok);
  },
  'the page is on its own'() {
    const html = read('frontend/mock_nest.html');
    assert.deepStrictEqual(Array.from(html.matchAll(/<script src="([^"]+)"/g), (m) => m[1]), ['sprites/species.js', 'sprites/avatars.js', 'visuals/mock_nest.js']);
    const inline = Array.from(html.matchAll(/<script>([\s\S]*?)<\/script>/g), (m) => m[1]);
    assert.strictEqual(inline.length, 1);
    new vm.Script(inline[0], { filename: 'mock_nest.html' });                     // syntax only: it needs a page to run
    assert.ok(html.includes(`content="connect-src 'none'"`));
    // Only that it is written there; whether it works takes a browser.
    ["!e.repeat && (e.key === 'p'", 'if (e.repeat) e.preventDefault()', 'nest.hold(true)', 'nest.hold(false)'].forEach((s) => assert.ok(inline[0].includes(s), s));
    [html, read('frontend/visuals/mock_nest.js')].forEach((text) =>
      assert.ok(!/\bfetch\b|XMLHttpRequest|WebSocket|EventSource|sendBeacon|pywebview|setInterval|setTimeout|body\.js|https?:\/\/|\bimport\b/.test(text)));
    const notes = Array.from(read('frontend/visuals/mock_nest.js').matchAll(/(?:\b(?:no|yes|broken|changed)\(|note = )'([a-z]+)'/g), (m) => m[1]);
    notes.forEach((n) => assert.ok(new RegExp(`\\b${n}: ['"]`).test(inline[0]), `the page has no words for ${n}`));
    ['frontend/index.html', 'frontend/sprites/body.js', 'mindful/api/app.py'].forEach((f) => assert.ok(!read(f).includes('mock_nest'), `${f} knows it`));
  },
};

let failed = 0;
Object.entries(tests).forEach(([name, test]) => {
  try { test(); console.log('ok   ' + name); } catch (e) { failed += 1; console.log('FAIL ' + name + '\n     ' + (e.stack || e)); }
});
console.log(`${Object.keys(tests).length - failed} of ${Object.keys(tests).length} passed`);
process.exitCode = failed ? 1 : 0;
