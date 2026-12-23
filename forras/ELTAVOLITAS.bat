@echo off
setlocal
chcp 65001 >nul
if not exist "%~dp0adatok\python\python.exe" (
  echo Hianyzik a telepito. Bontsd ki a teljes ZIP-et, majd onnan inditsd!
  pause
  exit /b 1
)
"%~dp0adatok\python\python.exe" -I -B -X utf8 "%~dp0adatok\kod\telepito.py" --remove %*
set "rc=%errorlevel%"
pause
exit /b %rc%
