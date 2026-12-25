@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ============================================
echo   Peter Pool - Windows First-Time Setup
echo ============================================

where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python 3.10+ not found on PATH. Install Python first.
    exit /b 1
)

where npm >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Node.js / npm not found on PATH. Install Node.js 18+ first.
    exit /b 1
)

if not exist ".env" (
    copy ".env.example" ".env" >nul
    echo [INFO] Created .env from .env.example. Add your API keys or local LLM URL before launching.
)

echo [1/3] Installing Python dependencies...
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
if errorlevel 1 exit /b 1

echo [2/3] Building React desktop UI...
pushd frontend
call npm install
if errorlevel 1 (
    popd
    exit /b 1
)
call npm run build
if errorlevel 1 (
    popd
    exit /b 1
)
popd

echo [3/3] Creating Peter Pool Desktop and Start Menu shortcuts...
python install_shortcuts.py

echo.
echo Setup complete!
echo 1. Edit .env with your Groq / Google AI Studio keys OR local LLM endpoint.
echo 2. Double-click "Peter Pool" on your Desktop (or run pythonw launch_peter_pool.pyw).
pause
