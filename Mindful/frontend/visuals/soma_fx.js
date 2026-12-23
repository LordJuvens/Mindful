/* Stand-in by Claude, only to show that the signals arrive: breath, heartbeat, a
   shiver when hurt and a drop of sweat in a fever. Codex owns this folder: replace
   freely, keep the shape of window.MindfulVisuals (docs/coop/visual_contract.md). */
(function (root) {
  let drop = null, flinch = 0;

  root.MindfulVisuals = {
    init({ layer }) {
      drop = root.document.createElement('div');
      drop.className = 'soma-drop soma-solid';
      layer.appendChild(drop);
      root.MindfulSoma.on('flinch', (m) => { flinch = m.strength; });
    },
    pose(soma) {
      if (soma.quiet) return { sx: 1, sy: 1, dy: 0, tilt: 0 };
      const depth = 0.012 + 0.02 * soma.arousal, beat = Math.exp(-soma.beat * 9) * 0.008 * (0.4 + soma.tension);
      const swell = (soma.breath - 0.5) * depth;
      return { sx: 1 - swell * 0.5 + beat, sy: 1 + swell + beat, dy: 0, tilt: flinch * Math.sin(flinch * 40) * 5 };
    },
    frame(t, dt, soma, rig) {
      flinch = Math.max(0, flinch - dt * 1.2);
      const show = soma.heat > 0.6 && !soma.quiet && !rig.egg;
      drop.style.display = show ? 'block' : 'none';
      if (!show) return;
      const box = rig.svg.getBoundingClientRect(), home = drop.parentElement.getBoundingClientRect();
      const fall = (t / 1600) % 1;
      drop.style.left = (box.right - home.left - box.width * 0.24).toFixed(0) + 'px';
      drop.style.top = (box.top - home.top + box.height * (0.3 + 0.25 * fall)).toFixed(0) + 'px';
    },
  };
})(typeof window !== 'undefined' ? window : globalThis);
