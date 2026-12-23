@echo off
cd /d "%~dp0"

echo [MIND] Activating virtual environment...
call .venv\Scripts\activate.bat
if errorlevel 1 (
    echo ERROR: Could not activate .venv
    pause
    exit /b 1
)

echo [MIND] Installing / updating all dependencies...
pip install -r requirements.txt --quiet
if errorlevel 1 (
    echo ERROR: pip install -r requirements.txt failed.
    pause
    exit /b 1
)

echo [MIND] Installing PyInstaller...
pip install pyinstaller --quiet

echo [MIND] Building executable...
echo       (first build takes several minutes - please wait)
echo.

REM Core hidden imports that PyInstaller misses for FastAPI + uvicorn
set HI=--hidden-import fastapi
set HI=%HI% --hidden-import uvicorn
set HI=%HI% --hidden-import uvicorn.logging
set HI=%HI% --hidden-import uvicorn.loops
set HI=%HI% --hidden-import uvicorn.loops.auto
set HI=%HI% --hidden-import uvicorn.protocols
set HI=%HI% --hidden-import uvicorn.protocols.http
set HI=%HI% --hidden-import uvicorn.protocols.http.auto
set HI=%HI% --hidden-import uvicorn.protocols.websockets
set HI=%HI% --hidden-import uvicorn.protocols.websockets.auto
set HI=%HI% --hidden-import uvicorn.lifespan
set HI=%HI% --hidden-import uvicorn.lifespan.on
set HI=%HI% --hidden-import starlette
set HI=%HI% --hidden-import anyio
set HI=%HI% --hidden-import anyio._backends._asyncio
set HI=%HI% --hidden-import anyio._backends._trio
set HI=%HI% --hidden-import email.mime.text
set HI=%HI% --hidden-import email.mime.multipart
set HI=%HI% --hidden-import multipart

REM Collect full packages (picks up all sub-modules and data files)
set CA=--collect-all fastapi
set CA=%CA% --collect-all uvicorn
set CA=%CA% --collect-all starlette
set CA=%CA% --collect-all pydantic
set CA=%CA% --collect-all pydantic_core
set CA=%CA% --collect-all anyio
set CA=%CA% --collect-all webview
set CA=%CA% --collect-all requests
set CA=%CA% --collect-all httpx
set CA=%CA% --collect-all dotenv

IF EXIST "docs\icon.ico" (
    pyinstaller --onefile --windowed --name MIND %HI% %CA% --icon=docs\icon.ico app.py
) ELSE (
    pyinstaller --onefile --windowed --name MIND %HI% %CA% app.py
)

if errorlevel 1 (
    echo.
    echo ERROR: PyInstaller build failed. See output above.
    pause
    exit /b 1
)

REM Copy .env next to the exe (optional — MIND v2 is fully local, .env
REM is only needed if you want to override MIND_MODEL / MIND_OLLAMA_URL).
IF EXIST ".env" (
    copy /Y ".env" "dist\.env" >nul
    echo [MIND] Copied .env to dist\.env
)

echo.
echo ============================================================
echo  Build complete!
echo  Executable: dist\MIND.exe
echo.
echo  Remember: MIND needs Ollama running on localhost:11434
echo  with qwen3.5:4b (or your configured MIND_MODEL) pulled.
echo  If the exe fails silently, check dist\mind_error.log
echo ============================================================
pause
