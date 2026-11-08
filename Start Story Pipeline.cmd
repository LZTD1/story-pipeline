@echo off
setlocal
cd /d "C:\story-pipeline-ssh"
for /f "usebackq delims=" %%P in ("C:\story-pipeline-ssh\server\local-password.txt") do set "MYPWD=%%P"
if not defined MYPWD (
  echo Password file missing. Startup cancelled.
  pause
  exit /b 1
)
start "Story Pipeline Server" /min "%LocalAppData%\Programs\Python\Python312\python.exe" server\app.py
 timeout /t 3 /nobreak >nul
start "" http://localhost:8760/login
endlocal
