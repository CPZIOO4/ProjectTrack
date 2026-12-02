@echo off
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto run
if defined PROJECTTRACK_PYTHON goto bootstrap
for /f "delims=" %%I in ('py -3 -c "import sys; assert sys.version_info >= (3,11); print(sys.executable)" 2^>nul') do set "PROJECTTRACK_PYTHON=%%I"
if defined PROJECTTRACK_PYTHON goto bootstrap
for /f "delims=" %%I in ('python -c "import sys; assert sys.version_info >= (3,11); print(sys.executable)" 2^>nul') do set "PROJECTTRACK_PYTHON=%%I"
if defined PROJECTTRACK_PYTHON goto bootstrap
for /f "delims=" %%I in ('powershell.exe -NoProfile -Command "foreach ($item in (Get-AppxPackage -Name 'OpenAI.CodexPrimaryRuntime.*')) { $entry = Join-Path $item.InstallLocation 'dependencies\python\python.exe'; if (Test-Path -LiteralPath $entry) { $entry; break } }"') do set "PROJECTTRACK_PYTHON=%%I"
if not defined PROJECTTRACK_PYTHON (
  echo Python 3.11+ is required. Set PROJECTTRACK_PYTHON to the full path to python.exe.
  exit /b 1
)

:bootstrap
"%PROJECTTRACK_PYTHON%" -B -m venv ".venv"
if errorlevel 1 exit /b 1

:run
".venv\Scripts\python.exe" -B -c "import fastapi, uvicorn, websockets" >nul 2>&1
if errorlevel 1 (
  ".venv\Scripts\python.exe" -B -m pip --isolated --disable-pip-version-check --no-cache-dir install --index-url https://pypi.org/simple -r requirements.txt
  if errorlevel 1 exit /b 1
)
".venv\Scripts\python.exe" -B -m hub %*
exit /b %ERRORLEVEL%
