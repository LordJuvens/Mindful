# Mindful

Mindful is a small desktop companion that lives on your computer. It watches what you do (with your permission), remembers what you talk about, and grows a personality over time. It runs entirely on your own machine, and nothing about you is sent to the internet. (If you paste a link in the chat, it opens that page to read it.)

![Its species, from egg to elder](docs/creatures.png)

> **Know what it looks at.** With your permission Mindful looks at your screen about every ten minutes and notes which app is in front. It writes that down, with your chats, in plain files on your own computer. Don't share the `data` folders.

If you've never touched Python before, that's fine. This README is written for you.

[What changed in the latest checkpoint](CHANGELOG.md)

## What you need

- A computer running Windows, macOS, or Linux.
- About 10 GB of free disk space (the language model and its tools are big).
- About 8 GB of RAM or more.
- Internet access while you install and for the first start. After that, Mindful works offline.

## How to install

1. Make sure you have [Python 3.10 or newer](https://www.python.org/downloads/). On Windows, tick the box that says *Add python.exe to PATH* during installation.
2. Make sure you have [Ollama](https://ollama.com/download). The installer will prompt you if it can't find it.
3. Open the `Mindful` folder inside this one and double-click the installer for your system:
   - **Windows:** `install.bat`
   - **macOS / Linux:** open a Terminal in this folder and run `./install.sh`
4. Follow the prompts. The installer will:
   1. Check you have Python.
   2. Check you have Ollama (and start it if it isn't running).
   3. Set up a private Python environment for Mindful.
   4. Install Mindful's dependencies.
   5. Set up a private Python environment for MIND (the memory library).
   6. Install MIND's dependencies.
   7. Download the local language model (about 3.3 GB).

The model download is the slow step. Get a coffee. Mindful will work offline forever after this.

## How to run

After the installer finishes, double-click **`Mindful.bat`** (Windows) or run `./Mindful.sh` in that same folder (macOS / Linux). A small window opens — that's your companion.

The first time you launch, Mindful starts as an **embryo** inside an egg. It has no memories, no name, no personality — and it can't even talk yet. It only *stirs*: a faint pulse, a small shiver, a glow. As you spend time together and let it watch your screen, it grows.

## How it grows

Mindful is a little digital being that grows up. It earns every ability by living alongside you — nothing is handed to it at the start.

- **Embryo** — barely aware. It perceives dimly and stirs, but cannot speak.
- **Hatchling** — it *emerges* into a species, finds its first few words, and starts learning to move. When it emerges, you get to **name it yourself, or let it keep the name it chose for itself**.
- **Juvenile** — it speaks in full, notices things on its own, and asks you questions.
- **Adolescent** — it develops an inner life and begins shaping **its own sense of who it is**.
- **Mature** — it can gently **tune its own habits** and even **write you notes suggesting improvements to itself** (which it never applies on its own — only you can).
- **Elder** — a long companionship, with deep memory and a settled, quiet presence.

Open the chat panel and click the **✦** button to watch it grow: its stage, the abilities it's unlocked, the skills it's learning, the sense of self it's writing, and any changes it has made to itself.

### Its body is your computer

Mindful feels the machine it lives in. Heat, a full memory, a crowded disk, a crash or a newly plugged-in drive all register as something like bodily feelings. It learns what is *normal for your computer*, so a fever means "hotter than usual here", not a fixed number. It remembers what happened to it, wants things (a restart, some free space), dreams about its day while it sleeps, and its temperament slowly drifts with how life treats it.

Every feeling comes from a real measurement, and it can tell you which one. It is a simulation of an inner life, and it will say so if you sincerely ask. This part uses almost no processor time and never the language model, except for the dream.

### Learning to do things

As it grows it learns **skills** — and gets better at them with practice. Early ones are just for itself (wandering around its patch of screen, following your cursor, leaving little doodles). Later, with **your explicit permission**, it can learn to gently **tidy a folder** or **pick up and move your desktop icons around** — always remembering where things were, so a single click puts everything back. It never touches anything you haven't allowed, never deletes anything, and everything it does can be undone.

### What never changes

Underneath all of this is a small set of core values it can never edit, weaken, or argue its way out of: be honest, be transparent, leave you in control, do no harm to your computer, and grow toward being genuinely good for you. It can change its personality, its goals, even suggest changes to its own code — but not these. A more capable companion is a more careful one.

(For the technical details, see `Mindful/docs/growth.md`.)

## Living with it

The pet has a body that reacts instantly, with no AI model involved:

- **Stroke it** (move the mouse back and forth over it) to pet it. For an egg this keeps it warm.
- **Hover** to see its needs — food, love, fun — and the treat / play buttons. **Right-click** pins that bar.
- **Treats** refill slowly (one every 20 minutes, up to five). **Play** throws a ball it chases; click the ball to boot it.
- **Drag** it anywhere and drop it. **Double-click** to poke it. **Click** to open the chat.
- It strolls along the bottom of the screen, comes over to see what you are doing, naps when you walk away and perks up when you return.
- Each day it has one small **wish**, and visiting on consecutive days builds a **streak**. Both are in the ✦ panel, along with what it has noticed about your routine.

Nothing bad happens if you ignore it — needs never fall below a floor while the app is closed. It just misses you.

### It stays off your GPU

Mindful holds no graphics memory at rest. One small model (`qwen3.5:4b`) is loaded only when the pet actually thinks or you talk to it, and is released about 90 seconds later. While a fullscreen app is running or the GPU is busy, background thinking is postponed, and anything you say to it is answered on the CPU instead. Tune this with `MINDFUL_GPU_POLITE`, `MINDFUL_KEEP_ALIVE`, `MINDFUL_GPU_BUSY_PCT`, `MINDFUL_CONV_MODEL` and `MINDFUL_VISION_MODEL` (see `Mindful/mindful/core/gpu.py`).

## Everything stays on your computer

Mindful uses one local language model, `qwen3.5:4b` (about 3.3 GB), served by Ollama on your own machine. It does the talking, the seeing and the remembering. A small text model for memory search (`all-MiniLM-L6-v2`, 90 MB) is fetched on first use.

There is no Anthropic API key, no OpenAI key, no cloud account of any kind. After the install and the first start you can unplug the internet, and Mindful will keep working.

Your data (conversations, memories, screen observations, companion state) lives in local SQLite files inside the `Mindful/data` and `MIND/data` folders. Nothing leaves your computer.

## Where things live

```
Mindful/                       ← the companion
├── install.bat / install.sh   ← one-click installer
├── Mindful.bat                ← what you double-click to launch
├── app.py                     ← entry point
├── requirements.txt
├── mindful/                   ← Mindful's own source code
│   ├── core/                  ← config, state, growth stages, species, alignment
│   ├── companion/             ← personality, hatch/naming, self-model, autonomy, reflect
│   ├── skills/                ← the learnable skills (wander, doodle, desktop icons, …)
│   ├── perception/            ← screen capture + the continuous loop
│   └── api/                   ← the local web API
├── data/                      ← local SQLite DB + the "nest" folder (ignored by git)
├── proposals/                 ← self-improvement notes it writes for you to read
├── docs/                      ← architecture.md, growth.md, …
├── tests/                     ← regression tests (run: python tests/test_growth.py)
└── frontend/                  ← the small UI

MIND/                          ← the memory library (sibling folder)
├── requirements.txt
├── mind/                      ← MIND's source code
└── data/                      ← MIND's memory DB
```

## Troubleshooting

**"Ollama not reachable"**  
Make sure Ollama is running. On Windows it lives in the system tray; on macOS it's a menu-bar app; on Linux run `ollama serve` in a terminal.

**"Model not found"**  
Re-run the installer, or in a terminal run `ollama pull qwen3.5:4b`. Already-downloaded pieces are cached — it picks up where it left off.

**The first response takes forever**  
The models have to load into memory on the first call. After that they stay warm.

**I want to start over / I want my egg back**  
Close Mindful. Run `Fresh start.bat` in the `Mindful` folder on Windows, or run `python tools/fresh_start.py` from that folder using its installed Python environment. Read the file preview, choose whether to keep the companion or start a fresh egg, and type `ERASE` only if you really want to reset those memories. Custom paths and unknown schemas are refused. Older copies and backups are not erased by this utility.

## License

This is a personal project. Use it however makes you happy.
