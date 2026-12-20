# AGY at Home on Windows (native port)

This branch adds a native Windows port. The upstream project targets macOS and Linux and depends on
systemd and bubblewrap; this port keeps the same `ask` flow, skill and MCP server, but runs the
server as an ordinary user process and routes the model's `run_command` through Git Bash.

- Repo (this branch): https://github.com/X7xenon/agy-at-home (default branch `windows`)
- Upstream: https://github.com/Wizhill05/agy-at-home

For day-to-day usage — `ask` options and examples, OpenCode and editor integration, exit codes and
common workflows — see [docs/windows-usage.md](docs/windows-usage.md).

---

## Read this first: warnings

> [!WARNING]
> **Use at your own risk.** AGY at Home drives the Gemini web app with automation. That is a legal
> gray area and may go against Google's terms, so Google could limit, suspend or ban the Google
> account you use with it. Proceed with caution. Safer: use a throwaway Google account and a browser
> profile separate from your everyday one.

> [!CAUTION]
> **Full machine access.** The server runs with `ACCESS=full`: whoever authorizes the connector gets
> every file your Windows user can read or write, plus a shell with network access. The
> "Authorize AGY at Home" page says exactly this. Only authorize a connector you added yourself, and
> only on a machine you are willing to expose to the Gemini account you signed in with.

Things that catch people out, in order of frequency:

