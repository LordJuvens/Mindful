@echo off
cd /d "%~dp0"
echo [MIND] Setup — installing all dependencies into .venv
echo.

if not exist ".venv" (
    echo Creating virtual environment...
    python -m venv .venv
    if errorlevel 1 (
        echo ERROR: Could not create .venv. Is Python installed and on PATH?
        pause
        exit /b 1
    )
)

call .venv\Scripts\activate.bat

echo Installing packages from requirements.txt...
pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo ERROR: Some packages failed to install.
    pause
    exit /b 1
)

echo.
echo ============================================================
echo  Setup complete! You can now run MIND.bat to launch the app.
echo ============================================================
pause
