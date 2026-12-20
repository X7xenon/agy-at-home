# Using AGY at Home on Windows: detailed instructions

This page is the day-to-day usage guide for the native Windows port. For installation, warnings and
the Gemini connector setup, read [WINDOWS.md](../WINDOWS.md) first. Everything here assumes the stack
is already set up and working.

---

## 1. Starting it: one command

Gemini calls your MCP server from Google's servers over the public HTTPS tunnel, so these must be
alive:

1. the public HTTPS tunnel,
2. the MCP server,
3. a signed-in bridge browser profile.

Open a PowerShell window and run this; leave the window open while you work:

```powershell
agy-at-home start
```

It starts the tunnel (ngrok by default) and the MCP server, waits until both the local and public
`/health` endpoints answer, prints the connector URL, and watches both processes. Press **Ctrl+C**
once to stop the server and the tunnel together; stale pids from earlier `start-server.ps1` /
`start-tunnel.ps1` runs are cleaned up first.

Expected output (port and pid values differ):

```text
Tunnel ready: https://<name>.ngrok-free.dev
MCP server healthy: http://127.0.0.1:8791/health

MCP server:    http://127.0.0.1:8791/health (pid 1234)
Public URL:    https://<name>.ngrok-free.dev
Connector URL: https://<name>.ngrok-free.dev/mcp
Passphrase:    agy-at-home server passphrase  (file: ...\passphrase)
Logs:          C:\Users\<you>\.local\state\agy-at-home

AGY at Home is ready. Use T3 Code (provider: AGY at Home) or `agy-at-home ask`.
Keep this window open. Press Ctrl+C to stop the server and tunnel.
```

In PowerShell, typing `agy-at-home` runs `bin\agy-at-home.ps1` (copy it to `%USERPROFILE%\.local\bin`;
it takes precedence over the `.cmd` shim), so Ctrl+C has no cmd.exe "Terminate batch job" prompt.

Check the whole setup in another terminal:

```powershell
agy-at-home status
```

Expected shape (values differ):

```text
agy-at-home 0.9.0
  Setup:      0/7 steps done (next: requirements)
  Server:     agy-at-home-server (not installed), local health ok (127.0.0.1:8791)
  Public URL: https://<name>.ngrok-free.dev (custom: configured)
  Browser:    attached on port 9226 (Chrome/151.x) - running
  Account:    (browser default)
  Model:      best (config)
  Connector:  AGY at Home
```

