@echo off
cd /d "%~dp0"

echo [MIND] Activating virtual environment...
call .venv\Scripts\activate.bat
if errorlevel 1 (
    echo.
    echo ERROR: Could not activate .venv
    echo Make sure you have created a virtual environment at .venv\
    echo Run:  python -m venv .venv
    pause
    exit /b 1
)

echo [MIND] Checking / installing dependencies...
pip install -r requirements.txt --quiet
if errorlevel 1 (
    echo.
    echo ERROR: pip install failed. Check your internet connection and requirements.txt
    pause
    exit /b 1
)

echo [MIND] Starting...
python app.py
if errorlevel 1 (
    echo.
    echo ERROR: app.py exited with an error (see above).
    echo Common causes:
    echo   - Ollama is not running (open the Ollama app, or run 'ollama serve')
    echo   - Required models not pulled yet (run the installer again)
    echo   - Missing Python dependency (re-run the installer)
    pause
)
