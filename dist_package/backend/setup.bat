@echo off
echo ================================
echo Trading Platform - Backend Setup
echo ================================
echo.

echo Creating virtual environment...
python -m venv venv

echo.
echo Activating virtual environment...
call venv\Scripts\activate

echo.
echo Installing Python dependencies...
pip install -r requirements.txt

echo.
echo ================================
echo Setup Complete!
echo ================================
echo.
echo To start the backend server, run:
echo   python main.py
echo.
echo The API will be available at:
echo   http://localhost:8000
echo   http://localhost:8000/docs (Swagger UI)
echo.
pause
