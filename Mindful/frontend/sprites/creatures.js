/* creatures.js — Mindful art v3: one cohesive, rigged, flat-outline style.

   Loaded after species.js and replaces its sprites. Every creature is built by
   the same builder from a small species definition, so all six share line
   weight, proportions and face construction — and every one has the same
   "rig" the body layer (body.js) animates:

     .rig-body    whole creature; squash / tilt / hop
     .rig-eyes    open eyes (scaled for blinks, widened when startled)
     .rig-pupils  moved to follow the cursor
     .rig-lids    closed / happy / sleepy eye arcs (path, d set at runtime)
     .rig-mouth   mouth (path, d set at runtime)

   Face geometry is published on the <svg> as data-ex / data-ey / data-er /
   data-my so body.js needs no per-species knowledge.

   Growth is visible: stage 1 (hatchling) is small and still wears its shell;
   each later stage is larger and adds features (st >= 2, 3, 4, 5).

   No gradients, no opacity against the background, no shadows: the desktop
   window is colour-keyed, and soft pixels would fringe.
*/
(function () {
  const SPRITES = window.MINDFUL_SPRITES || (window.MINDFUL_SPRITES = {});
  const PERSONALITIES = window.MINDFUL_PERSONALITIES || (window.MINDFUL_PERSONALITIES = {});
  const SCALE = [0, 0.70, 0.84, 0.94, 1, 1];
  const INK_EYE = '#22201E';

  const ol = (d, w) => `stroke="${d}" stroke-width="${w || 2.6}" stroke-linejoin="round" stroke-linecap="round"`;
  const P = (path, fill, d, extra) => `<path d="${path}" fill="${fill}" ${d ? ol(d) : ''} ${extra || ''}/>`;
  const E = (cx, cy, rx, ry, fill, d, extra) =>
    `<ellipse cx="${cx}" cy="${cy}" rx="${rx}" ry="${ry}" fill="${fill}" ${d ? ol(d) : ''} ${extra || ''}/>`;
  const L = (path, d, w, extra) => `<path d="${path}" fill="none" ${ol(d, w || 2)} ${extra || ''}/>`;
  const mirror = (s) => `${s}<g transform="translate(120 0) scale(-1 1)">${s}</g>`;

  const BLOB = 'M60 38 C84 38 95 58 95 77 C95 99 80 109 60 109 C40 109 25 99 25 77 C25 58 36 38 60 38Z';

  // Each species: colours + face geometry + draw(st) -> {back, body, front}
  const SPECIES = {
    ember: {
      c: { b: '#F0704A', d: '#5A1E0E', l: '#FFD9A8', a: '#FFB02E', k: '#F58FA0' },
      face: { ex: 14, ey: 66, er: 8, my: 80, top: 38 },
      draw(st, c) {
        const tall = st >= 5 ? 'translate(60 44) scale(1.12 1.28) translate(-60 -44)' : '';
        return {
          back:
            `<g transform="${tall}"><g class="flame">` +
            P('M60 10 C54 22 47 24 50 36 C42 30 43 22 45 17 C36 26 35 36 42 44 L78 44 C86 36 84 24 75 18 C77 26 73 30 69 32 C71 22 66 16 60 10Z', c.a, c.d) +
            P('M60 24 C56 31 55 34 57 41 L64 41 C66 35 63 30 60 24Z', '#FFE08A') + '</g></g>' +
            (st >= 3 ? P('M92 92 C106 90 110 78 104 68 C104 78 98 82 90 82Z', c.a, c.d, 'class="flame"') : ''),
          body:
            mirror(E(45, 107, 9, 5, '#D2542F', c.d)) + P(BLOB, c.b, c.d) + E(60, 91, 19, 13, c.l) +
            (st >= 2 ? mirror(E(26, 82, 5, 8, c.b, c.d, 'transform="rotate(14 26 82)"')) : ''),
          front:
            (st >= 4 ? mirror(P('M33 60 l3 -5 l3 5 l-3 5Z', c.a)) : '') +
            (st >= 5 ? L('M50 44 Q60 49 70 44', c.a, 2.4) : ''),
        };
      },
    },

    fennec: {
      c: { b: '#F2C078', d: '#5C3A12', l: '#FFF1D6', a: '#F4A6B8', k: '#F4A6B8' },
      face: { ex: 15, ey: 64, er: 8, my: 87, top: 36 },
      draw(st, c) {
        const ear = st === 1 ? 0.62 : st === 2 ? 0.82 : 1;
        return {
          back:
            `<g transform="translate(60 50) scale(1 ${ear}) translate(-60 -50)">` +
            mirror(P('M38 52 L22 6 Q46 16 55 42Z', c.b, c.d) + P('M38 44 L29 17 Q43 24 49 40Z', c.a) +
              (st >= 5 ? P('M22 6 L27 20 L31 12Z', c.d) : '')) + '</g>' +
            (st >= 2 ? P('M86 98 C108 100 114 78 102 66 C104 80 96 86 86 86Z', c.b, c.d) +
              P('M102 66 C106 72 105 78 101 82 C103 76 103 72 102 66Z', c.l) : ''),
          body:
            mirror(E(46, 107, 9, 5, '#E0A85C', c.d)) +
            P('M60 36 C82 36 92 54 92 74 C92 98 78 109 60 109 C42 109 28 98 28 74 C28 54 38 36 60 36Z', c.b, c.d) +
            E(60, 84, 14, 10, c.l) +
            (st >= 4 ? P('M48 98 l4 5 l4 -4 l4 5 l4 -5 l4 4 l4 -5 Q60 110 48 98Z', c.l) : ''),
          front:
            P('M56.5 77 L63.5 77 L60 81.5Z', c.d, c.d, 'stroke-width="1.5"') +
            (st >= 5 ? mirror(L('M40 82 L28 80 M40 86 L29 88', c.d, 1.4)) : ''),
        };
      },
    },

    owl: {
      c: { b: '#A98F78', d: '#3E2C1F', l: '#F3E3CF', a: '#F2A93B', k: '#E9A08C' },
      face: { ex: 14, ey: 64, er: 9, my: null, top: 34 },
      draw(st, c) {
        return {
          back: mirror(P(st >= 5 ? 'M38 48 L22 16 L52 38Z' : 'M38 46 L30 22 L50 38Z', c.b, c.d)),
          body:
            mirror(E(50, 109, 7, 3.5, c.a, c.d, 'stroke-width="2"')) +
            P('M60 34 C84 34 94 56 94 76 C94 99 80 110 60 110 C40 110 26 99 26 76 C26 56 36 34 60 34Z', c.b, c.d) +
            (st >= 2 ? mirror(P('M27 72 C18 84 20 98 31 103 C32 92 31 82 30 74Z', '#8A7260', c.d)) : '') +
            E(60, 93, 17, 13, c.l) + mirror(`<circle cx="46" cy="64" r="15" fill="${c.l}"/>`) +
            (st >= 2 ? L('M52 90 l3 3 l3 -3 M62 90 l3 3 l3 -3 M57 98 l3 3 l3 -3', c.b, 1.8) : ''),
          front:
            P('M55 73 L65 73 L60 83Z', c.a, c.d, 'stroke-width="2"') +
            (st >= 4 ? mirror(`<circle cx="46" cy="64" r="13" fill="none" ${ol(c.a, 1.8)}/>`) : ''),
        };
      },
    },

    wisp: {
      flying: true,
      c: { b: '#4FD1A5', d: '#0B4F3C', l: '#D8FFF0', a: '#B8F5DC', k: '#8EE8C8' },
      face: { ex: 14, ey: 62, er: 8.5, my: 78, top: 30 },
      draw(st, c) {
        const sprout = L('M60 30 C60 20 66 14 72 14', c.d, 2.4) + `<circle cx="75" cy="13" r="5" fill="${c.a}" ${ol(c.d, 2)}/>`;
        return {
          back:
            sprout + (st >= 3 ? `<g transform="translate(120 0) scale(-1 1)">${sprout}</g>` : '') +
            (st >= 5 ? `<ellipse cx="60" cy="24" rx="19" ry="5" fill="none" ${ol('#FFE08A', 2.4)}/>` : ''),
          body:
            P('M60 30 C82 30 94 48 94 68 C94 88 80 100 62 100 C58 106 60 112 68 114 C54 116 46 108 48 99 C34 94 26 82 26 68 C26 48 38 30 60 30Z', c.b, c.d) +
            E(60, 80, 17, 12, c.l),
          front:
            (st >= 2 ? `<g class="particle"><circle cx="18" cy="50" r="3.2" fill="${c.a}" ${ol(c.d, 1.6)}/>` +
              `<circle cx="104" cy="40" r="2.6" fill="${c.a}" ${ol(c.d, 1.6)}/>` +
              `<circle cx="105" cy="86" r="3.2" fill="${c.a}" ${ol(c.d, 1.6)}/></g>` : '') +
            (st >= 4 ? L('M54 44 C54 38 64 38 64 44 C64 48 58 48 59 44', c.d, 1.8) : ''),
        };
      },
    },

    golem: {
      c: { b: '#8FA3B8', d: '#26333F', l: '#C9D6E2', a: '#5BC8F5', k: '#B48FA8' },
      face: { ex: 15, ey: 68, er: 7.5, my: 82, top: 36 },
      draw(st, c) {
        return {
          back:
            (st >= 2 ? mirror(`<rect x="10" y="70" width="14" height="27" rx="5" fill="#73879C" ${ol(c.d)}/>`) : '') +
            (st >= 5 ? mirror(P('M26 46 L20 26 L34 40Z', c.a, c.d, 'class="golem-gem" stroke-width="2"')) : ''),
          body:
            mirror(`<rect x="34" y="101" width="20" height="10" rx="4" fill="#73879C" ${ol(c.d)}/>`) +
            P('M40 36 L80 36 Q94 38 96 54 L98 92 Q98 108 82 109 L38 109 Q22 108 22 92 L24 54 Q26 38 40 36Z', c.b, c.d) +
            P('M30 44 Q32 40 40 40 L62 40 L56 47 L31 49Z', c.l) +
            (st >= 2 ? P('M33 53 L87 53 L85 59 L35 59Z', '#73879C') : '') +
            (st >= 3 ? L('M80 62 l5 6 l-4 5 M30 88 l5 4', c.d, 1.6) : ''),
          front:
            P('M60 87 L67 95 L60 103 L53 95Z', c.a, c.d, 'class="golem-gem" stroke-width="2"') +
            (st >= 4 ? P('M38 37 Q44 27 52 35 Q58 28 66 36 Q60 41 52 39 Q44 42 38 37Z', '#7CB86A', c.d, 'stroke-width="2"') : ''),
        };
      },
    },

    wraith: {
      flying: true,
      c: { b: '#7B5FD0', d: '#24154F', l: '#D9CCFF', a: '#B79CFF', k: '#9B7FE8', m: '#D9CCFF' },
      face: { ex: 12, ey: 64, er: 7.5, my: 80, top: 24 },
      draw(st, c) {
        return {
          back:
            (st >= 2 ? mirror(P('M30 72 C16 74 12 86 18 96 C22 88 26 86 32 86Z', c.b, c.d)) : '') +
            (st >= 5 ? `<g class="wisp">` + mirror(P('M12 40 l4 -8 l4 8 l-4 8Z', c.a, c.d, 'stroke-width="1.8"')) + '</g>' : ''),
          body:
            P('M60 18 C66 28 92 34 92 66 L92 104 Q85 112 78 104 Q72 96 66 104 Q60 112 54 104 Q48 96 42 104 Q35 112 28 104 L28 66 C28 34 54 30 60 18Z', c.b, c.d) +
            E(60, 67, 25, 23, '#2E1D63') +
            (st >= 3 ? P('M36 88 Q60 98 84 88 L84 95 Q60 105 36 95Z', c.a, c.d, 'stroke-width="2"') : ''),
          front:
            (st >= 4 ? P('M60 30 l2.2 4.6 l5 .6 l-3.7 3.4 l1 5 L60 41 l-4.5 2.6 l1 -5 l-3.7 -3.4 l5 -.6Z', '#FFE08A') : ''),
        };
      },
    },
  };

  function face(f, c) {
    const eyes = [-1, 1].map((s) => {
      const x = 60 + s * f.ex;
      return `<ellipse cx="${x}" cy="${f.ey}" rx="${f.er}" ry="${f.er * 1.12}" fill="#fff" ${ol(c.d, 2)}/>`;
    }).join('');
    const pupils = [-1, 1].map((s) => {
      const x = 60 + s * f.ex, r = f.er * 0.56;
      return `<circle cx="${x}" cy="${f.ey}" r="${r}" fill="${INK_EYE}"/>` +
        `<circle cx="${x + r * 0.35}" cy="${f.ey - r * 0.35}" r="${r * 0.32}" fill="#fff"/>`;
    }).join('');
    const cheeks = mirror(E(60 - f.ex - f.er - 2, f.ey + f.er + 4, 5, 3.2, c.k));
    const mouth = f.my == null ? '' :
      `<path class="rig-mouth" d="" fill="none" ${ol(c.m || c.d, 2.4)}/>`;
    return `<g class="rig-face">${cheeks}<g class="rig-eyes">${eyes}<g class="rig-pupils">${pupils}</g></g>` +
      `<path class="rig-lids" d="" fill="none" ${ol(c.m || c.d, 2.8)} style="display:none"/>${mouth}</g>`;
  }

  const SHELL = (top) =>
    `<g transform="translate(0 ${top - 38})">` +
    P('M35 46 L43 38 L51 45 L60 37 L69 45 L77 38 L85 46 C84 22 36 22 35 46Z', '#FFF8EC', '#6B5A45') +
    E(50, 33, 3, 2, '#E6D9C2') + '</g>';

  function build(key, st) {
    const sp = SPECIES[key], c = sp.c, f = sp.face, k = SCALE[st];
    const parts = sp.draw(st, c);
    const attrs = `data-ex="${f.ex}" data-ey="${f.ey}" data-er="${f.er}" data-my="${f.my == null ? '' : f.my}"`;
    return `<svg viewBox="0 0 120 120" xmlns="http://www.w3.org/2000/svg" ${attrs}>` +
      `<g class="rig-body"><g transform="translate(60 112) scale(${k}) translate(-60 -112)">` +
      parts.back + parts.body + face(f, c) + parts.front + (st === 1 ? SHELL(f.top) : '') +
      `</g></g></svg>`;
  }

  // ── The egg ────────────────────────────────────────────────────────────────
  // Cracks c1..c3 are revealed by body.js as the embryo approaches hatching;
  // .egg-core brightens with warmth; .egg-face appears while it is being stroked.
  const EI = '#3B2F73';
  SPRITES.egg =
    `<svg viewBox="0 0 120 120" xmlns="http://www.w3.org/2000/svg" data-egg="1">` +
    `<g class="rig-body">` +
    P('M60 16 C82 16 96 50 96 74 C96 98 80 112 60 112 C40 112 24 98 24 74 C24 50 38 16 60 16Z', '#E9E1FF', EI) +
    `<ellipse class="egg-glow" cx="60" cy="74" rx="20" ry="24" fill="#FFF3C4" style="opacity:.25"/>` +
    E(42, 82, 6, 8, '#B7A4F0') + E(78, 58, 5, 7, '#B7A4F0') + E(70, 94, 4, 5, '#B7A4F0') + E(50, 38, 3.5, 5, '#B7A4F0') +
    E(45, 46, 5, 9, '#FFFFFF', null, 'transform="rotate(-22 45 46)"') +
    L('M40 30 l7 6 l-4 7 l8 4', EI, 2.2, 'class="crack c1" style="display:none"') +
    L('M84 44 l-8 5 l5 7 l-9 5 l4 6', EI, 2.2, 'class="crack c2" style="display:none"') +
    L('M30 66 l8 3 l6 -6 l7 6 l8 -5 l7 6 l8 -5 l8 5', EI, 2.4, 'class="crack c3" style="display:none"') +
    `<g class="egg-face" style="display:none">` +
    L('M45 72 q5 -6 10 0 M65 72 q5 -6 10 0', EI, 2.6) + L('M56 80 q4 3 8 0', EI, 2.2) +
    mirror(E(40, 79, 4.5, 3, '#F4A6B8')) + `</g>` +
    `</g></svg>`;

  // ── Registry: <species>_s<stage> plus the legacy keys ──────────────────────
  Object.keys(SPECIES).forEach((key) => {
    const basePers = PERSONALITIES[key] || PERSONALITIES.egg || {};
    for (let st = 1; st <= 5; st++) {
      const id = `${key}_s${st}`;
      SPRITES[id] = build(key, st);
      const young = st <= 2;
      PERSONALITIES[id] = Object.assign({}, basePers, {
        walkSpeed: Math.round((basePers.walkSpeed || 30) * (st === 1 ? 0.7 : st === 5 ? 0.8 : 1)),
        bobAmp: (basePers.bobAmp || 4) + (young ? 2 : 0),
        flying: !!SPECIES[key].flying && st >= 2,
      });
    }
    SPRITES[key] = SPRITES[`${key}_s4`];
    SPRITES[`${key}_young`] = SPRITES[`${key}_s1`];
  });

  // stage 0 → egg, stages 1..5 → that stage's own form.
  window.spriteKeyFor = function (species, stageIndex) {
    if (!species || !SPECIES[species] || !(stageIndex > 0)) return 'egg';
    return `${species}_s${Math.max(1, Math.min(5, stageIndex))}`;
  };
  window.MINDFUL_CREATURES = { species: Object.keys(SPECIES), build };
})();
