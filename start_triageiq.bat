@echo off
title TriageIQ - Smart Hospital Server (Wi-Fi / Hotspot Mode)
cd /d "%~dp0"
echo ========================================================
echo   TriageIQ Smart Hospital System Starting
echo ========================================================
echo.

:: Ensure Windows Firewall allows incoming phone/tablet connections on port 8000 (including Mobile Hotspot / Public networks)
netsh advfirewall firewall show rule name="TriageIQ-Port-8000" >nul 2>&1
if errorlevel 1 (
    echo Opening Windows Firewall TCP port 8000 for Wi-Fi and Mobile Hotspot...
    powershell -NoProfile -Command "Start-Process netsh -ArgumentList 'advfirewall firewall add rule name=\"TriageIQ-Port-8000\" dir=in action=allow protocol=TCP localport=8000 profile=any' -Verb RunAs -Wait" >nul 2>&1
)

echo   Laptop Browser URL:  http://localhost:8000
echo   Hostname URL (mDNS): http://%COMPUTERNAME%.local:8000/doctor
for /f "usebackq delims=" %%i in (`powershell -NoProfile -Command "Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -ne '127.0.0.1' -and $_.IPAddress -notlike '169.254.*' -and $_.InterfaceAlias -notmatch 'vEthernet|VirtualBox|VMware|WSL|Loopback' } | Select-Object -ExpandProperty IPAddress"`) do (
    echo   Mobile / Hotspot URL: http://%%i:8000/doctor
)
echo.
echo   TIP: If using Phone Hotspot + Mobile Data and you want a REAL
echo   installable app (not shortcut), run start_triageiq_https.bat instead!
echo   Keep this window open during your exhibition! Ctrl+C to stop.
echo ========================================================
echo.
start "" http://localhost:8000
"%~dp0venv\Scripts\python.exe" -m uvicorn app.main:app --host 0.0.0.0 --port 8000
pause
