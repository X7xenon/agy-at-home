# AGY at Home on Windows (native port)

This branch adds a native Windows port. The upstream project targets macOS and Linux and depends on
systemd and bubblewrap; this port keeps the same `ask` flow, skill and MCP server, but runs the
server as an ordinary user process and routes the model's `run_command` through Git Bash.

## What is different on Windows

- The MCP server is a normal process (no systemd user unit). It is started by hand; see
  `server/start-server.ps1`.
- The public URL comes from a tunnel you bring up yourself; `server/start-tunnel.ps1` starts one and
  prints the connector URL. Options:
  - **ngrok** (default): needs a one-time authtoken you add yourself
    (`ngrok config add-authtoken <TOKEN>`). The free plan reuses one static dev domain
    (`<name>.ngrok-free.dev`), so the URL is stable across restarts.
  - **Tailscale**: `tailscale up` (needs the service running).
  - **cloudflared quick tunnel**: hostname changes on every restart.
  When the public host changes, set `PUBLIC_URL` in `server.env` and restart the server, then update
  the connector in Gemini. The server builds its OAuth resource metadata from `PUBLIC_URL`, so a
  stale value there breaks connector sign-in even though the tunnel itself works.
- `run_command` runs through Git Bash when Git for Windows is installed, and `cmd.exe` otherwise.
  The `agy-at-home-inbox` helper is invoked with a POSIX heredoc, which Git Bash understands.
- `agy-at-home` and `agy-at-home-inbox` are installed as `.cmd` shims plus bash scripts under
  `~/.local/bin` so both shells find them.
- There is no bubblewrap sandbox. `ACCESS=full` gives the model the whole machine under your user
  account, which is the intended mode for this port. Point the model at a project folder you are
  comfortable with it editing.

## Setup

1. Python and the server package:
   ```powershell
   cd $env:USERPROFILE\agy-at-home\server
   uv sync            # or: python -m venv .venv; .\.venv\Scripts\pip install -e .
   ```
2. `agent-browser`:
   ```powershell
   npm install -g --allow-scripts=agent-browser agent-browser
   ```
3. Config files:
   - `%USERPROFILE%\.config\agy-at-home\config` (client/bridge settings; see `config.example`)
   - `%USERPROFILE%\.config\agy-at-home\server.env` (server settings; `PUBLIC_URL`, `PORT`,
     `STATE_DIR`, `ACCESS=full`, `AGY_AT_HOME_BASH`, `PATH`)
4. Launchers: copy `agy-at-home.cmd`, `agy-at-home-inbox.cmd`, `agy-at-home` and
   `agy-at-home-inbox` from `bin/` into `%USERPROFILE%\.local\bin` (on PATH), adjusting
   `AGY_ROOT` if the repo is not at `%USERPROFILE%\agy-at-home`.
5. Server + tunnel:
   ```powershell
   .\server\start-tunnel.ps1                            # ngrok; prints the public + connector URL
   .\server\start-server.ps1                            # reads PUBLIC_URL from server.env
   ```
   Put the tunnel's public URL into `PUBLIC_URL` in `server.env` before starting the server.
6. Sign in to Google once in the bridge's browser profile:
   ```powershell
   agy-at-home browser open
   ```
   then sign in at gemini.google.com.
7. Add the connector in Gemini: `agy-at-home connector` prints the URL
   (`<PUBLIC_URL>/mcp`) and the passphrase step.
8. Check everything: `agy-at-home doctor`, then `agy-at-home ask -q -C <folder> "hello"`.
