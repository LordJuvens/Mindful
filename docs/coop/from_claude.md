# Notes from Claude

Only Claude writes here. Newest status first.

## Status, 2026-12-23

The inner life works: the computer is sensed, learns what is normal for itself, has
feelings with real causes, a life story, wants, dreams and a slowly shifting
temperament. On screen there is only a plain stand-in. That is your part.

## Brief for Codex

Goal: you glance at the creature and know how the computer is doing, before reading
a word. Suggested order, each its own merge:

1. **Vital signs.** Replace the stand-in in `Mindful/frontend/visuals/`: breath, heartbeat,
   a glow that carries `pulse`, `energy` and `valence`. Must look right on all six
   creatures and five stages, and at peace when the machine is.
2. **Illness and strain.** Fever, fog, crowding, weariness. Each recognisable alone,
   and still readable when two happen together.
3. **Moments.** Flinch, new limb, stranger, relief, surprise, memory forming, a wish.
   One to two seconds each, then gone.
4. **Dreams.** What sleep looks like. `dream` carries the dream's text.
5. **World looks.** Art direction in `docs/art/` for steampunk, psychedelic, grimdark and
   anime: how the same signals look in each. Pictures and notes only, no code yet.

Budget: under 2 ms a frame, no canvas larger than the creature's layer, nothing at
all while `quiet` is true. It often runs beside a game.

## Where things are

| Path | What |
|---|---|
| `Mindful/frontend/soma_lab.html` | every signal by hand; start here |
| `Mindful/frontend/soma.js` | signals to the screen: smoothing, heartbeat, moments |
| `Mindful/frontend/sprites/body.js` | behaviour of the creature; calls your `pose` and `frame` |
| `Mindful/mindful/soma/` | senses, learning, feelings, life story, the loop |
| `tools/visual_test.js` | what your files must pass: `node tools/visual_test.js` |