- `Server: ... local health ok` and a `Public URL` mean the local and public sides are up.
- `Account: (browser default)` is fine. If you want to force a specific account, see
  [account](#account).
- `Setup: 0/7` is normal on Windows: the port does not run the Linux `install.sh`/systemd steps.

For a full health check:

```powershell
agy-at-home doctor
agy-at-home doctor --live      # sends a real one-word question end to end
```

If the server or tunnel is down, run `agy-at-home start` again. The manual scripts still work as
a fallback (server first, then tunnel; both from the repo root):

```powershell
cd $env:USERPROFILE\agy-at-home
.\server\start-server.ps1
.\server\start-tunnel.ps1
```

---

## 2. The main command: `ask`

`agy-at-home ask` opens a new Gemini chat in the bridge browser, attaches the connector, sends your
question, waits for the answer, and prints it.

```text
agy-at-home ask [options] [QUESTION...]
```

### Options

| Option | Meaning |
|---|---|
| `-C DIR` | Project folder (default: current directory). |
| `-m, --model MODEL` | `best`, `deep`, `fast`, `auto`, or `code`. Default `best`: Neon on a paid plan, Auto otherwise, checked on every chat. |
| `-c, --continue` | Continue the last `ask` session for this folder (keeps context). |
| `--chat` | Turn off Task mode (Task mode is on by default on plans that have it). |
| `--window MIN` | Minutes to keep the chat open for follow-ups (default `0`). |
| `--timeout SEC` | Seconds to wait for an answer (default `3600`). |
| `--account EMAIL` | Require a specific Google account in the browser. |
| `-q, --quiet` | Hide progress and tool lines on stderr; the answer still goes to stdout. |

Piped stdin is appended to the question, or used as the question when no positional text is given.

### Examples

Ask about the current folder:

```powershell
agy-at-home ask "why does the build fail?"
```

Ask about another folder:

```powershell
agy-at-home ask -C C:\src\my-app "where are retries configured?"
```

Quiet mode, for scripts (answer only on stdout):

```powershell
agy-at-home ask -q -C C:\src\my-app "summarize the architecture"
```

Pipe a diff in:

```powershell
git diff | agy-at-home ask -q "review this diff for bugs"
```

Continue the previous conversation in this folder:

```powershell
agy-at-home ask -c "now write a unit test for that"
```

Use a faster model:

```powershell
agy-at-home ask -m fast "list the public endpoints"
```

Keep the chat open for follow-ups for 30 minutes:

```powershell
agy-at-home ask --window 30 "start a refactor plan for this module"
```

Save the answer to a file (progress still on stderr):

```powershell
agy-at-home ask -q -C C:\src\my-app "list the TODOs" > todos.txt
```

### What happens under the hood

- A new chat is opened in the dedicated bridge profile and the **AGY at Home** connector is attached.
- Gemini reads files and runs commands through your MCP server (the `list_files`, `read_file`,
  `search` and `run_command` tools), which reaches this machine over the public URL.
- Commands run through **Git Bash** as your Windows user. Gemini can edit files in the target folder,
  so only point it at a project you are comfortable with it changing, and check `git diff` after.
- The turn's question and answer are saved under `<folder>\.agy-at-home\` (see [section 6](#6-files-it-creates-in-your-project)).
- The tab is closed when the turn ends, unless you keep it open with `--window`.

### Exit codes

| Exit | Meaning | What to do |
|---|---|---|
| `0` | Answered. | Nothing. |
| `1` | Timeout, browser error, or account mismatch. | Check `agy-at-home status`, retry, or sign in again. |
| `2` | Usage error. | Fix the command line. |
| `3` | The model had no tools after a retry. | Run `agy-at-home doctor`; check the connector is attached. |
| `5` | Model not available on this account's plan. | Drop `-m`, or use `-m auto`. |
| `6` | Connector missing from Gemini's `@` menu. | Run `agy-at-home connector` and re-add it. |
| `7` | Usage limit reached. | Wait for the quota to reset. |
| `8` | MCP server or tunnel is down. | Run `agy-at-home start` (or manually `.\server\start-server.ps1` then `.\server\start-tunnel.ps1`). |
| `130` | Interrupted with Ctrl-C. | Retry if needed. |

---

## 3. Everyday commands

### start

```powershell
agy-at-home start                          # ngrok (default) + server, foreground
agy-at-home start --provider cloudflared   # cloudflared tunnel instead of ngrok
agy-at-home start --port 8791              # override PORT from server.env
```

Starts the tunnel and MCP server together, waits until local and public `/health` answer, prints the
connector URL, and stops both on Ctrl+C. Keep the window open while using Gemini, T3 Code, OpenCode,
or `agy-at-home ask`. Logs are written to `server.log`, `server.out.log`, `tunnel.log`, and
`tunnel.out.log` in `%USERPROFILE%\.local\state\agy-at-home\`.

### status

```powershell
agy-at-home status
agy-at-home status --json      # machine-readable, for scripts and agents
```

Never makes a live Gemini call and never asks for elevation.

### doctor

```powershell
agy-at-home doctor
agy-at-home doctor --live
```

`--live` sends a real one-word test question through the Gemini web app. Exit `0` means all checks
passed (warnings allowed); `1` means a blocking failure.

### connector

```powershell
agy-at-home connector                 # show the MCP URL and the six Gemini screens
agy-at-home connector name "My PC"    # rename the connector (must match the name in Gemini)
```

### account

```powershell
agy-at-home account                   # show configured and detected account
agy-at-home account use you@gmail.com # pin a specific account
agy-at-home account reset             # use the browser's default account
```

### model

```powershell
agy-at-home model                     # show the current default
agy-at-home model fast                # best | deep | fast | auto | code
```

`best` adapts to the signed-in account, so you rarely need to change this.

### browser

```powershell
agy-at-home browser                   # show the chosen browser and profile
agy-at-home browser list              # list detected Chromium browsers
agy-at-home browser use brave-browser # switch browser
agy-at-home browser open              # open the bridge profile (for sign-in)
agy-at-home browser restart
agy-at-home browser stop
```

### server (Windows)

On Windows the server is a plain process, not a systemd unit. Only `passphrase` maps to the CLI:

```powershell
agy-at-home server passphrase                 # print the connector passphrase
agy-at-home server passphrase "new value"     # change it (restart the server afterwards)
```

Use `agy-at-home start` to run the server and tunnel together. For only the server use
`server\start-server.ps1`; for only the tunnel use `server\start-tunnel.ps1` (start the server first).

### tunnel

```powershell
agy-at-home tunnel status
agy-at-home tunnel url
agy-at-home tunnel up
```

### logs

```powershell
agy-at-home logs                # server logs
agy-at-home logs browser        # browser log
```

### config

```powershell
agy-at-home config list
agy-at-home config set AGY_AT_HOME_MODEL fast
agy-at-home config unset AGY_AT_HOME_MODEL
```

Never edit `%USERPROFILE%\.config\agy-at-home\config` by hand; use `config`. The exception is
`server.env`, which is written by hand on Windows because `install.sh` does not run here.

### version and update

```powershell
agy-at-home version
agy-at-home version --check
agy-at-home update --check
```

---

## 4. Using it from OpenCode (agent skill)

AGY at Home ships an OpenCode/agent skill. Install it once:

```powershell
# copy the bundled skill into your personal skills folder
New-Item -ItemType Directory -Force -Path "$env:USERPROFILE\.agents\skills\agy-at-home" | Out-Null
Copy-Item "$env:USERPROFILE\agy-at-home\skills\agy-at-home\SKILL.md" `
          "$env:USERPROFILE\.agents\skills\agy-at-home\SKILL.md" -Force
```

OpenCode discovers skills automatically; you do not register it anywhere. Then just ask in plain
language and let the agent use the skill:

```text
Use the agy-at-home skill to ask Gemini about this folder: "why does the test suite fail?"
```

```text
Use the agy-at-home skill - ask Gemini to review my uncommitted changes for bugs.
```

Under the hood the agent runs the same CLI, for example:

```powershell
agy-at-home ask -q -C "C:\path\to\project" "your question"
git diff | agy-at-home ask -q "review this diff for bugs"
```

The skill also tells the agent the warnings to show, the exit codes to interpret, and the rule to
never ask for or print the passphrase.

---

## 5. Using it from an editor (ACP)

AGY at Home speaks the Agent Client Protocol, so editors can use it as an external agent. Keep
`agy-at-home start` running in its own PowerShell window so the MCP server and tunnel are up.

```powershell
agy-at-home acp
```

Print the provider entry for your editor and paste it in:

```powershell
agy-at-home config t3      # T3 Code
agy-at-home config zed     # Zed
agy-at-home config all     # both
```

On Windows, `agy-at-home config t3` prints an extensionless `commandPath`
(`bin\agy-at-home`). Editors that spawn the command directly cannot execute that file, so point them
at the server venv's `python.exe` and pass the launcher as an argument:

```json
"commandPath": "C:\\Users\\<you>\\agy-at-home\\server\\.venv\\Scripts\\python.exe",
"commandArgs": ["-I", "C:\\Users\\<you>\\agy-at-home\\bin\\agy-at-home", "acp"]
```

The same applies to Zed. The ACP server reads stdin on a worker thread on Windows, so a redirected or
piped stdin works. While `agy-at-home start` is running, open T3 Code, pick **AGY at Home** as the
provider, and send a prompt; closing the `start` window or pressing Ctrl+C stops the server it uses.

`agy-at-home acp` is also the default when stdin is not a TTY, so an editor that pipes JSON-RPC to
the process just works.

---

## 6. Files it creates in your project

Each `ask` run writes into `<project>\.agy-at-home\`:

| Path | Contents |
|---|---|
| `questions\qN.md` | The question sent to Gemini. |
| `answers\qN.md` | The answer Gemini handed back. |
| `bridge.json` | Session state (last chat URL, delivered question ids). |
| `.bridge.lock` | Lock file used while a turn runs. |

These are local working files. Add `.agy-at-home/` to your project's `.gitignore` if you do not want
them in version control.

Global state lives outside the project:

| Path | Contents |
|---|---|
| `%USERPROFILE%\.config\agy-at-home\config` | Client/bridge settings. |
| `%USERPROFILE%\.config\agy-at-home\server.env` | Server settings (`PUBLIC_URL`, `PORT`, `STATE_DIR`, `ACCESS`, `PATH`, `AGY_AT_HOME_BASH`). |
| `%USERPROFILE%\.local\state\agy-at-home\` | Passphrase, OAuth store, activity log, server pid and logs. |
| `%USERPROFILE%\.cache\agy-at-home\` | Browser profile, sessions, browser log. |

Leave the state folder alone; it holds the passphrase and OAuth tokens.

---

## 7. Common workflows

### Review uncommitted changes

```powershell
git diff | agy-at-home ask -q "review this diff for bugs, security issues and missing tests"
```

### Explain a codebase

```powershell
agy-at-home ask -q -C C:\src\my-app "explain the architecture and the main data flow"
```

### Find where something is configured

```powershell
agy-at-home ask -q -C C:\src\my-app "where are HTTP retries and timeouts configured?"
```

### Debug a failing test

```powershell
agy-at-home ask -q -C C:\src\my-app "run the failing test, find the cause, and propose a fix"
```

### Generate tests

```powershell
agy-at-home ask -q -C C:\src\my-app "write unit tests for the parser module and run them"
```

### Multi-turn work

```powershell
agy-at-home ask -q -C C:\src\my-app "propose a refactor plan for the auth module"
agy-at-home ask -q -c -C C:\src\my-app "implement step 1 of that plan"
agy-at-home ask -q -c -C C:\src\my-app "now update the tests"
```

### Security review

```powershell
git diff | agy-at-home ask -q -m deep "look for injection, authz and secret-handling problems"
```

---

## 8. Quick troubleshooting

| Symptom | Fix |
|---|---|
| `ask` exits `8` | Server or tunnel is down: run `agy-at-home start` (or `.\server\start-server.ps1` then `.\server\start-tunnel.ps1`). |
| `ask` exits `6` | Run `agy-at-home connector`; re-add or rename the app in Gemini. |
| `ask` exits `5` | Use `-m auto` or drop `-m`. |
| `ask` exits `3` | Run `agy-at-home doctor`; confirm the connector is attached in a chat. |
| Answer looks truncated or off-topic | Update the port (`git pull` on `windows`) and restart the server; old builds cut multi-line prompts at the first newline. |
| `Wrong passphrase` on the authorize page | Run `agy-at-home server passphrase` and paste that exact value. |
| Public `/health` shows a warning page in a browser | ngrok free-plan interstitial; open it once, or send `ngrok-skip-browser-warning: 1`. API clients are unaffected. |
| Connector sign-in goes to the wrong host | `PUBLIC_URL` in `server.env` does not match the live tunnel; fix it, restart the server, update the connector. |

For the full troubleshooting table, see [WINDOWS.md](../WINDOWS.md#troubleshooting).

---

## 9. Safety reminders

- The model can read and write any file your Windows user can, and run commands with network access.
  Only point it at folders you are willing to expose, and review changes with `git diff`.
- Keep the passphrase and the ngrok authtoken private. Rotate the passphrase with
  `agy-at-home server passphrase` if it leaks, then restart the server.
- Driving the Gemini web app with automation is a Google ToS gray area. Use a throwaway Google account
  and a dedicated browser profile.
