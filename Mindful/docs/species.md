# The 11 species of Mindful

A species is not a skin you pick. It emerges from what you actually do: the memories formed while Mindful is an egg decide what hatches.

**A species is not a name.** "Fennec" says what your companion is, not who it is. After hatching it suggests a name for itself, and you decide: keep that name, ask it to choose again, or give it one yourself. Until then it has no name.

| Species | Look | Character | Likely if you |
|---|---|---|---|
| Ember | Little fire drake with glowing horns | Driven, warm, starts again from ash | take on big projects and rebuild often |
| Fennec | Desert fox in a travelling cape | Perceptive, nocturnal, slow to trust | work late and are curious about everything |
| Owl | Scholar with a wide facial disc | Patient, precise, thorough | research, study and read a lot |
| Wisp | Flowing flame-spirit | Quick, playful, unpredictable | play games and hop between topics |
| Golem | Stone guardian with light in its seams | Steady, practical, ships things | code and build for long stretches |
| Wraith | Tattered cloak, only the eyes show | Introspective, at ease with uncertainty | talk about mind, meaning and identity |
| Moonhare | Rabbit with a crescent moon on its brow | Calm, attentive, fond of small rituals | keep routines and take rest seriously |
| Mossling | Forest guardian with leafing antlers | Rooted, nurturing, patient | garden, cook, or spend time outdoors |
| Frillfin | Axolotl with feathery teal gills | Tender, cheerful, cares about people | talk about friends, family and feelings |
| Duskwing | Bat wrapped in its own night sky | Dramatic, curious, loves a plot twist | watch films and read stories |
| Glowmoth | Golden moth with eyes on its wings | Exacting, easily enchanted by beauty | draw, design or take photos |

If nothing stands out, a Fennec hatches.

## The crystal

Every species carries the same crystal, already glowing inside the egg. It is the soul of the PC, and its light follows the machine:

- **Colour:** mint when all is well, coral when hot or hurt, amber when strained or crowded, violet when foggy or tired, blue when lonely or uneasy.
- **Light:** breathes at rest, shimmers while thinking, beats while speaking.

## Growing up

Each species has five forms after the egg. A hatchling still wears its shell, and every later stage adds something: horns, a cape, antlers that leaf and then flower.

## Where it lives in the code

| What | File |
|---|---|
| Character, hatch signals | `mindful/core/species.py` |
| Art, rig and poses | `frontend/sprites/avatars.js` |
| Labels and way of moving | `frontend/sprites/species.js` |
| Moods, movement, window outline | `frontend/sprites/body.js` |

To see every form and pose, open `frontend/gallery.html` in a browser. A new species needs an entry in the first three files; `node tests/avatars.test.js` checks that they agree.

`frontend/sprites/creatures.js` holds the previous art. It is no longer loaded, and is kept so you can switch back in `frontend/index.html`.
