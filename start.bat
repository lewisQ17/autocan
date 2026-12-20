@echo off
rem AutoCAN starten op Windows: dubbelklik dit bestand.
rem De eerste keer maakt het zelf een eigen omgeving en installeert alles (1 tot 3 minuten, internet nodig). Daarna start het meteen.
rem Extra opties gaan door naar AutoCAN, bv.:  start.bat --port 8743
rem Het echte werk staat in install\bootstrap.py. Dit bestand zoekt alleen een Python om dat mee te starten.
setlocal EnableExtensions
chcp 65001 >nul 2>nul
set "PYTHONUTF8=1"
cd /d "%~dp0"

if not exist "%~dp0install\bootstrap.py" goto :nietuitgepakt

set "PYCMD="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul && set "PYCMD=py -3"
if not defined PYCMD (
  python -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul && set "PYCMD=python"
)
if not defined PYCMD (
  python3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul && set "PYCMD=python3"
)
if not defined PYCMD goto :geenpython

%PYCMD% "%~dp0install\bootstrap.py" %*
set "RC=%errorlevel%"
if not "%RC%"=="0" (
  echo.
  pause
)
exit /b %RC%

:geenpython
echo.
echo ----------------------------------------------------------------
echo   AutoCAN kan nog niet starten: er staat geen Python op je computer.
echo ----------------------------------------------------------------
echo   AutoCAN heeft Python 3.11 of nieuwer nodig.
echo.
echo   1. Ga naar https://www.python.org/downloads/ en download de nieuwste Python voor Windows.
echo   2. Open het bestand. Vink onderaan "Add python.exe to PATH" aan en klik op "Install Now".
echo   3. Dubbelklik daarna opnieuw op start.bat.
echo.
pause
exit /b 2

:nietuitgepakt
echo.
echo AutoCAN kan nog niet starten: dit bestand staat niet in de AutoCAN-map.
echo Pak het zip-bestand eerst helemaal uit en dubbelklik dan op start.bat in de uitgepakte map.
echo.
pause
exit /b 2
