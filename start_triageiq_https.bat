@echo off
title TriageIQ - Mobile Hotspot + Real Installable App (HTTPS Mode)
cd /d "%~dp0"
echo ====================================================================
echo   TriageIQ Exhibition Launcher (HTTPS Mode for Mobile Data/Hotspot)
echo ====================================================================
echo.
echo Starting TriageIQ server on port 8000...
start "TriageIQ Backend" cmd /k ""%~dp0venv\Scripts\python.exe" -m uvicorn app.main:app --host 0.0.0.0 --port 8000"
timeout /t 3 /nobreak >nul

where cloudflared >nul 2>&1
if %errorlevel%==0 (
    echo Using Cloudflare Quick Tunnel for instant HTTPS...
    echo Look for the https://....trycloudflare.com link below, open /doctor on mobile, and tap Install!
    echo.
    cloudflared tunnel --url http://localhost:8000
) else (
    echo Opening instant HTTPS tunnel via Pinggy ^(works with Mobile Hotspot + Mobile Data^)...
    echo Copy the https://....pinggy.link URL below, open /doctor on your phone, and tap Install Doctor App!
    echo ^(If asked a passphrase/confirmation, just press Enter^)
    echo.
    ssh -p 443 -o StrictHostKeyChecking=no -o ServerAliveInterval=30 -R0:localhost:8000 a.pinggy.io
)
pause
