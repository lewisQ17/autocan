@echo off
rem AutoCAN starten met toegang vanaf je telefoon (via je eigen wifi, met een koppelcode). Dubbelklik dit bestand.
call "%~dp0start.bat" --lan %*
exit /b %errorlevel%
