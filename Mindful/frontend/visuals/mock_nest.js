/* mock_nest.js: a pretend desktop with four pretend folders, for trying out how a
   companion could tidy up. It knows nothing of the real desktop, of files or of the
   app, and only uses what it is given: a store, a clock, frames, and whether a game
   is running. mock_nest.html draws it. Tests: node tests/test_mock_nest.js

   The rules:
   - A pinned folder never moves: not by the companion, not by undo, not by hand.
     The owner has to take the pin off first.
   - A change is stored first and shown after. If it can't be stored, or what is
     stored makes no sense, everything stops until the owner does something.
   - The companion moves one folder at a time. Until it is put down it counts as
     lying where it was, and just before that everything is asked once more.
   - It only moves when there certainly is no game. Not knowing means waiting.
   - Without movement no frames are asked for. */
(function () {
  'use strict';

  const KEY = 'mindful.mock_nest.v1';
  const COLS = 12, ROWS = 6;
  const FOLDERS = { books: 'Books', sketches: 'Sketches', music: 'Music', stars: 'Stars' };
  const IDS = Object.keys(FOLDERS);
  const FRAME = 1000 / 30;                    // ms between two drawings, at least
  const WALK = 700, CARRY = 1100;             // ms

  // A house is 4 wide and 3 high: a roof, and below it two folders on each side with
  // room for the companion in between. These are the only places it is ever built.
  const LAYOUTS = [];
  [3, 0].forEach((y) => [4, 5, 2, 6, 0, 8].forEach((x) => LAYOUTS.push({ x, y })));
  const slots = (h) => [[h.x, h.y + 2], [h.x + 3, h.y + 2], [h.x, h.y + 1], [h.x + 3, h.y + 1]];
  const door = (h) => ({ x: h.x + 2, y: h.y + 3 });          // where the companion's feet are
  const HOME = { x: 6, y: 6 };

  const copy = (o) => JSON.parse(JSON.stringify(o));
  const isAt = (tile, spot) => tile.x === spot[0] && tile.y === spot[1];
  const inHouse = (h, x, y) => x >= h.x && x < h.x + 4 && y >= h.y && y < h.y + 3;
  const isSlot = (h, tile) => slots(h).some((s) => isAt(tile, s));
  const inTheWay = (h, tile) => inHouse(h, tile.x, tile.y) && !isSlot(h, tile);
  const onGrid = (x, y) => Number.isInteger(x) && Number.isInteger(y) && x >= 0 && x < COLS && y >= 0 && y < ROWS;
  const apart = (tiles) => new Set(IDS.map((id) => `${tiles[id].x} ${tiles[id].y}`)).size === IDS.length;

  // ── What is stored ────────────────────────────────────────────────────────

  function fresh(species) {
    return {
      v: 1, species,
      tiles: { books: { x: 1, y: 1, pin: false }, sketches: { x: 10, y: 1, pin: false }, music: { x: 1, y: 4, pin: false }, stars: { x: 10, y: 4, pin: false } },
      house: null,            // a number in LAYOUTS
      last: null,             // the last tidying, for undo: { done, moves: [{ id, from, to }] }
    };
  }

  const has = (o, names) => !!o && typeof o === 'object' && !Array.isArray(o) && Object.keys(o).sort().join() === names.slice().sort().join();
  const isSpot = (s) => Array.isArray(s) && s.length === 2 && onGrid(s[0], s[1]);

  function valid(s, species) {
    if (!has(s, ['v', 'species', 'tiles', 'house', 'last']) || s.v !== 1 || !species.includes(s.species) || !has(s.tiles, IDS)) return false;
    if (!IDS.every((id) => has(s.tiles[id], ['x', 'y', 'pin']) && onGrid(s.tiles[id].x, s.tiles[id].y) && typeof s.tiles[id].pin === 'boolean')) return false;
    if (!apart(s.tiles)) return false;
    if (s.house !== null && !(Number.isInteger(s.house) && LAYOUTS[s.house] && !IDS.some((id) => inTheWay(LAYOUTS[s.house], s.tiles[id])))) return false;
    if (s.last === null) return true;
    if (!has(s.last, ['done', 'moves']) || typeof s.last.done !== 'boolean' || !Array.isArray(s.last.moves)) return false;
    const moves = s.last.moves;
    return moves.every((m) => has(m, ['id', 'from', 'to']) && IDS.includes(m.id) && isSpot(m.from) && isSpot(m.to))
      && new Set(moves.map((m) => m.id)).size === moves.length;
  }

  // ── Choosing where to build ───────────────────────────────────────────────

  // The nearest of the twelve places that needs no pinned folder to move. A folder
  // that already lies right stays, so each free slot is empty and the moves can be
  // made one by one without two folders ever sharing a place. null: no such place.
  function plan(state) {
    const loose = IDS.filter((id) => !state.tiles[id].pin);
    if (!loose.length) return null;
    let best = null;
    LAYOUTS.forEach((h, layout) => {
      if (IDS.some((id) => state.tiles[id].pin && inTheWay(h, state.tiles[id]))) return;
      const todo = loose.filter((id) => !isSlot(h, state.tiles[id])), steps = [];
      let far = layout === state.house ? -0.5 : 0;           // no moving house for nothing
      slots(h).forEach((to) => {
        if (!todo.length || IDS.some((id) => isAt(state.tiles[id], to))) return;
        const way = (id) => Math.abs(state.tiles[id].x - to[0]) + Math.abs(state.tiles[id].y - to[1]);
        const id = todo.reduce((a, b) => (way(b) < way(a) ? b : a));
        todo.splice(todo.indexOf(id), 1);
        far += way(id);
        steps.push({ id, from: [state.tiles[id].x, state.tiles[id].y], to });
      });
      if (!best || far < best.far) best = { layout, steps, far };
    });
    return best;
  }

  // What undo has to know after this step. A tidying that was interrupted goes on in
  // the same list, so undo brings back how it was before all of it.
  function remember(last, step) {
    const moves = last && !last.done ? copy(last.moves) : [];
    const i = moves.findIndex((m) => m.id === step.id);
    const old = i < 0 ? null : moves.splice(i, 1)[0];
    // Unless the owner moved it in between: then it goes back to where they put it.
    const from = old && old.to[0] === step.from[0] && old.to[1] === step.from[1] ? old.from : step.from;
    if (from[0] !== step.to[0] || from[1] !== step.to[1]) moves.push({ id: step.id, from, to: step.to });
    return { done: false, moves };
  }

  // ── The nest ──────────────────────────────────────────────────────────────

  /* store     getItem and setItem, as localStorage has them
     species   the names there are
     gaming    () => 'yes', 'no' or 'unknown'
     hidden    () => whether nobody can see the page
     now       () => ms, never going back
     frame     asks for one call later on and gives a number; cancelFrame takes it back
     draw      called with view() after every change

     What the owner does gives { ok, why }. */
  function createNest({ store, species, gaming, hidden, now, frame, cancelFrame, draw }) {
    let state = fresh(species[0]), seen = null;  // seen: the stored text that belongs to state
    let problem = null;       // 'damaged', 'storage' or 'changed': nothing may move
    let run = null;           // { layout, steps, i, phase, t, start }
    let paused = false, carried = null, at = HOME, last = 0, handle = null, note = 'idle';
    let held = false;         // the owner has a folder in hand: they go first

    const no = (why) => { note = why; show(); return { ok: false, why }; };
    const yes = (why) => { note = why; show(); return { ok: true, why }; };
    const show = () => draw(view());

    function mayMove() {
      try { return !held && gaming() === 'no' && !hidden(); } catch (e) { return false; }
    }

    // ── Storing ──

    function load() {
      endRun();
      problem = null;
      try {
        seen = store.getItem(KEY);
        if (seen === null) state = fresh(species[0]);
      } catch (e) { problem = 'storage'; }
      if (!problem && seen !== null) {
        let found = null;
        try { found = JSON.parse(seen); } catch (e) { /* damaged */ }
        if (valid(found, species)) state = found; else problem = 'damaged';
      }
      at = !problem && state.house !== null ? door(LAYOUTS[state.house]) : HOME;
      note = problem || 'idle';
    }

    function broken(why) {
      endRun();
      problem = note = why;
      return false;
    }

    // Stored first; only then it is so. Another page may have pinned something since,
    // so what is stored has to be what we know.
    function save(next) {
      const text = JSON.stringify(next);
      if (problem || !valid(next, species)) return false;
      try {
        if (store.getItem(KEY) !== seen) return broken('changed');
        store.setItem(KEY, text);
        if (store.getItem(KEY) !== text) return broken('storage');
      } catch (e) { return broken('storage'); }
      seen = text;
      state = next;
      return true;
    }

    // ── Moving ──

    function endRun() {
      if (handle !== null) cancelFrame(handle);
      run = handle = carried = null;
      paused = false;
    }

    function begin() {        // the step it is at, from where it stands now
      run.phase = run.i < run.steps.length ? 'walk' : 'settle';
      run.t = 0;
      run.start = at;
      carried = null;
    }

    function ask() { if (handle === null) handle = frame(tick); }

    function pause() {        // what it carries lies where it was: nothing was stored yet
      if (handle !== null) cancelFrame(handle);
      handle = null;
      paused = true;
      begin();
      note = 'waiting';
      if (held) note = 'held';
    }

    function goOn() {
      if (!mayMove()) { pause(); return; }
      paused = false;
      note = 'building';
      last = now();
      ask();
    }

    function planAgain() {    // the owner changed something meanwhile
      const p = plan(state);
      if (!p) { endRun(); note = 'noroom'; return; }
      run = { layout: p.layout, steps: p.steps, i: 0 };
      begin();
      goOn();
    }

    function tick() {
      handle = null;
      if (!run || paused) return;
      if (!mayMove()) { pause(); show(); return; }
      const t = now();
      if (t - last < FRAME) { ask(); return; }
      run.t += Math.min(t - last, 100);
      last = t;
      advance();
      if (run && !paused) ask();
      show();
    }

    function advance() {
      const k = Math.min(1, run.t / (run.phase === 'carry' ? CARRY : WALK)), e = k * k * (3 - 2 * k);
      const between = (a, b) => a + (b - a) * e;
      const step = run.steps[run.i];
      if (run.phase === 'carry') {
        const x = between(step.from[0], step.to[0]), y = between(step.from[1], step.to[1]) - 0.35 * Math.sin(Math.PI * k);
        carried = { id: step.id, x, y };
        at = under(x, y);
        if (k === 1) putDown(step);
        return;
      }
      const goal = run.phase === 'walk' ? under(step.from[0], step.from[1]) : door(LAYOUTS[run.layout]);
      at = { x: between(run.start.x, goal.x), y: between(run.start.y, goal.y) };
      if (k < 1) return;
      if (run.phase === 'settle') { moveIn(); return; }
      run.phase = 'carry';
      run.t = 0;
    }

    const under = (x, y) => ({ x: x + 0.5, y: Math.min(ROWS, y + 1.9) });     // holding it up

    function putDown(step) {
      const next = copy(state), tile = next.tiles[step.id];
      if (tile.pin || !isAt(tile, step.from) || IDS.some((id) => isAt(next.tiles[id], step.to))) { planAgain(); return; }
      tile.x = step.to[0];
      tile.y = step.to[1];
      next.house = null;
      next.last = remember(state.last, step);
      if (!mayMove()) { pause(); return; }                   // the last question before it counts
      if (!save(next)) { if (run) endRun(); return; }
      run.i += 1;
      begin();
    }

    function moveIn() {
      const next = copy(state);
      next.house = run.layout;
      if (next.last) next.last.done = true;
      if (!mayMove()) { pause(); return; }
      const saved = save(next);
      endRun();
      if (saved) note = 'built';
    }

    // ── What the owner can do ──

    function build() {
      if (problem) return no(problem);
      if (run) return no(paused ? 'waiting' : 'building');
      const p = plan(state);
      if (!p) return no('noroom');
      if (!p.steps.length && state.house === p.layout) return no('built');
      run = { layout: p.layout, steps: p.steps, i: 0 };
      begin();
      goOn();
      show();
      return { ok: true, why: note };                        // 'waiting' when it can't start yet
    }

    // After a change by the owner. The companion looks again what it can do.
    function changed(why) {
      if (run) { planAgain(); show(); return { ok: true, why }; }
      return yes(why);
    }

    function pin(id, on) {
      if (problem) return no(problem);
      if (!IDS.includes(id) || typeof on !== 'boolean') return no('unknown');
      const next = copy(state);
      next.tiles[id].pin = on;
      return save(next) ? changed(on ? 'pinned' : 'unpinned') : no(note);
    }

    function move(id, x, y) {
      if (problem) return no(problem);
      if (!IDS.includes(id)) return no('unknown');
      if (!onGrid(x, y)) return no('outside');
      if (state.tiles[id].pin) return no('ispinned');
      if (IDS.some((other) => other !== id && isAt(state.tiles[other], [x, y]))) return no('taken');
      const next = copy(state), tile = next.tiles[id], house = LAYOUTS[state.house];
      if (isAt(tile, [x, y])) return yes('idle');
      if (house && (inHouse(house, tile.x, tile.y) || inHouse(house, x, y))) next.house = null;
      tile.x = x;
      tile.y = y;
      return save(next) ? changed('moved') : no(note);
    }

    // Back to before the last tidying, all at once and without frames, so also during
    // a game. What the owner moved since then stays there. What is pinned stays too,
    // and is kept in the list for when the pin comes off. If two folders would end up
    // in one place, nothing moves at all.
    function undo() {
      if (problem) return no(problem);
      endRun();
      if (!state.last) return no('nothing');
      const next = copy(state), left = [];
      let back = 0;
      next.last.moves.forEach((m) => {
        const tile = next.tiles[m.id];
        if (!isAt(tile, m.to)) return;
        if (tile.pin) { left.push(m); return; }
        tile.x = m.from[0];
        tile.y = m.from[1];
        back += 1;
      });
      if (!back) return no(left.length ? 'ispinned' : 'nothing');
      if (!apart(next.tiles)) return no('collision');
      next.house = null;
      next.last = left.length ? { done: true, moves: left } : null;
      return save(next) ? yes(left.length ? 'undonepart' : 'undone') : no(note);
    }

    function setSpecies(name) {
      if (problem) return no(problem);
      if (!species.includes(name)) return no('unknown');
      const next = copy(state);
      next.species = name;
      if (!save(next)) return no(note);
      show();
      return { ok: true, why: note };
    }

    // Read again what is stored, after 'storage' or 'changed'.
    function reload() {
      load();
      show();
      return { ok: !problem, why: note };
    }

    // Start over, only when what is stored makes no sense. The pins are lost, so this
    // is never done without the owner.
    function reset() {
      if (problem !== 'damaged') return no(problem || 'nothing');
      const next = fresh(species[0]);
      problem = null;
      if (!save(next)) return no(note);
      at = HOME;
      return yes('idle');
    }

    // To be called when gaming() or hidden() may give another answer.
    function look() {
      if (!run) return;
      if (paused) goOn(); else if (!mayMove()) pause();
      show();
    }

    // While the owner drags a folder the companion waits. Call it with false after
    // move(), or when they let go without moving anything.
    function hold(on) {
      held = on === true;
      look();
    }

    function view() {
      const house = LAYOUTS[state.house] || null, moving = !!run && !paused;
      return {
        species: state.species, problem, note, moving,
        tiles: IDS.map((id) => {
          const up = !!carried && carried.id === id, tile = state.tiles[id];
          return { id, label: FOLDERS[id], pin: tile.pin, carried: up, x: up ? carried.x : tile.x, y: up ? carried.y : tile.y };
        }),
        at: { x: at.x, y: at.y },
        mood: moving ? (run.phase === 'carry' ? 'air' : 'neutral') : house && !run ? 'happy' : 'neutral',
        house: house && { x: house.x, y: house.y },
        planks: house ? slots(house).filter((s) => !IDS.some((id) => isAt(state.tiles[id], s))) : [],      // where a folder is missing
        site: run ? { x: LAYOUTS[run.layout].x, y: LAYOUTS[run.layout].y } : null,
        canUndo: !problem && !!state.last && state.last.moves.length > 0,
      };
    }

    load();
    return { build, pin, move, undo, setSpecies, reload, reset, look, hold, view };
  }

  const api = { createNest, plan, valid, fresh, slots, door, KEY, COLS, ROWS, IDS, LAYOUTS, FRAME };
  if (typeof module === 'object' && module.exports) module.exports = api;
  else window.MockNest = api;
})();
