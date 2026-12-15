@echo off
setlocal
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -File "%~dp0Setup-Host.ps1"
set "result=%errorlevel%"
if not "%result%"=="0" echo Host stopped. Check the message above. If a policy blocked the script, contact your administrator.
pause
exit /b %result%
