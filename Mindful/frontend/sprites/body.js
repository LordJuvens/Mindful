/* body.js — the pet's body: everything that makes it feel alive in real time.

   No language model is involved in anything in this file. It runs at 60 fps
   and gives the creature:

     senses      cursor position (even outside its window), whether you are
                 at the computer, which app you switched to
     a face      gaze that follows the cursor, blinking, and expressions
                 driven by what is happening and how its needs are
     touch       stroke it to pet it, double-click to poke it, drag it around
                 the desktop and drop it, right-click to pin the care bar
     needs       fullness / affection / fun from /api/needs, shown on hover
     care        treats it walks over to eat, a ball game it chases
     a life      it strolls along the bottom of the screen (by moving its own
                 window), comes over to see what you are doing, naps when you
                 are away and perks up when you come back

   The slow, thoughtful side (words, memories, growth) stays in Python; this
   is only the body. Public surface: window.MindfulBody.
*/
(function () {
  const $ = (id) => document.getElementById(id);
  const now = () => performance.now();
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const post = (url, body) => fetch(url, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}),
  }).then((r) => r.json());

  const SPRITE = window.MINDFUL_SPRITE_SIZE || 96;   // set by the art file
  const K = SPRITE / 96;                             // distances below were tuned at 96 px
  const LOW = { hungry: 'hungry…', lonely: 'pet me?', bored: 'play?', cold: 'brr…' };
  const EMOTE_COLOR = { '♥': '#ff7d9c', 'z': '#b9c4ff', '!': '#ffd166', '?': '#9be7ff', '✦': '#ffe08a', '♪': '#9df5c8', '@': '#d7b8ff' };

  let engine, host, layer, bar, noticeEl;
  let rig = null, rigSvg = null;
  let needs = null, growth = null, sense = null;
  let gaze = { x: 0, y: 0 }, localMouse = null;
  let happyUntil = 0, startledUntil = 0, eatUntil = 0, asleep = false;
  let nextBlink = 2000, blinkUntil = 0;
  let wobbleAt = -1e9, wobbleAmp = 0, jy = 0, jvy = 0, squashAt = -1e9;
  let strokeDist = 0, lastPetPost = 0, suppressClickUntil = 0, barPinned = false;
  let win = null, floorY = null, roamTarget = null, nextRoamAt = 6000, movePending = false;
  let drag = null, falling = false, fallVy = 0, fallFrom = 0;
  let treat = null, ball = null, lastNag = 0, lastZ = 0, lastSwitches = null, lastSwitchEmote = 0;
  let last = now();
  let hostNear = false, sensePending = false, senseAgain = false, senseTimer = null;
  let visualUntil = 0, senseEpoch = 0;

  // Keep the responsive native-rate path for interaction and motion. Quiet
  // body updates use actual elapsed time at roughly 30 Hz; the engine's own
  // position loop remains unchanged.
  function activeBody(t) {
    return hostNear || barPinned || !!(host && host._down) || !!drag || falling || roamTarget != null ||
      !!treat || !!ball || jy > 0 || jvy > 0 || t - wobbleAt < 1200 || t - squashAt < 260 ||
      (localMouse && t - localMouse.at < 1500) || t < visualUntil || t < blinkUntil || t < happyUntil || t < startledUntil || t < eatUntil || isThinking() ||
      (typeof chatPanelOpen !== 'undefined' && chatPanelOpen) ||
      (engine && engine.state !== 'idle' && engine.state !== 'sleeping');
  }

  function senseDelay() {
    if (document.hidden) return 1500;
    return !sense || activeBody(now()) || document.querySelector('.modal-overlay.active') ? 300 : 800;
  }

  function scheduleSense(delay) {
    clearTimeout(senseTimer);
    senseTimer = setTimeout(pollSense, delay);
  }

  function wakeSense() {
    clearTimeout(senseTimer);
    if (sensePending) { senseAgain = true; return; }
    pollSense();
  }

  // ── Styles ────────────────────────────────────────────────────────────────
  const CSS = `
  .flame{animation:mfFlame 1.1s ease-in-out infinite;transform-box:fill-box;transform-origin:50% 100%}
  .flame ~ .flame{animation-delay:-.4s}
  @keyframes mfFlame{0%,100%{transform:scale(1,1)}50%{transform:scale(.93,1.09)}}
  .particle,.wisp{animation:mfFloat 3.2s ease-in-out infinite}
  @keyframes mfFloat{0%,100%{transform:translateY(0)}50%{transform:translateY(-4px)}}
  .golem-gem{animation:none}
  #care-bar{position:absolute;left:50%;bottom:${Math.round(SPRITE * 1.1)}px;transform:translateX(-50%);width:148px;display:none;
    background:#161b27;border:1px solid #3a3f58;border-radius:10px;padding:7px 8px 6px;
    font:10px/1.3 system-ui,sans-serif;color:#cbd5e1;cursor:default;z-index:5}
  #sprite-host.near #care-bar,#care-bar.pinned{display:block}
  #xp-mini{display:none;bottom:-9px !important}
  #sprite-host.near #xp-mini{display:block}
  #speech-bubble{width:max-content;max-width:min(320px,calc(100vw - 24px)) !important}
  .cb-m{display:flex;align-items:center;gap:6px;margin-bottom:3px}
  .cb-l{width:34px;color:#94a3b8}
  .cb-t{flex:1;height:5px;border-radius:3px;background:#2a3044;overflow:hidden}
  .cb-t i{display:block;height:100%;border-radius:3px;background:#7c6af7}
  .cb-t i.low{background:#f6ad55}
  .cb-btns{display:flex;gap:5px;margin-top:5px}
  .cb-btns button{flex:1;padding:3px 0;border-radius:7px;border:1px solid #3a3f58;background:#20263a;
    color:#e2e8f0;font:inherit;cursor:pointer}
  .cb-btns button:hover{background:#2c3450}
  .cb-wish{margin-top:5px;color:#94a3b8}
  .cb-wish.done{color:#9df5c8}
  .mf-emote{position:absolute;bottom:${Math.round(SPRITE * 0.96)}px;width:24px;height:24px;border-radius:50%;box-sizing:border-box;
    background:#161b27;border:1.5px solid #3a3f58;display:flex;align-items:center;justify-content:center;
    font:700 14px system-ui,sans-serif;pointer-events:none;animation:mfEmote 1.3s ease-out forwards}
  .fix{display:flex;flex-direction:column;gap:5px;margin:4px 0}
  .fix input{padding:5px 7px;border-radius:7px;border:1px solid #3a3f58;background:#161b27;color:#e2e8f0;font:inherit}
  .erase-list{margin:4px 0;padding-left:8px;border-left:2px solid #b4545f;max-height:160px;overflow-y:auto;overflow-wrap:anywhere}
  .fix button,.fix-undo{padding:3px 8px;border-radius:7px;border:1px solid #3a3f58;background:#20263a;color:#e2e8f0;font:inherit;cursor:pointer}
  #state-dot,#xp-mini-level{display:none !important}
  .sprite-svg-wrap svg{overflow:visible}
  @keyframes mfEmote{0%{transform:translateY(0) scale(.6)}20%{transform:translateY(-8px) scale(1.1)}100%{transform:translateY(-44px) scale(1);visibility:hidden}}
  #mf-notice{position:absolute;bottom:${Math.round(SPRITE * 1.2)}px;padding:4px 9px;border-radius:9px;background:#161b27;
    border:1px solid #3a3f58;color:#e2e8f0;font:11px system-ui,sans-serif;white-space:nowrap;
    pointer-events:none;display:none;transform:translateX(-50%)}
  .mf-treat{position:absolute;width:14px;height:14px;border-radius:50%;background:#e9a64b;
    border:2px solid #5c3a12;box-sizing:border-box;pointer-events:none}
  .mf-ball{position:absolute;width:20px;height:20px;border-radius:50%;background:#ff6b6b;
    border:2px solid #5a1e0e;box-sizing:border-box;pointer-events:auto;cursor:pointer;overflow:hidden}
  .mf-ball::after{content:"";position:absolute;left:-2px;right:-2px;top:6px;height:4px;background:#fff3c4}
  `;

  // ── Rig ───────────────────────────────────────────────────────────────────
  function refreshRig() {
    const svg = host.querySelector('.sprite-svg-wrap svg');
    if (svg === rigSvg) return;
    rigSvg = svg;
    if (!svg) { rig = null; return; }
    const d = svg.dataset, q = (s) => svg.querySelector(s);
    rig = {
      egg: !!d.egg, ex: +d.ex, ey: +d.ey, er: +d.er, my: d.my === '' || d.my == null ? null : +d.my,
      body: q('.rig-body'), eyes: q('.rig-eyes'), pupils: q('.rig-pupils'), lids: q('.rig-lids'),
      mouth: q('.rig-mouth'), glow: q('.egg-glow'), eggFace: q('.egg-face'),
      cracks: ['.c1', '.c2', '.c3'].map(q),
      pupilList: Array.from(svg.querySelectorAll('.rig-pupils')),
      mouthKind: d.mouth || '',
      parts: Rig ? Rig.bind(svg) : null,
    };
    if (rig.parts && !rig.parts.skins.length && !rig.egg) rig.parts = null;   // older art without a full rig
  }

  // ── Limbs, eyelids and the soul crystal ───────────────────────────────────
  const Rig = window.MindfulRig || null;
  const isThinking = () => typeof isWaitingForResponse !== 'undefined' && isWaitingForResponse;
  const CORE = {
    feverish: '#FF8F78', hurt: '#FF8F78', strained: '#FFC45E', crowded: '#FFC45E', excited: '#FFE07A', proud: '#FFE07A',
    foggy: '#BDA8FF', weary: '#BDA8FF', dreaming: '#BDA8FF', waking: '#BDA8FF', lonely: '#8DB8FF', uneasy: '#8DB8FF',
  };

  // The crystal shows how the computer feels: breathing at rest, shimmering
  // while it thinks, beating while it speaks.
  function stepCore(t) {
    if (!rig || !rig.parts) return;
    const breath = soma ? soma.now.breath : (1 + Math.sin(t / 900)) / 2;
    let light = 0.15 + 0.45 * breath;
    if (isThinking()) light = 0.55 + 0.45 * Math.sin(t / 170);
    else if (engine.state === 'talking') light = 0.25 + 0.75 * Math.exp(-((t % 620) / 620) * 4);
    else if (asleep) light = 0.05 + 0.2 * breath;
    const live = soma && soma.now.live;
    Rig.glow(rig.parts, light, (live && CORE[soma.now.feeling]) || Rig.MINT);
  }

  function limbMood(expr) {
    if (expr === 'neutral' || expr === 'happy') {
      if (jy > 2 || falling || engine.state === 'excited') return 'air';
      if (expr === 'neutral' && isThinking()) return 'think';
    }
    return expr === 'startled' && drag ? 'air' : expr;
  }

  function expression(t) {
    if (asleep) return 'asleep';
    if (t < startledUntil || drag) return 'startled';
    if (t < eatUntil) return 'eating';
    if (t < happyUntil) return 'happy';
    if (needs && LOW[needs.feeling]) return 'sad';
    if (soma && soma.now.live && HURTS.includes(soma.now.feeling)) return 'sad';
    return 'neutral';
  }

  // The machine as a body: soma.js brings the signals, visuals/ decides the look.
  const soma = window.MindfulSoma, visuals = window.MindfulVisuals || {};
  const STILL = { sx: 1, sy: 1, dy: 0, tilt: 0 };
  function safely(what, fn) {      // a fault in a visual must not stop the pet
    try { return fn(); } catch (e) { if (!safely[what]) { safely[what] = true; console.error('[visuals]', what, e); } return null; }
  }
  const somaPose = () => Object.assign({}, STILL, soma && visuals.pose ? safely('pose', () => visuals.pose(soma.now)) : null);
  function stepSoma(t, dt) {
    if (!soma) return;
    soma.sleeping(asleep || (typeof isSleeping !== 'undefined' && isSleeping));
    soma.step(dt, t);
    if (rig && visuals.frame) safely('frame', () => visuals.frame(t, dt, soma.now, { svg: rigSvg, body: rig.body, egg: !!rig.egg }));
  }
  function startSoma() {
    if (!soma) return;
    if (visuals.init) safely('init', () => visuals.init({ host, layer }));
    soma.on('flinch', (m) => { startledUntil = now() + 900 + 1200 * m.strength; emote('!'); wobble(8); });
    soma.on('relief', () => { happyUntil = now() + 4000; hop(6); });
    soma.on('company', () => { happyUntil = now() + 3000; });
    ['limb', 'stranger', 'surprise'].forEach((k) => soma.on(k, () => emote('?')));
    soma.on('memory', () => emote('✦'));
    soma.start();
  }
  const HURTS = ['feverish', 'hurt', 'lonely', 'weary', 'foggy', 'uneasy'];

  function applyRig(t, dt) {
    if (!rig) return;
    const expr = expression(t);

    // body: wobble, hop, landing squash
    const w = (t - wobbleAt) / 1000;
    const tilt = w < 1.2 ? Math.sin(w * 16) * wobbleAmp * (1 - w / 1.2) : 0;
    if (jy > 0 || jvy > 0) { jy += jvy * dt * 60; jvy -= 0.55 * dt * 60; if (jy <= 0) { jy = 0; jvy = 0; squashAt = t; } }
    const sq = (t - squashAt) / 260;
    const squash = sq < 1 ? Math.sin(sq * Math.PI) * 0.12 : 0;
    const pose = somaPose();
    rig.body.setAttribute('transform',
      `translate(0 ${(pose.dy - jy).toFixed(1)}) rotate(${(tilt + pose.tilt).toFixed(2)} 60 112) translate(60 112) scale(${((1 + squash) * pose.sx).toFixed(4)} ${((1 - squash) * pose.sy).toFixed(4)}) translate(-60 -112)`);

    stepCore(t);

    if (rig.egg) {
      const warmth = needs ? needs.affection / 100 : 0.4;
      if (rig.glow) rig.glow.style.opacity = (0.12 + 0.78 * warmth + Math.sin(t / 700) * 0.06).toFixed(2);
      if (rig.eggFace) rig.eggFace.style.display = expr === 'happy' ? '' : 'none';
      const f = growth ? growth.stage_fraction || 0 : 0;
      [0.33, 0.6, 0.85].forEach((th, i) => { if (rig.cracks[i]) rig.cracks[i].style.display = f >= th ? '' : 'none'; });
      return;
    }

    // gaze
    const mood = limbMood(expr), reach = rig.er * (rig.parts ? 0.32 : 0.4);
    const look = mood === 'think' ? { x: 0.55, y: -0.8 } : gaze;       // eyes drift up while it thinks
    rig.pupilList.forEach((el) => el.setAttribute('transform', `translate(${(look.x * reach).toFixed(2)} ${(look.y * reach).toFixed(2)})`));

    // eyes: blink / widen, or swap to lid arcs
    if (t > nextBlink) { blinkUntil = t + 120; nextBlink = t + 1600 + Math.random() * 3800; }
    const lidded = expr === 'happy' || expr === 'asleep';
    rig.eyes.style.display = lidded ? 'none' : '';
    rig.lids.style.display = lidded ? '' : 'none';
    if (lidded) {
      const e = rig.er, y = rig.ey;
      rig.lids.setAttribute('d', [-1, 1].map((s) => {
        const x = 60 + s * rig.ex - e;
        return expr === 'happy' ? `M${x} ${y + 2} q${e} ${-e * 1.3} ${2 * e} 0` : `M${x} ${y} q${e} ${e * 0.75} ${2 * e} 0`;
      }).join(' '));
    } else {
      // Art with eyelids blinks with them; older art squashes the whole eye.
      const wide = expr === 'startled' ? (rig.parts ? 1.09 : 1.18) : 1;
      const sy = rig.parts ? 1 : t < blinkUntil ? 0.1 : (expr === 'sad' ? 0.82 : 1);
      rig.eyes.setAttribute('transform', `translate(60 ${rig.ey}) scale(${wide} ${wide * sy}) translate(-60 ${-rig.ey})`);
    }

    if (rig.parts) Rig.apply(rig.parts, Rig.gesture(mood, t, !!(soma && soma.now.quiet), rig.parts.species), dt, t < blinkUntil ? 1 : 0);

    // mouth
    if (rig.mouth && Rig) {
      rig.mouth.setAttribute('d', Rig.mouthPath(rig.mouthKind, mood === 'think' ? 'think' : expr, rig.my, t));
    } else if (rig.mouth) {
      const y = rig.my;
      const o = `M56 ${y} a4 4 0 1 0 8 0 a4 4 0 1 0 -8 0`;
      const shapes = {
        neutral: `M55 ${y - 1} q5 4 10 0`,
        happy: `M52 ${y - 2} q8 9 16 0`,
        sad: `M54 ${y + 2} q6 -5 12 0`,
        startled: o,
        eating: Math.floor(t / 160) % 2 ? o : `M55 ${y} h10`,
        asleep: `M57 ${y} h6`,
      };
      rig.mouth.setAttribute('d', shapes[expr]);
    }
  }

  // ── Little effects ────────────────────────────────────────────────────────
  function emote(glyph) {
    visualUntil = Math.max(visualUntil, now() + 1350);
    const el = document.createElement('span');
    el.className = 'mf-emote';
    el.textContent = glyph;
    el.style.color = EMOTE_COLOR[glyph] || '#fff';
    el.style.left = (engine.x + SPRITE / 2 - 8 + (Math.random() * 30 - 15)) + 'px';
    layer.appendChild(el);
    setTimeout(() => el.remove(), 1350);
  }

  let noticeTimer = null;
  function notice(text, ms) {
    visualUntil = Math.max(visualUntil, now() + (ms || 3500));
    noticeEl.textContent = text;
    noticeEl.style.left = clamp(engine.x + SPRITE / 2, 70, window.innerWidth - 70) + 'px';
    noticeEl.style.display = 'block';
    clearTimeout(noticeTimer);
    noticeTimer = setTimeout(() => { noticeEl.style.display = 'none'; }, ms || 3500);
  }

  function hop(power) { if (jy === 0) jvy = power || 4.5; }
  function wobble(amp) { wobbleAt = now(); wobbleAmp = amp || 7; }
  function hatched() { return !!(rig && !rig.egg); }

  // ── Needs + care bar ──────────────────────────────────────────────────────
  function renderBar() {
    if (!needs) return;
    const meter = (label, v) =>
      `<div class="cb-m"><span class="cb-l">${label}</span><span class="cb-t"><i class="${v < 25 ? 'low' : ''}" style="width:${v}%"></i></span></div>`;
    const w = needs.wish;
    const wish = w.done ? `<div class="cb-wish done">wish granted today</div>`
      : `<div class="cb-wish">wish: ${w.text} (${w.progress}/${w.target})</div>`;
    if (needs.is_egg) {
      bar.innerHTML = meter('warmth', needs.affection) + `<div class="cb-wish">stroke the egg to keep it warm</div>` + wish;
      return;
    }
    bar.innerHTML = meter('food', needs.fullness) + meter('love', needs.affection) + meter('fun', needs.fun) +
      `<div class="cb-btns"><button data-act="feed">treat ×${needs.treats}</button><button data-act="play">play</button></div>` + wish;
  }

  function takeNeeds(n) {
    needs = n;
    renderBar();
    (n.events || []).forEach((ev) => {
      if (ev.kind === 'streak' && ev.streak > 1) notice(`Day ${ev.streak} together · +${ev.xp} xp`, 5000);
      if (ev.kind === 'wish_done') { notice(`Wish granted · +${ev.xp} xp`, 5000); happyUntil = now() + 2500; hop(6); emote('✦'); }
    });
  }

  function pollNeeds() { fetch('/api/needs').then((r) => r.json()).then(takeNeeds).catch(() => {}); }
  function pollGrowth() { fetch('/api/growth').then((r) => r.json()).then((g) => { growth = g; }).catch(() => {}); }
  function care(action) { return post('/api/care', { action }).then((n) => { takeNeeds(n); return n; }).catch(() => null); }

  // ── Touch ─────────────────────────────────────────────────────────────────
  function onPet() {
    const t = now();
    happyUntil = t + 1300;
    emote('♥');
    if (!hatched()) wobble(5);
    if (asleep) return;
    if (t - lastPetPost > 1500) { lastPetPost = t; care('pet'); }
  }

  function canRoam() {
    return inApp() && !!(sense && sense.window && win) && window.innerWidth <= 320 &&
      !(typeof chatPanelOpen !== 'undefined' && chatPanelOpen) &&
      !(typeof isSleeping !== 'undefined' && isSleeping);
  }

  function postMove() {
    if (movePending || !win) return;
    movePending = true;
    post('/api/window/move', { x: Math.round(win.x), y: Math.round(win.y) })
      .catch(() => {}).then(() => { movePending = false; });
  }

  function bindTouch() {
    // The pet and its care bar are separate islands on the desktop. Keep the
    // bar up for a moment, so the cursor can cross the gap between them.
    let leaving = null;
    host.addEventListener('pointerenter', () => { hostNear = true; clearTimeout(leaving); host.classList.add('near'); wakeSense(); });
    host.addEventListener('pointerleave', () => { clearTimeout(leaving); leaving = setTimeout(() => { hostNear = false; host.classList.remove('near'); }, 900); });
    host.addEventListener('pointerdown', (e) => {
      wakeSense();
      if (e.button !== 0 || e.target.closest('#care-bar')) return;
      drag = null;
      if (canRoam()) {
        host._down = { sx: e.screenX, sy: e.screenY, wx: win.x, wy: win.y, id: e.pointerId };
        try { host.setPointerCapture(e.pointerId); } catch (_) {}
      }
    });
    host.addEventListener('pointermove', (e) => {
      const d = host._down;
      if (d && (e.buttons & 1)) {
        const dx = e.screenX - d.sx, dy = e.screenY - d.sy;
        if (!drag && Math.hypot(dx, dy) > 8) { drag = d; roamTarget = null; falling = false; engine.setRoamWalking(false); emote('!'); }
        if (drag) {
          win.x = clamp(d.wx + dx, sense.work_area.left, sense.work_area.right - win.w);
          win.y = clamp(d.wy + dy, sense.work_area.top, floorY);
          postMove();
        }
        return;
      }
      if (e.target.closest('#care-bar')) return;
      strokeDist += Math.hypot(e.movementX || 0, e.movementY || 0);
      if (strokeDist > 170) { strokeDist = 0; onPet(); }
    });
    const up = () => {
      host._down = null;
      if (drag) {
        drag = null;
        suppressClickUntil = now() + 300;
        falling = true; fallVy = 0; fallFrom = win.y;
      }
    };
    host.addEventListener('pointerup', up);
    host.addEventListener('pointercancel', up);
    host.addEventListener('dblclick', (e) => {
      if (e.target.closest('#care-bar')) return;
      startledUntil = now() + 800; hop(6); emote('!');
      if (asleep) asleep = false;
    });
    host.addEventListener('contextmenu', (e) => {
      e.preventDefault();
      barPinned = !barPinned;
      bar.classList.toggle('pinned', barPinned);
    });
    bar.addEventListener('click', (e) => {
      e.stopPropagation();
      const b = e.target.closest('button');
      if (!b) return;
      if (b.dataset.act === 'feed') feed();
      if (b.dataset.act === 'play') play();
    });
    bar.addEventListener('dblclick', (e) => e.stopPropagation());
    document.addEventListener('mousemove', (e) => { localMouse = { x: e.clientX, y: e.clientY, at: now() }; });
  }

  // ── Treats ────────────────────────────────────────────────────────────────
  function feed() {
    if (treat || ball) return;
    care('feed').then((n) => {
      if (!n) return;
      if (!n.ok) {
        const m = n.next_treat_s != null ? ` · next in ${Math.ceil(n.next_treat_s / 60)} min` : '';
        notice('No treats left' + m);
        return;
      }
      const el = document.createElement('div');
      el.className = 'mf-treat';
      layer.appendChild(el);
      const side = Math.random() < 0.5 ? -1 : 1;
      const x = clamp(engine.x + SPRITE / 2 + side * (40 + Math.random() * 30) * K, 8, window.innerWidth - 22);
      treat = { el, x, y: 150, vy: 0, landed: false };
    });
  }

  function stepTreat(t, dt) {
    if (!treat) return;
    if (!treat.landed) {
      treat.vy += 900 * dt; treat.y -= treat.vy * dt;
      if (treat.y <= 0) { treat.y = 0; treat.landed = true; engine.walkTo(treat.x - SPRITE / 2 + (engine.x + SPRITE / 2 < treat.x ? -14 : 14)); }
    } else if (!treat.eating && Math.abs(engine.x + SPRITE / 2 - treat.x) < 34 * K) {
      treat.eating = true; eatUntil = t + 1300;
      setTimeout(() => {
        if (treat) { treat.el.remove(); treat = null; }
        happyUntil = now() + 1800; emote('✦'); hop(4);
      }, 1300);
    }
    treat.el.style.left = (treat.x - 7) + 'px';
    treat.el.style.bottom = treat.y + 'px';
  }

  // ── Ball game ─────────────────────────────────────────────────────────────
  function play() {
    if (ball || treat || asleep) return;
    const el = document.createElement('div');
    el.className = 'mf-ball';
    layer.appendChild(el);
    if (typeof registerInteractive === 'function') registerInteractive(el);
    ball = { el, x: engine.x + SPRITE / 2, y: 60, vx: (Math.random() < 0.5 ? -1 : 1) * 150, vy: 250, hits: 0, until: now() + 15000, lastChase: 0 };
    el.addEventListener('click', (e) => {
      e.stopPropagation();
      ball.vy = 330; ball.vx = (Math.random() * 2 - 1) * 220; ball.hits++;
    });
    happyUntil = now() + 1200; emote('♪');
  }

  function stepBall(t, dt) {
    if (!ball) return;
    const maxX = window.innerWidth - 12;
    ball.vy -= 900 * dt; ball.x += ball.vx * dt; ball.y += ball.vy * dt;
    if (ball.y < 0) { ball.y = 0; ball.vy = Math.abs(ball.vy) > 60 ? -ball.vy * 0.62 : 0; ball.vx *= 0.9; }
    if (ball.x < 12) { ball.x = 12; ball.vx = Math.abs(ball.vx); }
    if (ball.x > maxX) { ball.x = maxX; ball.vx = -Math.abs(ball.vx); }
    const pet = engine.x + SPRITE / 2;
    if (t - ball.lastChase > 350) {
      ball.lastChase = t;
      engine.speed = engine.personality.dashSpeed || engine.personality.walkSpeed * 2 || 90;
      engine.walkTo(ball.x - SPRITE / 2);
    }
    if (Math.abs(pet - ball.x) < 30 * K && ball.y < 24 * K && ball.vy <= 0) {
      ball.vx = (ball.x >= pet ? 1 : -1) * (130 + Math.random() * 110);
      if (ball.x > maxX - 30 || ball.x < 42) ball.vx = -ball.vx;
      ball.vy = 260 + Math.random() * 90; ball.hits++;
      hop(3.5); if (Math.random() < 0.4) emote('♪');
    }
    ball.el.style.left = (ball.x - 10) + 'px';
    ball.el.style.bottom = ball.y + 'px';
    if (t > ball.until) {
      ball.el.remove(); ball = null;
      engine.speed = engine.personality.walkSpeed;
      happyUntil = t + 2200; emote('♥');
      care('play');
    }
  }

  // ── Window shape ──────────────────────────────────────────────────────────
  // The desktop window cannot be transparent, so instead it is CUT to the
  // pet's outline. For every update we draw the pet's outline shapes, exactly
  // as they are posed right now, plus any open bubble / bar / panel with its
  // rounded corners, onto a hidden canvas. The covered pixels, as row spans, go
  // to /api/window/shape. The cut runs through the pet's own dark outline, so
  // there is no margin around it for the page background to show through.
  const inApp = () => !!window.pywebview;
  const PAGE_BG = '#161b27';
  const CUT_UI = ['#speech-bubble.visible', '#care-bar', '#mf-notice', '#chat-panel', '.side-panel', '#growth-toast',
    '.soma-solid', '#monologue-panel', '#xp-mini', '.modal-overlay', '.mf-emote', '.mf-treat', '.mf-ball'];
  const LEAD_MS = 40;      // roughly how long a new shape takes to reach the screen
  const cut = document.createElement('canvas');
  let cutCtx = null, sil = [], silSvg = null, headAt = null, headV = { x: 0, y: 0 };
  let shapeBusy = false, lastShape = '', lastShapeAt = 0;

  function shapePath(el) {
    const n = (a) => +el.getAttribute(a) || 0;
    if (el.tagName === 'path') return new Path2D(el.getAttribute('d'));
    const p = new Path2D();
    if (el.tagName === 'rect') p.roundRect(n('x'), n('y'), n('width'), n('height'), n('rx'));
    else p.ellipse(n('cx'), n('cy'), n('rx') || n('r'), n('ry') || n('r'), 0, 0, Math.PI * 2);
    return p;
  }

  // The shapes that make up the outline: marked data-sil in avatars.js. Older
  // art has no marks, so there every body shape counts.
  function silhouette() {
    if (silSvg === rigSvg) return sil;
    silSvg = rigSvg; headAt = null;
    let els = Array.from(rigSvg.querySelectorAll('[data-sil]'));
    if (!els.length) {
      els = Array.from(rigSvg.querySelectorAll('path,ellipse,circle,rect'))
        .filter((el) => !el.closest('clipPath,defs,.rig-face,.egg-face,.crack'));
    }
    sil = els.map((el) => ({
      el, path: shapePath(el), width: el.getAttribute('stroke') ? +el.getAttribute('stroke-width') || 1 : 0,
      bounds: localPaintBounds(el),
      open: el.dataset.sil === 'line' || (el.dataset.sil == null && el.getAttribute('fill') === 'none'),
    }));
    return sil;
  }

  // Follow the head, so a hop can be cut a moment ahead of where it is.
  function trackHead(t) {
    const m = rig && rig.body && rig.body.getScreenCTM();
    if (!m) return;
    const p = { x: m.a * 60 + m.c * 45 + m.e, y: m.b * 60 + m.d * 45 + m.f, t };
    if (headAt && t > headAt.t) {
      const dt = t - headAt.t;
      headV = { x: (p.x - headAt.x) / dt, y: (p.y - headAt.y) / dt };
    } else headV = { x: 0, y: 0 };
    headAt = p;
  }

  // Only an optimization hint. Unknown geometry falls back to the full canvas.
  // Cache local bounds alongside the same immutable Path2D, never independently
  // from that path. Canvas stroke and sweep are added after the live transform.
  function localPaintBounds(el) {
    try {
      // Match shapePath's attribute parser, not computed CSS geometry. A
      // rectangle/ellipse drawn from attributes cannot use a smaller CSS box.
      const n = (a) => +el.getAttribute(a) || 0;
      let box;
      if (el.tagName === 'rect') {
        const x = n('x'), y = n('y'), w = n('width'), h = n('height');
        if (w < 0 || h < 0) return null;
        box = [x, y, x + w, y + h];
      } else if (['ellipse', 'circle'].includes(el.tagName)) {
        const x = n('cx'), y = n('cy'), rx = n('rx') || n('r'), ry = n('ry') || n('r');
        if (rx < 0 || ry < 0) return null;
        box = [x - rx, y - ry, x + rx, y + ry];
      } else if (el.tagName === 'path') {
        // getBBox describes CSS geometry, while Path2D uses the d attribute.
        // Ask the browser to serialize that attribute as CSS d; if it differs
        // from the live computed d, or cannot be represented, never crop.
        const d = el.getAttribute('d');
        if (!d || !/^[\s\dEeMmZzLlHhVvCcSsQqTtAa+.,-]+$/.test(d)) return null;
        const style = document.createElementNS('http://www.w3.org/2000/svg', 'path').style;
        style.setProperty('d', 'path("' + d + '")');
        const expected = style.getPropertyValue('d'), cs = getComputedStyle(el);
        if (!expected || expected === 'none' || cs.d !== expected || cs.display === 'none') return null;
        const r = el.getBBox();
        if (r.width < 0 || r.height < 0) return null;
        box = [r.x, r.y, r.x + r.width, r.y + r.height];
      } else return null;
      return box.every(Number.isFinite) && box[0] <= box[2] && box[1] <= box[3]
        && (box[0] !== box[2] || box[1] !== box[3]) ? box : null;
    } catch (_) { return null; }
  }

  function newPaintBounds() {
    return { valid: true, x0: Infinity, y0: Infinity, x1: -Infinity, y1: -Infinity };
  }

  function extendPaintBounds(b, box, m, k, dx = 0, dy = 0, stroke = 0) {
    if (!b || !b.valid) return;
    if (!box || ![...box, m.a, m.b, m.c, m.d, m.e, m.f, k, dx, dy, stroke].every(Number.isFinite)
        || k <= 0 || stroke < 0 || box[0] > box[2] || box[1] > box[3]) {
      b.valid = false; return;
    }
    const half = stroke / 2;
    const ax0 = m.a * (box[0] - half), ax1 = m.a * (box[2] + half);
    const cy0 = m.c * (box[1] - half), cy1 = m.c * (box[3] + half);
    const bx0 = m.b * (box[0] - half), bx1 = m.b * (box[2] + half);
    const dy0 = m.d * (box[1] - half), dy1 = m.d * (box[3] + half);
    const x0 = (Math.min(ax0, ax1) + Math.min(cy0, cy1) + m.e + Math.min(0, dx)) * k;
    const x1 = (Math.max(ax0, ax1) + Math.max(cy0, cy1) + m.e + Math.max(0, dx)) * k;
    const y0 = (Math.min(bx0, bx1) + Math.min(dy0, dy1) + m.f + Math.min(0, dy)) * k;
    const y1 = (Math.max(bx0, bx1) + Math.max(dy0, dy1) + m.f + Math.max(0, dy)) * k;
    if (![x0, y0, x1, y1].every(Number.isFinite)) { b.valid = false; return; }
    b.x0 = Math.min(b.x0, x0); b.y0 = Math.min(b.y0, y0);
    b.x1 = Math.max(b.x1, x1); b.y1 = Math.max(b.y1, y1);
  }

  function paintPet(ctx, k, bounds) {
    const dx = clamp(headV.x * LEAD_MS, -14, 14), dy = clamp(headV.y * LEAD_MS, -14, 14);
    const steps = Math.hypot(dx, dy) < 1 ? 0 : Math.ceil(Math.hypot(dx, dy) / 3);
    silhouette().forEach((s) => {
      const m = s.el.getScreenCTM();
      if (!m) return;
      extendPaintBounds(bounds, s.bounds, m, k, steps ? dx : 0, steps ? dy : 0, s.width);
      ctx.lineWidth = s.width;
      for (let i = 0; i <= steps; i++) {
        const f = steps ? i / steps : 0;
        ctx.setTransform(m.a * k, m.b * k, m.c * k, m.d * k, (m.e + dx * f) * k, (m.f + dy * f) * k);
        if (!s.open) ctx.fill(s.path);
        if (s.width) ctx.stroke(s.path);
      }
    });
  }

  function corners(el, q) {
    const cs = getComputedStyle(el);
    const px = (v, whole) => (v.endsWith('%') ? parseFloat(v) / 100 * whole : parseFloat(v)) || 0;
    return ['TopLeft', 'TopRight', 'BottomRight', 'BottomLeft'].map((c) => {
      const r = cs[`border${c}Radius`].split(' ');
      return { x: px(r[0], q.width), y: px(r[1] || r[0], q.height) };
    });
  }

  function paintUi(ctx, k, bounds) {
    ctx.setTransform(k, 0, 0, k, 0, 0);
    const identity = {a:1, b:0, c:0, d:1, e:0, f:0};
    CUT_UI.forEach((sel) => document.querySelectorAll(sel).forEach((el) => {
      const q = shown(el); if (!q) return;
      extendPaintBounds(bounds, [q.left, q.top, q.left + q.width, q.top + q.height], identity, k);
      ctx.beginPath();
      ctx.roundRect(q.left, q.top, q.width, q.height, corners(el, q));
      ctx.fill();
      if (el.id === 'speech-bubble') {        // its little tail
        const cx = (q.left + q.right) / 2;
        extendPaintBounds(bounds, [cx - 10, q.bottom - 1, cx + 10, q.bottom + 9], identity, k);
        ctx.beginPath(); ctx.moveTo(cx - 10, q.bottom - 1); ctx.lineTo(cx, q.bottom + 9); ctx.lineTo(cx + 10, q.bottom - 1); ctx.fill();
      }
    }));
  }

  // These arrays contain only integer pixel coordinates. Exact numeric
  // equality is equivalent to the old comma/semicolon serialized keys.
  function sameNumbers(a, b) {
    if (!a || !b || a.length !== b.length) return false;
    for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return false;
    return true;
  }

  function sameShape(previous, w, h, rects) {
    if (!previous || previous.w !== w || previous.h !== h || previous.rects.length !== rects.length) return false;
    for (let i = 0; i < rects.length; i++) if (!sameNumbers(previous.rects[i], rects[i])) return false;
    return true;
  }

  // Covered pixels (alpha of at least half) as [left, top, right, bottom];
  // identical rows are merged into one band.
  function coveredRects(pixels, w, h) {
    const out = [];
    let band = [], bandRow = null;
    for (let y = 0; y < h; y++) {
      const row = [], o = y * w;
      let x = 0;
      while (x < w) {
        while (x < w && !(pixels[o + x] >>> 31)) x++;
        if (x >= w) break;
        const from = x;
        while (x < w && pixels[o + x] >>> 31) x++;
        row.push(from, x);
      }
      if (sameNumbers(row, bandRow)) { band.forEach((r) => { r[3] = y + 1; }); continue; }
      band = []; bandRow = row;
      for (let i = 0; i < row.length; i += 2) { const r = [row[i], y, row[i + 1], y + 1]; band.push(r); out.push(r); }
    }
    return out;
  }

  function readShapeRects(ctx, w, h, bounds) {
    const full = () => coveredRects(new Uint32Array(ctx.getImageData(0, 0, w, h).data.buffer), w, h);
    if (!bounds || !bounds.valid || ![bounds.x0, bounds.y0, bounds.x1, bounds.y1].every(Number.isFinite)) return full();
    // Round outwards and allow extra pixels for anti-aliasing. Do not change
    // the painted image or alpha threshold; these are readback bounds only.
    const x = Math.max(0, Math.floor(bounds.x0 - 3)), y = Math.max(0, Math.floor(bounds.y0 - 3));
    const right = Math.min(w, Math.ceil(bounds.x1 + 3)), bottom = Math.min(h, Math.ceil(bounds.y1 + 3));
    const rw = right - x, rh = bottom - y;
    if (rw <= 0 || rh <= 0 || rw * rh >= w * h * 0.8) return full();
    let rects;
    try {
      rects = coveredRects(new Uint32Array(ctx.getImageData(x, y, rw, rh).data.buffer), rw, rh);
    } catch (_) { return full(); }
    if (!rects.length) return full(); // an unexpectedly empty crop must not hide a nonempty mask
    return rects.map(([l,t,r,b]) => [l + x, t + y, r + x, b + y]);
  }

  function shown(el) {
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return null;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || +cs.opacity < 0.05) return null;
    if (r.right < 0 || r.bottom < 0 || r.left > window.innerWidth || r.top > window.innerHeight) return null;
    return r;
  }

  function reportShape(t) {
    if (!inApp() || !rigSvg) return;
    trackHead(t);
    const big = window.innerWidth * window.innerHeight > 130000;      // chat is open
    const lively = Math.hypot(headV.x, headV.y) * LEAD_MS >= 1 || expression(t) !== 'neutral';
    if (shapeBusy || t - lastShapeAt < (big ? 90 : lively ? 20 : 45)) return;
    lastShapeAt = t;

    // Work in real screen pixels, so the edge is as fine as the display allows.
    const k = big ? 1 : window.devicePixelRatio || 1;
    const w = Math.round(window.innerWidth * k), h = Math.round(window.innerHeight * k);
    if (!w || !h) return;
    if (cut.width !== w || cut.height !== h || !cutCtx) {
      cut.width = w; cut.height = h;
      cutCtx = cut.getContext('2d', { willReadFrequently: true });
    }
    cutCtx.setTransform(1, 0, 0, 1, 0, 0);
    cutCtx.clearRect(0, 0, w, h);
    cutCtx.lineJoin = cutCtx.lineCap = 'round';
    const bounds = newPaintBounds();
    paintPet(cutCtx, k, bounds);
    paintUi(cutCtx, k, bounds);
    const rects = readShapeRects(cutCtx, w, h, bounds);
    if (!rects.length) return;       // an empty list would bring the full rectangle back
    if (sameShape(lastShape, w, h, rects)) return;
    lastShape = { w, h, rects }; shapeBusy = true;
    post('/api/window/shape', { rects, inner_w: w, inner_h: h })
      .then((r) => r.ok, () => false)
      .then((ok) => { shapeBusy = false; if (!ok) { lastShape = ''; lastShapeAt = now() + 500; } });   // try again shortly
  }

  // ── Senses, roaming, falling, napping ─────────────────────────────────────
  // Dialogs (naming, hatching, sleep, feeding) need more room than the
  // pet-sized window has: grow the window while one is up, shrink it after.
  let grewForOverlay = false, lastResizeAt = 0;
  function fitOverlays() {
    if (!inApp() || typeof resizeOsWindow !== 'function') return;
    const up = ['#name-overlay', '#hatch-overlay', '#sleep-overlay', '#feed-overlay']
      .some((sel) => { const el = document.querySelector(sel); return el && shown(el); });
    const t = now();
    if (t - lastResizeAt < 1200) return;
    if (up && window.innerWidth <= 320) { grewForOverlay = true; lastResizeAt = t; resizeOsWindow('expanded'); }
    else if (!up && grewForOverlay) {
      grewForOverlay = false;
      if (!(typeof chatPanelOpen !== 'undefined' && chatPanelOpen)) { lastResizeAt = t; resizeOsWindow('pet'); }
    }
  }

  function pollSense() {
    if (sensePending) return;
    sensePending = true;
    const epoch = senseEpoch;
    return Promise.resolve().then(() => { fitOverlays(); return fetch('/api/pet/sense'); }).then((r) => r.json()).then((s) => {
      if (epoch !== senseEpoch) return; // geometry from before a resize or visibility transition is stale
      sense = s;
      if (s.shaped === false) lastShape = '';      // the window was made anew: send the outline again, also when the pet sits still
      if (s.window) {
        floorY = s.home.y;
        if (!win || (!drag && !falling && roamTarget == null)) win = { x: s.window.x, y: s.window.y, w: s.home.w, h: s.home.h };
      } else { win = null; }
      if (lastSwitches != null && s.switches !== lastSwitches && !asleep && hatched() &&
          now() - lastSwitchEmote > 60000 && Math.random() < 0.5) { lastSwitchEmote = now(); emote('?'); }
      lastSwitches = s.switches;
      const pageSleeping = typeof isSleeping !== 'undefined' && isSleeping;
      if (s.away && !asleep && !pageSleeping && !ball && !treat) {
        asleep = true; roamTarget = null; engine.setRoamWalking(false);
        engine.setState(window.MINDFUL_SPRITE_STATES.SLEEPING);
      } else if (!s.away && asleep) {
        asleep = false;
        if (!pageSleeping) engine.setState(window.MINDFUL_SPRITE_STATES.IDLE);
        happyUntil = now() + 2500; hop(5); emote('!');
      }
    }).catch(() => {}).finally(() => {
      sensePending = false;
      const delay = senseAgain ? 0 : senseDelay();
      senseAgain = false;
      scheduleSense(delay);
    });
  }

  function stepGaze(dt) {
    let tx = 0, ty = 0;
    const cx = engine.x + SPRITE / 2, cy = window.innerHeight - 12 - SPRITE * 0.55;
    let dx = null, dy = null;
    if (localMouse && now() - localMouse.at < 1500) { dx = localMouse.x - cx; dy = localMouse.y - cy; }
    else if (sense && sense.cursor && win) { dx = sense.cursor.x - (win.x + cx); dy = sense.cursor.y - (win.y + cy); }
    if (dx != null) {
      const d = Math.hypot(dx, dy) || 1, k = d / (d + 60);
      tx = dx / d * k * (engine.facing === 'left' ? -1 : 1); ty = dy / d * k;
    }
    const a = Math.min(1, dt * 9);
    gaze.x += (tx - gaze.x) * a; gaze.y += (ty - gaze.y) * a;
  }

  function stepRoam(t, dt) {
    const roam = canRoam();
    engine.autoWander = !roam && !ball && !treat;
    if (!roam) { if (engine.roamWalking) engine.setRoamWalking(false); roamTarget = null; return; }

    if (falling) {
      fallVy += 2600 * dt; win.y += fallVy * dt;
      if (win.y >= floorY) {
        win.y = floorY; falling = false; squashAt = t;
        const drop = floorY - fallFrom;
        if (drop > 250) { startledUntil = t + 1200; emote('@'); wobble(9); } else if (drop > 30) wobble(4);
      }
      postMove();
      return;
    }
    if (drag) return;

    const centre = (window.innerWidth - SPRITE) / 2;
    const busy = ball || treat || asleep || t < eatUntil;
    if (!busy && engine.state === 'idle' && Math.abs(engine.x - centre) > 3 && roamTarget == null) engine.walkTo(centre);

    if (roamTarget != null) {
      const dx = roamTarget - win.x, step = (engine.personality.walkSpeed || 0) * dt;
      if (Math.abs(dx) <= step || busy) { roamTarget = null; engine.setRoamWalking(false); postMove(); }
      else { win.x += Math.sign(dx) * step; engine.setRoamWalking(true, dx < 0 ? 'left' : 'right'); postMove(); }
      return;
    }
    if (busy || t < nextRoamAt || !engine.personality.walkSpeed || host.matches(':hover') || barPinned) return;
    const p = engine.personality;
    nextRoamAt = t + (p.idleMin + Math.random() * (p.idleMax - p.idleMin)) * 1000 + 2500;
    if (Math.random() < 0.25 || Math.abs(engine.x - centre) > 3) return;
    const wa = sense.work_area, lonely = needs && needs.feeling === 'lonely';
    let target;
    if (sense.cursor && Math.random() < (lonely ? 0.75 : 0.35)) {
      target = sense.cursor.x - win.w / 2 + (Math.random() * 260 - 130);   // come and see what you're doing
    } else {
      target = win.x + (Math.random() * 2 - 1) * 420;
    }
    target = clamp(target, wa.left, wa.right - win.w);
    if (Math.abs(target - win.x) > 24) roamTarget = target;
  }

  function stepMood(t) {
    if (asleep) { if (t - lastZ > 2400) { lastZ = t; emote('z'); } return; }
    if (needs && LOW[needs.feeling] && t - lastNag > 55000 && !ball && !treat) {
      lastNag = t; notice(LOW[needs.feeling], 3000); wobble(4);
    }
  }

  function frame(t) {
    requestAnimationFrame(frame);
    if (document.hidden) { last = t; return; }
    // Small jitter margin handles 60 Hz frame timestamps without dropping
    // to 20 Hz. Active updates still use every native refresh.
    if (!activeBody(t) && t - last < 31.5) return;
    const dt = clamp((t - last) / 1000, 0, 0.1); last = t;
    refreshRig();
    stepGaze(dt); stepRoam(t, dt); stepTreat(t, dt); stepBall(t, dt); stepMood(t);
    stepSoma(t, dt);
    applyRig(t, dt);
    reportShape(t);
  }

  // ── "What I know about you" block in the growth panel ─────────────────────
  function renderKnow() {
    let box = $('body-know');
    if (!box) {
      box = document.createElement('div'); box.id = 'body-know';
      const anchor = $('growth-summary');
      if (!anchor) return;
      anchor.insertAdjacentElement('afterend', box);
    }
    const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
    Promise.all(['/api/routines', '/api/needs', '/api/soma/story', '/api/soma', '/api/memory/corrections'].map((u) => fetch(u).then((r) => r.json()))).then(([r, n, story, me, fixes]) => {
      const line = (s) => `<div class="log-line">${s}</div>`;
      const w = n.wish;
      let h = `<div class="sub-h">Together</div>` +
        line(`Day streak: ${n.streak} (best ${n.best_streak}) · bond ${n.bond}`) +
        line(w.done ? `Today's wish: granted` : `Today's wish: it ${w.text} — ${w.progress}/${w.target} (+${w.reward_xp} xp)`) +
        line(`Care xp still available today: ${n.care_xp_left}`);
      h += `<div class="sub-h">What it has noticed about you</div>`;
      h += r.facts.length ? r.facts.map(line).join('')
        : line(`Still learning your routine (${r.hours_observed} h watched so far).`);
      if (r.top_apps.length) h += line(r.top_apps.map((a) => `${a.app} ${a.hours} h`).join(' · '));
      h += `<div class="sub-h">Correct its memory</div>` +
        `<form id="fix-form" class="fix"><input name="wrong" maxlength="300" required placeholder="Wrong: my cat is called Max">` +
        `<input name="right" maxlength="160" placeholder="Right (leave empty to forget it)"><button>Correct</button></form>` +
        `<div id="fix-status" class="log-line" role="status"></div>` +
        (fixes.erasing === 'open' ? line('Something is still being erased. Until that is done it stays hidden, and nothing new is learned from memories.') : '') +
        (fixes.erasing === 'unavailable' ? line('It can\'t read its notes about what is being erased, so it uses no memories now. They are not gone.') : '') +
        (fixes.restored ? line(`${fixes.restored} erased ${fixes.restored === 1 ? 'memory is' : 'memories are'} back, probably from a backup. Not used until you decide. ` +
          `<button class="fix-undo" data-restored>look…</button>`) : '') +
        fixes.corrections.map((c) => `<div class="log-line">${c.wrong ? esc(c.wrong) + ' → ' : ''}${c.right ? esc(c.right) : 'forgotten'} ` +
          `<button class="fix-undo" data-undo="${c.id}">${c.wrong ? 'undo' : 'remove'}</button>` +
          (c.wrong ? ` <button class="fix-undo" data-erase="${c.id}">erase for good…</button>` : '') + `</div>`).join('');
      const g = r.gpu;
      h += `<div class="sub-h">GPU manners</div>` +
        line(g.busy ? `Staying off the GPU (${g.reason}).` : g.thinking ? `Thinking right now.` : `GPU is free; nothing loaded unless it is thinking.`) +
        line(`Thoughts put off so far: ${g.deferred} · on CPU: ${g.cpu_calls} · on GPU: ${g.gpu_calls}`) +
        Object.entries(g.usage || {}).slice(0, 5).map(([what, u]) =>
          line(`${esc(what.replace(/_/g, ' '))}: ${u.calls}× · ${u.seconds} s · largest prompt ${u.largest_prompt} of ${g.num_ctx} tokens`)).join('');
      if (me.live) {
        const list = (a) => a.map((x) => line(esc(x))).join('');
        h += `<div class="sub-h">Its body, this computer</div>` +
          line(`Feels ${esc(me.feeling)}${me.because ? ': ' + esc(me.because) : ''}`) +
          line(`Pulse ${Math.round(me.pulse)} · ${esc(story.temperament.join(', '))} · ${story.age_days} days old`) +
          (story.knows_body ? '' : line('Still learning what is normal for this machine.')) + list(story.learned);
        if (story.dream) h += `<div class="sub-h">Last dream</div>` + line(esc(story.dream.text));
        const past = story.life.filter((e) => e.kind !== 'dream').slice(0, 8);
        if (past.length) h += `<div class="sub-h">Its life so far</div>` +
          list(past.map((e) => `${new Date(e.t * 1000).toLocaleDateString()} · ${e.text}`));
      }
      box.innerHTML = h;
      bindFixes(box);
    }).catch(() => {});
  }

  // The owner puts a memory right, or takes such a correction back.
  function bindFixes(box) {
    const say = (s) => { const el = $('fix-status'); if (el) el.textContent = s; };
    $('fix-form').addEventListener('submit', (e) => {
      e.preventDefault();
      const f = e.target.elements;
      fetch('/api/memory/corrections', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ wrong: f.wrong.value, right: f.right.value }),
      }).then((r) => r.json().then((d) => {
        if (!r.ok) { say(typeof d.detail === 'string' ? d.detail : 'That did not work.'); return; }
        e.target.reset();
        say(`Corrected. ${d.hidden} stored ${d.hidden === 1 ? 'memory is' : 'memories are'} now hidden from it. Reopen this panel to undo.`);
      })).catch(() => say('That did not work.'));
    });
    box.querySelectorAll('[data-undo]').forEach((b) => b.addEventListener('click', () => {
      fetch('/api/memory/corrections/' + b.dataset.undo, { method: 'DELETE' })
        .then((r) => { if (r.ok) b.parentElement.remove(); else say('That did not work.'); }).catch(() => say('That did not work.'));
    }));
    box.querySelectorAll('[data-erase], [data-restored]').forEach((b) => b.addEventListener('click', () => {
      const back = 'restored' in b.dataset;
      b.disabled = true;
      previewErase(b.parentElement, back ? '/api/memory/restored' : '/api/memory/corrections/' + b.dataset.erase, say, back)
        .catch((e) => say(e.message || 'That did not work.')).finally(() => { b.disabled = false; });
    }));
  }

  // What else goes, and what stays. null: the server can't tell (memory/derived.py).
  function eraseNote(d) {
    const say = [];
    if (d.description === null) say.push('It can\'t be told whether its description of itself rests on this.');
    else if (d.description && d.description.length) say.push(`Its description of itself may rest on this, so these parts start over from its first words: ${d.description.join(', ')}.`);
    else say.push('Its present description of itself doesn\'t rest on this, so that stays.');
    say.push('Old versions of that description are emptied.');
    if (d.diary === null) say.push('It can\'t be told whether its diary contains this.');
    else if (d.diary) say.push(`${d.diary} in its own diary ${d.diary === 1 ? 'goes' : 'go'} too.`);
    say.push('Its count of meaningful days starts again. Its name, its chapters and what you chose for it stay.');
    for (const [n, what, where] of [[d.projects, 'your projects', 'under Growth'], [d.proposals, 'its proposals', 'in the proposals folder']]) {
      if (n === null) say.push(`It can't be told whether ${what} contain these words.`);
      else if (n) say.push(`${n} of ${what} ${n === 1 ? 'has' : 'have'} these words too. That is not erased; you can delete it yourself ${where}.`);
    }
    say.push('Backups are not changed, and the same thing in other words can be missed.');
    return say.join(' ');
  }

  // Show exactly which memories would go. Nothing is deleted before the second click.
  // back: memories that were erased before and came with a backup; those can also be kept.
  async function previewErase(row, url, say, back) {
    const old = row.querySelector('.erase-list'); if (old) { old.remove(); return; }
    const res = await fetch(url + '/matches');
    if (!res.ok) { const d = await res.json().catch(() => ({})); throw new Error(typeof d.detail === 'string' ? d.detail : 'That did not work.'); }
    const shown = await res.json(), { memories } = shown;
    const list = document.createElement('div'); list.className = 'erase-list';
    memories.forEach((m) => {
      const p = document.createElement('div');
      p.textContent = '• ' + m.content + (m.summary ? ' (a summary made of these)' : ''); list.appendChild(p);
    });
    // One id for this list, so that clicking again after an error goes on with the same erasing.
    const body = JSON.stringify({ ids: memories.map((m) => m.id), operation: crypto.randomUUID(), description: shown.description });
    const button = (text, path, done) => {
      const b = document.createElement('button'); b.className = 'fix-undo'; b.textContent = text;
      b.addEventListener('click', async () => {
        const all = [...list.querySelectorAll('button')]; all.forEach((x) => { x.disabled = true; });
        try {
          const r = await fetch(url + path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body });
          const d = await r.json();
          if (!r.ok) { say(typeof d.detail === 'string' ? d.detail : 'That did not work.'); list.remove(); return; }
          done(d, b);
        } catch (_) { say('It is not certain whether that worked. You can try again.'); all.forEach((x) => { x.disabled = false; }); }
      });
      list.appendChild(b);
    };
    if (memories.length || !back) {
      const note = document.createElement('div');
      note.textContent = eraseNote(shown);
      list.appendChild(note);
      button(memories.length ? `Erase these ${memories.length} for good` : 'Nothing stored. Erase this note', '/erase', (d, b) => {
        if (d.status === 'done' || d.status === 'unclean') {
          say(`Erased ${d.erased}.` + (d.clean ? '' : ' A file was in use, so old text may still be left inside it. That is cleaned up later.'));
          row.remove();
        } else if (d.status === 'review') {
          say(`Erased ${d.erased}. Meanwhile something new was stored that this correction also hides, so it stays. Please look at the list again.`);
          list.remove();
        } else if (d.status === 'pending') {
          say(`Not finished: ${d.erased} erased, ${d.remaining} still to go. Those stay hidden, and it goes on by itself later. You can also try again now.`);
          b.disabled = false;
        } else { say('This was given up earlier. Please look at the list again.'); list.remove(); }
      });
    }
    if (memories.length && back) button('Keep them', '/keep', (d) => { say(`Kept ${d.kept}. They are in use again.`); row.remove(); });
    row.appendChild(list);
  }

  // ── Boot ──────────────────────────────────────────────────────────────────
  function onVisibility() {
    last = now();
    engine.lastFrame = last; // avoid elapsed-time catch-up, without changing pause ownership
    senseEpoch++;
    if (!document.hidden) { lastShape = ''; wakeSense(); }
  }

  function init(opts) {
    engine = opts.engine; host = opts.host; layer = host.parentElement;
    host.style.width = SPRITE + 'px'; host.style.height = Math.round(SPRITE * 1.1) + 'px';
    const style = document.createElement('style'); style.textContent = CSS; document.head.appendChild(style);
    bar = document.createElement('div'); bar.id = 'care-bar'; host.appendChild(bar);
    noticeEl = document.createElement('div'); noticeEl.id = 'mf-notice'; layer.appendChild(noticeEl);
    bindTouch();
    startSoma();
    const paint = () => { if (inApp()) { document.documentElement.style.background = PAGE_BG; document.body.style.background = PAGE_BG; } };
    paint(); window.addEventListener('pywebviewready', paint);
    pollNeeds(); pollGrowth(); pollSense();
    setInterval(pollNeeds, 20000);
    setInterval(pollGrowth, 60000);
    window.addEventListener('resize', () => { senseEpoch++; lastShape = ''; wakeSense(); });
    document.addEventListener('visibilitychange', onVisibility);
    if (document.hidden) onVisibility();
    const gt = $('growth-toggle');
    if (gt) gt.addEventListener('click', () => setTimeout(renderKnow, 50));
    requestAnimationFrame(frame);
  }

  window.MindfulBody = {
    init, emote, notice, renderKnow,
    consumeClick: (e) => now() < suppressClickUntil || !!(e && e.target.closest && e.target.closest('#care-bar')),
    debug: () => ({ needs, sense, win, asleep, roamTarget, expr: expression(now()) }),
    test: { feed, play, onPet, hop },
  };
})();
