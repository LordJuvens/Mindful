# The visual contract

Everything the visuals may read about the being. `frontend/soma.js` (Claude)
publishes it; `frontend/visuals/` (Codex) draws it. Works the same in the app and
in `frontend/soma_lab.html`, where sliders replace the real machine.

## State: `window.MindfulSoma.now`

Smoothed 60 times a second, so it can be drawn as it is.

| field | range | meaning |
|---|---|---|
| `pulse` | 44..150 | heartbeats per minute |
| `beat` | 0..1 | position inside the current heartbeat, 0 = the beat itself |
| `breath` | 0..1 | position inside the breath: 0 empty, 1 full |
| `effort` | 0..1 | how hard the processor works |
| `heat` | 0..1 | warmth against what is normal for this machine; above 0.6 is a fever |
| `fog` | 0..1 | working memory filling up |
| `crowding` | 0..1 | disk filling up |
| `flow` | 0..1 | network traffic, hearing the outside |
| `energy` | 0..1 | rested to worn out |
| `tension` | 0..1 | something is wrong |
| `valence` | -1..1 | bad to good |
| `arousal` | 0..1 | still to stirred up |
| `feeling` | word | one of the feelings below |
| `because` | text | the true cause, for a tooltip; may be empty |
| `quiet` | bool | a fullscreen app is up: draw as little as possible |
| `live` | bool | false when no body data arrives |

Feelings: `calm content curious excited strained feverish foggy crowded weary
uneasy hurt lonely proud waking dreaming`

The numbers are also CSS variables on the page root: `--soma-heat`,
`--soma-breath`, `--soma-effort`, `--soma-fog`, `--soma-crowding`, `--soma-flow`,
`--soma-energy`, `--soma-tension`, `--soma-valence`, `--soma-arousal`. The feeling
is `data-feeling` on the page root.

## Moments: `MindfulSoma.on(kind, fn)`

`fn({kind, strength, text})`, strength 0..1.

| kind | when |
|---|---|
| `flinch` | a program crashed |
| `wake` | first signs of life after a start; strength grows with the time away |
| `limb` | a drive or device was connected |
| `stranger` | a program it has never met |
| `relief` | something that hurt has stopped |
| `surprise` | something it did not expect |
| `memory` | it will remember this |
| `want` | it wants something |
| `dream` | a dream from deep sleep |
| `beat` | every heartbeat (not logged; for sound or light) |

`MindfulSoma.on('*', fn)` hears all but `beat`.

## What to provide: `window.MindfulVisuals`

In `frontend/visuals/soma_fx.js`. All optional; a missing one is skipped.

- `init({host, layer})`: once. `host` is the 96 px sprite box, `layer` its parent.
- `frame(t, dt, soma, rig)`: every frame. `rig` has `svg`, `body`, `egg` (bool).
- `pose(soma)`: returns `{sx, sy, dy, tilt}`, added to the body's own motion. This is
  where breathing lives.

## Limits

- The desktop window is cut to the shape of what is drawn. Anything outside the
  creature must carry the class `soma-solid`, or it will not be visible.
- No gradients or half-transparent edges against the desktop; soft pixels fringe.
  Inside the body's outline they are fine.
- Keep the `.rig-*` classes and `data-ex/ey/er/my` on every creature: the gaze,
  blinking and mouth use them.
- At most 2 ms a frame. No WebGL, no video, no external assets or requests.
- When `quiet` is true, stop all decoration.
