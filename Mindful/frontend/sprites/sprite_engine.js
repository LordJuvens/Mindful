/* sprite_engine.js — Mindful's desktop-pet animation brain.

   SpriteEngine owns a single DOM element (the sprite container) and drives
   it through a state machine. Each frame it:

     1. Advances the current state's behaviour (idle wander, talking bob,
        sleeping still, excited bounce).
     2. Updates DOM transforms (translate X/Y + facing flip).
     3. Respects boundaries: never walks off the overlay band, never into
        the chat panel when it is open.

   States:
     idle      — quietly breathes. Occasionally picks a random target and
                 walks to it. Flying species (wraith) drift on a sine wave
                 instead of walking.
     walking   — moving toward a target X position. Transitions back to
                 idle when the target is reached or a new state is pushed.
     talking   — soft bob; doesn't move. Triggered by speech-bubble visibility.
     sleeping  — deep slow breathe; no movement. Triggered by sleep overlay.
     excited   — quick bounce + scale pulse. Triggered by level-up.

   Direction:
     Every time the sprite changes horizontal target, `facing` is set to
     'left' or 'right'. The outer wrapper applies scaleX(-1) when facing
     left so the SVG itself doesn't need to be mirrored.

   Integration:
     The engine exposes imperative methods — `setSpecies`, `setState`,
     `pulse`, `walkTo`, `bounds`, `position` — which the outer frontend
     calls. The engine never reaches outward into the page.
*/

