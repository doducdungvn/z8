@echo off
setlocal
echo Starting zLo Bot Server (Zalo Web + Telegram)...
cd /d "%~dp0telegram_bot"
"C:\Users\Z\AppData\Local\Programs\Python\Python313\python.exe" app.py
pause
