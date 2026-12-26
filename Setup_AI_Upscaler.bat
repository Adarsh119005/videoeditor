@echo off
cd /d "%~dp0"
echo Installing the optional CPU AI upscaler in a separate virtual environment...
python "%~dp0setup_ai_upscaler.py"
if errorlevel 1 echo Setup failed. See the error above. Try Python 3.11 or 3.12.
pause
