@echo off
setlocal
set PORT=8098
set ROOT=%~dp0
set SITE_URL=http://127.0.0.1:%PORT%/

REM ------------------------------------------------------------
REM Showcase site launcher: kills any old instance on the port,
REM starts the FastAPI server, then opens the homepage in the
REM default browser as soon as the port is actually listening.
REM
REM Data comes from the site-owned snapshot data/catalog/active/.
REM Import first: .venv\Scripts\python.exe import_site_data.py --source <dir>
REM See docs/developer/DATA_CONTRACT.md.
REM
REM Usage:
REM   start_site.bat             start (and restart if already running) + open browser
REM   start_site.bat nobrowser   start only, do not open the browser
REM
REM Keep this file ASCII-only and CRLF. cmd parses .bat bytes with the OEM
REM codepage (936 on zh-CN); UTF-8 Chinese in REM lines can swallow the CRLF
REM and turn the tail of a comment into a bogus command.
REM ------------------------------------------------------------

REM Data root: XDJ_SITE_DATA_DIR or default data/ (see docs/developer/DATA_CONTRACT.md)

REM Kill any previous server instance listening on the port
for /f "tokens=5" %%p in ('netstat -ano ^| findstr ":%PORT% " ^| findstr LISTENING') do (
    echo Killing old server on port %PORT% ^(PID %%p^)
    taskkill /PID %%p /F >nul 2>&1
)

if /i "%~1"=="nobrowser" goto :serve

REM Wait until the port actually accepts connections (max ~40s), then hand
REM the URL to the default browser. A fixed sleep would open the browser too
REM early on a cold start and land on the browser's "can't reach" page.
start "" /min powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command ^
 "$u='%SITE_URL%'; for($i=0;$i -lt 100;$i++){ $c=New-Object Net.Sockets.TcpClient; try{ $c.Connect('127.0.0.1',%PORT%); $c.Close(); Start-Process $u; break }catch{ $c.Close(); Start-Sleep -Milliseconds 400 } }"

:serve
echo Starting showcase site: %SITE_URL%
echo Close this window to stop the server.
"%ROOT%.venv\Scripts\python.exe" "%ROOT%api.py" --port %PORT%
