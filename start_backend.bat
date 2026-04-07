@echo off
:: start_backend.bat
cd /d "C:\AlgoTrade\backend_ws"
call venv\Scripts\activate.bat
uvicorn main:app --host 127.0.0.1 --port 8000
pause
