@echo off
setlocal EnableExtensions
chcp 65001 >nul 2>&1
pushd "%~dp0"
if errorlevel 1 goto :cd_err

set "VENV_PY=%CD%\.venv\Scripts\python.exe"
if exist "%VENV_PY%" goto :run_app

echo [TabForge] Creating Python virtual environment and installing dependencies...
where python >nul 2>&1
if errorlevel 1 goto :no_python
python -m venv ".venv"
if errorlevel 1 goto :venv_err
"%VENV_PY%" -m pip install --prefer-binary -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt
if errorlevel 1 goto :pip_err

:run_app
echo [TabForge] Starting local server at http://127.0.0.1:8765 ...
echo [TabForge] Press Ctrl+C or close this window to stop.
"%VENV_PY%" -m tabforge %*
if errorlevel 1 (
    echo.
    echo [TabForge] Server exited with an error.
    pause
)
popd
exit /b %errorlevel%

:cd_err
echo [TabForge] Failed to switch to project directory.
pause
exit /b 1

:no_python
echo [TabForge] Python 3.11+ not found in PATH. Please install Python first.
pause
exit /b 1

:venv_err
echo [TabForge] Failed to create .venv virtual environment.
pause
exit /b 1

:pip_err
echo [TabForge] Failed to install dependencies. Check your network and try again.
pause
exit /b 1
