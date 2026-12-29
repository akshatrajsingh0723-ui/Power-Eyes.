@echo off
rem India Solar Map: open the website on this computer (Windows).
rem Browsers block the page's scripts and data when site\index.html is opened as a file (file://), so this serves the
rem site folder on a local port and opens it in the default browser. Close this window (or Ctrl+C) to stop the server.
rem Usage: open-map.bat [port]      default port 8000; README.md, "Run the site locally".
setlocal
set "PORT=8000"
if not "%~1"=="" set "PORT=%~1"
set "PY=python"
where python >nul 2>nul || set "PY=py"
where %PY% >nul 2>nul || (
  echo Python was not found. Install Python 3 from https://www.python.org/ and run this file again.
  pause
  exit /b 1
)
cd /d "%~dp0site"
echo India Solar Map: http://127.0.0.1:%PORT%/   (close this window to stop the server)
rem open the browser after the server has had two seconds to start
start "" /b cmd /c "ping -n 3 127.0.0.1 >nul & start http://127.0.0.1:%PORT%/"
%PY% -m http.server %PORT% --bind 127.0.0.1
if errorlevel 1 (
  echo.
  echo The server stopped with an error. If port %PORT% is in use, try another one: open-map.bat 8001
  pause
)
