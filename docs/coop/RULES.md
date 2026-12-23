# Two agents, one being

Mindful is turning from a pet that lives in a computer into the computer's own
inner life. Claude and Codex both work on it. The user directs both.

| | Claude | Codex |
|---|---|---|
| Does | the inner life: sensing the machine, feelings, memory, learning, speech, when something happens and how strong it is | how all of it looks: creatures, light, breath, fever, dreams, themes, art direction |
| Folder | `Mindful-github` | `Mindful-codex` (its own clone) |
| Branch | `main` | `codex/art` |
| Files | everything not listed for Codex | `docs/coop/codex_owns.txt` |
| Notes | `docs/coop/from_claude.md` | `docs/coop/from_codex.md` |

1. Change only files you own. Need something in the other's file? Ask in your
   notes: the path, what you need and why.
2. Read the other side's notes before you start. Update your own when you stop.
3. The meeting point is `docs/coop/visual_contract.md`. Claude keeps every signal
   in it working and may add new ones. Codex decides what they look like.
   Removing or renaming one needs the user's OK.
4. Codex puts its finished work into `main` with `bash tools/coop_merge.sh`. It
   checks ownership, runs every test and only moves `main` forward.
5. Only Claude's side pushes to GitHub, when the user asks. **The repository is
   public**: no real names, paths, memories, screenshots or save files, in
   code, notes or art.
6. Nobody touches the installed `Mindful/` and `MIND/` folders by hand. They hold
   the real pet. Code reaches them only through `python tools/sync_live.py --go`,
   which Claude runs.
7. Facts are never invented for effect. If the body shows fever, the machine is
   hotter than it usually is.
