@echo off
echo ============================================================
echo  pdf-po-sync — Update Script
echo ============================================================
echo.

cd /d "%~dp0"

echo [1/3] Pulling latest code from Git...
git pull origin main
if errorlevel 1 (
    echo ERROR: git pull failed. Check your network or repo access.
    pause
    exit /b 1
)

echo.
echo [2/3] Installing / updating Python dependencies...
pip install -r requirements.txt --quiet
if errorlevel 1 (
    echo ERROR: pip install failed.
    pause
    exit /b 1
)

echo.
echo [3/3] Done.
echo.
echo Update complete. Changes are live on the next scheduled run.
echo No restart needed — Task Scheduler picks up changes automatically.
echo.
pause