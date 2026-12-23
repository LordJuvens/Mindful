# Setup Guide

## Requirements

- Python 3.10 or higher
- [Ollama](https://ollama.com) with the model `qwen3.5:4b` (no API key, no cloud)
- ~200 MB disk space (embedding model + database)

## Installation

### 1. Clone or download the project

```bash
git clone <repo-url>
cd MIND
```

### 2. Create a virtual environment (recommended)

```bash
python3 -m venv .venv
source .venv/bin/activate   # Linux/macOS
# .venv\Scripts\activate    # Windows
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Get the local model

```bash
ollama pull qwen3.5:4b
```

Every setting has a default. To change one, copy `.env.example` to `.env`.

### 5. (Optional) Install as a command

```bash
pip install -e .
```

This makes `mind` available as a global command.

### 6. First run

```bash
python -m mind.cli.main
# or: mind
```

**First-run note:** The `sentence-transformers` library downloads `all-MiniLM-L6-v2` on the first run (~90 MB). This is a one-time download cached locally by HuggingFace. You will see:

```
[MIND] Downloading embedding model 'all-MiniLM-L6-v2' (~90 MB, one-time)...
```

Subsequent runs load from cache instantly.

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `MIND_DB_PATH` | `./data/mind.db` | SQLite database path |
| `MIND_REFLECTION_MODEL` | `qwen3.5:4b` | Local Ollama model for all LLM calls |
| `MIND_TOP_K` | `5` | Memories retrieved per query |
| `MIND_DECAY_RATE_BASE` | `0.1` | Base decay rate (Ebbinghaus) |
| `MIND_SESSION_LOG` | `true` | Whether to log each session |
| `MIND_EMBED_MODEL` | `all-MiniLM-L6-v2` | Sentence-transformer model |

## Running Tests

```bash
python3 -m unittest discover -s mind/tests -p "test_*.py" -v
```

Tests use stubs for `anthropic` and `sentence_transformers` — no API key needed.

## File Layout

```
MIND/
  mind/
    core/        config.py, schema.py, identity.py
    memory/      extractor.py, gates.py, store.py, decay.py, feeder.py, reflect.py
    retrieval/   embedder.py, retriever.py
    cli/         main.py, commands.py
    tests/       test_*.py, stub_setup.py
  docs/          all documentation
  data/          SQLite database (gitignored)
  stubs/         test stubs for anthropic + sentence-transformers
  .env.example   environment template
  requirements.txt
  pyproject.toml
```
