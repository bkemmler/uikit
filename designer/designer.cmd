@echo off
rem Starts the uikit designer on Windows: double click, or designer.cmd [template or folder] [options]
setlocal
set "RUN=python"
where py >nul 2>nul && set "RUN=py -3"
%RUN% "%~dp0app.py" %*
if errorlevel 1 (
  echo.
  echo The designer ended with an error. It needs Python 3.9 or newer, see the message above.
  pause
)
