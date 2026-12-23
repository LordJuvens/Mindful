@echo off
REM ============================================================
REM  Mindful — Fully Local Installer (Windows)
REM
REM  Zero cloud dependencies. Sets up everything needed to run
REM  Mindful and its MIND memory library completely offline.
REM
REM  Steps:
REM    1. Check Python (3.10+)
REM    2. Check / install Ollama
REM    3. Create venv for Mindful
REM    4. Install Mindful requirements
REM    5. Create venv for MIND
REM    6. Install MIND requirements
REM    7. Pull required Ollama models
REM ============================================================

setlocal enabledelayedexpansion
cd /d "%~dp0"

echo.
echo ============================================================
echo   Mindful — Fully Local Installer
echo ============================================================
echo.
echo This installer will set up Mindful to run entirely on your
echo computer. No internet connection will be required after
echo installation finishes.
echo.
echo You only need internet access DURING this install to download
echo Ollama and the language models.
echo.
pause

REM ----------------------------------------------------------
REM Step 1 — Check Python
REM ----------------------------------------------------------
echo.
echo [1/7] Checking for Python...
where python >nul 2>&1
if errorlevel 1 (
    echo.
    echo   X  Python is not installed or not on PATH.
    echo.
    echo   Please install Python 3.10 or newer from:
    echo       https://www.python.org/downloads/
    echo.
    echo   IMPORTANT: During install, check the box that says
    echo              "Add python.exe to PATH".
    echo.
    pause
    exit /b 1
)
for /f "tokens=2 delims= " %%v in ('python --version 2^>^&1') do set PYVER=%%v
echo   OK Python %PYVER% detected.

REM ----------------------------------------------------------
REM Step 2 — Check / install Ollama
REM ----------------------------------------------------------
echo.
echo [2/7] Checking for Ollama...
where ollama >nul 2>&1
if errorlevel 1 (
    echo.
    echo   Ollama is not installed. It's the local model runtime.
    echo.
    echo   Please download and install from:
    echo       https://ollama.com/download/windows
    echo.
    echo   After the installer finishes, re-run this script.
    echo.
    pause
    exit /b 1
)
echo   OK Ollama detected.

REM Make sure the Ollama service is reachable
echo   Making sure Ollama is running...
curl -s http://localhost:11434/api/version >nul 2>&1
if errorlevel 1 (
    echo   Ollama service is not responding. Starting it...
    start "" ollama serve
    timeout /t 5 /nobreak >nul
)

REM ----------------------------------------------------------
REM Step 3 — Mindful venv
REM ----------------------------------------------------------
echo.
echo [3/7] Creating Mindful virtual environment...
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    if errorlevel 1 (
        echo   X  Failed to create venv.
        pause
        exit /b 1
    )
    echo   OK Mindful venv created.
) else (
    echo   OK Mindful venv already exists.
)

REM ----------------------------------------------------------
REM Step 4 — Install Mindful requirements
REM ----------------------------------------------------------
echo.
echo [4/7] Installing Mindful Python packages (this may take a few minutes)...
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip >nul
python -m pip install -r requirements.txt
if errorlevel 1 (
    echo   X  Mindful install failed.
    pause
    exit /b 1
)
echo   OK Mindful packages installed.
call .venv\Scripts\deactivate.bat

REM ----------------------------------------------------------
REM Step 5 — MIND venv
REM ----------------------------------------------------------
echo.
echo [5/7] Creating MIND virtual environment...
if exist "..\MIND" (
    pushd "..\MIND"
    if not exist ".venv\Scripts\python.exe" (
        python -m venv .venv
        if errorlevel 1 (
            echo   X  Failed to create MIND venv.
            popd
            pause
            exit /b 1
        )
        echo   OK MIND venv created.
    ) else (
        echo   OK MIND venv already exists.
    )
    popd
) else (
    echo   X  MIND directory not found at ..\MIND
    echo      Please make sure the MIND folder is next to Mindful.
    pause
    exit /b 1
)

REM ----------------------------------------------------------
REM Step 6 — Install MIND requirements
REM ----------------------------------------------------------
echo.
echo [6/7] Installing MIND Python packages (this may take a few minutes)...
pushd "..\MIND"
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip >nul
python -m pip install -r requirements.txt
if errorlevel 1 (
    echo   X  MIND install failed.
    call .venv\Scripts\deactivate.bat
    popd
    pause
    exit /b 1
)
call .venv\Scripts\deactivate.bat
popd
echo   OK MIND packages installed.

REM ----------------------------------------------------------
REM Step 7 — Pull Ollama models
REM ----------------------------------------------------------
echo.
echo [7/7] Downloading local language models...
echo       This is the slow step — about 3.3 GB.
echo       You only need to do this once.
echo.

echo   Pulling qwen3.5:4b (talking, seeing and remembering)...
ollama pull qwen3.5:4b
if errorlevel 1 goto :model_error


echo.
echo ============================================================
echo   Install complete!
echo ============================================================
echo.
echo   You can now launch Mindful by double-clicking:
echo       Mindful.bat
echo.
echo   After this, Mindful works fully offline.
echo.
pause
exit /b 0

:model_error
echo.
echo   X  Model download failed. Check your internet connection
echo      and re-run this installer. Ollama will pick up where
echo      it left off — already-downloaded layers are cached.
echo.
pause
exit /b 1
