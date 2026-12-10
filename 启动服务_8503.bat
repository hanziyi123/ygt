@echo off
chcp 65001 >nul
cd /d D:\加氢裂化\cause_effect
title 因果图操作台 8503（uv venv · 关窗口即停止）
:loop
echo [%date% %time%] 启动服务（.venv）...
".venv\Scripts\python.exe" -m streamlit run streamlit_app.py --server.port 8503 --server.address 127.0.0.1 --server.headless true --server.fileWatcherType none
echo.
echo [%date% %time%] 服务退出，3 秒后自动重启（Ctrl+C 或关窗口可停止）
timeout /t 3 >nul
goto loop
