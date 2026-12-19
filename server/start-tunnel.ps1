# Start a public tunnel to the AGY at Home MCP server and print the URL to use in Gemini.
#
# There is no systemd user unit on Windows, so the tunnel is a plain background process you bring up
# yourself. This starts ngrok (default) or a cloudflared quick tunnel and prints the connector URL.
# The endpoint only lives while the tunnel process runs.
#
# Usage:
#   .\start-tunnel.ps1                        # ngrok, port from %USERPROFILE%\.config\agy-at-home\server.env
#   .\start-tunnel.ps1 -Provider cloudflared
#   .\start-tunnel.ps1 -Port 8791
#
# ngrok needs a one-time authtoken. This script never asks for or stores it; run this yourself first
# (token: https://dashboard.ngrok.com/get-started/your-authtoken):
#   ngrok config add-authtoken <TOKEN>

param(
    [ValidateSet("ngrok", "cloudflared")]
    [string]$Provider = "ngrok",
    [int]$Port = 0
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
if (-not $Port) { if ($settings["PORT"]) { $Port = [int]$settings["PORT"] } else { $Port = 8791 } }

# Confirm the app answers before exposing it. If nothing is listening the tunnel still comes up
# looking healthy and only fails when someone loads the URL, which reads as a tunnel problem.
try {
    $h = Invoke-WebRequest "http://127.0.0.1:$Port/health" -UseBasicParsing -TimeoutSec 5
    Write-Host "Local app answers on port $Port`: $($h.Content)"
} catch {
    Write-Host "Nothing healthy on http://127.0.0.1:$Port/health - start the server first (start-server.ps1)."
    exit 1
}

$url = ""
if ($Provider -eq "ngrok") {
    $ngrok = (Get-Command ngrok -ErrorAction SilentlyContinue).Source
    if (-not $ngrok) {
        $p = Join-Path $env:LOCALAPPDATA "ngrok\ngrok.exe"
        if (Test-Path $p) { $ngrok = $p }
    }
    if (-not $ngrok) { throw "ngrok not found. Install it: winget install Ngrok.Ngrok, or https://ngrok.com/download/windows" }

    $cfg = Join-Path $env:LOCALAPPDATA "ngrok\ngrok.yml"
    if (-not (Test-Path $cfg)) {
        Write-Host "ngrok is not authenticated. Run this yourself (do not paste the token anywhere else):"
        Write-Host "  ngrok config add-authtoken <TOKEN>"
        Write-Host "Token: https://dashboard.ngrok.com/get-started/your-authtoken"
        exit 1
    }

    if (-not (Get-Process ngrok -ErrorAction SilentlyContinue)) {
        $out = Join-Path $env:TEMP "agy-at-home-ngrok.out.log"
        $err = Join-Path $env:TEMP "agy-at-home-ngrok.err.log"
        Start-Process -FilePath $ngrok -ArgumentList "http", "$Port", "--log", "stdout" `
            -RedirectStandardOutput $out -RedirectStandardError $err -WindowStyle Hidden
    }
    # ngrok's local API hands back the public URL. The free plan reuses one static dev domain, so
    # the URL is stable across restarts.
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Seconds 1
        try {
            $t = Invoke-RestMethod "http://127.0.0.1:4040/api/tunnels" -TimeoutSec 3
            $url = ($t.tunnels | Where-Object { $_.config.addr -match ":$Port$" } | Select-Object -First 1).public_url
            if ($url) { break }
        } catch { }
    }
} else {
    $cf = (Get-Command cloudflared -ErrorAction SilentlyContinue).Source
    if (-not $cf) {
        $p = Join-Path $env:LOCALAPPDATA "cloudflared\cloudflared.exe"
        if (Test-Path $p) { $cf = $p }
    }
    if (-not $cf) { throw "cloudflared not found. See https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/" }

    $log = Join-Path $env:TEMP "agy-at-home-cloudflared.log"
    $out = Join-Path $env:TEMP "agy-at-home-cloudflared.out.log"
    if (-not (Get-Process cloudflared -ErrorAction SilentlyContinue)) {
        Start-Process -FilePath $cf -ArgumentList "tunnel", "--url", "http://127.0.0.1:$Port", "--no-autoupdate" `
            -RedirectStandardOutput $out -RedirectStandardError $log -WindowStyle Hidden
    }
    for ($i = 0; $i -lt 40; $i++) {
        Start-Sleep -Seconds 1
        if (Test-Path $log) {
            $m = Select-String -Path $log -Pattern "https://[a-z0-9-]+\.trycloudflare\.com" | Select-Object -Last 1
            if ($m) { $url = $m.Matches[0].Value; break }
        }
    }
    if ($url) {
        Write-Host "Note: a cloudflared quick-tunnel hostname changes on every restart."
    }
}

if (-not $url) {
    Write-Host "Tunnel process started but no public URL yet. Check http://127.0.0.1:4040 (ngrok) or the log in %TEMP%."
    exit 1
}

Write-Host ""
Write-Host "Public URL:    $url"
Write-Host "Connector URL: $url/mcp"
Write-Host ""
Write-Host "Set PUBLIC_URL=$url in $envFile, restart the server (start-server.ps1),"
Write-Host "then point the Gemini connector at $url/mcp."