1. **The passphrase is generated, not chosen.** The server writes a random passphrase on first
   start (`<STATE_DIR>\passphrase`). Enter exactly that value on the "Authorize AGY at Home" page;
   any other text is rejected. See [The passphrase](#the-passphrase-and-its-lockout).
2. **Google custom connectors need a personal US account.** Personal Google account (not Workspace),
   age 18+, located in the US, Gemini Apps Activity/History on, language English. Without these the
   connector does not appear in Gemini at all.
3. **The server and the tunnel must stay running.** Gemini calls the MCP server from Google's
   servers over the public HTTPS URL. If either process stops, every `ask` fails.
4. **`PUBLIC_URL` must equal the live public host.** The server builds its OAuth metadata from it, so
   a stale value breaks connector sign-in even when the tunnel itself works. Changing the host means:
   edit `server.env`, restart the server, then update the connector URL in Gemini.
5. **ngrok's free plan shows a browser warning page once.** It is `ERR_NGROK_6024` and only affects a
   browser opening the URL; API/MCP clients (including Gemini) skip it.
6. **Do not commit secrets.** The ngrok authtoken lives in `%LOCALAPPDATA%\ngrok\ngrok.yml` and the
   passphrase in `<STATE_DIR>`; both are outside the repo. Never paste either into a commit or chat.

---

## What is different on Windows

- The MCP server and public tunnel are ordinary foreground processes (no systemd user unit).
  `agy-at-home start` starts both together, prints the connector URL, and stops both on Ctrl+C.
  The separate `server/start-server.ps1` and `server/start-tunnel.ps1` remain available.
- The public URL comes from a tunnel you bring up yourself; `server/start-tunnel.ps1` starts one and
  prints the connector URL (`agy-at-home start` wraps it). Options:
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
- Console output is forced to UTF-8 (the Windows console and redirected logs default to a legacy code
  page such as cp1252, which crashed the setup/connector boxes).
- npm shims are unwrapped before launch: subprocess runs a `.cmd` through `cmd.exe`, which cuts an
  argument at the first newline, so a multi-line prompt would reach Gemini truncated. The bridge now
  calls the real `.exe` behind the shim.

---

## Requirements

- Windows 10/11.
- Python 3.10+ for the agent/CLI (standard library only).
- `uv` (Python 3.12+) for the server environment.
- Node.js 18+ and `agent-browser` (`npm install -g --allow-scripts=agent-browser agent-browser`).
- **Git for Windows** (the model's shell). `X:\Softwares\Git\bin\bash.exe` in the example below;
  adjust to your install.
- A Chromium-based browser (Chrome, Chromium, Brave, Edge or Vivaldi). Firefox and Safari do not work.
- A personal Google account that supports custom connectors (see warning 2 above).
- A public HTTPS tunnel. ngrok is the default here.

---

## Setup

1. Clone and install the server package:
   ```powershell
   git clone -b windows https://github.com/X7xenon/agy-at-home.git $env:USERPROFILE\agy-at-home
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
4. Launchers: copy `agy-at-home.ps1`, `agy-at-home.cmd`, `agy-at-home-inbox.cmd`, `agy-at-home` and
   `agy-at-home-inbox` from `bin/` into `%USERPROFILE%\.local\bin` (on PATH), adjusting
   `AGY_ROOT` if the repo is not at `%USERPROFILE%\agy-at-home`. In PowerShell the `.ps1` launcher
   takes precedence over the `.cmd` shim, so typing `agy-at-home` avoids cmd.exe's batch prompt on
   Ctrl+C.
5. Start it in a PowerShell window you keep open:
   ```powershell
   agy-at-home start
   ```
   It starts the public tunnel and the MCP server together, waits until both are healthy, prints the
   connector URL, and stops both when you press Ctrl+C. Put the tunnel's public URL into `PUBLIC_URL`
   in `server.env` before the first start. Manual alternative: run `.\server\start-server.ps1` first,
   then `.\server\start-tunnel.ps1` (both from the repo root).
6. Sign in to Google once in the bridge's browser profile:
   ```powershell
   agy-at-home browser open
   ```
   then sign in at gemini.google.com.
7. Add the connector in Gemini: `agy-at-home connector` prints the URL
   (`<PUBLIC_URL>/mcp`) and the passphrase step. See the next section.
8. Check everything: `agy-at-home doctor`, then `agy-at-home ask -q -C <folder> "hello"`.

---

## The passphrase and its lockout

The server generates the passphrase once, on first start, and writes it to
`<STATE_DIR>\passphrase` (`STATE_DIR` defaults to `%USERPROFILE%\.local\state\agy-at-home`).
It is not a password you choose and it is not stored in the repo.

Read it in **your own** terminal:

```powershell
agy-at-home server passphrase
```

Enter that exact value on the "Authorize AGY at Home" page. It is case-sensitive, has no surrounding
spaces, and the `-` characters are part of it. Copy-paste it rather than retyping.

To change it:

```powershell
agy-at-home server passphrase "a new passphrase"
# then stop the agy-at-home start window with Ctrl+C and run `agy-at-home start` again
# the server only reads the passphrase at startup
```

Lockouts, so you know what a failure means:

| What you did | What you see | How to recover |
|---|---|---|
| Wrong passphrase | `Wrong passphrase.` | Re-enter the exact value. |
| 5 wrong attempts on one authorization request | `Too many attempts. Start again from your chat app.` | Restart the connector flow in Gemini. |
| 10 wrong attempts within 15 minutes (global) | `Too many failed attempts. Login is locked for about N more minutes.` | Wait it out; do not keep trying. |

---

## Connect Gemini (the only manual part)

Requirements: a personal Google account (18+, US, **Gemini Apps History** on, language **English**).

1. Open `https://gemini.google.com/customize/connectors` (Customize -> Connectors; Google's help
   also calls it Settings -> Connected Apps -> "Add a custom app").
2. Click **+** (Create custom app) at the top right and enter the MCP Server URL
   `https://<your-host>/mcp`, then **Next**.
3. Tick "I understand and accept..." and click **Connect**.
4. Google asks to "Link your Google Account and ... account" (named after your hostname): click
   **Agree and continue**.
5. On the "Authorize AGY at Home" page from your machine, enter the passphrase
   (`agy-at-home server passphrase`) and click **Authorize**.
6. "Save your custom app": name it **AGY at Home** (or rename it with
   `agy-at-home connector name <NAME>`) and click **Connect**.

Optional, for unattended runs: under **Custom apps**, open the app and set **Available actions**
(**Read only** and **Write / delete**) to **Allow**. Otherwise Gemini asks before tool calls and AGY
at Home clicks "Allow once" for you.

`agy-at-home connector` prints the same six screens with your real URL filled in.

---

## Daily use

Open a PowerShell window and start everything; keep that window open while you work:

```powershell
agy-at-home start                               # MCP server + tunnel; Ctrl+C stops both
```

In another terminal:

```powershell
agy-at-home status                              # setup, server, tunnel, browser, account, model
agy-at-home ask -q -C C:\path\to\project "why does the build fail?"
git diff | agy-at-home ask -q "review this diff for bugs"
agy-at-home ask -q -c "follow-up question"      # continue the last session in this folder
agy-at-home doctor                              # health checks
agy-at-home doctor --live                       # end-to-end test question
```

Answers go to stdout with `-q`; progress and tool lines go to stderr. Big tasks can take up to about
an hour.

`ask` exit codes:

| Exit | Meaning |
|---|---|
| 0 | answered |
| 1 | timeout, browser error or account mismatch |
| 3 | Gemini had no tools; run `agy-at-home doctor` |
| 5 | model not on this account's plan; drop `-m` (the default `best` adapts) or use `-m auto` |
| 6 | connector missing in Gemini; run `agy-at-home connector` and follow the steps |
| 7 | usage limit reached; wait for the quota to reset |
| 8 | server or tunnel down; restart them (see below) |

Use it from OpenCode (or any agent) through the bundled skill: `skills/agy-at-home/SKILL.md`
(copy it to `%USERPROFILE%\.agents\skills\agy-at-home\`). The skill tells the agent to run
`agy-at-home ask` and how to interpret the exit codes.

---

## Keeping the server and tunnel alive

There is no systemd unit. The easy way is one foreground command in a PowerShell window you keep
open:

```powershell
agy-at-home start
```

It starts ngrok (or `--provider cloudflared`), then the MCP server, waits for local and public
`/health`, prints the connector URL, and watches both children. Press Ctrl+C once and both are
stopped and their pid files removed. Use `--port N` to override the port. Logs go to
`%USERPROFILE%\.local\state\agy-at-home\` (`server.log`, `tunnel.log`).

The separate scripts still work for manual control:

- Server: `.\server\start-server.ps1`. It reads `%USERPROFILE%\.config\agy-at-home\server.env`,
  polls `/health` for up to 30 seconds, and prints the pid and the connector URL. Run it before the
  tunnel script (the tunnel script checks that the server answers).
- Tunnel: `.\server\start-tunnel.ps1` (ngrok). Stop it with `Stop-Process -Name ngrok`.

A server started from an agent/automation shell may be reaped when that shell closes. Keep an
`agy-at-home start` window open, or register a logon task that runs it.

Health checks:

```powershell
Invoke-WebRequest http://127.0.0.1:8791/health -UseBasicParsing
curl.exe -s -H "ngrok-skip-browser-warning: 1" https://<your-host>/health
```

---

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Gemini answers the wrong thing, or says the message was cut off | An old build passed the multi-line prompt through the npm `.cmd` shim; `cmd.exe` truncated it at the first newline | Update to a build with the shim fix (`git pull` on `windows`) and restart the server |
| `Wrong passphrase.` | Typo, or a value you chose yourself | Run `agy-at-home server passphrase` and paste that exact value |
| `Too many attempts. Start again from your chat app.` | 5 wrong passphrases on one request | Restart the connector flow in Gemini |
| `Login is locked for about N more minutes.` | 10 wrong passphrases in 15 minutes | Wait it out |
| Connector not listed in Gemini | Account does not meet Google's requirements, or the app was not saved | Check warning 2 (personal, US, 18+, Activity on, English); redo the six screens |
| `ask` exits 6 | Connector name not found in Gemini's `@` menu | Run `agy-at-home connector`; confirm the app name matches `AGY_AT_HOME_CONNECTOR` |
| `ask` exits 8, or `/health` fails | Server or tunnel stopped | Run `agy-at-home start` (or `.\server\start-server.ps1` then `.\server\start-tunnel.ps1`) |
| Public `/health` shows an ngrok warning page | Free-plan browser interstitial (`ERR_NGROK_6024`) | Open it once in a browser, or send `ngrok-skip-browser-warning: 1`; API clients are unaffected |
| Connector sign-in redirects to a stale host | `PUBLIC_URL` does not match the live tunnel | Set `PUBLIC_URL` in `server.env`, restart the server, update the connector URL |
| `agy-at-home` not found | `%USERPROFILE%\.local\bin` not on PATH or the launcher was not copied | Copy `bin\agy-at-home.ps1` (and the other launchers) to `%USERPROFILE%\.local\bin`, or add that folder to PATH |
| Server says it started but dies later | It was launched from a shell that closed | Run `agy-at-home start` in a terminal you keep open, or use a logon task |
| `server status/start/stop` refuses on Windows | There is no systemd here | Use `agy-at-home start` (or `server\start-server.ps1` and `server\start-tunnel.ps1`); only `server passphrase` maps to the CLI |
| Ctrl+C in a `agy-at-home.cmd` wrapper asks Terminate batch job | PowerShell picked the `.cmd` shim instead of the `.ps1` launcher | Copy `bin\agy-at-home.ps1` to `%USERPROFILE%\.local\bin` so `agy-at-home` resolves to it |

---

## Security notes

- In full mode the model can do anything your user can do, never `sudo` (there is no sudo on
  Windows). It can read and write any file you can.
- The passphrase is the only thing between the internet and that access. Keep it private; rotate it
  with `agy-at-home server passphrase` if it leaks, then restart the server.
- The ngrok authtoken is a credential. Keep it in `%LOCALAPPDATA%\ngrok\ngrok.yml`; never commit it.
- The OAuth store, passphrase, activity log and pid live under `<STATE_DIR>`; leave that folder alone
  and out of version control.
- Prefer a throwaway Google account and a dedicated browser profile, per the warning at the top.

---

## Stopping and uninstalling

```powershell
Stop-Process -Name ngrok                 # stop the tunnel
Stop-Process -Id (Get-Content "$env:USERPROFILE\.local\state\agy-at-home\server.pid")
```

To remove the port: delete the repo clone, the launchers in `%USERPROFILE%\.local\bin`, the config in
`%USERPROFILE%\.config\agy-at-home`, and the state in `%USERPROFILE%\.local\state\agy-at-home`. Then
delete the custom app in Gemini (Customize -> Connectors).
