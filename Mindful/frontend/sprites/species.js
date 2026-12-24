/* species.js — SVG sprite registry, redesigned v2 for Mindful's growth system.

   All six species have been hand-crafted for clarity at 96 px, with layered
   gradients, expressive faces, and per-element animation classes (flame,
   particle, wisp, golem-gem) wired to keyframes in index.html.

   Young forms are now species-specific rather than generic — each baby has the
   most distinctive feature of its adult form, just in baby proportions.
*/

(function () {
  // ── Eye helper ─────────────────────────────────────────────────────────────
  // white sclera ring → coloured iris → dark pupil → specular highlight
  const eye = (cx, cy, r, iris, cls) =>
    `<circle cx="${cx}" cy="${cy}" r="${r + 1.1}" fill="white" opacity="0.92"/>` +
    `<circle cx="${cx}" cy="${cy}" r="${r}" fill="${iris}"/>` +
    `<circle cx="${cx}" cy="${cy}" r="${r * 0.58}" fill="#0c0a09"${cls ? ` class="${cls}"` : ''}/>` +
    `<circle cx="${cx + r * 0.28}" cy="${cy - r * 0.28}" r="${Math.max(0.9, r * 0.27)}" fill="white"/>`;

  // ── The egg (embryo) ───────────────────────────────────────────────────────
  const EGG = `<svg viewBox="0 0 120 120" fill="none" xmlns="http://www.w3.org/2000/svg">
    <defs>
      <radialGradient id="eg1" cx="40%" cy="30%" r="70%">
        <stop offset="0%" stop-color="#d4c4ff"/>
        <stop offset="50%" stop-color="#8b6de8"/>
        <stop offset="100%" stop-color="#2d1f6a"/>
      </radialGradient>
      <radialGradient id="eg2" cx="50%" cy="56%" r="42%">
        <stop offset="0%" stop-color="#fdfaff" stop-opacity="0.88"/>
        <stop offset="60%" stop-color="#b9a0ff" stop-opacity="0.28"/>
        <stop offset="100%" stop-color="#b9a0ff" stop-opacity="0"/>
      </radialGradient>
    </defs>
    <ellipse cx="60" cy="67" rx="34" ry="43" fill="url(#eg1)"/>
    <ellipse cx="60" cy="67" rx="34" ry="43" fill="none" stroke="#b0a0f0" stroke-width="1" opacity="0.35"/>
    <ellipse cx="60" cy="65" rx="17" ry="20" fill="url(#eg2)" class="egg-core"/>
    <ellipse cx="50" cy="49" rx="6.5" ry="9.5" fill="white" opacity="0.2"/>
    <ellipse cx="48" cy="47" rx="3" ry="4.5" fill="white" opacity="0.22"/>
  </svg>`;

  // ── EMBER — Fire Spirit ────────────────────────────────────────────────────
  const EMBER = `<svg viewBox="0 0 120 120" xmlns="http://www.w3.org/2000/svg">
    <defs>
      <radialGradient id="em1" cx="44%" cy="36%" r="65%">
        <stop offset="0%" stop-color="#fde68a"/>
        <stop offset="30%" stop-color="#f97316"/>
        <stop offset="72%" stop-color="#dc2626"/>
        <stop offset="100%" stop-color="#7f1d1d"/>
      </radialGradient>
      <radialGradient id="em2" cx="50%" cy="45%" r="50%">
        <stop offset="0%" stop-color="#fed7aa" stop-opacity="0.65"/>
        <stop offset="100%" stop-color="#fed7aa" stop-opacity="0"/>
      </radialGradient>
      <radialGradient id="em3" cx="50%" cy="50%" r="50%">
        <stop offset="0%" stop-color="#fde68a" stop-opacity="0.28"/>
        <stop offset="100%" stop-color="#fde68a" stop-opacity="0"/>
      </radialGradient>
    </defs>
    <ellipse cx="60" cy="68" rx="38" ry="34" fill="url(#em3)"/>
    <path d="M47 90 Q37 108 44 117 Q49 120 51 111 Q43 103 54 94Z" fill="#f97316" class="flame"/>
    <path d="M60 93 Q57 113 64 118 Q69 120 70 111 Q63 105 65 96Z" fill="#fbbf24" class="flame"/>
    <path d="M73 90 Q83 108 76 117 Q71 120 69 111 Q77 103 66 94Z" fill="#f97316" class="flame"/>
    <path d="M40 64 Q16 46 14 70 Q18 84 40 74Z" fill="#ef4444"/>
    <path d="M40 64 Q20 52 20 64" fill="none" stroke="#fca5a5" stroke-width="1.2" opacity="0.65"/>
    <path d="M40 68 Q18 58 18 70" fill="none" stroke="#fca5a5" stroke-width="1" opacity="0.5"/>
    <path d="M80 64 Q104 46 106 70 Q102 84 80 74Z" fill="#ef4444"/>
    <path d="M80 64 Q100 52 100 64" fill="none" stroke="#fca5a5" stroke-width="1.2" opacity="0.65"/>
    <path d="M80 68 Q102 58 102 70" fill="none" stroke="#fca5a5" stroke-width="1" opacity="0.5"/>
    <ellipse cx="60" cy="70" rx="22" ry="26" fill="url(#em1)"/>
    <ellipse cx="60" cy="74" rx="11" ry="13" fill="url(#em2)"/>
    <path d="M53 46 Q50 30 54 21 Q57 32 56 27 Q58 18 60 25 Q62 18 64 27 Q63 32 66 21 Q70 30 67 46Z" fill="#fbbf24" class="flame"/>
    <path d="M47 52 Q43 36 48 26 Q51 38 50 50Z" fill="#f97316" opacity="0.85" class="flame"/>
    <path d="M73 52 Q77 36 72 26 Q69 38 70 50Z" fill="#f97316" opacity="0.85" class="flame"/>
    ${eye(52, 63, 5, '#b45309', 'eye eye-l')}
    ${eye(68, 63, 5, '#b45309', 'eye eye-r')}
    <path d="M56 73 Q60 77 64 73" stroke="#7f1d1d" stroke-width="1.8" fill="none" stroke-linecap="round"/>
  </svg>`;

  // ── FENNEC — Desert Fox ────────────────────────────────────────────────────
  const FENNEC = `<svg viewBox="0 0 120 120" xmlns="http://www.w3.org/2000/svg">
    <defs>
      <radialGradient id="fn1" cx="44%" cy="38%" r="64%">
        <stop offset="0%" stop-color="#fef3c7"/>
        <stop offset="52%" stop-color="#f59e0b"/>
        <stop offset="100%" stop-color="#b45309"/>
      </radialGradient>
      <radialGradient id="fn2" cx="50%" cy="36%" r="65%">
        <stop offset="0%" stop-color="#fde68a"/>
        <stop offset="100%" stop-color="#d97706"/>
      </radialGradient>
      <radialGradient id="fn3" cx="30%" cy="30%" r="70%">
        <stop offset="0%" stop-color="#fef9c3"/>
        <stop offset="100%" stop-color="#f59e0b"/>
      </radialGradient>
    </defs>
    <ellipse cx="87" cy="90" rx="16" ry="11" fill="url(#fn3)" transform="rotate(-20 87 90)"/>
    <ellipse cx="87" cy="90" rx="7" ry="5" fill="#fffbeb" opacity="0.75" transform="rotate(-20 87 90)"/>
    <ellipse cx="60" cy="87" rx="22" ry="20" fill="url(#fn2)"/>
    <ellipse cx="60" cy="91" rx="12" ry="12" fill="#fffbeb" opacity="0.38"/>
    <path d="M44 40 L34 1 L58 34Z" fill="#f59e0b"/>
    <path d="M76 40 L86 1 L62 34Z" fill="#f59e0b"/>
    <path d="M45 38 L38 8 L55 32Z" fill="#fecdd3" opacity="0.78"/>
    <path d="M75 38 L82 8 L65 32Z" fill="#fecdd3" opacity="0.78"/>
    <circle cx="60" cy="54" r="25" fill="url(#fn1)"/>
    <ellipse cx="39" cy="60" rx="8" ry="6" fill="#fed7aa" opacity="0.52"/>
    <ellipse cx="81" cy="60" rx="8" ry="6" fill="#fed7aa" opacity="0.52"/>
    <circle cx="50" cy="50" r="8.5" fill="#0c0a09"/>
    <circle cx="50" cy="50" r="6.5" fill="#1c1917"/>
    <circle cx="52.6" cy="47.4" r="2.6" fill="white"/>
    <circle cx="70" cy="50" r="8.5" fill="#0c0a09"/>
    <circle cx="70" cy="50" r="6.5" fill="#1c1917"/>
    <circle cx="72.6" cy="47.4" r="2.6" fill="white"/>
    <ellipse cx="60" cy="62" rx="5.5" ry="4" fill="#fde68a" opacity="0.52"/>
    <ellipse cx="60" cy="61" rx="2.8" ry="2.2" fill="#78350f"/>
    <path d="M57 64 Q60 68 63 64" stroke="#92400e" stroke-width="1.6" fill="none" stroke-linecap="round"/>
    <line x1="32" y1="59" x2="50" y2="62" stroke="#78350f" stroke-width="0.85" opacity="0.42"/>
    <line x1="32" y1="62" x2="50" y2="63.5" stroke="#78350f" stroke-width="0.85" opacity="0.42"/>
    <line x1="88" y1="59" x2="70" y2="62" stroke="#78350f" stroke-width="0.85" opacity="0.42"/>
    <line x1="88" y1="62" x2="70" y2="63.5" stroke="#78350f" stroke-width="0.85" opacity="0.42"/>
  </svg>`;

  // ── OWL — Patient Observer ─────────────────────────────────────────────────
  const OWL = `<svg viewBox="0 0 120 120" xmlns="http://www.w3.org/2000/svg">
    <defs>
      <linearGradient id="ow1" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="#d6d3d1"/>
        <stop offset="100%" stop-color="#3d3834"/>
      </linearGradient>
      <radialGradient id="ow2" cx="50%" cy="58%" r="55%">
        <stop offset="0%" stop-color="#f5f0eb"/>
        <stop offset="100%" stop-color="#f5f0eb" stop-opacity="0"/>
      </radialGradient>
      <radialGradient id="ow3" cx="35%" cy="30%" r="65%">
        <stop offset="0%" stop-color="#fef3c7"/>
        <stop offset="100%" stop-color="#d97706"/>
      </radialGradient>
    </defs>
    <path d="M34 72 Q20 62 22 92 Q34 100 38 84Z" fill="#57534e"/>
    <path d="M86 72 Q100 62 98 92 Q86 100 82 84Z" fill="#57534e"/>
    <path d="M34 72 Q22 68 24 80" fill="none" stroke="#78716c" stroke-width="1" opacity="0.5"/>
    <path d="M86 72 Q98 68 96 80" fill="none" stroke="#78716c" stroke-width="1" opacity="0.5"/>
    <ellipse cx="60" cy="79" rx="27" ry="30" fill="url(#ow1)"/>
    <ellipse cx="60" cy="83" rx="17" ry="21" fill="url(#ow2)"/>
    <path d="M48 74 Q60 70 72 74" fill="none" stroke="#a8a29e" stroke-width="1.1" opacity="0.55"/>
    <path d="M46 80 Q60 76 74 80" fill="none" stroke="#a8a29e" stroke-width="1" opacity="0.5"/>
    <path d="M46 86 Q60 82 74 86" fill="none" stroke="#a8a29e" stroke-width="0.9" opacity="0.44"/>
    <path d="M47 92 Q60 88 73 92" fill="none" stroke="#a8a29e" stroke-width="0.8" opacity="0.37"/>
    <circle cx="60" cy="46" r="27" fill="#78716c"/>
    <path d="M47 26 L44 11 L53 24Z" fill="#57534e"/>
    <path d="M73 26 L76 11 L67 24Z" fill="#57534e"/>
    <ellipse cx="60" cy="48" rx="21" ry="19" fill="#f5f0eb" opacity="0.5"/>
    <circle cx="50" cy="46" r="11.5" fill="#ece9e4"/>
    <circle cx="70" cy="46" r="11.5" fill="#ece9e4"/>
    <circle cx="50" cy="46" r="9" fill="url(#ow3)"/>
    <circle cx="70" cy="46" r="9" fill="url(#ow3)"/>
    <circle cx="50" cy="46" r="6" fill="#1c1917" class="eye eye-l"/>
    <circle cx="70" cy="46" r="6" fill="#1c1917" class="eye eye-r"/>
    <circle cx="52.5" cy="43.5" r="2.2" fill="white"/>
    <circle cx="72.5" cy="43.5" r="2.2" fill="white"/>
    <path d="M57 54 L60 60 L63 54Z" fill="#d4a017"/>
    <rect x="48" y="103" width="6" height="8" rx="2" fill="#78716c"/>
    <rect x="66" y="103" width="6" height="8" rx="2" fill="#78716c"/>
    <path d="M51 111 L48 118 M51 111 L51 119 M51 111 L54 118" stroke="#a16207" stroke-width="2.1" stroke-linecap="round"/>
    <path d="M69 111 L66 118 M69 111 L69 119 M69 111 L72 118" stroke="#a16207" stroke-width="2.1" stroke-linecap="round"/>
  </svg>`;

  // ── WISP — Playful Spirit ──────────────────────────────────────────────────
  const WISP = `<svg viewBox="0 0 120 120" xmlns="http://www.w3.org/2000/svg">
    <defs>
      <radialGradient id="ws1" cx="40%" cy="36%" r="66%">
        <stop offset="0%" stop-color="#a7f3d0"/>
        <stop offset="52%" stop-color="#10b981"/>
        <stop offset="100%" stop-color="#065f46"/>
      </radialGradient>
      <radialGradient id="ws2" cx="50%" cy="50%" r="45%">
        <stop offset="0%" stop-color="#ecfdf5" stop-opacity="0.82"/>
        <stop offset="100%" stop-color="#6ee7b7" stop-opacity="0"/>
      </radialGradient>
      <radialGradient id="ws3" cx="50%" cy="50%" r="50%">
        <stop offset="0%" stop-color="#34d399" stop-opacity="0.26"/>
        <stop offset="100%" stop-color="#34d399" stop-opacity="0"/>
      </radialGradient>
    </defs>
    <circle cx="60" cy="60" r="37" fill="url(#ws3)"/>
    <circle cx="29" cy="52" r="3.5" fill="#6ee7b7" opacity="0.7" class="particle"/>
    <circle cx="93" cy="47" r="2.6" fill="#a7f3d0" opacity="0.65" class="particle"/>
    <circle cx="90" cy="74" r="2.1" fill="#6ee7b7" opacity="0.5" class="particle"/>
    <circle cx="25" cy="70" r="2.1" fill="#34d399" opacity="0.55" class="particle"/>
    <circle cx="63" cy="96" r="1.8" fill="#6ee7b7" opacity="0.45" class="particle"/>
    <circle cx="60" cy="58" r="27" fill="url(#ws1)"/>
    <circle cx="60" cy="58" r="16" fill="url(#ws2)"/>
    <path d="M53 35 Q50 21 54 12 Q57 22 56 18 Q58 10 60 17 Q62 10 64 18 Q63 22 66 12 Q70 21 67 35Z" fill="#6ee7b7" class="flame"/>
    <path d="M45 40 Q40 26 44 16 Q47 28 46 38Z" fill="#34d399" opacity="0.9" class="flame"/>
    <path d="M75 40 Q80 26 76 16 Q73 28 74 38Z" fill="#34d399" opacity="0.9" class="flame"/>
    <path d="M40 49 Q30 37 34 26 Q38 38 40 47Z" fill="#10b981" opacity="0.7" class="flame"/>
    <path d="M80 49 Q90 37 86 26 Q82 38 80 47Z" fill="#10b981" opacity="0.7" class="flame"/>
    <circle cx="51" cy="56" r="7.5" fill="#022c22"/>
    <circle cx="51" cy="56" r="5.8" fill="#064e3b"/>
    <circle cx="51" cy="56" r="3.2" fill="#0c0a09"/>
    <circle cx="53.2" cy="53.8" r="1.5" fill="white"/>
    <circle cx="70" cy="55" r="5.8" fill="#022c22"/>
    <circle cx="70" cy="55" r="4.4" fill="#064e3b"/>
    <circle cx="70" cy="55" r="2.4" fill="#0c0a09"/>
    <circle cx="71.8" cy="53.2" r="1.2" fill="white"/>
    <path d="M51 66 Q60 74 69 66" stroke="#022c22" stroke-width="2.2" fill="none" stroke-linecap="round"/>
  </svg>`;

  // ── GOLEM — Steadfast Builder ──────────────────────────────────────────────
  const GOLEM = `<svg viewBox="0 0 120 120" xmlns="http://www.w3.org/2000/svg">
    <defs>
      <linearGradient id="gl1" x1="0" y1="0" x2="0.3" y2="1">
        <stop offset="0%" stop-color="#9ca3af"/>
        <stop offset="100%" stop-color="#1f2937"/>
      </linearGradient>
      <linearGradient id="gl2" x1="0" y1="0" x2="0.2" y2="1">
        <stop offset="0%" stop-color="#9ca3af"/>
        <stop offset="100%" stop-color="#374151"/>
      </linearGradient>
      <radialGradient id="gl3" cx="38%" cy="32%" r="66%">
        <stop offset="0%" stop-color="#bfdbfe"/>
        <stop offset="50%" stop-color="#3b82f6"/>
        <stop offset="100%" stop-color="#1e3a8a"/>
      </radialGradient>
      <radialGradient id="gl4" cx="50%" cy="50%" r="50%">
        <stop offset="0%" stop-color="#93c5fd" stop-opacity="0.48"/>
        <stop offset="100%" stop-color="#93c5fd" stop-opacity="0"/>
      </radialGradient>
    </defs>
    <rect x="17" y="62" width="19" height="32" rx="7" fill="url(#gl1)"/>
    <rect x="84" y="62" width="19" height="32" rx="7" fill="url(#gl1)"/>
    <rect x="19" y="85" width="15" height="5" rx="2.5" fill="#374151" opacity="0.5"/>
    <rect x="86" y="85" width="15" height="5" rx="2.5" fill="#374151" opacity="0.5"/>
    <rect x="32" y="56" width="56" height="54" rx="10" fill="url(#gl1)"/>
    <line x1="60" y1="58" x2="60" y2="108" stroke="#374151" stroke-width="1.8" opacity="0.42"/>
    <line x1="34" y1="76" x2="86" y2="76" stroke="#374151" stroke-width="1.6" opacity="0.42"/>
    <circle cx="60" cy="84" r="14" fill="url(#gl4)"/>
    <circle cx="60" cy="84" r="9.5" fill="url(#gl3)" class="golem-gem"/>
    <circle cx="60" cy="84" r="5.5" fill="#93c5fd" opacity="0.52" class="golem-gem"/>
    <circle cx="57.5" cy="81.5" r="2.2" fill="white" opacity="0.6"/>
    <rect x="34" y="20" width="52" height="42" rx="11" fill="url(#gl2)"/>
    <line x1="60" y1="22" x2="60" y2="60" stroke="#374151" stroke-width="1.8" opacity="0.38"/>
    <rect x="39" y="32" width="17" height="12" rx="4.5" fill="#bfdbfe" opacity="0.9"/>
    <rect x="64" y="32" width="17" height="12" rx="4.5" fill="#bfdbfe" opacity="0.9"/>
    <rect x="41" y="34" width="12" height="8" rx="3" fill="#1e40af" class="eye eye-l"/>
    <rect x="66" y="34" width="12" height="8" rx="3" fill="#1e40af" class="eye eye-r"/>
    <rect x="43" y="35.5" width="5.5" height="4.5" rx="1.5" fill="#93c5fd" opacity="0.9"/>
    <rect x="68" y="35.5" width="5.5" height="4.5" rx="1.5" fill="#93c5fd" opacity="0.9"/>
    <rect x="44" y="51" width="32" height="5" rx="2.5" fill="#374151"/>
    <line x1="49" y1="51" x2="49" y2="56" stroke="#4b5563" stroke-width="1.1"/>
    <line x1="55" y1="51" x2="55" y2="56" stroke="#4b5563" stroke-width="1.1"/>
    <line x1="60" y1="51" x2="60" y2="56" stroke="#4b5563" stroke-width="1.1"/>
    <line x1="65" y1="51" x2="65" y2="56" stroke="#4b5563" stroke-width="1.1"/>
    <line x1="71" y1="51" x2="71" y2="56" stroke="#4b5563" stroke-width="1.1"/>
    <circle cx="40" cy="26" r="2.2" fill="#6b7280"/>
    <circle cx="80" cy="26" r="2.2" fill="#6b7280"/>
    <circle cx="40" cy="57" r="2.2" fill="#6b7280"/>
    <circle cx="80" cy="57" r="2.2" fill="#6b7280"/>
  </svg>`;

  // ── WRAITH — Philosophical Wanderer ───────────────────────────────────────
  const WRAITH = `<svg viewBox="0 0 120 120" xmlns="http://www.w3.org/2000/svg">
    <defs>
      <radialGradient id="wr1" cx="46%" cy="24%" r="76%">
        <stop offset="0%" stop-color="#ede9fe" stop-opacity="0.97"/>
        <stop offset="40%" stop-color="#7c3aed" stop-opacity="0.88"/>
        <stop offset="78%" stop-color="#3b0764" stop-opacity="0.48"/>
        <stop offset="100%" stop-color="#1e0038" stop-opacity="0.05"/>
      </radialGradient>
      <radialGradient id="wr2" cx="50%" cy="50%" r="50%">
        <stop offset="0%" stop-color="#7c3aed" stop-opacity="0.17"/>
        <stop offset="100%" stop-color="#7c3aed" stop-opacity="0"/>
      </radialGradient>
      <radialGradient id="wr3" cx="50%" cy="50%" r="50%">
        <stop offset="0%" stop-color="#c4b5fd" stop-opacity="0.72"/>
        <stop offset="100%" stop-color="#7c3aed" stop-opacity="0"/>
      </radialGradient>
    </defs>
    <ellipse cx="60" cy="50" rx="44" ry="48" fill="url(#wr2)"/>
    <circle cx="33" cy="42" r="2.3" fill="#c4b5fd" opacity="0.5" class="particle"/>
    <circle cx="88" cy="38" r="1.7" fill="#a78bfa" opacity="0.42" class="particle"/>
    <circle cx="84" cy="64" r="1.5" fill="#c4b5fd" opacity="0.38" class="particle"/>
    <path d="M50 96 Q43 110 47 119 Q50 122 53 116 Q49 108 57 100Z" fill="#7c3aed" opacity="0.28" class="wisp"/>
    <path d="M60 100 Q57 113 62 120 Q65 122 67 115 Q62 109 64 102Z" fill="#6d28d9" opacity="0.22" class="wisp"/>
    <path d="M70 96 Q77 110 73 119 Q70 122 67 116 Q71 108 63 100Z" fill="#7c3aed" opacity="0.28" class="wisp"/>
    <path d="M60 12 Q88 24 90 58 Q92 80 78 96 Q68 108 60 116 Q52 108 42 96 Q28 80 30 58 Q32 24 60 12Z" fill="url(#wr1)"/>
    <path d="M60 16 Q80 26 82 55 Q78 72 60 80 Q42 72 38 55 Q40 26 60 16Z" fill="#a78bfa" opacity="0.1"/>
    <ellipse cx="50" cy="50" rx="10" ry="11" fill="url(#wr3)"/>
    <ellipse cx="70" cy="48" rx="9" ry="10" fill="url(#wr3)"/>
    <ellipse cx="50" cy="50" rx="6.5" ry="8" fill="#0c0a09"/>
    <ellipse cx="70" cy="48" rx="6" ry="7.5" fill="#0c0a09"/>
    <ellipse cx="50" cy="50" rx="4" ry="5" fill="#7c3aed"/>
    <ellipse cx="70" cy="48" rx="3.5" ry="4.5" fill="#7c3aed"/>
    <ellipse cx="48.2" cy="47.2" rx="2" ry="2.4" fill="#c4b5fd" opacity="0.82"/>
    <ellipse cx="68.2" cy="45.2" rx="1.7" ry="2.1" fill="#c4b5fd" opacity="0.82"/>
    <path d="M54 63 Q60 66 66 62" stroke="#6d28d9" stroke-width="1.4" fill="none" opacity="0.55"/>
  </svg>`;

  const SPRITES = { egg: EGG, ember: EMBER, fennec: FENNEC, owl: OWL, wisp: WISP, golem: GOLEM, wraith: WRAITH };

  // ── Young (hatchling) forms ────────────────────────────────────────────────
  // Each species gets its most distinctive adult feature shrunk to baby size:
  // huge head-to-body ratio, oversized eyes, simplified but recognisable.

  SPRITES.ember_young = `<svg viewBox="0 0 120 120" xmlns="http://www.w3.org/2000/svg">
    <defs>
      <radialGradient id="ey1" cx="44%" cy="36%" r="62%">
        <stop offset="0%" stop-color="#fde68a"/>
        <stop offset="55%" stop-color="#f97316"/>
        <stop offset="100%" stop-color="#dc2626"/>
      </radialGradient>
    </defs>
    <path d="M54 94 Q49 106 52 112 Q55 114 56 108 Q52 103 57 97Z" fill="#f97316" opacity="0.8" class="flame"/>
    <path d="M66 94 Q71 106 68 112 Q65 114 64 108 Q68 103 63 97Z" fill="#fbbf24" opacity="0.8" class="flame"/>
    <ellipse cx="60" cy="87" rx="16" ry="14" fill="#f97316"/>
    <circle cx="60" cy="54" r="30" fill="url(#ey1)"/>
    <path d="M53 28 Q51 17 55 10 Q57 19 60 13 Q63 19 65 10 Q69 17 67 28Z" fill="#fbbf24" class="flame"/>
    <circle cx="49" cy="51" r="6.8" fill="#fef3c7" opacity="0.9"/>
    <circle cx="49" cy="51" r="4.8" fill="#b45309"/>
    <circle cx="49" cy="51" r="2.8" fill="#1c1917"/>
    <circle cx="50.8" cy="49.2" r="1.2" fill="white"/>
    <circle cx="71" cy="51" r="6.8" fill="#fef3c7" opacity="0.9"/>
    <circle cx="71" cy="51" r="4.8" fill="#b45309"/>
    <circle cx="71" cy="51" r="2.8" fill="#1c1917"/>
    <circle cx="72.8" cy="49.2" r="1.2" fill="white"/>
    <path d="M55 63 Q60 67 65 63" stroke="#7f1d1d" stroke-width="1.6" fill="none" stroke-linecap="round"/>
  </svg>`;

  SPRITES.fennec_young = `<svg viewBox="0 0 120 120" xmlns="http://www.w3.org/2000/svg">
    <defs>
      <radialGradient id="fy1" cx="44%" cy="38%" r="62%">
        <stop offset="0%" stop-color="#fef9c3"/>
        <stop offset="100%" stop-color="#f59e0b"/>
      </radialGradient>
    </defs>
    <path d="M41 44 L30 2 L58 38Z" fill="#f59e0b"/>
    <path d="M79 44 L90 2 L62 38Z" fill="#f59e0b"/>
    <path d="M42 41 L35 10 L54 36Z" fill="#fecdd3" opacity="0.78"/>
    <path d="M78 41 L85 10 L66 36Z" fill="#fecdd3" opacity="0.78"/>
    <ellipse cx="60" cy="88" rx="18" ry="15" fill="#f59e0b"/>
    <circle cx="60" cy="58" r="28" fill="url(#fy1)"/>
    <circle cx="49" cy="54" r="10" fill="#0c0a09"/>
    <circle cx="71" cy="54" r="10" fill="#0c0a09"/>
    <circle cx="52" cy="51" r="3.2" fill="white"/>
    <circle cx="74" cy="51" r="3.2" fill="white"/>
    <ellipse cx="60" cy="67" rx="2.8" ry="2.2" fill="#78350f"/>
    <path d="M57 69.5 Q60 73 63 69.5" stroke="#92400e" stroke-width="1.4" fill="none" stroke-linecap="round"/>
  </svg>`;

  SPRITES.owl_young = `<svg viewBox="0 0 120 120" xmlns="http://www.w3.org/2000/svg">
    <defs>
      <linearGradient id="oy1" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="#d6d3d1"/>
        <stop offset="100%" stop-color="#57534e"/>
      </linearGradient>
    </defs>
    <ellipse cx="60" cy="88" rx="17" ry="15" fill="#78716c"/>
    <path d="M48 31 L45 19 L54 29Z" fill="#57534e"/>
    <path d="M72 31 L75 19 L66 29Z" fill="#57534e"/>
    <circle cx="60" cy="53" r="30" fill="url(#oy1)"/>
    <ellipse cx="60" cy="55" rx="23" ry="21" fill="#e7e4df" opacity="0.5"/>
    <circle cx="49" cy="52" r="13" fill="#f5f0eb"/>
    <circle cx="71" cy="52" r="13" fill="#f5f0eb"/>
    <circle cx="49" cy="52" r="10" fill="#d97706"/>
    <circle cx="71" cy="52" r="10" fill="#d97706"/>
    <circle cx="49" cy="52" r="7" fill="#1c1917"/>
    <circle cx="71" cy="52" r="7" fill="#1c1917"/>
    <circle cx="51.8" cy="49.2" r="2.8" fill="white"/>
    <circle cx="73.8" cy="49.2" r="2.8" fill="white"/>
    <path d="M57 62 L60 68 L63 62Z" fill="#d4a017"/>
  </svg>`;

  SPRITES.wisp_young = `<svg viewBox="0 0 120 120" xmlns="http://www.w3.org/2000/svg">
    <defs>
      <radialGradient id="wy1" cx="42%" cy="38%" r="62%">
        <stop offset="0%" stop-color="#a7f3d0"/>
        <stop offset="100%" stop-color="#059669"/>
      </radialGradient>
      <radialGradient id="wy2" cx="50%" cy="50%" r="45%">
        <stop offset="0%" stop-color="#ecfdf5" stop-opacity="0.75"/>
        <stop offset="100%" stop-color="#6ee7b7" stop-opacity="0"/>
      </radialGradient>
    </defs>
    <circle cx="32" cy="56" r="3" fill="#6ee7b7" opacity="0.65" class="particle"/>
    <circle cx="88" cy="54" r="2.5" fill="#34d399" opacity="0.6" class="particle"/>
    <circle cx="60" cy="60" r="33" fill="#34d399" opacity="0.1"/>
    <circle cx="60" cy="60" r="29" fill="url(#wy1)"/>
    <circle cx="60" cy="60" r="17" fill="url(#wy2)"/>
    <path d="M54 34 Q52 24 56 16 Q58 25 60 19 Q62 25 64 16 Q68 24 66 34Z" fill="#6ee7b7" class="flame"/>
    <circle cx="50" cy="57" r="8.5" fill="#022c22"/>
    <circle cx="50" cy="57" r="6.5" fill="#064e3b"/>
    <circle cx="70" cy="57" r="6.5" fill="#022c22"/>
    <circle cx="70" cy="57" r="5" fill="#064e3b"/>
    <circle cx="52.5" cy="54.5" r="2.5" fill="white"/>
    <circle cx="72" cy="54.5" r="2" fill="white"/>
    <path d="M51 67 Q60 75 69 67" stroke="#022c22" stroke-width="2" fill="none" stroke-linecap="round"/>
  </svg>`;

  SPRITES.golem_young = `<svg viewBox="0 0 120 120" xmlns="http://www.w3.org/2000/svg">
    <defs>
      <linearGradient id="gy1" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="#9ca3af"/>
        <stop offset="100%" stop-color="#374151"/>
      </linearGradient>
      <radialGradient id="gy2" cx="38%" cy="32%" r="65%">
        <stop offset="0%" stop-color="#bfdbfe"/>
        <stop offset="100%" stop-color="#1e40af"/>
      </radialGradient>
    </defs>
    <rect x="18" y="68" width="16" height="26" rx="6" fill="url(#gy1)"/>
    <rect x="86" y="68" width="16" height="26" rx="6" fill="url(#gy1)"/>
    <rect x="28" y="38" width="64" height="70" rx="14" fill="url(#gy1)"/>
    <line x1="60" y1="40" x2="60" y2="106" stroke="#374151" stroke-width="1.8" opacity="0.38"/>
    <rect x="36" y="50" width="48" height="18" rx="7" fill="#bfdbfe" opacity="0.9"/>
    <rect x="38" y="52" width="44" height="14" rx="5" fill="#1e40af"/>
    <rect x="40" y="54" width="19" height="9" rx="3.5" fill="#93c5fd" opacity="0.9"/>
    <rect x="61" y="54" width="19" height="9" rx="3.5" fill="#93c5fd" opacity="0.9"/>
    <circle cx="60" cy="88" r="11" fill="url(#gy2)" class="golem-gem"/>
    <circle cx="60" cy="88" r="6" fill="#93c5fd" opacity="0.52" class="golem-gem"/>
    <circle cx="57.5" cy="85.5" r="2.2" fill="white" opacity="0.6"/>
    <circle cx="36" cy="44" r="2.2" fill="#6b7280"/>
    <circle cx="84" cy="44" r="2.2" fill="#6b7280"/>
  </svg>`;

  SPRITES.wraith_young = `<svg viewBox="0 0 120 120" xmlns="http://www.w3.org/2000/svg">
    <defs>
      <radialGradient id="ywr1" cx="44%" cy="26%" r="72%">
        <stop offset="0%" stop-color="#ede9fe" stop-opacity="0.96"/>
        <stop offset="52%" stop-color="#7c3aed" stop-opacity="0.84"/>
        <stop offset="100%" stop-color="#2e1065" stop-opacity="0.22"/>
      </radialGradient>
    </defs>
    <circle cx="36" cy="52" r="2.1" fill="#c4b5fd" opacity="0.5" class="particle"/>
    <circle cx="84" cy="48" r="1.7" fill="#a78bfa" opacity="0.45" class="particle"/>
    <path d="M53 96 Q47 107 50 115 Q53 118 55 112 Q51 106 58 100Z" fill="#7c3aed" opacity="0.26" class="wisp"/>
    <path d="M67 96 Q73 107 70 115 Q67 118 65 112 Q69 106 62 100Z" fill="#7c3aed" opacity="0.26" class="wisp"/>
    <ellipse cx="60" cy="60" rx="31" ry="39" fill="url(#ywr1)"/>
    <circle cx="49" cy="55" r="10" fill="#0c0a09"/>
    <circle cx="71" cy="55" r="10" fill="#0c0a09"/>
    <circle cx="49" cy="55" r="6.2" fill="#7c3aed"/>
    <circle cx="71" cy="55" r="6.2" fill="#7c3aed"/>
    <circle cx="46.5" cy="52.5" r="2.8" fill="#c4b5fd" opacity="0.82"/>
    <circle cx="68.5" cy="52.5" r="2.8" fill="#c4b5fd" opacity="0.82"/>
    <path d="M55 68 Q60 71 65 67" stroke="#6d28d9" stroke-width="1.4" fill="none" opacity="0.6"/>
  </svg>`;

  // ── Per-species form map + meta ────────────────────────────────────────────
  const SPECIES_FORMS = {
    ember:  { hatchling: 'ember_young',  adult: 'ember'  },
    fennec: { hatchling: 'fennec_young', adult: 'fennec' },
    owl:    { hatchling: 'owl_young',    adult: 'owl'    },
    wisp:   { hatchling: 'wisp_young',   adult: 'wisp'   },
    golem:  { hatchling: 'golem_young',  adult: 'golem'  },
    wraith: { hatchling: 'wraith_young', adult: 'wraith' },
  };

  const SPECIES_META = {
    egg:    { label: 'Egg',    primary: '#7c6af7', glow: 'rgba(124,106,247,0.35)' },
    ember:  { label: 'Ember',  primary: '#fb7185', glow: 'rgba(251,113,133,0.45)' },
    fennec: { label: 'Fennec', primary: '#fbbf24', glow: 'rgba(251,191,36,0.40)'  },
    owl:    { label: 'Owl',    primary: '#a8a29e', glow: 'rgba(212,160,23,0.40)'  },
    wisp:   { label: 'Wisp',   primary: '#34d399', glow: 'rgba(52,211,153,0.45)'  },
    golem:  { label: 'Golem',  primary: '#93c5fd', glow: 'rgba(59,130,246,0.40)'  },
    wraith: { label: 'Wraith', primary: '#c4b5fd', glow: 'rgba(124,58,237,0.40)'  },
    moonhare: { label: 'Moonhare', primary: '#c3c8ec', glow: 'rgba(138,144,198,0.40)' },
    mossling: { label: 'Mossling', primary: '#9cc476', glow: 'rgba(125,179,92,0.40)'  },
    frillfin: { label: 'Frillfin', primary: '#fbb9cc', glow: 'rgba(103,215,218,0.40)' },
    duskwing: { label: 'Duskwing', primary: '#a78bd0', glow: 'rgba(122,101,159,0.45)' },
    glowmoth: { label: 'Glowmoth', primary: '#f5ae57', glow: 'rgba(245,174,87,0.40)'  },
  };

  // stage 0 (embryo) → egg | stage 1 (hatchling) → young | stage 2+ → adult
  function spriteKeyFor(species, stageIndex) {
    if (!species || stageIndex <= 0 || !SPECIES_FORMS[species]) return 'egg';
    if (stageIndex === 1) return SPECIES_FORMS[species].hatchling;
    return SPECIES_FORMS[species].adult;
  }

  // ── Motion personalities ───────────────────────────────────────────────────
  const PERSONALITIES = {
    egg:    { walkSpeed: 0,  dashSpeed: 0,   idleMin: 99, idleMax: 99, flying: false, bobAmp: 2,  dashChance: 0.0  },
    ember:  { walkSpeed: 46, dashSpeed: 120, idleMin: 3,  idleMax: 7,  flying: false, bobAmp: 8,  dashChance: 0.35 },
    fennec: { walkSpeed: 55, dashSpeed: 160, idleMin: 2,  idleMax: 6,  flying: false, bobAmp: 4,  dashChance: 0.45 },
    owl:    { walkSpeed: 25, dashSpeed: 55,  idleMin: 6,  idleMax: 14, flying: false, bobAmp: 5,  dashChance: 0.15 },
    wisp:   { walkSpeed: 72, dashSpeed: 150, idleMin: 1,  idleMax: 4,  flying: true,  bobAmp: 10, dashChance: 0.60 },
    golem:  { walkSpeed: 22, dashSpeed: 40,  idleMin: 7,  idleMax: 16, flying: false, bobAmp: 2,  dashChance: 0.05 },
    wraith: { walkSpeed: 34, dashSpeed: 34,  idleMin: 3,  idleMax: 8,  flying: true,  bobAmp: 12, dashChance: 0.0  },
    moonhare: { walkSpeed: 38, dashSpeed: 130, idleMin: 5, idleMax: 12, flying: false, bobAmp: 9,  dashChance: 0.20 },
    mossling: { walkSpeed: 28, dashSpeed: 60,  idleMin: 6, idleMax: 14, flying: false, bobAmp: 4,  dashChance: 0.10 },
    frillfin: { walkSpeed: 32, dashSpeed: 80,  idleMin: 4, idleMax: 9,  flying: false, bobAmp: 6,  dashChance: 0.20 },
    duskwing: { walkSpeed: 48, dashSpeed: 125, idleMin: 3, idleMax: 9,  flying: true,  bobAmp: 9,  dashChance: 0.35 },
    glowmoth: { walkSpeed: 36, dashSpeed: 70,  idleMin: 3, idleMax: 8,  flying: true,  bobAmp: 11, dashChance: 0.25 },
  };
  Object.keys(SPECIES_FORMS).forEach((sp) => {
    const base = PERSONALITIES[sp] || PERSONALITIES.egg;
    PERSONALITIES[sp + '_young'] = Object.assign({}, base, {
      walkSpeed:  Math.round(base.walkSpeed * 0.7),
      dashChance: base.dashChance * 0.6,
      bobAmp:     base.bobAmp + 2,
      flying:     false,
    });
  });

  window.MINDFUL_SPRITES       = SPRITES;
  window.MINDFUL_PERSONALITIES = PERSONALITIES;
  window.MINDFUL_SPECIES_FORMS = SPECIES_FORMS;
  window.MINDFUL_SPECIES_META  = SPECIES_META;
  window.spriteKeyFor          = spriteKeyFor;
})();
