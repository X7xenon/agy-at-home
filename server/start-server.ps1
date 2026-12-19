# Start the AGY at Home MCP server on Windows as a background process.
# There is no systemd user unit on Windows, so this is the equivalent of `agy-at-home server start`.
#
# Usage:
#   .\start-server.ps1 -PublicUrl "https://<your-tunnel-host>"
#   .\start-server.ps1                       # reads PUBLIC_URL from %USERPROFILE%\.config\agy-at-home\server.env
#
# Bring the tunnel up yourself first (Tailscale or `cloudflared tunnel --url http://127.0.0.1:8791`).

param(
    [string]$PublicUrl = "",
    [string]$RepoRoot = (Split-Path -Parent $PSScriptRoot),
    [int]$Port = 0,
    [string]$StateDir = ""
)

$ErrorActionPreference = "Stop"

$envFile = Join-Path $env:USERPROFILE ".config\agy-at-home\server.env"
$settings = @{}
if (Test-Path $envFile) {
    foreach ($line in Get-Content $envFile) {
        if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') {
            $settings[$Matches[1]] = $Matches[2].Trim('"').Trim("'")
        }
    }
}
if (-not $PublicUrl) { $PublicUrl = $settings["PUBLIC_URL"] }
if (-not $Port) { if ($settings["PORT"]) { $Port = [int]$settings["PORT"] } else { $Port = 8791 } }
if (-not $StateDir) {
    if ($settings["STATE_DIR"]) { $StateDir = $settings["STATE_DIR"] }
    else { $StateDir = Join-Path $env:USERPROFILE ".local\state\agy-at-home" }
}
if (-not $PublicUrl) { throw "No PUBLIC_URL: pass -PublicUrl or set it in $envFile" }

$python = Join-Path $RepoRoot "server\.venv\Scripts\python.exe"
if (-not (Test-Path $python)) { $python = "python" }

# Stop a server we started before, if any.
$pidFile = Join-Path $StateDir "server.pid"
if (Test-Path $pidFile) {
    $old = 0
    [void][int]::TryParse((Get-Content $pidFile -Raw).Trim(), [ref]$old)
    if ($old) { Stop-Process -Id $old -Force -ErrorAction SilentlyContinue }
}

$env:PUBLIC_URL = $PublicUrl
$env:PORT = "$Port"
$env:STATE_DIR = $StateDir
$env:ACCESS = if ($settings["ACCESS"]) { $settings["ACCESS"] } else { "full" }
if ($settings["AGY_AT_HOME_BASH"]) { $env:AGY_AT_HOME_BASH = $settings["AGY_AT_HOME_BASH"] }
# server.env's PATH is meant for the model's commands (it is exported to run_command inside the
# server). Do not overwrite this launcher's own PATH with it, or Python may not find its runtime.

New-Item -ItemType Directory -Force -Path $StateDir | Out-Null
$log = Join-Path $StateDir "server.log"
$out = Join-Path $StateDir "server.out.log"
$proc = Start-Process -FilePath $python -ArgumentList "-I", (Join-Path $RepoRoot "server\server.py") `
    -RedirectStandardError $log -RedirectStandardOutput $out `
    -WindowStyle Hidden -PassThru
$proc.Id | Out-File -Encoding ascii $pidFile

# The venv's python.exe spawns the base interpreter as a child, so the server can take a few
# seconds to bind. Poll instead of checking once, or the script reports a false failure.
$up = $false
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Seconds 1
    try {
        $r = Invoke-WebRequest "http://127.0.0.1:$Port/health" -UseBasicParsing -TimeoutSec 3
        Write-Host "Server up (pid $($proc.Id)): $($r.Content)"
        $up = $true
        break
    } catch {
        if ($proc.HasExited) { break }
    }
}
if (-not $up) {
    Write-Host "Server did not answer on http://127.0.0.1:$Port/health (exited=$($proc.HasExited)); see $log"
    if (Test-Path $log) { Get-Content $log | Select-Object -Last 20 | ForEach-Object { Write-Host "  $_" } }
    exit 1
}
Write-Host "Connector URL for Gemini: $PublicUrl/mcp"
