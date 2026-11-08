@echo off
setlocal
cd /d "C:\story-pipeline-ssh"
set "GIT=C:\Users\danil\.cache\codex-runtimes\codex-primary-runtime\dependencies\native\git\cmd\git.exe"
if not exist "%GIT%" (
  echo Git not found. Update cancelled.
  pause
  exit /b 1
)
echo Updating Story Pipeline from GitHub using SSH...
echo Local database and settings are not deleted.
echo.
"%GIT%" pull --ff-only origin main
if errorlevel 1 (
  echo.
  echo Update failed. Existing files have not been reset or deleted.
  echo Check the error above, then close this window.
  pause
  exit /b 1
)
echo.
echo Update completed. Restart the Story Pipeline server to use the new version.
echo Existing projects, passwords and API keys were preserved.
pause
