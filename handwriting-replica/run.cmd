@echo off
setlocal
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
set PYTHONWARNINGS=ignore
pushd "%~dp0"
".venv\Scripts\python.exe" "scripts\hwr.py" %*
set HWR_EXIT=%ERRORLEVEL%
popd
exit /b %HWR_EXIT%
