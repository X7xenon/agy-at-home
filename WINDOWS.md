# AGY at Home on Windows (native port)

This branch adds a native Windows port. Upstream targets macOS and Linux and depends on systemd and
bubblewrap; this port keeps the same `ask` flow, skill and MCP server, but runs the server as an
ordinary user process and routes the model's `run_command` through Git Bash.

This page is the full Windows guide: warnings first, then setup, the Gemini connector, daily use and
troubleshooting.

---

## Read this first (warnings)

> [!WARNING]
> **Full machine access.** In the default `ACCESS=full` mode the model can read and write every file
> your Windows user can, and run a shell with network access. The "Authorize AGY at Home" page says
> the same thing. Only add the connector in Gemini yourself, and only point `ask` at folders you are
> comfortable with it editing.

> [!WARNING]
> **Google account risk.** AGY at Home drives the Gemini web app with automation. That is a legal
> gray area and may go against Google's terms, so Google could limit, suspend or ban the account you
> use with it. Safer: use a throwaway Google account and a browser profile separate from your
> everyday one.

> [!WARNING]
> **The passphrase is generated, not chosen.** On first start the server writes a random passphrase
> to `%USERPROFILE%\.local\state\agy-at-home\passphrase`. Type anything else on the "Authorize AGY at
> Home" page and you get "Wrong passphrase". Show the real one with
> `agy-at-home server passphrase` and paste it exactly (it is case-sensitive).

