# MIND Desktop App

MIND runs as a native desktop window powered by **pywebview** (a lightweight Python library that opens a real OS window with an HTML/CSS/JS frontend) and **FastAPI** as a local backend. No browser tab, no Electron, no extra runtimes required beyond Python.

---

## Launching MIND

### Option A — Double-click launcher (recommended)

Double-click **`MIND.bat`** in the project root. It will:

1. Change into the MIND folder automatically
2. Activate the virtual environment
3. Start the app — a native window opens within a few seconds

### Option B — PowerShell

Right-click `MIND.ps1` → **Run with PowerShell**, or from a PowerShell terminal:

```powershell
.\MIND.ps1
```

### Option C — Terminal (any shell)

```bash
cd path\to\MIND
.venv\Scripts\activate     # Windows
# or: source .venv/bin/activate  (Linux/macOS)
python app.py
```

---

## Creating a Desktop Shortcut to MIND.bat

1. In File Explorer, navigate to the MIND project folder.
2. Right-click **`MIND.bat`** → **Create shortcut**.
3. Drag the new shortcut to your Desktop (or anywhere convenient).
4. Optional — give it a nicer icon:
   - Right-click the shortcut → **Properties** → **Change Icon…**
   - Browse to `docs\icon.ico` (if present) or choose any `.ico` file.
5. Double-click the shortcut to launch MIND.

> **Tip:** You can also pin the shortcut to the Taskbar by right-clicking it and choosing **Pin to taskbar**.

---

## Building a Standalone Executable (dist\MIND.exe)

Run **`build.bat`** from the project root (double-click or terminal):

```bat
build.bat
```

This will:

1. Activate the virtual environment
2. Install PyInstaller into the venv if not already present
3. Bundle everything into a single `dist\MIND.exe`
   - If `docs\icon.ico` exists, it is used as the application icon
   - The `--windowed` flag suppresses the terminal window

> **Note:** The first build takes several minutes while PyInstaller analyses all dependencies. Subsequent builds are faster.

The resulting `dist\MIND.exe` is fully self-contained — no Python, no venv, no manual activation needed on the target machine. You can copy it anywhere, pin it to the Taskbar, or create a Desktop shortcut to it like any normal Windows application.

---

## Using the Desktop App

### Sending messages

- Type in the input bar at the bottom of the window.
- Press **Enter** to send.
- Press **Shift+Enter** to insert a newline without sending.
- MIND's responses appear with a blue left-border accent in the conversation panel.

### Conflict warnings and reflection notices

- **Amber banners** (⚠ CONFLICT) appear inline whenever retrieved memories contradict each other.
- **Cyan banners** (⚡ Reflection recommended) appear when the system detects it is time to consolidate memories.

### Sidebar buttons

| Button | Action |
|---|---|
| `/reflect` | Runs the three-stage reflection pipeline (consolidation → quality review → focus inference) and shows a summary inline. |
| `/identity` | Displays your core identity traits and current focus entries inline. |
| `/stats` | Shows memory counts broken down by type, source, and status. |
| `/feed file…` | Opens a native file picker — choose a `.txt` or `.md` file to ingest into memory. |

### Feed (file ingestion)

Click **`/feed file…`** in the sidebar. A native file dialog opens. Select a `.txt` or `.md` file. MIND chunks it, extracts memories, and shows a summary: *N chunks, N stored, N rejected*.

### Settings panel (⚙)

Click the **⚙** button in the top-right header to open the settings overlay. It shows:

- Current session number
- Active memory count
- A **Shut Down** button — runs the decay pass, saves the session summary, and closes cleanly.

### Dark / Light theme

Click the **◐** button in the header to toggle between dark and light themes. The preference is not persisted between sessions (dark is always the default).

### Shutting down

Either:
- Click **⚙ → Shut Down**
- Close the window normally (×) — MIND runs the shutdown sequence automatically

Both paths apply the memory decay pass and save a session summary to the database before exiting.

---

## Keyboard Shortcuts

| Key | Action |
|---|---|
| Enter | Send message |
| Shift+Enter | Newline in message input |

---

## Port

MIND tries to start on **localhost:7432**. If that port is already in use, it automatically tries the next port (7433, 7434, …) and prints a notice in the terminal. The window always connects to whichever port was actually used.

---

## CLI still works

The terminal interface is completely unchanged:

```bash
python -m mind.cli.main
```

Both the desktop app and the CLI share the **same database** (`data/mind.db`). Memories, sessions, and focus entries created in one interface are immediately visible in the other (on next startup).

---

## Troubleshooting

**Window doesn't open / "pywebview not installed"**
Run `pip install pywebview` inside the venv, or re-run `pip install -r requirements.txt`.

**No answer from the model**
Make sure that Ollama is running and that `ollama pull qwen3.5:4b` has finished.

**Port 7432 already in use**
MIND will automatically pick the next free port and print a message. If you see this repeatedly, check for stale MIND processes with Task Manager.

**Build fails with "icon not found"**
Place a valid `.ico` file at `docs\icon.ico` or remove the `--icon` flag from `build.bat`. The build script already handles a missing icon gracefully.
