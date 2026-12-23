/* soma.js: the body's signals for the screen. Contract: docs/coop/visual_contract.md

   Polls /api/soma, smooths the numbers to 60 fps, keeps the heartbeat and breath
   running, and tells listeners about moments. Draws nothing: that is visuals/.
   Owner: Claude. */
(function (root) {
  const NUMBERS = ['pulse', 'effort', 'heat', 'fog', 'crowding', 'flow', 'energy', 'tension', 'valence', 'arousal'];
  const FEELINGS = ['calm', 'content', 'curious', 'excited', 'strained', 'feverish', 'foggy', 'crowded', 'weary',
    'uneasy', 'hurt', 'lonely', 'proud', 'waking', 'dreaming'];
  const KINDS = ['flinch', 'wake', 'limb', 'stranger', 'relief', 'surprise', 'memory', 'want', 'dream', 'beat', 'company'];
  const POLL_MS = 2000, FRESH_S = 15, VARS_EVERY_MS = 100;

  const now = {
    pulse: 62, beat: 0, breath: 0, effort: 0.1, heat: 0.3, fog: 0.4, crowding: 0, flow: 0, energy: 0.75,
    tension: 0.1, valence: 0.15, arousal: 0.25, feeling: 'calm', because: '', quiet: false, live: false,
  };
  const goal = Object.assign({}, now);
  const listeners = {};
  let phase = 0, lastId = null, missed = 0, varsAt = -1e9, asleep = false;

  function on(kind, fn) { (listeners[kind] = listeners[kind] || []).push(fn); }

  function emit(kind, strength, text) {
    const m = { kind, strength: strength == null ? 0.5 : strength, text: text || '' };
    (listeners[kind] || []).concat(kind === 'beat' ? [] : listeners['*'] || []).forEach((fn) => {
      try { fn(m); } catch (e) { console.error('[soma] listener failed', e); }
    });
  }

  /* Take one snapshot in the shape /api/soma returns. */
  function feed(s) {
    NUMBERS.forEach((k) => { if (typeof s[k] === 'number' && isFinite(s[k])) goal[k] = s[k]; });
    goal.feeling = FEELINGS.includes(s.feeling) ? s.feeling : 'calm';
    now.because = s.because || ''; now.quiet = !!s.quiet; now.live = !!s.live;
    const moments = s.moments || [];
    const newest = moments.reduce((a, m) => Math.max(a, m.id), 0);
    // The ids start again when Mindful restarts.
    if (lastId != null && newest < lastId) lastId = 0;
    moments.forEach((m) => { if (m.id > (lastId || 0) && (m.age || 0) < FRESH_S) emit(m.kind, m.strength, m.text); });
    lastId = newest;
  }

  function step(dt, t) {
    const k = 1 - Math.exp(-dt / 0.8);
    NUMBERS.forEach((n) => { now[n] += (goal[n] - now[n]) * k; });
    now.feeling = asleep ? 'dreaming' : goal.feeling;
    now.beat += dt * (asleep ? 44 : now.pulse) / 60;
    if (now.beat >= 1) { now.beat %= 1; emit('beat', 0.3 + 0.7 * now.arousal); }
    phase += dt / (asleep ? 6.5 : 5.6 - 3.2 * now.arousal);
    now.breath = (1 - Math.cos(phase * 2 * Math.PI)) / 2;
    if (root.document && t - varsAt > VARS_EVERY_MS) {
      varsAt = t;
      const el = root.document.documentElement;
      NUMBERS.concat('breath').forEach((n) => { if (n !== 'pulse') el.style.setProperty('--soma-' + n, now[n].toFixed(2)); });
      if (el.dataset.feeling !== now.feeling) el.dataset.feeling = now.feeling;
    }
  }

  function poll() {
    fetch('/api/soma').then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then((s) => { missed = 0; feed(s); })
      .catch(() => { if (++missed > 3) now.live = false; });
  }

  root.MindfulSoma = {
    now, on, feed, step, emit, FEELINGS, KINDS,
    start() { poll(); setInterval(poll, POLL_MS); },
    sleeping(yes) { asleep = !!yes; },
  };
})(typeof window !== 'undefined' ? window : globalThis);
