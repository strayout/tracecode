@echo off
chcp 65001 >nul
cd /d "%~dp0"
set PORT=8799
if not "%~1"=="" set PORT=%~1
echo Starting TraceCode Control Plane at http://127.0.0.1:%PORT%/
start "TraceCode Server" .venv\Scripts\python.exe scripts\start_server.py --host 127.0.0.1 --port %PORT%
powershell -NoProfile -Command "$u='http://127.0.0.1:%PORT%/api/health'; for($i=0;$i -lt 30;$i++){try{$r=Invoke-RestMethod -Uri $u -TimeoutSec 2; if($r.status -eq 'ok'){Start-Process 'http://127.0.0.1:%PORT%/'; exit 0}}catch{}; Start-Sleep -Milliseconds 300}; Write-Host 'Server did not become ready on %PORT% within 9s.'"
