#!/usr/bin/env bash
# ============================================================
#  Mindful — Fully Local Installer (macOS / Linux)
#
#  Zero cloud dependencies. Sets up everything needed to run
#  Mindful and its MIND memory library completely offline.
#
#  Steps:
#    1. Check Python (3.10+)
#    2. Check / install Ollama
#    3. Create venv for Mindful
#    4. Install Mindful requirements
#    5. Create venv for MIND
#    6. Install MIND requirements
#    7. Pull required Ollama models
# ============================================================

set -e
cd "$(dirname "$0")"

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
BOLD='\033[1m'
NC='\033[0m'

echo
echo -e "${BOLD}============================================================${NC}"
echo -e "${BOLD}  Mindful — Fully Local Installer${NC}"
echo -e "${BOLD}============================================================${NC}"
echo
echo "This installer will set up Mindful to run entirely on your"
echo "computer. No internet connection will be required after"
echo "installation finishes."
echo
echo "You only need internet access DURING this install to download"
echo "Ollama and the language models."
echo
read -rp "Press Enter to continue, or Ctrl+C to cancel..."

# ----------------------------------------------------------
# Step 1 — Python
# ----------------------------------------------------------
echo
echo -e "${BOLD}[1/7]${NC} Checking for Python..."
if ! command -v python3 >/dev/null 2>&1; then
    echo -e "  ${RED}X  Python 3 is not installed.${NC}"
    echo
    echo "  macOS: install from https://www.python.org/downloads/"
    echo "         or run: brew install python@3.11"
    echo "  Linux: sudo apt install python3 python3-venv python3-pip"
    echo
    exit 1
fi
PYVER=$(python3 --version | awk '{print $2}')
echo -e "  ${GREEN}OK${NC} Python ${PYVER} detected."

# ----------------------------------------------------------
# Step 2 — Ollama
# ----------------------------------------------------------
echo
echo -e "${BOLD}[2/7]${NC} Checking for Ollama..."
if ! command -v ollama >/dev/null 2>&1; then
    echo -e "  ${YELLOW}Ollama is not installed. Installing now...${NC}"
    echo "  (This uses the official install script from https://ollama.com)"
    echo
    if ! curl -fsSL https://ollama.com/install.sh | sh; then
        echo -e "  ${RED}X  Automatic install failed.${NC}"
        echo
        echo "  Please install manually:"
        echo "    macOS:  download from https://ollama.com/download/mac"
        echo "    Linux:  https://ollama.com/download/linux"
        echo
        exit 1
    fi
fi
echo -e "  ${GREEN}OK${NC} Ollama detected."

# Make sure the Ollama service is reachable
echo "  Making sure Ollama is running..."
if ! curl -fsS http://localhost:11434/api/version >/dev/null 2>&1; then
    echo "  Ollama service is not responding. Starting it..."
    # Background the service; ignore if it's already up
    nohup ollama serve >/tmp/ollama.log 2>&1 &
    sleep 4
fi

# ----------------------------------------------------------
# Step 3 — Mindful venv
# ----------------------------------------------------------
echo
echo -e "${BOLD}[3/7]${NC} Creating Mindful virtual environment..."
if [ ! -x ".venv/bin/python" ]; then
    python3 -m venv .venv
    echo -e "  ${GREEN}OK${NC} Mindful venv created."
else
    echo -e "  ${GREEN}OK${NC} Mindful venv already exists."
fi

# ----------------------------------------------------------
# Step 4 — Mindful requirements
# ----------------------------------------------------------
echo
echo -e "${BOLD}[4/7]${NC} Installing Mindful Python packages (this may take a few minutes)..."
# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install --upgrade pip >/dev/null
python -m pip install -r requirements.txt
deactivate
echo -e "  ${GREEN}OK${NC} Mindful packages installed."

# ----------------------------------------------------------
# Step 5 — MIND venv
# ----------------------------------------------------------
echo
echo -e "${BOLD}[5/7]${NC} Creating MIND virtual environment..."
if [ ! -d "../MIND" ]; then
    echo -e "  ${RED}X  MIND directory not found at ../MIND${NC}"
    echo "     Please make sure the MIND folder is next to Mindful."
    exit 1
fi
pushd "../MIND" >/dev/null
if [ ! -x ".venv/bin/python" ]; then
    python3 -m venv .venv
    echo -e "  ${GREEN}OK${NC} MIND venv created."
else
    echo -e "  ${GREEN}OK${NC} MIND venv already exists."
fi
popd >/dev/null

# ----------------------------------------------------------
# Step 6 — MIND requirements
# ----------------------------------------------------------
echo
echo -e "${BOLD}[6/7]${NC} Installing MIND Python packages (this may take a few minutes)..."
pushd "../MIND" >/dev/null
# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install --upgrade pip >/dev/null
python -m pip install -r requirements.txt
deactivate
popd >/dev/null
echo -e "  ${GREEN}OK${NC} MIND packages installed."

# ----------------------------------------------------------
# Step 7 — Pull models
# ----------------------------------------------------------
echo
echo -e "${BOLD}[7/7]${NC} Downloading local language models..."
echo "       This is the slow step — about 3.3 GB."
echo "       You only need to do this once."
echo

pull_model () {
    local model="$1"
    local label="$2"
    echo "  Pulling ${model} (${label})..."
    if ! ollama pull "${model}"; then
        echo -e "  ${RED}X  Model download failed: ${model}${NC}"
        echo "     Check your internet connection and re-run this installer."
        echo "     Already-downloaded layers are cached by Ollama."
        exit 1
    fi
}

pull_model "gemma3:4b"                   "talking, seeing and remembering"

echo
echo -e "${BOLD}============================================================${NC}"
echo -e "${BOLD}  Install complete!${NC}"
echo -e "${BOLD}============================================================${NC}"
echo
echo "  You can now launch Mindful by running:"
echo "      ./Mindful.sh        (or double-click Mindful.bat on Windows)"
echo
echo "  After this, Mindful works fully offline."
echo
