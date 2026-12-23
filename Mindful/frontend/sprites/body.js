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

  const SPRITE = 96;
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

  // ── Styles ────────────────────────────────────────────────────────────────
  const CSS = `
  .flame{animation:mfFlame 1.1s ease-in-out infinite;transform-box:fill-box;transform-origin:50% 100%}
  .flame ~ .flame{animation-delay:-.4s}
  @keyframes mfFlame{0%,100%{transform:scale(1,1)}50%{transform:scale(.93,1.09)}}
  .particle,.wisp{animation:mfFloat 3.2s ease-in-out infinite}
  @keyframes mfFloat{0%,100%{transform:translateY(0)}50%{transform:translateY(-4px)}}
  .golem-gem{animation:none}
  #care-bar{position:absolute;left:50%;bottom:106px;transform:translateX(-50%);width:148px;display:none;
    background:#161b27;border:1px solid #3a3f58;border-radius:10px;padding:7px 8px 6px;
    font:10px/1.3 system-ui,sans-serif;color:#cbd5e1;cursor:default;z-index:5}
  #sprite-host:hover #care-bar,#care-bar.pinned{display:block}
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
  .mf-emote{position:absolute;bottom:92px;width:24px;height:24px;border-radius:50%;box-sizing:border-box;
    background:#161b27;border:1.5px solid #3a3f58;display:flex;align-items:center;justify-content:center;
    font:700 14px system-ui,sans-serif;pointer-events:none;animation:mfEmote 1.3s ease-out forwards}
  #state-dot,#xp-mini-level{display:none !important}
  .sprite-svg-wrap svg{overflow:visible}
  @keyframes mfEmote{0%{transform:translateY(0) scale(.6)}20%{transform:translateY(-8px) scale(1.1)}100%{transform:translateY(-44px) scale(1);visibility:hidden}}
  #mf-notice{position:absolute;bottom:118px;padding:4px 9px;border-radius:9px;background:#161b27;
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
    };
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

    if (rig.egg) {
      const warmth = needs ? needs.affection / 100 : 0.4;
      if (rig.glow) rig.glow.style.opacity = (0.12 + 0.78 * warmth + Math.sin(t / 700) * 0.06).toFixed(2);
      if (rig.eggFace) rig.eggFace.style.display = expr === 'happy' ? '' : 'none';
      const f = growth ? growth.stage_fraction || 0 : 0;
      [0.33, 0.6, 0.85].forEach((th, i) => { if (rig.cracks[i]) rig.cracks[i].style.display = f >= th ? '' : 'none'; });
      return;
    }

    // gaze
    rig.pupils.setAttribute('transform', `translate(${(gaze.x * rig.er * 0.4).toFixed(2)} ${(gaze.y * rig.er * 0.4).toFixed(2)})`);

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
      const wide = expr === 'startled' ? 1.18 : 1, sy = t < blinkUntil ? 0.1 : (expr === 'sad' ? 0.82 : 1);
      rig.eyes.setAttribute('transform', `translate(60 ${rig.ey}) scale(${wide} ${wide * sy}) translate(-60 ${-rig.ey})`);
    }

    // mouth
    if (rig.mouth) {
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
    host.addEventListener('pointerdown', (e) => {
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
      const x = clamp(engine.x + SPRITE / 2 + side * (40 + Math.random() * 30), 8, window.innerWidth - 22);
      treat = { el, x, y: 150, vy: 0, landed: false };
    });
  }

  function stepTreat(t, dt) {
    if (!treat) return;
    if (!treat.landed) {
      treat.vy += 900 * dt; treat.y -= treat.vy * dt;
      if (treat.y <= 0) { treat.y = 0; treat.landed = true; engine.walkTo(treat.x - SPRITE / 2 + (engine.x + SPRITE / 2 < treat.x ? -14 : 14)); }
    } else if (!treat.eating && Math.abs(engine.x + SPRITE / 2 - treat.x) < 34) {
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
    if (Math.abs(pet - ball.x) < 30 && ball.y < 24 && ball.vy <= 0) {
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
  // pet's outline: we rasterise the sprite once per form, turn its alpha into
  // row spans (slightly grown, so animation stays inside), and send those —
  // plus any bubble / bar / panel rectangles — to /api/window/shape.
  const inApp = () => !!window.pywebview;
  const PAGE_BG = '#161b27';
  const RECT_UI = ['#speech-bubble.visible', '#care-bar', '#mf-notice', '#chat-panel', '.side-panel',
    '#growth-toast', '.soma-solid', '#monologue-panel', '#xp-mini', '.modal-overlay', '#hatch-overlay', '#sleep-overlay', '#name-overlay'];
  const ROUND_UI = ['.mf-emote', '.mf-treat', '.mf-ball'];
  let mask = null, maskSvg = null, shapeBusy = false, lastShape = '', lastShapeAt = 0;

  function spans(alpha, W, H, g) {
    const GW = W + 2 * g, GH = H + 2 * g;
    const a = new Uint8Array(GW * GH), b = new Uint8Array(GW * GH);
    for (let y = 0; y < H; y++) for (let x = 0; x < W; x++) if (alpha[(y * W + x) * 4 + 3] > 24) a[(y + g) * GW + x + g] = 1;
    for (let y = 0; y < GH; y++) for (let x = 0; x < GW; x++) {
      if (!a[y * GW + x]) continue;
      for (let k = Math.max(0, x - g); k <= Math.min(GW - 1, x + g); k++) b[y * GW + k] = 1;
    }
    a.fill(0);
    for (let y = 0; y < GH; y++) for (let x = 0; x < GW; x++) {
      if (!b[y * GW + x]) continue;
      for (let k = Math.max(0, y - g); k <= Math.min(GH - 1, y + g); k++) a[k * GW + x] = 1;
    }
    const out = [];
    for (let y = 0; y < GH; y++) {
      let x = 0;
      while (x < GW) {
        if (!a[y * GW + x]) { x++; continue; }
        const x0 = x; while (x < GW && a[y * GW + x]) x++;
        out.push([y - g, x0 - g, x - g]);
      }
    }
    return out;
  }

  function rasterise() {
    const svg = rigSvg, wrap = host.querySelector('.sprite-svg-wrap');
    if (!svg || !wrap || maskSvg === svg) return;
    maskSvg = svg; mask = null;
    const W = wrap.offsetWidth, H = wrap.offsetHeight;
    const clone = svg.cloneNode(true);
    clone.setAttribute('width', W); clone.setAttribute('height', H);
    const rb = clone.querySelector('.rig-body'); if (rb) rb.removeAttribute('transform');
    const img = new Image();
    img.onload = () => {
      if (maskSvg !== svg) return;
      const c = document.createElement('canvas'); c.width = W; c.height = H;
      const ctx = c.getContext('2d'); ctx.drawImage(img, 0, 0, W, H);
      const data = ctx.getImageData(0, 0, W, H).data;
      mask = { W, H, tight: spans(data, W, H, 4), fat: spans(data, W, H, 11) };
    };
    img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(new XMLSerializer().serializeToString(clone));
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
    if (!inApp() || shapeBusy || t - lastShapeAt < 45) return;
    rasterise();
    const rects = [];
    const wrap = host.querySelector('.sprite-svg-wrap');
    const r = wrap.getBoundingClientRect();
    if (mask) {
      const kx = r.width / mask.W, ky = r.height / mask.H;
      const deform = t - wobbleAt < 1200 || t - squashAt < 300 || t < eatUntil;
      const jump = jy * 0.8 * ky, flip = engine.facing === 'left';
      (deform ? mask.fat : mask.tight).forEach(([y, x0, x1]) => {
        const a = flip ? mask.W - x1 : x0, b = flip ? mask.W - x0 : x1;
        const top = Math.round(r.top + y * ky - jump);
        rects.push([Math.floor(r.left + a * kx), top, Math.ceil(r.left + b * kx), top + Math.ceil(ky)]);
      });
    } else {
      rects.push([Math.floor(r.left), Math.floor(r.top), Math.ceil(r.right), Math.ceil(r.bottom)]);
    }
    RECT_UI.forEach((sel) => document.querySelectorAll(sel).forEach((el) => {
      const q = shown(el); if (!q) return;
      const tail = el.id === 'speech-bubble' ? 12 : 0;
      rects.push([Math.floor(q.left) - 1, Math.floor(q.top) - 1, Math.ceil(q.right) + 1, Math.ceil(q.bottom) + 1 + tail]);
      if (el.id === 'care-bar') {
        const cx = Math.round(r.left + r.width / 2);
        rects.push([cx - 16, Math.floor(q.bottom) - 2, cx + 16, Math.round(r.bottom) - 24]);
      }
    }));
    ROUND_UI.forEach((sel) => document.querySelectorAll(sel).forEach((el) => {
      const q = shown(el); if (!q) return;
      const cy = (q.top + q.bottom) / 2, ry = q.height / 2 + 1, rx = q.width / 2 + 1, cx = (q.left + q.right) / 2;
      for (let y = Math.floor(q.top) - 1; y <= Math.ceil(q.bottom); y++) {
        const d = (y + 0.5 - cy) / ry; if (Math.abs(d) >= 1) continue;
        const hw = rx * Math.sqrt(1 - d * d);
        rects.push([Math.floor(cx - hw), y, Math.ceil(cx + hw), y + 1]);
      }
    }));
    const key = rects.join(';');
    if (key === lastShape) return;
    lastShape = key; lastShapeAt = t; shapeBusy = true;
    post('/api/window/shape', { rects, inner_w: window.innerWidth, inner_h: window.innerHeight })
      .catch(() => {}).then(() => { shapeBusy = false; });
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
    fitOverlays();
    fetch('/api/pet/sense').then((r) => r.json()).then((s) => {
      sense = s;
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
    }).catch(() => {});
  }

  function stepGaze(dt) {
    let tx = 0, ty = 0;
    const cx = engine.x + SPRITE / 2, cy = window.innerHeight - 70;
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
    const dt = clamp((t - last) / 1000, 0, 0.1); last = t;
    refreshRig();
    stepGaze(dt); stepRoam(t, dt); stepTreat(t, dt); stepBall(t, dt); stepMood(t);
    stepSoma(t, dt);
    applyRig(t, dt);
    reportShape(t);
    requestAnimationFrame(frame);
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
    Promise.all(['/api/routines', '/api/needs', '/api/soma/story', '/api/soma'].map((u) => fetch(u).then((r) => r.json()))).then(([r, n, story, me]) => {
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
      const g = r.gpu;
      h += `<div class="sub-h">GPU manners</div>` +
        line(g.busy ? `Staying off the GPU (${g.reason}).` : g.thinking ? `Thinking right now.` : `GPU is free; nothing loaded unless it is thinking.`) +
        line(`Thoughts put off so far: ${g.deferred} · on CPU: ${g.cpu_calls} · on GPU: ${g.gpu_calls}`);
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
    }).catch(() => {});
  }

  // ── Boot ──────────────────────────────────────────────────────────────────
  function init(opts) {
    engine = opts.engine; host = opts.host; layer = host.parentElement;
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
    setInterval(pollSense, 300);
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
