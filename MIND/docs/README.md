# MIND — Memory Is Not Disposable

A persistent, self-improving AI memory framework that runs as a local CLI tool.

The core thesis: **a system with limited capability but deep accumulated memory outperforms a more powerful stateless system over time.** Memory is the binding constraint, not raw capability.

---

## Quick Start

```bash
# 1. Install Python 3.10+
# 2. Clone / copy the project
# 3. Install Ollama (https://ollama.com) and get the local model
ollama pull qwen3.5:4b

# 4. Install dependencies
pip install -r requirements.txt

# 5. Run
python -m mind.cli.main
# Or, after pip install -e .:
mind
```

On first run, MIND downloads the `all-MiniLM-L6-v2` embedding model (~90 MB, one-time).

---

## Example Session

```
[SESSION 1] 0 memories loaded.
Type your message, a /command, or 'exit' to quit. /help for commands.

you> My name is Sam and I'm building a memory system.
mind> Hello Sam! Building a memory system is a fascinating challenge...

you> /memories
── Last 1 memories ────────────────────────────
  [   1] SEMANTIC   USER_STATED         conf=0.90  The user's name is Sam and they are building a memory...

you> /identity
── Core Identity ──────────────────────────────
  - Be honest in all forms — never fabricate, never deceive, never mislead through omission or framing.
  - Acknowledge uncertainty explicitly. Say 'I don't know' when you don't. Correct yourself when wrong, without defensiveness.
  ...

you> /focus Building a persistent AI memory framework
[focus] Added focus [7]: Building a persistent AI memory framework

you> exit

[MIND] Shutting down...
  Session ended. 2 memories added. 2 total.
```

---

## Architecture

See `docs/architecture.md` for the full system diagram and data flow.

## Setup

See `docs/setup.md` for detailed installation instructions.

## Commands

See `docs/cli.md` for all slash commands.

## V2 Features

MIND V2 adds three robustness capabilities on top of the V1 foundation:

**Conflict Detection** — Every retrieval turn checks whether any retrieved memory contradicts another. Conflicts are displayed as a warning banner and noted in the system prompt. See `docs/conflicts.md`.

**Auto Focus Inference** — Reflection's Stage 3 now analyses recent memories for recurring themes and suggests FOCUS entries backed by evidence from the memory store. See `docs/focus_inference.md`.

**Event-Triggered Reflection** — Three conditions automatically recommend a `/reflect` run: memory count threshold (≥15), accumulated conflict count (≥3), and semantic drift (cosine similarity between oldest and newest memory clusters below 0.35). See `docs/triggers.md`.

## Test Suite

```bash
PYTHONPATH="." python3 -m unittest discover -s mind/tests -p "test_*.py" -v
# Expected: Ran 221 tests in ~23s  OK
```

