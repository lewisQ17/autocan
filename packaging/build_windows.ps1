# Build AutoCAN.exe (folder dist\AutoCAN), a zip and, when Inno Setup (iscc) is installed, an installer.
# Run on a build machine (GitHub Actions windows-latest), NOT on the owner's Mac. Needs: Python 3.11+, Rust (rustup).
$ErrorActionPreference = 'Stop'
# PowerShell does not stop on a failing program by itself: check the exit code after every external command.
function Check($what) { if ($LASTEXITCODE -ne 0) { throw "$what mislukt (exit $LASTEXITCODE)" } }
Set-Location (Join-Path $PSScriptRoot '..')
python -m venv build\venv; Check 'venv'
& build\venv\Scripts\Activate.ps1
python -m pip install --upgrade pip maturin; Check 'pip maturin'
Push-Location native; maturin build --release --out ..\build\wheels; $rc = $LASTEXITCODE; Pop-Location; if ($rc -ne 0) { throw "maturin mislukt (exit $rc)" }
python -m pip install (Get-ChildItem build\wheels\autocan_native-*.whl | Select-Object -First 1).FullName
Check 'pip native wheel'
python -m pip install -e '.[desktop]'; Check 'pip desktop'
python packaging\make_icons.py packaging\icons; Check 'make_icons'
python -m PyInstaller --noconfirm --clean --distpath dist --workpath build\pyi packaging\autocan.spec; Check 'PyInstaller'
if (-not (Test-Path dist\AutoCAN\AutoCAN.exe)) { throw 'AutoCAN.exe is niet gemaakt' }
Compress-Archive -Path dist\AutoCAN -DestinationPath dist\AutoCAN-windows.zip -Force
$iscc = Get-Command iscc -ErrorAction SilentlyContinue
$version = python -c "from importlib.metadata import version; print(version('autocan'))"; Check 'versienummer'
if ($iscc) { & iscc "/DAppVersion=$version" packaging\autocan.iss; Check 'Inno Setup' } else { Write-Host 'Inno Setup niet gevonden: alleen de zip is gemaakt.' }
Write-Host 'Klaar: dist\AutoCAN\AutoCAN.exe, dist\AutoCAN-windows.zip'