(function () {
  const SPRITES = window.MINDFUL_SPRITES || {};
  const PERSONALITIES = window.MINDFUL_PERSONALITIES || {};

  const STATE_IDLE     = 'idle';
  const STATE_WALKING  = 'walking';
  const STATE_TALKING  = 'talking';
  const STATE_SLEEPING = 'sleeping';
  const STATE_EXCITED  = 'excited';

  const STATE_CLASS_MAP = {
    [STATE_IDLE]:     'sprite-state-idle',
    [STATE_WALKING]:  'sprite-state-walking',
    [STATE_TALKING]:  'sprite-state-talking',
    [STATE_SLEEPING]: 'sprite-state-sleeping',
    [STATE_EXCITED]:  'sprite-state-excited'
  };

  class SpriteEngine {
    constructor(options) {
      this.host = options.host;                         // the positioning element
      this.spriteSize = options.spriteSize || 96;       // px, visual sprite width
      this.species = options.species || 'egg';
      this.personality = PERSONALITIES[this.species] || PERSONALITIES.egg;
      this.boundsFn = options.boundsFn || (() => ({ left: 0, right: window.innerWidth }));
      this.onWalkDecision = options.onWalkDecision || null; // callback for optional logging

      // Mutable motion state
      this.x = options.initialX || 0;
      this.y = 0;                                       // vertical offset (bob / flying wave)
      this.targetX = this.x;
      this.facing = 'right';
      this.state = STATE_IDLE;
      this.speed = this.personality.walkSpeed;
      this.nextDecisionAt = performance.now() + 2000;
      this.lastFrame = performance.now();
      this.bobPhase = Math.random() * Math.PI * 2;
      this.waveSeed = Math.random() * 1000;
      this.excitedUntil = 0;
      this.paused = false;
      this.autoWander = true;   // body.js turns this off when the OS window roams instead
      this.roamWalking = false; // walking animation while the window itself moves

      // Build the inner wrappers:
      //   .sprite-facing  applies scaleX(-1) for left-facing
      //     .sprite-bob   applies vertical bob / excited bounce
      //       innerHTML   the SVG itself
      this._buildDom();
      this.applySpecies(this.species);

      // Run loop
      this._rafTick = this._rafTick.bind(this);
      this._running = true;
      requestAnimationFrame(this._rafTick);
    }

    // ── DOM construction ────────────────────────────────────────────────────

    _buildDom() {
      const facing = document.createElement('div');
      facing.className = 'sprite-facing';
      facing.style.width = this.spriteSize + 'px';
      facing.style.height = Math.round(this.spriteSize * 1.1) + 'px';
      facing.style.willChange = 'transform';

      const bob = document.createElement('div');
      bob.className = 'sprite-bob';
      bob.style.width = '100%';
      bob.style.height = '100%';

      const inner = document.createElement('div');
      inner.className = 'sprite-svg-wrap';
      inner.style.width = '100%';
      inner.style.height = '100%';

      bob.appendChild(inner);
      facing.appendChild(bob);
      this.host.insertBefore(facing, this.host.firstChild);

      this._facingEl = facing;
      this._bobEl = bob;
      this._innerEl = inner;
    }

    // ── Public API ──────────────────────────────────────────────────────────

    applySpecies(speciesKey) {
      this.species = (speciesKey && SPRITES[speciesKey]) ? speciesKey : 'egg';
      this.personality = PERSONALITIES[this.species] || PERSONALITIES.egg;
      this.speed = this.personality.walkSpeed;
      this._innerEl.innerHTML = SPRITES[this.species] || SPRITES.egg;
      this._innerEl.classList.toggle('sprite-flying', !!this.personality.flying);
      this.nextDecisionAt = performance.now() + 500;
    }

    setSpecies(speciesKey) {
      if (speciesKey === this.species) return;
      this.applySpecies(speciesKey);
    }

    setState(state) {
      if (!STATE_CLASS_MAP[state]) return;
      if (this.state === state) return;
      this.state = state;
      // Update class on the bob wrapper for CSS animations
      this._bobEl.className = 'sprite-bob ' + STATE_CLASS_MAP[state];
      if (state === STATE_IDLE) {
        this.nextDecisionAt = performance.now() + 500;
      }
      if (state === STATE_EXCITED) {
        this.excitedUntil = performance.now() + 1800;
      }
    }

    pulse() {
      // Shortcut: kick a brief excited bounce then return to prior state.
      const prev = (this.state === STATE_EXCITED) ? STATE_IDLE : this.state;
      this.setState(STATE_EXCITED);
      setTimeout(() => {
        if (this.state === STATE_EXCITED) this.setState(prev);
      }, 1800);
    }

    walkTo(x) {
      const b = this.boundsFn();
      // x is the sprite's LEFT edge, so keep the whole sprite inside the bounds.
      const clamped = Math.max(b.left, Math.min(Math.max(b.left, b.right - this.spriteSize), x));
      if (Math.abs(clamped - this.x) < 2) return;
      this.targetX = clamped;
      this.facing = (this.targetX < this.x) ? 'left' : 'right';
      if (this.state !== STATE_SLEEPING && this.state !== STATE_TALKING) {
        this.setState(STATE_WALKING);
      }
    }

    // Show the walking animation without moving inside the window (the
    // body layer is moving the OS window itself). facing: 'left' | 'right'.
    setRoamWalking(on, facing) {
      this.roamWalking = !!on;
      if (facing) this.facing = facing;
      if (on) { if (this.state === STATE_IDLE) this.setState(STATE_WALKING); }
      else if (this.state === STATE_WALKING) { this.targetX = this.x; this.setState(STATE_IDLE); }
    }

    pause()  { this.paused = true; }
    resume() { this.paused = false; this.lastFrame = performance.now(); }

    position() { return { x: this.x, facing: this.facing }; }
    bounds()   { return this.boundsFn(); }

    // ── Idle decision making ────────────────────────────────────────────────

    _pickNewTarget(now) {
      if (!this.autoWander) { this.nextDecisionAt = now + 1000; return; }
      const b = this.boundsFn();
      const width = Math.max(60, b.right - b.left - this.spriteSize);
      // Sometimes stay put — a little stillness is a feature.
      if (Math.random() < 0.2) {
        this.nextDecisionAt = now + this._jitter();
        return;
      }
      // Pick a destination biased toward wherever we currently are so we
      // don't constantly cross the screen.
      const centre = this.x;
      const spread = Math.min(width * 0.4, 320);
      let target = centre + (Math.random() * 2 - 1) * spread;
      target = Math.max(b.left, Math.min(b.right - this.spriteSize, target));

      const isDash = Math.random() < this.personality.dashChance;
      this.speed = isDash ? this.personality.dashSpeed : this.personality.walkSpeed;

      this.walkTo(target);
      if (typeof this.onWalkDecision === 'function') {
        try { this.onWalkDecision({ target, dash: isDash }); } catch (_) {}
      }
      this.nextDecisionAt = now + this._jitter();
    }

    _jitter() {
      const p = this.personality;
      return (p.idleMin + Math.random() * Math.max(0.1, p.idleMax - p.idleMin)) * 1000;
    }

    // ── Main loop ───────────────────────────────────────────────────────────

    _rafTick(now) {
      if (!this._running) return;
      // Visibility is an independent hold; never toggle the caller's pause state.
      if (document.hidden) { this.lastFrame = now; requestAnimationFrame(this._rafTick); return; }
      const dt = Math.max(0, Math.min(0.1, (now - this.lastFrame) / 1000));
      this.lastFrame = now;

      if (!this.paused) this._advance(dt, now);
      this._render();
      requestAnimationFrame(this._rafTick);
    }

    _advance(dt, now) {
      const p = this.personality;
      this.bobPhase += dt * (this.state === STATE_WALKING ? 8.0 : 2.6);

      // Flying species: drift on a sine wave continuously.
      if (p.flying) {
        this.y = Math.sin((now / 1000 + this.waveSeed) * 0.9) * p.bobAmp;
        if (this.state === STATE_WALKING) {
          this._stepToward(dt);
        } else if (this.state === STATE_IDLE && now >= this.nextDecisionAt) {
          this._pickNewTarget(now);
        }
        return;
      }

      // Terrestrial states
      if (this.state === STATE_WALKING) {
        this._stepToward(dt);
        this.y = Math.abs(Math.sin(this.bobPhase)) * p.bobAmp * -0.5;
      } else if (this.state === STATE_IDLE) {
        this.y = Math.sin(this.bobPhase) * 1.2;
        if (now >= this.nextDecisionAt) this._pickNewTarget(now);
      } else if (this.state === STATE_TALKING) {
        this.y = Math.sin(this.bobPhase * 1.5) * 2.5;
      } else if (this.state === STATE_SLEEPING) {
        this.y = Math.sin(now / 1200) * 1.5;
      } else if (this.state === STATE_EXCITED) {
        const phase = (now % 300) / 300;
        this.y = -Math.abs(Math.sin(phase * Math.PI)) * 18;
        if (now > this.excitedUntil) this.setState(STATE_IDLE);
      }
    }

    _stepToward(dt) {
      if (this.roamWalking) return;
      const dx = this.targetX - this.x;
      const step = this.speed * dt;
      if (Math.abs(dx) <= step) {
        this.x = this.targetX;
        this.setState(STATE_IDLE);
        return;
      }
      this.x += Math.sign(dx) * step;
    }

    _render() {
      // Position the host at absolute (x, y) within its parent container.
      this.host.style.transform = `translate3d(${this.x}px, ${this.y}px, 0)`;
      // Flip the inner facing wrapper when facing left.
      this._facingEl.style.transform = (this.facing === 'left')
        ? 'scaleX(-1)'
        : 'scaleX(1)';
    }
  }

  window.MindfulSpriteEngine = SpriteEngine;
  window.MINDFUL_SPRITE_STATES = {
    IDLE: STATE_IDLE,
    WALKING: STATE_WALKING,
    TALKING: STATE_TALKING,
    SLEEPING: STATE_SLEEPING,
    EXCITED: STATE_EXCITED
  };
})();