> [!NOTE]
> **Login lockout.** Five wrong passphrases on one authorization request end it ("Too many attempts.
> Start again from your chat app."). Ten wrong passphrases in 15 minutes lock the login globally for
> about 15 minutes. Do not guess: copy and paste.

> [!NOTE]
> **Keep the server and tunnel running.** The MCP server and the tunnel are ordinary background
> processes on Windows (no systemd). Gemini reaches your machine through the tunnel, so both must be
> up for `ask` to work. Start them in a terminal you keep open.

> [!NOTE]
> **The public URL must stay stable.** Gemini stores the connector URL. The server also builds its
> OAuth metadata from `PUBLIC_URL`. If the public host changes, update `PUBLIC_URL` in `server.env`,
> restart the server, and update the connector in Gemini.

> [!NOTE]
> **Never share secrets.** Keep the passphrase and the ngrok authtoken out of chat, screenshots and
> the repo. The authtoken lives in `%LOCALAPPDATA%\ngrok\ngrok.yml`; the passphrase lives in the state
> folder above. Both are outside the repository by design.

---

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
- npm installs `agent-browser` as a `.cmd` shim. The bridge unwraps it to the real `.exe` before
  calling it, because `cmd.exe` truncates a command-line argument at the first newline (that would
  cut the multi-line Gemini prompt down to its first line).
- There is no bubblewrap sandbox. `ACCESS=full` gives the model the whole machine under your user
  account, which is the intended mode for this port. Point the model at a project folder you are
  comfortable with it editing.

## Requirements

- Python 3.10+ for the agent/CLI (standard library only) and `uv` (Python 3.12+) for the server.
- Node.js 18+ for `agent-browser`.
- A Chromium-based browser (Chrome, Chromium, Brave, Edge or Vivaldi). Firefox and Safari do not work.
- Git for Windows (provides the `bash.exe` the model's commands run in).
- **A Google account that supports custom connectors.** Per Google's requirements:
  - Personal Google account (not a Google Workspace work or school account)
  - Age 18+
  - Located in the US
  - **Gemini Apps Activity / History** turned on
  - Language set to **English**
- A public HTTPS URL pointing at this machine (ngrok, Tailscale or cloudflared).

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
   The launcher polls `/health` for up to 30 seconds (the venv `python.exe` starts a child process,
   so binding can take a moment).
6. Sign in to Google once in the bridge's browser profile:
   ```powershell
   agy-at-home browser open
   ```
   then sign in at gemini.google.com.
7. Add the connector in Gemini: `agy-at-home connector` prints the URL (`<PUBLIC_URL>/mcp`) and the
   six screens.
8. Check everything: `agy-at-home doctor`, then `agy-at-home ask -q -C <folder> "hello"`.

## Connect Gemini (the six screens)

Requirements: a personal Google account (18+, US, Gemini Apps History on, language English).

`agy-at-home connector` prints the connector URL and the passphrase step. On the Connectors page
(`https://gemini.google.com/u/<n>/customize/connectors`, or Customize -> Connectors):

1. Click **+** (Create custom app) at the top right.
2. **MCP Server URL:** paste `https://<your-host>/mcp`, then click **Next**.
3. Tick **"I understand and accept..."**, then click **Connect**.
4. Google: **"Link your Google Account and ..."** - click **Agree and continue**.
5. **"Authorize AGY at Home"** page from this machine: paste the passphrase
   (`agy-at-home server passphrase`), then click **Authorize**. It is generated, case-sensitive and
   not something you choose.
6. **"Save your custom app"**: set **App name** to **AGY at Home**, then click **Connect**.

Optional, for unattended runs: on the same Connectors page under **Custom apps** -> **AGY at Home**
-> **Available actions**, set **Read only** and **Write / delete** to **Allow**. Otherwise Gemini
asks before tool calls.

If you changed the passphrase with `agy-at-home server passphrase <NEW>`, restart the server before
using it.

## Daily use

```powershell
agy-at-home ask -q -C "C:\path\to\project" "why does the build fail?"
git diff | agy-at-home ask -q "review this diff for bugs"
agy-at-home ask -q -c "follow-up question"        # continue the last session in this folder
agy-at-home ask -q -m fast "quick question"
```

- The answer goes to stdout; `-q` hides progress lines.
- Answers can take several minutes; allow up to 60 minutes for big tasks.
- The default model, `best`, uses Neon when the signed-in account has a paid plan and Auto when it
  does not, so you rarely need `-m`.
- `agy-at-home doctor --live` runs an end-to-end test question.

`ask` exit codes:

| Exit | Meaning |
|------|---------|
| 0 | answered |
| 1 | timeout, browser error or account mismatch |
| 3 | Gemini had no tools; run `agy-at-home doctor` |
| 5 | model not on this account's plan; drop `-m` or use `-m auto` |
| 6 | connector missing in Gemini; run `agy-at-home connector` |
| 7 | usage limit reached |
| 8 | server or tunnel down; restart them |

## Troubleshooting

| Symptom | Cause / fix |
|---------|-------------|
| "Wrong passphrase" | You typed a guess. The passphrase is generated; paste the output of `agy-at-home server passphrase` (case-sensitive). |
| "Too many attempts. Start again from your chat app." | Five wrong tries on that request. Restart the connector flow from Gemini. |
| Login locked for ~15 minutes | Ten wrong tries in 15 minutes. Wait, then paste the real passphrase. |
| Gemini answers off-topic, mentions the message being "cut off" | Fixed on this branch by unwrapping the `agent-browser.cmd` shim. Update to the latest `windows` branch. |
| Browser shows "You are about to visit ... (ERR_NGROK_6024)" | ngrok free-plan warning page, once per browser. Click through; API/MCP clients (Gemini) never see it. |
| `ask` exits 6 | The connector name is not in Gemini's `@` menu. Run `agy-at-home connector` and re-add it. |
| `ask` exits 8 | Local server or public tunnel is down. Run `server\start-tunnel.ps1` and `server\start-server.ps1`. |
| Public `/health` fails but local works | Tunnel is down or `PUBLIC_URL` is stale. Restart the tunnel, update `server.env`, restart the server. |
| `agy-at-home server status` prints a Windows notice | Expected: there is no systemd on Windows. Use the `.ps1` launchers. |
| UnicodeEncodeError in the console | Fixed on this branch (stdout/stderr are reconfigured to UTF-8). Update to the latest `windows` branch. |

## Stopping

```powershell
Stop-Process -Name ngrok            # stop the tunnel
# stop the server: close its terminal, or stop the python processes running server.py
```

Killing every `server.py` process is fine: the venv launcher and its child are one logical server.

## Security notes

- In full mode the model runs as you and can do anything your user can. Do not run the server on a
  shared machine.
- The server keeps its own files under `STATE_DIR` and protects them from the model; do not move them
  into the workspace.
- Treat the passphrase like a password: anyone with it can authorize a client that gets full access.
