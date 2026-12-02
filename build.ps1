param([switch]$SkipInstall)
$ErrorActionPreference = 'Stop'
$previousCache = $env:PYINSTALLER_CONFIG_DIR
$env:PYINSTALLER_CONFIG_DIR = Join-Path $PSScriptRoot 'build/.pyinstaller-cache'
Push-Location -LiteralPath $PSScriptRoot
try {
    if (!(Test-Path -LiteralPath '.venv\Scripts\python.exe')) {
        & cmd.exe /d /c start_hub.bat diag --once
        if ($LASTEXITCODE -ne 0) { throw 'Python environment setup failed.' }
    }
    $python = (Resolve-Path -LiteralPath '.venv\Scripts\python.exe').Path
    if (!$SkipInstall) {
        & $python -B -m pip --isolated --disable-pip-version-check --no-cache-dir install --index-url https://pypi.org/simple -r requirements-build.txt
        if ($LASTEXITCODE -ne 0) { throw 'Build dependency installation failed.' }
    }
    & $python -B -m unittest discover -s tests -v
    if ($LASTEXITCODE -ne 0) { throw 'Unit tests failed.' }

    $arguments = @(
        '-B', '-m', 'PyInstaller', '--clean', '--noconfirm', '--onefile', '--noconsole', '--noupx',
        '--name', 'ProjectTrack', '--icon', "$PSScriptRoot/assets/ProjectTrack.ico",
        '--manifest', "$PSScriptRoot/assets/projecttrack.manifest", '--version-file', "$PSScriptRoot/assets/version.txt",
        '--specpath', 'build', '--workpath', 'build/pyinstaller', '--distpath', 'dist',
        '--add-data', "$PSScriptRoot/web:web", '--add-data', "$PSScriptRoot/chrome_ext:chrome_ext",
        '--add-data', "$PSScriptRoot/assets/ProjectTrack.ico:assets",
        '--collect-binaries', 'pythonnet', '--hidden-import', 'clr', "$PSScriptRoot/launcher.py"
    )
    & $python @arguments
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed.' }
    $artifact = Get-Item -LiteralPath 'dist\ProjectTrack.exe'
    [pscustomobject]@{
        Path = $artifact.FullName
        Bytes = $artifact.Length
        SHA256 = (Get-FileHash -LiteralPath $artifact.FullName -Algorithm SHA256).Hash
    } | Format-List
} finally {
    Pop-Location
    $env:PYINSTALLER_CONFIG_DIR = $previousCache
}
