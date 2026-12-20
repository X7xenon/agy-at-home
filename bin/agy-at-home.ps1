# Launcher for agy-at-home on Windows PowerShell.
# Copy into a folder on PATH, e.g. %USERPROFILE%\.local\bin.
# Set AGY_ROOT if the repo is not at %USERPROFILE%\agy-at-home.
$ErrorActionPreference = "Stop"
$root = if ($env:AGY_ROOT) { $env:AGY_ROOT } else { Join-Path $env:USERPROFILE "agy-at-home" }
$py = Join-Path $root "server\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }
& $py -I (Join-Path $root "bin\agy-at-home") @args
exit $LASTEXITCODE
