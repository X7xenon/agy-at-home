@echo off
rem Launcher for agy-at-home-inbox on Windows (cmd). Copy into a folder on PATH, e.g. %USERPROFILE%\.local\bin.
rem Set AGY_ROOT if the repo is not at %USERPROFILE%\agy-at-home.
setlocal
if "%AGY_ROOT%"=="" set "AGY_ROOT=%USERPROFILE%\agy-at-home"
if exist "%AGY_ROOT%\server\.venv\Scripts\python.exe" (
  set "PY=%AGY_ROOT%\server\.venv\Scripts\python.exe"
) else (
  set "PY=python"
)
"%PY%" -I "%AGY_ROOT%\bin\agy-at-home-inbox" %*
exit /b %ERRORLEVEL%
