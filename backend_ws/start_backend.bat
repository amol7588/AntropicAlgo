@echo off
title AlgoTrade Backend
cd /d "%~dp0"

echo --- AlgoTrade Backend Setup ---

if not exist venv (
    echo Creating virtual environment...
    python -m venv venv
    if errorlevel 1 (
        echo ERROR: Failed to create venv. Make sure Python is installed and in PATH.
        pause
        exit /b 1
    )
)

echo Activating virtual environment...
call venv\Scripts\activate.bat

echo Installing dependencies...
pip install -r requirements.txt --quiet

echo Starting backend on port 8000...
set APP_ENV=production
uvicorn main:app --port 8000

pause
