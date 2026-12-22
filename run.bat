@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Setting up Snapline...
  py -3.12 -m venv .venv || goto :error
  ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt || goto :error
)
start "" ".venv\Scripts\pythonw.exe" "%~dp0app.py"
exit /b 0
:error
echo.
echo Setup failed. Make sure Python 3.12 is installed and available as "py -3.12".
pause
exit /b 1
