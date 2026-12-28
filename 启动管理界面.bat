@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "BOT_ENV=%LOCALAPPDATA%\WeChatAlive\venv"
if not exist "%BOT_ENV%\Scripts\pythonw.exe" set "BOT_ENV=%~dp0.venv"
if not exist "%BOT_ENV%\Scripts\pythonw.exe" (
  echo 请先运行“首次安装.bat”
  pause
  exit /b 1
)
start "微信 AI 机器人管理" "%BOT_ENV%\Scripts\pythonw.exe" "bot_dashboard.py"

