/* avatars.js: Mindful art v4. Eleven species, five life stages, one rig.

   Loaded after species.js. It replaces creatures.js (art v3), which is kept as
   a fallback: to go back, load creatures.js instead in index.html.

   HOW A SHAPE IS DRAWN. solid() paints a path in its shade colour, lays the
   same path over it in the light colour, shifted up and left and clipped to
   itself, then adds a dark outline. That gives every part the same light.

   THE WINDOW OUTLINE. The desktop window is cut to the pet's shape (body.js).
   Every path marked data-sil counts towards that cut-out: data-sil="" is filled
   and stroked, data-sil="line" is stroked only. A part that sticks out of the
   body and is not marked will be cut off, so mark it.

   THE RIG, moved by body.js through window.MindfulRig (bottom of this file):
     .rig-body        whole creature: squash, tilt, hop
     .rig-limb        arm / ear / tail / wing, turned around data-px, data-py
     .rig-eyes        open eyes          .rig-pupils  follow the cursor (one per eye)
     .rig-lidskin     upper eyelids      .rig-brow    eyebrows
     .rig-lids        closed-eye arcs    .rig-mouth   mouth
     .rig-core        the soul crystal: colour = the computer's mood (--core)

   Limbs are drawn for the left side and mirrored. On both sides a positive
   angle raises an arm outwards and tips an ear inwards.

   Species keys and labels name a KIND of creature. Personal names never belong
   in this file: the companion or its owner chooses one after hatching.
*/
(function () {
  const SPRITES = window.MINDFUL_SPRITES || (window.MINDFUL_SPRITES = {});
  const PERSONALITIES = window.MINDFUL_PERSONALITIES || (window.MINDFUL_PERSONALITIES = {});

  // On-screen size in px. index.html and body.js both read this one number.
  window.MINDFUL_SPRITE_SIZE = 128;

  const SCALE = [0, 0.72, 0.83, 0.92, 1, 1];
  const W = 2.8;                       // outline weight
  const MINT = '#74F0CB', GOLD = '#FFD978';

  // ── Drawing helpers ───────────────────────────────────────────────────────
  let idBase = 'mf', idCount = 0;
  const nextId = () => `${idBase}-${++idCount}`;
  const n2 = (v) => +v.toFixed(2);
  const stroke = (col, w) => `stroke="${col}" stroke-width="${w}" stroke-linejoin="round" stroke-linecap="round"`;

  const fill = (d, col, extra) => `<path d="${d}" fill="${col}" ${extra || ''}/>`;
  const line = (d, col, w, extra) => `<path d="${d}" fill="none" ${stroke(col, w || 2)} ${extra || ''}/>`;
  const oval = (cx, cy, rx, ry, col, extra) => `<ellipse cx="${cx}" cy="${cy}" rx="${rx}" ry="${ry}" fill="${col}" ${extra || ''}/>`;
  const stitch = (d, col) => line(d, col, 1.1, 'stroke-dasharray="2.4 2.4"');
  const gloss = (cx, cy, rx, ry, rot) => oval(cx, cy, rx, ry, '#fff', `opacity="0.32" transform="rotate(${rot || 0} ${cx} ${cy})"`);

  function solid(d, light, shade, ink, o) {
    o = Object.assign({ dx: -3.5, dy: -4, w: W, inner: '' }, o);
    const id = nextId();
    // Bigger parts also get a thin bright edge on the side facing the light.
    const rim = o.w >= 2.5 ? line(d, '#fff', 2, `opacity="0.3" transform="translate(${o.dx > 0 ? -2.2 : 2.2} 2.4)"`) : '';
    return `<clipPath id="${id}"><path d="${d}"/></clipPath>` + fill(d, shade) +
      `<g clip-path="url(#${id})">${fill(d, light, `transform="translate(${o.dx} ${o.dy})"`)}${o.inner}${rim}</g>` +
      line(d, ink, o.w, 'data-sil=""');
  }
  // One colour plus outline, for small parts.
  const flat = (d, col, ink, w) => fill(d, col) + line(d, ink, w || 2, 'data-sil=""');
  const dot = (cx, cy, r, col, ink, w) =>
    `<circle cx="${cx}" cy="${cy}" r="${r}" fill="${col}" ${stroke(ink, w || 1.8)} data-sil=""/>`;

  // fn(1) draws the left side; fn(-1) is mirrored to the right. Multiply the
  // shading offset by the argument so the light stays on the same side.
  const pair = (fn) => fn(1) + `<g transform="translate(120 0) scale(-1 1)">${fn(-1)}</g>`;
  const limb = (kind, s, px, py, inner, gain) =>
    `<g class="rig-limb" data-k="${kind}" data-side="${s === 1 ? 'l' : 'r'}" data-px="${px}" data-py="${py}" data-gain="${gain || 1}">${inner}</g>`;

  const leaf = (x, y, rot, size, col, ink) =>
    `<g transform="translate(${x} ${y}) rotate(${rot}) scale(${size})">` +
    flat('M0 1 C-6 -4 -6 -12 0 -18 C6 -12 6 -4 0 1Z', col, ink, 2) + line('M0 -2 L0 -12', ink, 1.1, 'opacity="0.55"') + '</g>';

  // The soul of the PC: every species carries one.
  function crystal(x, y, size, ink) {
    const gem = 'M0 -8 L5.6 0 L0 8 L-5.6 0Z', core = `style="fill:var(--core,${MINT})"`;
    return `<g class="rig-core" transform="translate(${x} ${y}) scale(${size})">` +
      `<circle class="core-halo" r="13" ${core} opacity="0.25"/>` +
      `<path d="${gem}" ${core} stroke="${ink}" stroke-width="2.4" stroke-linejoin="round" data-sil=""/>` +
      fill('M0 -8 L5.6 0 L0 8 L1.4 0Z', '#0B3F4A', 'opacity="0.32"') +
      fill('M0 -8 L-5.6 0 L1.4 0Z', '#fff', 'opacity="0.45"') +
      `<path class="core-light" d="M0 -6 L4 0 L0 6 L-4 0Z" fill="#fff" opacity="0.3"/></g>`;
  }

  // ── Shared anatomy ────────────────────────────────────────────────────────
  const HEAD = 'M60 27 C80 27 93 39 93 56 C93 73 79 82 60 82 C41 82 27 73 27 56 C27 39 40 27 60 27Z';
  const FURRY = 'M60 28 C78 28 90 38 92 52 C93 58 97 63 99 67 C94 68 91 69 89 71 C82 79 71 83 60 83 C49 83 38 79 31 71 C29 69 26 68 21 67 C23 63 27 58 28 52 C30 38 42 28 60 28Z';
  const TORSO = 'M60 74 C72 74 79 86 79 97 C79 106 71 110 60 110 C49 110 41 106 41 97 C41 86 48 74 60 74Z';
  const FOOT = 'M42 108 C42 103 47 101 51 101 C56 101 59 104 58 108 C58 111 54 112 50 112 C45 112 42 111 42 108Z';
  const ARM = 'M47 81 C42 81 37 88 36 94 C35 99 38 102 42 101 C46 100 49 94 50 88 C51 84 50 81 47 81Z';
  const COLLAR = 'M40 79 C46 86 74 86 80 79 C83 84 80 90 74 92 C66 95 54 95 46 92 C40 90 37 84 40 79Z';
  const CAPE = 'M43 78 C35 88 28 98 25 108 C33 105 37 110 44 107 C52 111 68 111 76 107 C83 110 87 105 95 108 C92 98 85 88 77 78Z';

  const arms = (c, tip) => pair((s) => limb('arm', s, 47, 84,
    solid(ARM, c.b, c.s, c.d, { dx: -2 * s, dy: -2, inner: tip ? oval(38, 99, 7, 6, tip) : '' })));
  const feet = (col, ink) => pair(() => flat(FOOT, col, ink, 2.4));
  const collar = (c) => solid(COLLAR, c.cloth, c.clothS, c.d, { dx: -1.5, dy: -3, inner: stitch('M43 85 C50 91 70 91 77 85', c.trim) });
  const cape = (c, extra) => solid(CAPE, c.cloth, c.clothS, c.d, { inner: extra || '' });
  // The belly patch, with the soft shadow the head casts on the chest.
  const belly = (col, cy, rx, ry) => oval(60, cy || 99, rx || 12, ry || 12, col) + oval(60, 80, 24, 8, '#140F1C', 'opacity="0.2"');

  // ── Species: colours, face geometry, and what each life stage adds ────────
  // face: ex, ey, er  eye distance from the middle, height, half width
  //       eh          eye height compared to its width     tilt  outer corner up
  //       look        iris (default) | slit | bead (all dark) | lamp (light in a
  //                   dark socket) | glow (all light)
  //       lash        a lash at the outer corner           lid   how far shut at rest
  //       my, mouth   mouth height (null: none) and kind   bx    blush distance
  const SPECIES = {
    // Desert fox: huge ears, white mask, a travelling cape held by the crystal.
    fennec: {
      c: { b: '#F4C178', s: '#D8924A', l: '#FFF3DA', d: '#3A2114', k: '#F09A93', i1: '#7FD6E8', i2: '#1F6E93', nose: '#4A2430',
        cloth: '#34728A', clothS: '#234F68', trim: '#F9DC97', ear: '#F0A0A0' },
      face: { ex: 16, ey: 56, er: 8.8, eh: 0.98, my: 75, top: 28, mouth: 'smirk', tilt: 0.36, lid: 0.12, lash: true, bx: 22 },
      draw(st, c) {
        // Wide cheek tufts running down to a narrow, pointed muzzle.
        const FOX = 'M60 29 C75 29 86 37 90 49 C94 56 100 60 105 66 C98 67 93 69 88 72 C80 78 72 81 66 84 C63 86 57 86 54 84 C48 81 40 78 32 72 C27 69 22 67 15 66 C20 60 26 56 30 49 C34 37 45 29 60 29Z';
        const EAR = 'M35 45 C24 35 13 19 13 5 C30 8 47 20 54 34 C51 43 43 47 35 45Z';
        return {
          back:
            limb('tail', 1, 74, 102, solid('M72 104 C88 111 108 101 109 82 C109 72 103 65 97 61 C98 72 92 78 84 84 C77 89 72 96 72 104Z', c.b, c.s, c.d,
              { inner: fill('M88 60 L114 60 L114 80 C108 76 104 82 100 76 C97 80 93 78 90 74Z', c.l) })) +
            (st >= 3 ? cape(c, st >= 4 ? stitch('M30 103 C38 101 40 105 46 103 C54 107 66 107 74 103 C80 105 82 101 90 103', c.trim) : '') : '') +
            pair((s) => limb('ear', s, 43, 42, solid(EAR, c.b, c.s, c.d, { dx: -3 * s,
              inner: fill('M37 39 C28 31 20 20 18 11 C31 15 42 24 47 34 C45 40 41 42 37 39Z', c.ear) + (st >= 5 ? fill('M8 0 L30 6 L16 20Z', c.d) : '') }) +
              (st >= 5 ? dot(26, 32, 2.6, GOLD, c.d, 1.6) : ''))),
          torso: solid(TORSO, c.b, c.s, c.d, { inner: belly(c.l) }) + feet(c.l, c.d) + (st >= 2 ? collar(c) : '') + crystal(60, st >= 2 ? 92 : 91, 0.85, c.d),
          head: solid(FOX, c.b, c.s, c.d, { dx: -4, inner:
            fill('M12 63 C32 59 44 65 53 70 C56 63 64 63 67 70 C76 65 88 59 108 63 L108 92 L12 92Z', c.l) +
            fill('M106 60 C94 66 84 76 66 86 L108 92Z', c.s, 'opacity="0.35"') +
            fill('M60 26 C55 33 55 39 60 46 C65 39 65 33 60 26Z', c.s) + gloss(42, 38, 8, 4, -28) }),
          front: fill('M56.5 67.5 C58 66 62 66 63.5 67.5 C63.5 70 61.5 71.5 60 72.5 C58.5 71.5 56.5 70 56.5 67.5Z', c.nose) +
            (st >= 4 ? pair(() => line('M34 68 L26 66 M35 71 L27 72', c.d, 1.2)) : ''),
          arms: arms(c, c.d),
        };
      },
    },

    // Little fire drake: flame crest, glowing horns, a belly lit from inside.
    ember: {
      c: { b: '#F26B48', s: '#BC3B30', l: '#FFD595', d: '#3B100F', k: '#FF9C7A', i1: '#FFD25E', i2: '#B4501A', a: '#FFAF33', y: '#FFE99A', horn: '#FFE3B0', hornS: '#E0A565' },
      face: { ex: 15.5, ey: 56, er: 9, eh: 1.02, my: 74, top: 27, mouth: 'grin', tilt: 0.28, lid: 0.14, look: 'slit', bx: 24 },
      draw(st, c) {
        // Heavy jowls and a pot belly: broad at the bottom, narrow at the brow.
        const DRAKE = 'M60 28 C76 28 87 36 89 49 C95 56 98 66 92 74 C85 82 73 84 60 84 C47 84 35 82 28 74 C22 66 25 56 31 49 C33 36 44 28 60 28Z';
        const POT = 'M60 73 C76 73 85 86 85 98 C85 107 74 111 60 111 C46 111 35 107 35 98 C35 86 44 73 60 73Z';
        return {
          back:
            limb('tail', 1, 72, 102,
              (st >= 3 ? `<g class="flame">${flat('M98 90 C89 85 90 75 98 65 C99 72 108 75 107 84 C106 90 102 92 98 90Z', c.a, c.d, 2.4)}${fill('M99 88 C95 84 96 79 99 75 C100 79 104 81 103 85 C102 88 101 89 99 88Z', c.y)}</g>` : '') +
              solid('M70 106 C86 112 102 106 104 93 C105 88 101 85 97 86 C97 93 90 96 78 93Z', c.b, c.s, c.d)) +
            (st >= 4 ? pair((s) => limb('wing', s, 44, 88, solid('M46 84 C34 74 20 72 8 80 C14 82 16 87 15 93 C21 90 26 93 27 99 C33 94 40 94 46 97Z', c.a, c.s, c.d,
              { dx: -2 * s, dy: -3, inner: line('M44 87 L15 80 M44 90 L28 97', c.d, 1.4, 'opacity="0.45"') }))) : '') +
            `<g transform="translate(60 40) scale(${st >= 5 ? 1.14 : 0.8 + st * 0.05}) translate(-60 -40)"><g class="flame">` +
            flat('M60 5 C55 15 46 17 47 27 C41 24 39 18 41 13 C32 21 32 32 38 42 L82 42 C88 32 87 20 78 13 C80 21 77 25 72 26 C73 16 67 11 60 5Z', c.a, c.d, W) +
            fill('M60 15 C57 22 52 25 53 33 C48 32 46 29 45 26 C42 32 44 38 48 42 L72 42 C76 38 78 32 75 25 C74 29 71 32 67 32 C68 25 64 21 60 15Z', c.y) + '</g></g>',
          torso: solid(POT, c.b, c.s, c.d, { inner: belly(c.l, 98, 18, 15) + line('M48 90 Q60 95 72 90 M47 103 Q60 108 73 103', c.s, 1.2, 'opacity="0.5"') }) +
            feet(c.b, c.d) + crystal(60, 97, 0.85, c.d),
          head: (st >= 2 ? pair((s) => solid('M39 40 C29 37 21 28 21 15 C30 18 41 25 47 33Z', c.horn, c.hornS, c.d,
              { dx: -2 * s, dy: -2, w: 2.5, inner: line('M26 26 L34 22 M31 33 L40 28', c.hornS, 1.6) })) : '') +
            solid(DRAKE, c.b, c.s, c.d, { dx: -4, dy: -5, inner: oval(60, 82, 25, 14, c.l) + gloss(42, 38, 8, 4, -28) +
              (st >= 3 ? pair(() => line('M31 61 q3 3 6 0 M34 66 q3 3 6 0', c.s, 1.7)) : '') +
              (st >= 5 ? fill('M60 30 L64 37 L60 44 L56 37Z', c.a) : '') }),
          front: pair(() => oval(57.5, 68, 1, 0.8, c.d)),
          arms: arms(c, c.a),
        };
      },
    },

    // Scholar owl: wide facial disc, strong brows, wings for arms.
    owl: {
      c: { b: '#A5866C', s: '#755843', l: '#F6E8D2', d: '#2B1B14', k: '#E8A58F', i1: '#FFC94D', i2: '#C26A12', a: '#F2A93B', brow: '#5B4031', cloth: '#5B4A86', clothS: '#40335F', trim: GOLD },
      face: { ex: 14.5, ey: 56, er: 11.6, eh: 1, my: null, top: 27, tilt: 0, lid: 0.16 },
      draw(st, c) {
        const WING = 'M46 80 C34 81 26 92 27 105 C35 106 46 101 50 91 C52 84 51 79 46 80Z';
        return {
          back: pair((s) => limb('ear', s, 42, 38, solid(st >= 3 ? 'M36 43 C27 34 20 22 19 9 C32 13 46 21 54 32Z' : 'M37 42 C30 34 26 26 25 17 C34 20 46 25 53 32Z', c.b, c.s, c.d,
            { dx: -3 * s, inner: line('M28 21 L42 35 M35 21 L46 32', c.s, 1.6) }), 0.45)),
          torso: solid('M60 72 C76 72 84 85 84 97 C84 107 74 111 60 111 C46 111 36 107 36 97 C36 85 44 72 60 72Z', c.b, c.s, c.d, { inner: belly(c.l, 98, 17, 16) +
              (st >= 2 ? line('M50 98 q3 3 6 0 M64 98 q3 3 6 0 M50 104 q3 3 6 0 M64 104 q3 3 6 0 M57 107 q3 3 6 0', c.b, 1.6) : '') }) +
            pair(() => flat('M44 110 C44 107 47 106 50 106 C54 106 56 108 56 110 C56 112.5 44 112.5 44 110Z', c.a, c.d, 2)) +
            (st >= 4 ? collar(c) : line('M42 82 Q60 96 78 82', c.d, 1.8)) + crystal(60, 90, 0.8, c.d),
          head: solid(HEAD, c.b, c.s, c.d, { dx: -4, inner:
            pair(() => oval(45.5, 57, 17, 18, c.l)) + fill('M60 24 L69 40 L60 54 L51 40Z', c.s) + gloss(38, 38, 6, 3, -35) }),
          front: solid('M55 65 C57 63 63 63 65 65 C65 70 62 75 60 77 C58 75 55 70 55 65Z', c.a, '#C9761E', c.d, { dx: -1.5, dy: -1, w: 2 }) +
            (st >= 5 ? `<circle cx="74" cy="56" r="14.5" fill="none" ${stroke(GOLD, 2)}/>` + line('M88 60 C93 68 90 76 84 82', GOLD, 1.4) : ''),
          arms: pair((s) => limb('arm', s, 47, 84, solid(WING, c.b, c.s, c.d, { dx: -2 * s, dy: -2,
            inner: line('M30 98 q4 -1 6 -6 M36 101 q5 -3 7 -9', c.d, 1.4, 'opacity="0.5"') }), 0.8)),
        };
      },
    },

    // Playful flame-spirit: one flowing drop with ribbon arms and a bright heart.
    wisp: {
      flying: true,
      c: { b: '#58DDB2', s: '#23997F', l: '#D9FFF1', d: '#083C35', k: '#A5F7DA', i1: '#9CFFE0', i2: '#0D6E68', a: '#B9F9E1', brow: '#0E5F53' },
      face: { ex: 14.5, ey: 53, er: 7, eh: 1.55, my: 70, top: 21, tilt: 0, lid: 0, look: 'bead', bx: 23 },
      draw(st, c) {
        const RIBBON = 'M33 64 C23 61 12 68 11 82 C17 78 22 80 25 87 C32 85 38 79 39 72 C39 67 37 65 33 64Z';
        return {
          back:
            (st >= 5 ? `<g class="particle"><ellipse cx="60" cy="13" rx="21" ry="5.5" fill="none" ${stroke(c.d, 5)} data-sil="line"/><ellipse cx="60" cy="13" rx="21" ry="5.5" fill="none" ${stroke(GOLD, 2.2)}/></g>` : '') +
            `<g class="flame">${flat('M50 28 C45 17 55 13 53 3 C64 7 74 17 69 29Z', c.a, c.d, 2.5)}</g>` +
            (st >= 3 ? pair((s) => limb('ear', s, 37, 35, solid('M31 41 C22 35 17 25 19 13 C28 17 39 24 44 32Z', c.b, c.s, c.d, { dx: -2 * s, dy: -3 }))) : ''),
          torso: '',
          head: solid('M60 20 C82 20 95 37 95 57 C95 77 82 87 73 92 C67 96 67 103 75 109 C60 113 47 105 46 92 C33 86 25 75 25 57 C25 37 38 20 60 20Z', c.b, c.s, c.d,
            { dx: -5, dy: -5, inner: oval(60, 84, 21, 14, c.l, 'opacity="0.7"') + gloss(41, 33, 9, 4.5, -32) + (st >= 4 ? line('M36 78 C44 84 40 92 50 98 M84 74 C78 80 82 86 72 90', c.a, 2, 'opacity="0.8"') : '') }),
          front: crystal(60, 83, 0.8, c.d) +
            (st >= 2 ? `<g class="particle">${dot(14, 46, 3.2, c.a, c.d)}${dot(106, 38, 2.6, c.a, c.d)}${st >= 4 ? dot(107, 92, 3, GOLD, c.d) : ''}</g>` : ''),
          arms: pair((s) => limb('arm', s, 36, 70, solid(RIBBON, c.b, c.s, c.d, { dx: -2 * s, dy: -3 }), 0.7)),
        };
      },
    },

    // Stone guardian: interlocking plates, light in the seams, moss with age.
    golem: {
      c: { b: '#9BACBF', s: '#65778C', l: '#D2DDE8', d: '#1C2732', k: null, i1: '#8FEAFF', i2: '#1C6E94', brow: '#4B5C6E', moss: '#7FBF6A', mossS: '#4C8A48' },
      face: { ex: 17, ey: 58, er: 8, eh: 0.82, my: 73, top: 28, mouth: 'flat', tilt: 0, lid: 0.14, look: 'lamp' },
      draw(st, c) {
        const seam = (d) => `<path d="${d}" fill="none" ${stroke(c.d, 3)}/><path d="${d}" fill="none" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" style="stroke:var(--core,${MINT})"/>`;
        const FIST = 'M42 80 L33 82 Q27 84 26 92 L25 100 Q26 107 33 107 L40 106 Q46 104 46 97 L48 86 Q48 80 42 80Z';
        return {
          back: (st >= 5 ? pair((s) => solid('M32 82 L18 66 L20 80 L10 78 L24 94Z', '#A8F2E4', '#3FA9A2', c.d, { dx: -2 * s, dy: -2, w: 2.4 })) : ''),
          torso: pair(() => flat('M42 104 L56 104 L57 112 L40 112Z', c.s, c.d, 2.4)) +
            solid('M44 77 L76 77 Q84 79 84 89 L83 102 Q82 108 75 108 L45 108 Q38 108 37 102 L36 89 Q36 79 44 77Z', c.b, c.s, c.d,
              { inner: (st >= 3 ? seam('M38 92 L47 95 L45 104 M82 90 L74 95 L77 103') : '') }) + crystal(60, 94, 1, c.d),
          head: solid('M38 30 L80 28 Q92 29 94 42 L95 67 Q94 81 81 82 L40 83 Q27 82 26 69 L26 43 Q27 31 38 30Z', c.b, c.s, c.d, { dx: -5, dy: -5, inner:
            fill('M24 26 L62 26 L54 38 L38 40 L30 52 L22 52Z', c.l) + fill('M24 74 L48 78 L46 88 L24 88Z', c.s, 'opacity="0.7"') +
            (st >= 2 ? seam('M96 44 L86 47 L83 41 L76 38') : '') + (st >= 4 ? seam('M24 66 L32 68 L35 76') : '') }),
          front: (st >= 3 ? solid('M29 38 C27 27 39 22 46 27 C52 18 66 18 71 25 C80 20 92 27 92 39 C86 36 82 43 75 38 C69 45 62 38 56 40 C48 46 40 38 29 38Z', c.moss, c.mossS, c.d, { dx: -2, dy: -4 }) : '') +
            (st >= 4 ? leaf(64, 24, 18, 0.85, '#A6DB83', c.d) + leaf(58, 24, -26, 0.7, '#8CCB72', c.d) : ''),
          arms: pair((s) => limb('arm', s, 41, 85, solid(FIST, c.b, c.s, c.d, { dx: -3 * s, dy: -3, inner: line('M24 97 L48 96', c.d, 1.8, 'opacity="0.6"') }), 0.85)),
        };
      },
    },

    // Quiet philosopher in a tattered cloak: only its eyes show.
    wraith: {
      flying: true,
      c: { b: '#8268DA', s: '#4F3A9E', l: '#D6C8FF', d: '#190E36', k: '#6B4FC0', w: '#E9E0FF', skin: '#251848', i1: '#D9B8FF', i2: '#7B3FD6', brow: '#8268DA', mouth: '#D6C8FF' },
      face: { ex: 12.5, ey: 57, er: 8.8, eh: 0.85, my: null, top: 20, lid: 0.16, tilt: 0.36, look: 'glow' },
      draw(st, c) {
        // One drifting piece of cloth: the hood's tip curls left, the hem trails right.
        const CLOAK = 'M58 9 C65 15 71 20 80 27 C92 36 96 50 94 64 C92 77 84 84 82 93 C80 101 85 106 92 107 C84 113 74 111 70 104 C68 110 63 115 55 115 C57 111 56 107 53 103 C48 108 40 109 33 105 C39 103 41 98 38 91 C34 83 26 76 25 62 C24 44 32 33 42 26 C49 20 52 13 47 5 C52 4 55 6 58 9Z';
        const SLEEVE = 'M37 78 C27 79 18 87 16 99 C22 96 27 98 31 103 C38 98 43 91 43 84 C43 79 41 77 37 78Z';
        return {
          back: (st >= 5 ? pair((s) => `<g class="particle">${solid('M9 44 L14 33 L19 44 L14 55Z', '#C9F6FF', '#7E9CF0', c.d, { dx: -2 * s, dy: -2, w: 2 })}</g>`) : ''),
          torso: '',
          head: solid(CLOAK, c.b, c.s, c.d,
              { dx: -5, dy: -4, inner: line('M46 84 C50 92 46 98 52 104 M74 84 C70 92 76 98 71 105 M60 84 C63 92 58 98 61 110', c.d, 1.6, 'opacity="0.35"') + gloss(40, 34, 9, 4, -40) }) +
            fill('M60 32 C78 32 87 44 87 58 C87 72 75 80 60 80 C45 80 33 72 33 58 C33 44 42 32 60 32Z', c.s) +
            fill('M60 35 C76 35 84 46 84 58 C84 70 73 77 60 77 C47 77 36 70 36 58 C36 46 44 35 60 35Z', c.skin) +
            line('M60 35 C76 35 84 46 84 58 C84 70 73 77 60 77 C47 77 36 70 36 58 C36 46 44 35 60 35Z', c.d, 2.2) +
            (st >= 3 ? stitch('M60 28 C80 28 90 42 90 58 C90 74 77 83 60 83 C43 83 30 74 30 58 C30 42 40 28 60 28Z', c.l) : ''),
          front: crystal(60, 26, 0.7, c.d) + (st >= 4 ? pair(() => fill('M48 88 l1.6 3.4 l3.6 .5 l-2.6 2.5 l.6 3.6 l-3.2 -1.7 l-3.2 1.7 l.6 -3.6 l-2.6 -2.5 l3.6 -.5Z', GOLD)) : ''),
          arms: st >= 2 ? pair((s) => limb('arm', s, 39, 82, solid(SLEEVE, c.b, c.s, c.d, { dx: -2 * s, dy: -3 }), 0.8)) : '',
        };
      },
    },

    // Rabbit of the night hours: the crystal rests in a crescent moon.
    moonhare: {
      c: { b: '#C3C8EC', s: '#8A90C6', l: '#F7F6FF', d: '#1F1E45', k: '#F2A9C6', i1: '#F9E7A0', i2: '#5D58B8', nose: '#D77FA3',
        moon: '#FFE9AE', moonS: '#DDB66A', cloth: '#3A3F80', clothS: '#292C5E', trim: '#F7E3A3', ear: '#EDB4CE' },
      face: { ex: 15.5, ey: 58, er: 9.4, eh: 1.24, my: 74, top: 28, mouth: 'w', tilt: 0.06, lid: 0.24, lash: true, bx: 19 },
      draw(st, c) {
        // An upright egg of a head, fullest at the cheeks.
        const HARE = 'M60 29 C75 29 86 40 88 54 C92 64 88 75 79 80 C72 83 48 83 41 80 C32 75 28 64 32 54 C34 40 45 29 60 29Z';
        const EAR = 'M41 42 C28 35 17 20 18 1 C33 5 48 19 52 34 C51 41 46 44 41 42Z';
        const stars = 'M36 96 l.1 0 M46 104 l.1 0 M84 97 l.1 0 M73 105 l.1 0 M31 105 l.1 0 M89 105 l.1 0';
        return {
          back:
            limb('tail', 1, 76, 102, solid('M74 106 C70 98 78 91 84 94 C88 89 98 92 97 99 C102 104 95 112 88 109 C83 113 76 111 74 106Z', c.l, c.b, c.d, { dx: -2, dy: -3 })) +
            (st >= 4 ? cape(c, line(stars, c.trim, 2.2)) : '') +
            pair((s) => limb('ear', s, 46, 40, solid(EAR, c.b, c.s, c.d, { dx: -3 * s, inner: fill('M42 37 C32 30 23 19 23 7 C34 12 44 22 47 34 C46 38 44 39 42 37Z', c.ear) }))),
          torso: solid(TORSO, c.b, c.s, c.d, { inner: belly(c.l) }) + feet(c.l, c.d) +
            (st >= 2 ? solid('M42 80 C50 84 70 84 78 80 C82 84 78 88 80 91 C74 90 73 95 68 93 C65 98 60 97 58 94 C53 98 49 95 48 92 C43 94 40 90 41 88 C37 86 38 82 42 80Z', c.l, c.b, c.d, { dx: -1, dy: -3, w: 2.3 }) : ''),
          head: solid(HARE, c.b, c.s, c.d, { dx: -4, inner: oval(60, 76, 17, 12, c.l) + gloss(41, 39, 7, 3.6, -30) +
            (st >= 3 ? line('M33 66 l.1 0 M37 70 l.1 0 M32 72 l.1 0 M87 66 l.1 0 M83 70 l.1 0 M88 72 l.1 0', '#fff', 2.2) : '') }),
          front: solid(st >= 3 ? 'M45 14 C45 32 75 32 75 14 C84 42 36 42 45 14Z' : 'M49 20 C49 32 71 32 71 20 C78 40 42 40 49 20Z', c.moon, c.moonS, c.d, { dx: -2, dy: -2, w: 2.4 }) +
            crystal(60, st >= 3 ? 20 : 24, 0.62, c.d) + (st >= 5 ? pair(() => `<g class="particle">${dot(9, 60, 2.8, c.moon, c.d)}</g>`) : '') +
            fill('M57 68.5 C58 67 62 67 63 68.5 C63 70.5 61 71.5 60 72.3 C59 71.5 57 70.5 57 68.5Z', c.nose),
          arms: arms(c, c.l),
        };
      },
    },

    // Small forest guardian: wooden antlers that leaf and finally flower.
    mossling: {
      c: { b: '#9CC476', s: '#64904F', l: '#F1F4CE', d: '#1F2C18', k: '#E9A787', i1: '#FFD36E', i2: '#A05A1C', nose: '#5C3B28', wood: '#A97850', woodS: '#74492F', leaf: '#7DB35C', leaf2: '#B9DA7C', petal: '#FFD9E4' },
      face: { ex: 18, ey: 56, er: 7.8, eh: 1.18, my: 74.5, top: 28, mouth: 'w', tilt: 0.1, lid: 0.06, look: 'bead', bx: 17 },
      draw(st, c) {
        // A fawn: broad brow, small chin, dark eyes set far apart.
        const FAWN = 'M60 28 C78 28 92 38 92 53 C92 66 79 75 72 80 C67 84 53 84 48 80 C41 75 28 66 28 53 C28 38 42 28 60 28Z';
        const small = 'M42 36 C41 29 36 25 31 21 C36 19 41 21 44 25 C47 28 50 31 51 35Z';
        const big = 'M43 37 C42 29 37 26 29 25 C22 24 17 19 17 11 C23 13 26 17 31 18 C30 12 32 6 38 2 C39 10 40 16 44 21 C48 26 51 30 52 36Z';
        return {
          back:
            limb('tail', 1, 76, 100, leaf(80, 102, 62, 1.35, c.leaf, c.d)) +
            pair((s) => limb('ear', s, 34, 48, solid('M35 53 C22 55 11 48 7 37 C20 34 33 37 39 44Z', c.b, c.s, c.d, { dx: -2 * s, dy: -3, inner: fill('M33 50 C24 50 16 46 13 41 C22 39 30 42 34 46Z', c.l) }))) +
            pair((s) => solid(st >= 3 ? big : small, c.wood, c.woodS, c.d, { dx: -2 * s, dy: -2, w: 2.5 }) +
              (st >= 2 ? leaf(st >= 3 ? 18 : 32, st >= 3 ? 13 : 22, -38, 0.6, c.leaf2, c.d) : '') +
              (st >= 4 ? leaf(37, 5, 24, 0.5, c.leaf, c.d) : '')),
          torso: solid(TORSO, c.b, c.s, c.d, { inner: belly(c.l) }) + feet(c.woodS, c.d) +
            (st >= 3 ? [[42, 82, 214], [78, 82, 146], [50, 83, 196], [70, 83, 164]].map((p) => leaf(p[0], p[1], p[2], 0.95, c.leaf, c.d)).join('') : '') +
            (st >= 2 ? [0, 72, 144, 216, 288].map((a) => leaf(60, 91, a, 0.62, st >= 5 ? c.petal : c.leaf2, c.d)).join('') : '') + crystal(60, 91, 0.72, c.d),
          head: solid(FAWN, c.b, c.s, c.d, { dx: -4, inner:
            fill('M24 62 C36 56 46 62 54 67 C57 62 63 62 66 67 C74 62 84 56 96 62 L96 90 L24 90Z', c.l) + gloss(40, 42, 6, 3, -30) }) +
            solid('M35 38 C38 28 50 25 60 25 C70 25 82 28 85 38 C80 36 77 42 72 38 C69 44 64 41 60 45 C56 41 51 44 48 38 C43 42 40 36 35 38Z', c.leaf, c.s, c.d, { dx: -2, dy: -4, w: 2.2 }),
          front: fill('M56.5 68 C58 66.5 62 66.5 63.5 68 C63.5 70.5 61.5 71.5 60 72.4 C58.5 71.5 56.5 70.5 56.5 68Z', c.nose) +
            (st >= 5 ? pair(() => [0, 72, 144, 216, 288].map((a) => leaf(41, 25, a, 0.34, c.petal, c.d)).join('') + dot(41, 25, 1.8, GOLD, c.d, 1.2)) : ''),
          arms: arms(c, c.woodS),
        };
      },
    },

    // Axolotl: feathery teal gills, broad smile, pearls.
    frillfin: {
      c: { b: '#FBB9CC', s: '#D98AA9', l: '#FFF0F3', d: '#43172E', k: '#FF8FA8', i1: '#8DF0EA', i2: '#1F7C93', a: '#67D7DA', aS: '#3A9CB0', brow: '#A3506F', pearl: '#FFFDF6' },
      face: { ex: 21, ey: 57, er: 6.2, eh: 1.08, my: 69, top: 30, tilt: 0, lid: 0, mouth: 'wide', look: 'bead', bx: 25 },
      draw(st, c) {
        const WIDE = 'M60 30 C82 30 97 41 97 57 C97 73 80 82 60 82 C40 82 23 73 23 57 C23 41 38 30 60 30Z';
        const frill = (d, vein, s) => solid(d, c.a, c.aS, c.d, { dx: -2 * s, dy: -2, w: 2.4, inner: line(vein, c.aS, 1.6) });
        return {
          back:
            limb('tail', 1, 74, 101, solid('M71 105 C88 113 108 104 113 86 C113 79 108 73 101 71 C101 82 92 88 77 91Z', c.b, c.s, c.d,
              { inner: fill('M92 70 L118 70 L118 98 C106 98 100 90 100 82Z', c.a) + line('M103 77 L109 90 M101 83 L103 96', c.aS, 1.5) })) +
            (st >= 3 ? solid('M50 36 C48 24 55 14 67 11 C65 19 71 25 71 36Z', c.a, c.aS, c.d, { dx: -2, dy: -2 }) : '') +
            pair((s) => limb('ear', s, 33, 53,
              frill('M37 44 C26 42 14 33 11 20 C24 19 37 28 43 38Z', 'M17 25 L36 41', s) +
              (st >= 2 ? frill('M31 65 C21 71 10 71 3 64 C12 57 24 55 33 58Z', 'M10 65 L30 61', s) : '') +
              frill('M31 55 C19 57 8 51 3 40 C16 37 29 42 35 49Z', 'M10 44 L30 52', s), 0.6)),
          torso: solid(TORSO, c.b, c.s, c.d, { inner: belly(c.l) }) + feet(c.b, c.d) +
            (st >= 4 ? [[44, 82], [49, 86.5], [54.5, 89], [60, 90], [65.5, 89], [71, 86.5], [76, 82]].map((p) => dot(p[0], p[1], 2.7, c.pearl, c.d, 1.5)).join('') : ''),
          head: solid(WIDE, c.b, c.s, c.d, { dx: -4, inner: oval(60, 82, 24, 13, c.l) + gloss(40, 40, 8, 3.6, -26) +
            (st >= 3 ? line('M47 36 l.1 0 M72 35 l.1 0 M78 40 l.1 0', c.s, 3) : '') }),
          front: crystal(60, 41, 0.62, c.d) + (st >= 5 ? `<g class="particle">${dot(17, 88, 3.6, '#D8FBFF', c.d)}${dot(24, 98, 2.4, '#D8FBFF', c.d)}${dot(104, 28, 3.4, '#D8FBFF', c.d)}</g>` : ''),
          arms: arms(c, c.s),
        };
      },
    },

    // Velvet bat wrapped in its own night sky.
    duskwing: {
      flying: true,
      c: { b: '#7A659F', s: '#4C3C70', l: '#E3D3F4', d: '#150D26', k: '#E58AA0', i1: '#FFC38A', i2: '#C4465A', nose: '#2A1836', wing: '#54418A', wingS: '#33265C', star: '#FFE6A6', ear: '#E79A8E', brow: '#2F2349' },
      face: { ex: 14.5, ey: 57, er: 9, eh: 1.02, my: 73, top: 28, lid: 0.22, tilt: 0.42, lash: true },
      draw(st, c) {
        const WING = 'M47 79 C36 72 19 74 8 86 C14 87 17 91 17 98 C23 94 29 97 31 104 C36 100 42 101 46 105 C51 97 53 84 47 79Z';
        return {
          back: pair((s) => limb('ear', s, 43, 40, solid('M36 45 C24 35 17 20 20 3 C25 10 31 11 36 8 C45 15 52 25 55 35Z', c.b, c.s, c.d,
            { dx: -3 * s, inner: fill('M38 40 C29 32 24 22 24 13 C29 17 34 16 37 14 C43 20 47 27 49 35Z', c.ear) }))) ,
          torso: solid(TORSO, c.b, c.s, c.d, { inner: belly(c.l) }) + feet(c.s, c.d) +
            solid('M41 79 C50 84 70 84 79 79 C84 83 80 87 83 90 C77 90 76 95 70 93 C67 98 62 97 60 94 C57 98 52 97 50 93 C44 95 43 90 37 90 C40 87 37 83 41 79Z', c.l, '#B7A2D2', c.d, { dx: -1, dy: -3, w: 2.4 }) +
            crystal(60, 91, 0.8, c.d),
          head: solid(FURRY, c.b, c.s, c.d, { dx: -4, inner: fill('M60 60 C70 52 86 54 88 64 C84 78 72 86 60 86 C48 86 36 78 32 64 C34 54 50 52 60 60Z', c.l, 'opacity="0.9"') + gloss(42, 38, 8, 4, -28) }),
          front: fill('M56 67.5 C58 65.5 62 65.5 64 67.5 C64 70 61.5 71 60 72 C58.5 71 56 70 56 67.5Z', c.nose) +
            (st >= 2 ? pair(() => fill('M54.5 74.5 L57.3 74.5 L56 78Z', '#fff', `${stroke(c.d, 0.8)}`)) : '') +
            (st >= 5 ? line('M52 33 C52 41 62 43 66 38 C61 39 57 36 57 31Z', c.star, 1, `style="fill:${c.star}"`) : ''),
          arms: pair((s) => limb('arm', s, 47, 83, solid(WING, c.wing, c.wingS, c.d, { dx: -2 * s, dy: -3, inner:
            line('M46 82 L17 95 M46 84 L31 101', c.d, 1.5, 'opacity="0.5"') +
            (st >= 3 ? line('M20 84 l.1 0 M29 81 l.1 0 M36 89 l.1 0 M27 91 l.1 0 M41 97 l.1 0', c.star, 2.3) : '') +
            (st >= 4 ? line('M20 84 L29 81 L36 89 L41 97', c.star, 0.7, 'opacity="0.8"') : '') }), 0.7)),
        };
      },
    },

    // Golden moth: soft ruff, feathered antennae, wings that look back at you.
    glowmoth: {
      flying: true,
      c: { b: '#FBE0A6', s: '#D9A85C', l: '#FFF9E6', d: '#3A2210', k: '#F5A17F', i1: '#FFB870', i2: '#6B2D3C', wing: '#F5AE57', wingS: '#C9692F', eyeA: '#5B2A4A', eyeB: '#8CE9D2', brow: '#A06A30' },
      face: { ex: 16, ey: 58, er: 10.6, eh: 1.12, my: 74, top: 28, mouth: 'small', lid: 0.02, tilt: 0.12, look: 'bead', bx: 18 },
      draw(st, c) {
        const spot = (x, y, r) => oval(x, y, r, r * 1.15, c.l) + oval(x, y, r * 0.76, r * 0.88, c.eyeA) + oval(x, y, r * 0.44, r * 0.5, c.eyeB) + oval(x - r * 0.18, y - r * 0.22, r * 0.16, r * 0.16, '#fff');
        return {
          back:
            (st >= 2 ? pair((s) => limb('wing', s, 50, 86,
              solid('M50 90 C36 88 22 93 16 104 C25 113 44 112 53 100Z', c.wing, c.wingS, c.d, { dx: -2 * s, dy: -3, inner: st >= 4 ? spot(30, 102, 5) : '' }) +
              solid(st >= 3 ? 'M50 88 C42 62 22 42 3 44 C-1 64 8 91 34 95 C42 96 48 93 50 88Z' : 'M50 88 C42 70 26 56 10 58 C7 74 14 91 35 94 C42 95 48 92 50 88Z', c.wing, c.wingS, c.d,
                { dx: -3 * s, inner: line('M50 88 L6 50 M50 88 L8 72 M50 88 L18 90', c.wingS, 1.5) + spot(st >= 3 ? 16 : 20, st >= 3 ? 67 : 76, st >= 3 ? 9 : 6.5) }))) : '') +
            pair((s) => limb('ear', s, 47, 34, solid('M49 35 C48 24 41 14 30 9 C24 6 17 8 15 12 C20 11 22 14 21 17 C25 15 28 17 28 21 C32 19 35 22 35 26 C39 25 42 30 43 37Z', c.b, c.s, c.d, { dx: -2 * s, dy: -2, w: 2.4 }))),
          torso: solid(TORSO, c.b, c.s, c.d, { inner: line('M42 98 Q60 104 78 98 M44 104 Q60 110 76 104', c.wing, 3) }) + feet(c.wingS, c.d) +
            solid('M40 79 C50 84 70 84 80 79 C86 83 82 88 86 92 C79 92 78 97 72 95 C68 101 62 99 60 96 C58 99 52 101 48 95 C42 97 41 92 34 92 C38 88 34 83 40 79Z', c.l, '#E9CF9B', c.d, { dx: -1, dy: -3, w: 2.4 }),
          head: solid(HEAD, c.b, c.s, c.d, { dx: -4, inner: oval(60, 80, 20, 12, c.l) + gloss(41, 39, 8, 4, -28) + (st >= 5 ? pair(() => line('M30 62 q3 2 5 5 M29 67 q3 1 5 4', c.wing, 1.8)) : '') }),
          front: crystal(60, 37, 0.66, c.d) + (st >= 5 ? pair(() => dot(15, 11, 2.8, c.eyeB, c.d, 1.6)) : ''),
          arms: arms(c, c.wing),
        };
      },
    },
  };

  // ── Face ──────────────────────────────────────────────────────────────────
  const eyeHeight = (f) => f.er * f.eh;

  // Growing up shows in the eyes: huge and wide open when small, narrower and
  // calmer with age.
  const EYE_SIZE = [0, 1.14, 1.07, 1, 0.97, 0.94], LID = [0, 0, 0.4, 1, 1, 1];
  const faceAt = (f, st) => Object.assign({}, f, {
    er: n2(Math.min(f.er * EYE_SIZE[st], f.ex - 1.5)), lid: n2((f.lid || 0) * LID[st] + (st === 5 ? 0.08 : 0)),
  });

  // What is inside the eye, and moves with the gaze. Each look has its own base colour.
  function pupil(look, x, cy, rx, ry, c) {
    const at = (dx, dy, w, h, col, extra) => oval(n2(x + rx * dx), n2(cy + ry * dy), n2(rx * w), n2(ry * h), col, extra);
    if (look === 'bead') return at(0, 0.5, 0.66, 0.36, c.i2) + at(0, 0.62, 0.42, 0.2, c.i1, 'opacity="0.8"') + at(-0.28, -0.36, 0.32, 0.28, '#fff') + at(0.3, 0.12, 0.13, 0.12, '#fff', 'opacity="0.85"');
    if (look === 'lamp') return at(0, 0, 0.62, 0.74, c.i2) + at(0, 0, 0.48, 0.58, c.i1) + at(0, 0, 0.24, 0.3, '#fff');
    if (look === 'glow') return at(0, 0.05, 0.6, 0.72, '#fff', 'opacity="0.55"') + at(0, 0.05, 0.34, 0.44, '#fff');
    return at(0, 0.04, 0.68, 0.8, c.i2) + at(0, 0.32, 0.5, 0.45, c.i1) +
      (look === 'slit' ? at(0, 0.02, 0.15, 0.68, '#140F1C') : at(0, 0.02, 0.33, 0.47, '#140F1C')) +
      at(-0.24, -0.32, 0.24, 0.22, '#fff') + at(0.24, 0.34, 0.12, 0.11, '#fff', 'opacity="0.9"');
  }

  function eye(s, f, c) {
    const rx = f.er, ry = eyeHeight(f), cx = 60 + s * f.ex, cy = f.ey, tilt = f.tilt, id = nextId();
    const base = f.look === 'bead' ? '#1A1222' : f.look === 'lamp' ? c.d : f.look === 'glow' ? c.i1 : c.w || '#FFFDFB';
    const p = (x, y) => `${n2(cx + x)} ${n2(cy + y)}`;
    const top = `M${p(-s * rx, ry * tilt)} C${p(-s * rx * 0.75, -ry * 1.1)} ${p(s * rx * 0.5, -ry * 1.3)} ${p(s * rx, -ry * tilt)}`;
    const shape = `${top} C${p(s * rx * 1.05, ry * 1.05)} ${p(-s * rx * 0.65, ry * 1.35)} ${p(-s * rx, ry * tilt)}Z`;
    const lidTop = n2(cy - ry * 4), lidEdge = n2(cy - ry * 0.9);
    return `<clipPath id="${id}"><path d="${shape}"/></clipPath>` + fill(shape, base) +
      `<g clip-path="url(#${id})">` +
      `<g class="rig-pupils">${pupil(f.look, cx, cy, rx, ry, c)}</g>` +
      line(top, c.d, 6.5, 'opacity="0.22"') +       // the lid's shadow on the eye
      `<g class="rig-lidskin">${fill(`M${n2(cx - rx * 1.5)} ${lidTop} L${n2(cx + rx * 1.5)} ${lidTop} L${n2(cx + rx * 1.5)} ${lidEdge} L${n2(cx - rx * 1.5)} ${lidEdge}Z`, c.skin || c.b)}` +
        line(`M${n2(cx - rx * 1.5)} ${lidEdge} L${n2(cx + rx * 1.5)} ${lidEdge}`, c.d, 2.4) + `</g>` +
      `</g>` +
      line(shape, c.d, 1.6) + line(f.lash ? `${top} L${p(s * rx * 1.22, -ry * (tilt + 0.26))}` : top, c.d, f.lash ? 3 : 2.4);
  }

  // Mouth shapes, shared by the still image and the live face.
  function mouthPath(kind, mood, y, t) {
    const o = `M56 ${y} a4 4 0 1 0 8 0 a4 4 0 1 0 -8 0`;
    if (mood === 'happy') return kind === 'wide' ? `M49 ${y - 3} q11 12 22 0` : `M52 ${y - 2} q8 9 16 0`;
    if (mood === 'sad') return `M54 ${y + 2} q6 -5 12 0`;
    if (mood === 'startled') return o;
    if (mood === 'eating') return Math.floor((t || 0) / 160) % 2 ? o : `M55 ${y} h10`;
    if (mood === 'asleep') return `M57 ${y} h6`;
    if (mood === 'think') return `M57 ${y + 1} q4 -2 7 0`;
    if (kind === 'w') return `M54.5 ${y - 1} q2.7 3.6 5.5 0 q2.7 3.6 5.5 0`;
    if (kind === 'wide') return `M50 ${y - 2} q10 7 20 0`;
    if (kind === 'smirk') return `M54 ${y - 0.5} q6 3.5 12 -2.5`;
    if (kind === 'grin') return `M50 ${y - 1.5} q10 6 20 0 M64.5 ${y + 0.8} l1.2 2.8 l1.7 -3.6`;   // one tooth shows
    if (kind === 'flat') return `M54.5 ${y} h11`;
    if (kind === 'small') return `M57.5 ${y - 0.5} q2.5 2.6 5 0`;
    return `M55 ${y - 1} q5 4 10 0`;
  }

  function face(f, c) {
    const ry = eyeHeight(f), by = n2(f.ey - ry - 3), bx = 60 - f.ex;
    return `<g class="rig-face">` +
      (c.k ? pair(() => oval(n2(60 - (f.bx || f.ex + f.er * 0.85)), n2(f.ey + ry + 3), 5, 2.8, c.k, 'opacity="0.75"')) : '') +
      `<g class="rig-eyes">${eye(-1, f, c)}${eye(1, f, c)}</g>` +
      `<path class="rig-lids" d="" fill="none" ${stroke(c.mouth || c.d, 3)} style="display:none"/>` +
      pair(() => `<g class="rig-brow" data-px="${bx}" data-py="${by}">${line(`M${n2(bx - 6)} ${n2(by + 1.5)} Q${bx} ${n2(by - 2.5)} ${n2(bx + 6)} ${n2(by + 1)}`, c.brow || c.s, 2.6)}</g>`) +
      (f.my == null ? '' : `<path class="rig-mouth" d="${mouthPath(f.mouth, 'neutral', f.my)}" fill="none" ${stroke(c.mouth || c.d, 2.3)}/>`) + `</g>`;
  }

  const shell = (top) => `<g transform="translate(0 ${top - 38})">` +
    solid('M35 46 L43 38 L51 45 L60 37 L69 45 L77 38 L85 46 C84 22 36 22 35 46Z', '#F3EDFF', '#B9A6EE', '#3B2F73', { dx: -3, dy: -3, inner: oval(50, 33, 3.4, 2.2, '#B7A4F0') + oval(70, 36, 2.6, 2, '#B7A4F0') }) + '</g>';

  function build(key, st) {
    const sp = SPECIES[key], c = sp.c, f = faceAt(sp.face, st);
    idBase = `mf-${key}${st}`; idCount = 0;
    const parts = sp.draw(st, c);
    const attrs = `data-species="${key}" data-ex="${f.ex}" data-ey="${f.ey}" data-er="${f.er}" data-my="${f.my == null ? '' : f.my}" ` +
      `data-ry="${n2(eyeHeight(f))}" data-lid="${f.lid}" data-mouth="${f.mouth || ''}"`;
    return `<svg viewBox="0 0 120 120" xmlns="http://www.w3.org/2000/svg" ${attrs}>` +
      `<g class="rig-body"><g transform="translate(60 112) scale(${SCALE[st]}) translate(-60 -112)">` +
      parts.back + parts.torso + parts.head + face(f, c) + parts.front + parts.arms + (st === 1 ? shell(f.top) : '') +
      `</g></g></svg>`;
  }

  // ── The egg ───────────────────────────────────────────────────────────────
  // Its crystal is already glowing inside. body.js reveals cracks c1..c3 as
  // hatching nears, brightens .egg-glow with warmth, shows .egg-face when petted.
  function buildEgg() {
    const ink = '#2A2058', trace = '#A592EC';
    idBase = 'mf-egg'; idCount = 0;
    return `<svg viewBox="0 0 120 120" xmlns="http://www.w3.org/2000/svg" data-egg="1"><g class="rig-body">` +
      solid('M60 14 C81 14 97 48 97 73 C97 98 81 112 60 112 C39 112 23 98 23 73 C23 48 39 14 60 14Z', '#EDE6FF', '#A995E8', ink, { dx: -6, dy: -5, w: 3, inner:
        line('M60 78 L60 50 L46 38 M52 86 L36 80 L30 64 M68 86 L84 80 L90 62 M56 96 L44 106 M64 96 L78 106', trace, 1.8) +
        [[46, 38], [30, 64], [90, 62], [44, 106], [78, 106]].map((p) => oval(p[0], p[1], 3, 3, trace)).join('') +
        `<ellipse class="egg-glow" cx="60" cy="86" rx="25" ry="22" style="fill:var(--core,${MINT});opacity:.3"/>` +
        gloss(44, 40, 6, 12, 22) }) +
      crystal(60, 86, 1.25, ink) +
      line('M40 28 l7 6 l-4 7 l8 4', ink, 2.2, 'class="crack c1" style="display:none"') +
      line('M86 42 l-8 5 l5 7 l-9 5 l4 6', ink, 2.2, 'class="crack c2" style="display:none"') +
      line('M27 68 l8 3 l6 -6 l7 6 M93 68 l-8 3 l-6 -6 l-7 6', ink, 2.4, 'class="crack c3" style="display:none"') +
      `<g class="egg-face" style="display:none">` + line('M43 58 q6 -7 12 0 M65 58 q6 -7 12 0', ink, 2.8) + line('M55 65 q5 4 10 0', ink, 2.3) +
      pair(() => oval(39, 65, 4.5, 2.8, '#F4A6B8')) + `</g></g></svg>`;
  }
  SPRITES.egg = buildEgg();

  // ── Registry: <species>_s<stage> plus the legacy keys ─────────────────────
  Object.keys(SPECIES).forEach((key) => {
    const base = PERSONALITIES[key] || PERSONALITIES.fennec || PERSONALITIES.egg || {};
    for (let st = 1; st <= 5; st++) {
      const id = `${key}_s${st}`;
      SPRITES[id] = build(key, st);
      PERSONALITIES[id] = Object.assign({}, base, {
        walkSpeed: Math.round((base.walkSpeed || 30) * (st === 1 ? 0.7 : st === 5 ? 0.8 : 1)),
        bobAmp: (base.bobAmp || 4) + (st <= 2 ? 2 : 0),
        flying: !!SPECIES[key].flying && st >= 2,
      });
    }
    SPRITES[key] = SPRITES[`${key}_s4`];
    SPRITES[`${key}_young`] = SPRITES[`${key}_s1`];
  });

  // stage 0 is the egg, stages 1 to 5 are that stage's own form.
  window.spriteKeyFor = function (species, stageIndex) {
    if (!species || !SPECIES[species] || !(stageIndex > 0)) return 'egg';
    return `${species}_s${Math.max(1, Math.min(5, stageIndex))}`;
  };
  window.MINDFUL_CREATURES = { species: Object.keys(SPECIES), build };

  // ── Posing ────────────────────────────────────────────────────────────────
  // Target angles (degrees) for a mood at time t (ms). `calm` stops the idle
  // sway, for when a game is running.
  //
  // MOVES is each species' own body language, laid over the shared pose. `idle`
  // is only used when not calm. Keep idle motion slow or in short bursts: every
  // change of outline means cutting the window again.
  const wag = (t, ms, amp, shift) => Math.sin(t / ms + (shift || 0)) * amp;
  const MOVES = {
    fennec: {    // the ears search for sound, each on its own
      idle: (t) => ({ earL: wag(t, 1300, 6), earR: wag(t, 1700, 6, 1), tail: wag(t, 1100, 7) }),
      air: () => ({ armL: 60, armR: 60, earL: -22, earR: -22, tail: 16 }),
    },
    ember: {     // heavy, proud, both fists up
      idle: (t) => ({ tail: wag(t, 1200, 8), wing: wag(t, 1000, 5) }),
      happy: (t) => ({ armL: 104 + wag(t, 150, 8), armR: 104 + wag(t, 150, 8), wing: wag(t, 150, 14) }),
      air: (t) => ({ armL: 40, armR: 40, tail: -18, wing: wag(t, 110, 24) }),
    },
    owl: {       // flaps, and tips its head tufts when curious
      happy: (t) => ({ armL: 46 + wag(t, 120, 24), armR: 46 + wag(t, 120, 24) }),
      air: (t) => ({ armL: 62 + wag(t, 110, 30), armR: 62 + wag(t, 110, 30), earL: -8, earR: -8 }),
    },
    wisp: {      // ribbons ripple, never quite together
      idle: (t) => ({ armL: 8 + wag(t, 700, 9), armR: 8 + wag(t, 700, 9, 2) }),
      happy: (t) => ({ armL: 50 + wag(t, 160, 22), armR: 50 + wag(t, 160, 22, 2) }),
      air: (t) => ({ armL: -14 + wag(t, 140, 10), armR: -14 + wag(t, 140, 10, 2), earL: -14, earR: -14 }),
    },
    golem: {     // slow and few movements
      idle: (t) => ({ armL: wag(t, 1900, 2), armR: -wag(t, 1900, 2) }),
      happy: (t) => ({ armL: 0, armR: 74 + wag(t, 300, 9) }),
      air: () => ({ armL: 34, armR: 34 }),
      startled: () => ({ armL: 16, armR: 16 }),
    },
    wraith: {    // sleeves drift and billow, it does not wave
      idle: (t) => ({ armL: 6 + wag(t, 1500, 8), armR: 6 + wag(t, 1500, 8, 1.4) }),
      happy: (t) => ({ armL: 38 + wag(t, 420, 10), armR: 38 + wag(t, 420, 10, 1.4) }),
      air: (t) => ({ armL: 30 + wag(t, 260, 8), armR: 30 + wag(t, 260, 8, 1.4) }),
    },
    moonhare: {  // one ear always hangs a little; both stream back in a leap
      idle: (t) => ({ earL: wag(t, 1600, 2), earR: -14 + wag(t, 1600, 3) }),
      air: () => ({ armL: 30, armR: 30, earL: -30, earR: -30, tail: 8 }),
    },
    mossling: {  // quick flicks of a leaf ear, a fast little tail
      idle: (t) => ({ earL: t % 3100 < 160 ? -14 : 0, earR: t % 4300 < 160 ? -14 : 0, tail: t % 5200 < 700 ? wag(t, 70, 14) : 0 }),
      air: () => ({ armL: 24, armR: 24, earL: 12, earR: 12, tail: 18 }),
    },
    frillfin: {  // gills ripple and the tail swims, as if under water
      idle: (t) => ({ earL: wag(t, 800, 7), earR: wag(t, 800, 7, 0.9), tail: wag(t, 900, 11) }),
      happy: (t) => ({ earL: wag(t, 130, 12), earR: wag(t, 130, 12, 0.9) }),
      air: (t) => ({ armL: 50, armR: 50, earL: -12 + wag(t, 120, 8), earR: -12 + wag(t, 120, 8, 0.9), tail: wag(t, 150, 16) }),
    },
    duskwing: {  // its arms are its wings: beat them low, so the face stays clear
      idle: (t) => ({ armL: 2 + wag(t, 1200, 4), armR: 2 + wag(t, 1200, 4) }),
      happy: (t) => ({ armL: 8 + wag(t, 130, 14), armR: 8 + wag(t, 130, 14) }),
      air: (t) => ({ armL: 4 + wag(t, 90, 22), armR: 4 + wag(t, 90, 22), earL: -20, earR: -20 }),
      think: () => ({ armL: 0, armR: 14 }),
      startled: () => ({ armL: 24, armR: 24 }),
      eating: (t) => ({ armL: -22 + wag(t, 110, 4), armR: -22 - wag(t, 110, 4) }),
    },
    glowmoth: {  // rests, then flutters; the antennae feel about by themselves
      idle: (t) => ({ earL: wag(t, 1100, 8), earR: wag(t, 1400, 8, 1.7), wing: t % 5600 < 800 ? wag(t, 55, 16) : wag(t, 1500, 3) }),
      happy: (t) => ({ armL: 40, armR: 40, earL: wag(t, 200, 10), earR: wag(t, 200, 10, 1.7), wing: wag(t, 55, 22) }),
      air: (t) => ({ armL: 16, armR: 16, earL: -24, earR: -24, wing: 6 + wag(t, 55, 28) }),
    },
  };

  function gesture(mood, t, calm, species) {
    const g = sharedPose(mood, t, calm), own = MOVES[species];
    const move = own && (mood === 'neutral' ? (calm ? null : own.idle) : own[mood]);
    return move ? Object.assign(g, move(t)) : g;
  }

  function sharedPose(mood, t, calm) {
    const w = calm ? 0 : Math.sin(t / 900);
    const g = { armL: 4 + w * 3, armR: 4 - w * 3, earL: w * 1.5, earR: w * 1.5, tail: calm ? 0 : Math.sin(t / 700) * 6, wing: calm ? 0 : Math.sin(t / 420) * 7,
      lid: null, brow: 0, browUp: 0 };
    if (!calm && t % 5300 < 170) g.earR += 12;                        // an ear twitch
    const wave = Math.sin(t / 110);
    if (mood === 'happy') Object.assign(g, { armL: 14, armR: 112 + wave * 14, earL: 4, earR: 4, tail: Math.sin(t / 130) * 13, browUp: 2 });
    else if (mood === 'air') Object.assign(g, { armL: 78, armR: 78, earL: -16, earR: -16, tail: -12, wing: Math.sin(t / 70) * 16, lid: 0, browUp: 2 });
    else if (mood === 'think') Object.assign(g, { armL: 4, armR: -112, earR: -30, brow: 0, browUp: 2.5, lid: 0.22 });
    else if (mood === 'startled') Object.assign(g, { armL: 42, armR: 42, earL: 7, earR: 7, tail: 14, lid: 0, browUp: 3.5 });
    else if (mood === 'sad') Object.assign(g, { armL: 0, armR: 0, earL: -24, earR: -24, tail: 10, lid: 0.32, brow: -14 });
    else if (mood === 'eating') Object.assign(g, { armL: -92 + wave * 6, armR: -92 - wave * 6, lid: 0.15 });
    else if (mood === 'asleep') Object.assign(g, { armL: 0, armR: 0, earL: -20, earR: -20, tail: 4, wing: 0, lid: 1 });
    return g;
  }

  function bind(svg) {
    const all = (s) => Array.from(svg.querySelectorAll(s));
    return {
      svg, species: svg.dataset.species, lid: +svg.dataset.lid || 0, ry: +svg.dataset.ry || 9, now: null,
      limbs: all('.rig-limb').map((el) => ({ el, k: el.dataset.k, side: el.dataset.side, px: +el.dataset.px, py: +el.dataset.py, gain: +el.dataset.gain })),
      skins: all('.rig-lidskin'), brows: all('.rig-brow').map((el) => ({ el, px: +el.dataset.px, py: +el.dataset.py })),
      lights: all('.core-light'), halos: all('.core-halo'),
    };
  }

  // Ease the pose towards gesture g. blink 1 = shut. dt null = jump there.
  function apply(r, g, dt, blink) {
    const k = dt == null || !r.now ? 1 : 1 - Math.exp(-dt * 13);
    const goal = Object.assign({}, g, { lid: g.lid == null ? r.lid : g.lid });
    if (!r.now) r.now = Object.assign({}, goal);
    Object.keys(goal).forEach((n) => { r.now[n] += (goal[n] - r.now[n]) * k; });
    const p = r.now;
    r.limbs.forEach((m) => {
      const a = m.k === 'arm' ? (m.side === 'l' ? p.armL : p.armR) : m.k === 'ear' ? (m.side === 'l' ? p.earL : p.earR) : m.k === 'wing' ? p.wing : p.tail;
      m.el.setAttribute('transform', `rotate(${(a * m.gain).toFixed(2)} ${m.px} ${m.py})`);
    });
    const lid = Math.max(p.lid, blink || 0);
    r.skins.forEach((el) => el.setAttribute('transform', `translate(0 ${(lid * r.ry * 1.8).toFixed(2)})`));
    r.brows.forEach((b) => b.el.setAttribute('transform', `translate(0 ${(-p.browUp).toFixed(2)}) rotate(${p.brow.toFixed(1)} ${b.px} ${b.py})`));
  }

  // light: 0 dim to 1 bright.
  function glow(r, light, colour) {
    r.lights.forEach((el) => { el.style.opacity = (0.1 + 0.75 * light).toFixed(2); });
    r.halos.forEach((el) => { el.style.opacity = (0.12 + 0.3 * light).toFixed(2); });
    if (colour && r.colour !== colour) { r.colour = colour; r.svg.style.setProperty('--core', colour); }
  }

  window.MindfulRig = { bind, apply, gesture, glow, mouthPath, MINT };
})();
