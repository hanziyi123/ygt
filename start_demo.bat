@echo off
setlocal
cd /d "%~dp0"
echo Starting causal graph workbench...
start "causalflow-server" cmd /k "%~dp0.venv\Scripts\python.exe" -m streamlit run streamlit_app.py --server.port 8502 --server.address 127.0.0.1 --server.headless true
timeout /t 3 >nul
start "" http://127.0.0.1:8502
echo.
echo Demo URL: http://127.0.0.1:8502
echo Close the "causalflow-server" window to stop the service.
pause
