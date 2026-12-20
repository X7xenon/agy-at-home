"""Everyday CLI commands for `agy-at-home` (status, browser, account, model, connector, tunnel, config, server, logs, completion, version)."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from agy_at_home import VERSION, config, doctor, setup, system


# ---------------------------------------------------------------- helpers


def _self_path() -> str:
    return os.path.realpath(sys.argv[0])


def _cdp_port() -> str:
    val = os.environ.get("AGY_AT_HOME_CDP_PORT")
    if val:
        return val.strip()
    entries = config.read_env_file(config.CONFIG)
    return (entries.get("AGY_AT_HOME_CDP_PORT") or str(config.CDP_PORT)).strip()


def _cdp_info(port: str | None = None) -> tuple[bool, str]:
    """Return (running, browser_label) by probing the local CDP /json/version endpoint."""
    p = port or _cdp_port()
    code, body = doctor._get(f"http://127.0.0.1:{p}/json/version", timeout=2)
    if code != 200:
        return False, ""
    try:
        name = str(json.loads(body).get("Browser") or "Chromium")
    except ValueError:
        name = "Chromium"
    return True, name


_PROC_ROOT = Path("/proc")


def _find_bridge_browser_pids(profile: Path, cdp_port: str) -> list[int]:
    """Return PIDs of running browser processes launched with our profile dir and CDP port."""
    targets = {str(profile).rstrip("/")}
    try:
        targets.add(str(profile.resolve()).rstrip("/"))
    except OSError:
        pass
    port_flag = f"--remote-debugging-port={cdp_port}"
    me = os.getpid()
    pids: list[int] = []
    proc_root = _PROC_ROOT
    if not proc_root.is_dir():
        return pids
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return pids
    for entry in entries:
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == me:
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        if not raw:
            continue
        args = [a.decode("utf-8", errors="replace") for a in raw.split(b"\x00") if a]
        if not args:
            continue
        # Chrome, Brave and other Chromium browsers rewrite their process title, so /proc/<pid>/cmdline
        # is often one space-joined string rather than NUL-separated arguments. Match the flags in the
        # joined line (with a space or the end after each value) so both forms work.
        line = " " + " ".join(args) + " "
        has_port = f" {port_flag} " in line or f" --remote-debugging-port {cdp_port} " in line
        if not has_port:
            continue
        has_profile = any(
            f" --user-data-dir={t}{end} " in line or f" --user-data-dir {t}{end} " in line
            for t in targets
            for end in ("", "/")
        )
        if has_profile:
            pids.append(pid)
    return sorted(pids)


def _systemd_is_active(unit: str) -> str:
    try:
        r = subprocess.run(
            ["systemctl", "--user", "is-active", unit],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return r.stdout.strip() or "inactive"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _systemd_unit_exists(unit: str) -> bool:
    try:
        r = subprocess.run(
            ["systemctl", "--user", "cat", unit],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _tunnel_unit_name(server_unit: str) -> str:
    return server_unit.removesuffix("-server") + "-tunnel"


def _effective_setting(key: str, default: str = "") -> tuple[str, str]:
    """Return (value, source) where source is 'env', 'config', or 'default'."""
    entries = config.read_env_file(config.CONFIG)
    in_file = key in entries
    in_env = key in os.environ
    if in_file:
        if in_env and os.environ[key] != entries[key]:
            return os.environ[key], "env"
        return entries[key], "config"
    if in_env and os.environ[key] != "":
        return os.environ[key], "env"
    return default, "default"


def _tunnel_info() -> dict[str, Any]:
    """Gather tunnel type, public URL, state, and Funnel mapping status without sudo prompts."""
    srv = config.server_install()
    env = srv.get("env") or {}
    state = setup.load_state()
    answers = state.get("answers") or {}
    url = (env.get("PUBLIC_URL") or answers.get("public_url") or "").rstrip("/")
    port_raw = env.get("PORT") or str(answers.get("port") or system.DEFAULT_PORT)
    try:
        port = int(port_raw)
    except ValueError:
        port = system.DEFAULT_PORT

    tunnel_unit = _tunnel_unit_name(srv["unit"])
    has_tunnel_unit = _systemd_unit_exists(tunnel_unit)

    t_type = str(answers.get("tunnel_type") or "").strip().lower()
    if not t_type:
        if doctor._is_tailscale_tunnel(url):
            t_type = "tailscale"
        elif has_tunnel_unit:
            t_type = "cloudflare"
        elif url:
            t_type = "custom"
        else:
            t_type = "none"

    info: dict[str, Any] = {
        "type": t_type,
        "public_url": url,
        "port": port,
        "state": "not configured",
        "funnel_present": None,
        "tunnel_unit": tunnel_unit if has_tunnel_unit else None,
    }

    if t_type == "tailscale":
        ts = shutil.which("tailscale")
        if not ts:
            info["state"] = "tailscale not installed"
            info["funnel_present"] = False
            return info
        backend, dns = setup._tailscale_raw_status(ts)
        info["state"] = backend or "unknown"
        info["dns"] = dns
        raw_serve = system.tailscale_serve_status(use_sudo=False)
        if raw_serve.strip() and dns:
            ports = system.find_our_funnel_ports(raw_serve, dns, port)
            info["funnel_present"] = bool(ports)
            info["funnel_ports"] = [hp for hp, _ in ports]
        else:
            info["funnel_present"] = None
    elif t_type == "cloudflare":
        if has_tunnel_unit:
            info["state"] = _systemd_is_active(tunnel_unit)
        else:
            info["state"] = "unit not installed"
    elif t_type == "custom":
        info["state"] = "configured" if url else "not configured"
    return info


def _running_browser_exe(pids: list[int]) -> str | None:
    """The executable the running bridge browser was started from (Brave reports itself as
    "Chrome" over CDP, so the process is the only reliable way to tell)."""
    for pid in pids:
        try:
            return os.path.realpath(f"/proc/{pid}/exe")
        except OSError:
            continue
    return None


def _same_browser(binary: str | None, running_exe: str | None) -> bool:
    """Whether the configured browser command starts the running executable. Commands on PATH
    are often launcher scripts (/usr/bin/google-chrome -> /opt/google/chrome/google-chrome runs
    ./chrome; brave-browser runs ./brave; Debian's chromium runs /usr/lib/chromium/chromium), so
    a script counts as the same browser when it sits in the running binary's folder or names it."""
    if not binary or not running_exe:
        return False
    target = os.path.realpath(binary)
    if target == running_exe:
        return True
    try:
        with open(target, "rb") as f:
            head = f.read(65536)
    except OSError:
        return False
    if not head.startswith(b"#!"):
        return False
    folder = os.path.dirname(running_exe)
    return os.path.dirname(target) == folder or folder.encode() in head


def _driver() -> str:
    """The page driver in effect: "ardia" or "agent-browser"."""
    value, _ = _effective_setting("AGY_AT_HOME_DRIVER", "agent-browser")
    return "ardia" if value.strip().lower() == "ardia" else "agent-browser"


def _ardia_info() -> dict[str, Any]:
    from agy_at_home import bridge

    cli = shutil.which(bridge.ARDIA[0])
    app = bridge.ardia_app()
    running = bridge._ardia_running()
    control, msg = bridge.ardia_up() if (cli and running) else (False, "")
    return {"cli": cli, "app": app, "running": running, "control": control, "message": msg,
            "data_dir": bridge.ardia_data_dir()}


def _ardia_status_line(info: dict[str, Any]) -> str:
    if not info["cli"]:
        return "ardia command not found (install Ardia, then turn on Settings > Plugins > Command Line)"
    if not info["running"]:
        return "not running; the next chat starts it" if info["app"] else "not running (start Ardia yourself)"
    if info["control"]:
        return "running, the ardia command controls it"
    return f"running, but the ardia command can't control it ({info['message'] or 'no answer'})"


def _use_ardia(target: str) -> int:
    from agy_at_home import bridge

    app = None
    if target.lower() != "ardia":
        resolved = shutil.which(os.path.expanduser(target))
        if not resolved or not bridge.is_ardia_app(resolved):
            print(f"agy-at-home browser use: {target!r} isn't Ardia's launcher", file=sys.stderr)
            return 1
        app = resolved
    else:
        app = bridge.ardia_app()
    config.set_config_value("AGY_AT_HOME_DRIVER", "ardia")
    if app:
        config.set_config_value("AGY_AT_HOME_BROWSER", app)
        print(f"Set AGY_AT_HOME_DRIVER=ardia and AGY_AT_HOME_BROWSER={app}")
    else:
        config.unset_config_value("AGY_AT_HOME_BROWSER")
        print("Set AGY_AT_HOME_DRIVER=ardia (Ardia's app wasn't found, so start Ardia yourself before a chat)")
    print("Chats now run in Ardia through its own `ardia browse` command (no debugging port), with Ardia's "
          "windows and Google sign-in.")
    if not shutil.which(bridge.ARDIA[0]):
        print("The ardia command isn't on PATH yet: in Ardia, turn on Settings > Plugins > Command Line.")
    print("Not signed in to Google in Ardia yet? Run `agy-at-home browser open` and sign in there.")
    return 0


def _leave_ardia() -> None:
    if _driver() == "ardia":
        config.unset_config_value("AGY_AT_HOME_DRIVER")
        print("Cleared AGY_AT_HOME_DRIVER (pages are driven by agent-browser again).")


def _chats_running() -> int:
    """How many bridge runs (ACP turns, `ask`) are in progress right now."""
    count = 0
    try:
        markers = list(config.ACTIVE_DIR.glob("*"))
    except OSError:
        return 0
    for marker in markers:
        pid = marker.name.split("-", 1)[0]
        if pid.isdigit():
            try:
                os.kill(int(pid), 0)
            except ProcessLookupError:
                continue
            except PermissionError:
                pass
            count += 1
    return count


def _browser_info() -> dict[str, Any]:
    from agy_at_home import bridge

    port = _cdp_port()
    profile = bridge.profile_dir()
    running, cdp_label = _cdp_info(port)
    pids = _find_bridge_browser_pids(profile, port) if running else []
    configured = (os.environ.get("AGY_AT_HOME_BROWSER") or "").strip()
    if not configured:
        configured = config.read_env_file(config.CONFIG).get("AGY_AT_HOME_BROWSER", "").strip()
    binary = bridge.browser_binary()

    if running and not pids:
        source = f"attached on port {port}"
        attached = True
    elif configured:
        source = "configured"
        attached = False
    elif binary:
        source = "auto-detected"
        attached = False
    else:
        source = "not found"
        attached = False

    return {
        "running": running,
        "attached": attached,
        "source": source,
        "configured": configured or None,
        "binary": binary,
        "cdp_browser": cdp_label or None,
        "cdp_port": port,
        "profile": str(profile),
        "pids": pids,
        "running_exe": _running_browser_exe(pids),
    }


def _tail_lines(path: Path, n: int) -> list[str]:
    text = path.read_text(errors="replace")
    lines = text.splitlines()
    return lines[-n:] if n > 0 else []


# ---------------------------------------------------------------- status


def cmd_status(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="agy-at-home status", add_help=False)
    p.add_argument("--json", dest="as_json", action="store_true")
    try:
        args = p.parse_args(argv)
    except SystemExit as e:
        return int(e.code) if isinstance(e.code, int) else 2

    state = setup.load_state()
    done_set = set(state.get("done") or [])
    total_steps = len(setup.STEPS)
    done_count = sum(1 for s in setup.STEPS if s.name in done_set)
    next_step = next((s.name for s in setup.STEPS if s.name not in done_set), None)
    setup_completed = bool(state.get("completed")) or (done_count == total_steps)

    srv = config.server_install()
    srv_env = srv.get("env") or {}
    port = srv_env.get("PORT", str(system.DEFAULT_PORT))
    unit_state = _systemd_is_active(srv["unit"]) if srv.get("unit_found") else "not installed"
    health_code, _ = doctor._get(f"http://127.0.0.1:{port}/health", timeout=2)
    local_health = "ok" if health_code == 200 else "down"

    tunnel = _tunnel_info()
    driver = _driver()
    browser = _browser_info()
    ardia = _ardia_info() if driver == "ardia" else None

    answers = state.get("answers") or {}
    acct, acct_src = _effective_setting("AGY_AT_HOME_ACCOUNT", "")
    if not acct and answers.get("account"):
        acct = str(answers["account"])
        acct_src = "setup"
    model, model_src = _effective_setting("AGY_AT_HOME_MODEL", config.FALLBACK_MODEL)
    connector, _ = _effective_setting("AGY_AT_HOME_CONNECTOR", "AGY at Home")

    data = {
        "version": VERSION,
        "setup": {
            "done": done_count,
            "total": total_steps,
            "completed": setup_completed,
            "next_step": next_step,
        },
        "server": {
            "unit": srv["unit"],
            "unit_found": bool(srv.get("unit_found")),
            "unit_state": unit_state,
            "port": port,
            "local_health": local_health,
        },
        "tunnel": tunnel,
        "browser": {
            "binary": browser["binary"],
            "cdp_browser": browser["cdp_browser"],
            "source": browser["source"],
            "cdp_port": browser["cdp_port"],
            "profile": browser["profile"],
            "running": browser["running"],
            "attached": browser["attached"],
            "running_exe": browser.get("running_exe"),
            "driver": driver,
        },
        "account": acct or None,
        "model": model,
        "connector": connector,
    }

    if args.as_json:
        print(json.dumps(data, indent=2))
        return 0

    setup_str = f"{done_count}/{total_steps} steps done"
    if next_step:
        setup_str += f" (next: {next_step})"
    elif setup_completed:
        setup_str += " (complete)"

    tunnel_url = tunnel["public_url"] or "(not configured)"
    tunnel_detail = f"{tunnel['type']}: {tunnel['state']}" if tunnel["type"] != "none" else "not configured"
    if tunnel["type"] == "tailscale" and tunnel["funnel_present"] is not None:
        tunnel_detail += ", funnel " + ("ok" if tunnel["funnel_present"] else "missing")

    if ardia is not None:
        data["browser"].update({"ardia_app": ardia["app"], "ardia_cli": ardia["cli"],
                                "ardia_running": ardia["running"], "ardia_control": ardia["control"]})
    if ardia is not None:
        br_str = f"Ardia, driven by `ardia browse` — {_ardia_status_line(ardia)}"
    elif browser["running"]:
        if browser["attached"]:
            br_str = f"attached on port {browser['cdp_port']} ({browser['cdp_browser']}) — running"
        else:
            br_label = browser.get("running_exe") or browser["binary"] or browser["cdp_browser"] or "browser"
            br_str = f"{br_label} (port {browser['cdp_port']}) — running"
            if browser.get("running_exe") and browser["binary"] \
                    and not _same_browser(browser["binary"], browser.get("running_exe")):
                br_str += f"; set to {browser['binary']}, run `agy-at-home browser restart` to switch"
    elif browser["binary"]:
        br_str = f"{browser['binary']} ({browser['source']}, port {browser['cdp_port']}) — not running"
    else:
        br_str = f"not found (port {browser['cdp_port']})"

    acct_str = acct if acct else "(browser default)"
    if acct and acct_src == "setup":
        acct_str += " (from setup)"

    print(f"agy-at-home {VERSION}")
    print(f"  Setup:      {setup_str}")
    print(f"  Server:     {srv['unit']} ({unit_state}), local health {local_health} (127.0.0.1:{port})")
    print(f"  Public URL: {tunnel_url} ({tunnel_detail})")
    print(f"  Browser:    {br_str}")
    print(f"  Account:    {acct_str}")
    print(f"  Model:      {model} ({model_src})")
    print(f"  Connector:  {connector}")
    return 0


# ---------------------------------------------------------------- browser


def _stop_bridge_browser() -> int:
    from agy_at_home import bridge

    port = _cdp_port()
    profile = bridge.profile_dir()
    running, cdp_label = _cdp_info(port)
    pids = _find_bridge_browser_pids(profile, port)

    if not running and not pids:
        print("Bridge browser is not running.")
        return 0
    if running and not pids:
        print(
            f"Refusing to stop browser on port {port} ({cdp_label or 'attached'}): "
            f"it was not started by AGY at Home with profile {profile}. Stop it yourself.",
            file=sys.stderr,
        )
        return 1

    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass

    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if not _find_bridge_browser_pids(profile, port) and not _cdp_info(port)[0]:
            print(f"Stopped bridge browser (port {port}).")
            return 0
        time.sleep(0.2)

    remaining = _find_bridge_browser_pids(profile, port)
    for pid in remaining:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    # Wait for the port and profile lock to be free, so `browser restart` can start a new one.
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        if not _find_bridge_browser_pids(profile, port) and not _cdp_info(port)[0]:
            print(f"Stopped bridge browser (port {port}).")
            return 0
        time.sleep(0.2)
    print(f"The bridge browser on port {port} did not exit; close it yourself.", file=sys.stderr)
    return 1


def _switch_running_browser(binary: str, restart: bool = True) -> int:
    """After `browser use`/`reset`: make the running bridge browser match the new setting.
    A browser started by AGY at Home is restarted unless a chat is using it right now."""
    from agy_at_home import bridge

    port = _cdp_port()
    running, label = _cdp_info(port)
    if not running:
        print("The bridge browser isn't running; the next chat starts it with this browser.")
        return 0
    pids = _find_bridge_browser_pids(bridge.profile_dir(), port)
    if not pids:
        print(f"Port {port} belongs to a browser AGY at Home didn't start ({label or 'unknown'}), so it keeps "
              "being used. Close it to switch.", file=sys.stderr)
        return 0
    current = _running_browser_exe(pids)
    if current and _same_browser(binary, current):
        print("The running bridge browser already is this browser.")
        return 0
    if not restart:
        print("The running bridge browser keeps going until you run: agy-at-home browser restart")
        return 0
    busy = _chats_running()
    if busy:
        print(f"{busy} chat(s) are using the bridge browser right now, so it wasn't restarted. "
              "Run `agy-at-home browser restart` when they're done.", file=sys.stderr)
        return 0
    rc = _stop_bridge_browser()
    if rc != 0:
        return rc
    try:
        bridge.ensure_browser()
    except Exception as e:
        print(f"agy-at-home browser: couldn't start {binary}: {e}", file=sys.stderr)
        return 1
    print(f"Restarted the bridge browser with {binary}.")
    print("Browsers can't read each other's saved logins, so if Gemini shows you signed out,")
    print("run `agy-at-home browser open` and sign in again.")
    return 0


def cmd_browser(argv: list[str]) -> int:
    from agy_at_home import bridge

    sub = argv[0] if argv else "show"
    rest = argv[1:] if argv else []
    no_restart = sub in ("use", "reset") and "--no-restart" in rest
    if no_restart:
        rest = [a for a in rest if a != "--no-restart"]

    if sub == "show":
        if rest:
            print("usage: agy-at-home browser show", file=sys.stderr)
            return 2
        if _driver() == "ardia":
            ai = _ardia_info()
            print(f"Browser:  Ardia ({ai['app'] or 'app not found'}), driven by `ardia browse`")
            print(f"Command:  {ai['cli'] or 'ardia not found on PATH'}")
            if ai["data_dir"]:
                print(f"Control:  {ai['data_dir']}")
            print(f"Status:   {_ardia_status_line(ai)}")
            return 0
        info = _browser_info()
        if info["attached"]:
            print(f"Browser:  {info['cdp_browser']} (attached on port {info['cdp_port']})")
        elif info["running_exe"]:
            print(f"Browser:  {info['running_exe']} (running)")
            if info["binary"] and not _same_browser(info["binary"], info["running_exe"]):
                print(f"Next:     {info['binary']} ({info['source']}); run `agy-at-home browser restart` to switch now")
        elif info["configured"] and not info["binary"]:
            print(f"Browser:  {info['configured']} (configured via AGY_AT_HOME_BROWSER — NOT FOUND)")
        elif info["binary"]:
            print(f"Browser:  {info['binary']} ({info['source']})")
        else:
            print("Browser:  none found (install Chrome/Chromium or run: agy-at-home browser use <name|path>)")
        print(f"Profile:  {info['profile']}")
        print(f"CDP port: {info['cdp_port']}")
        print(f"Status:   {'running' if info['running'] else 'not running'}")
        return 0

    if sub == "list":
        if rest:
            print("usage: agy-at-home browser list", file=sys.stderr)
            return 2
        installed = bridge.installed_browsers()
        active = None if _driver() == "ardia" else bridge.browser_binary()
        ardia_app = bridge.ardia_app()
        if ardia_app:
            in_use = _driver() == "ardia"
            print(f"  {'*' if in_use else ' '} ardia  (Ardia at {ardia_app}, driven by `ardia browse`)"
                  + ("  (in use)" if in_use else ""))
        active_real = os.path.realpath(active) if active else ""
        shown_reals: set[str] = set()
        if not installed and not active and not ardia_app:
            print("No Chromium-based browsers found on PATH.")
            return 0
        for path in installed:
            real = os.path.realpath(path)
            shown_reals.add(real)
            in_use = bool(active_real and real == active_real)
            mark = "*" if in_use else " "
            suffix = "  (in use)" if in_use else ""
            print(f"  {mark} {path}{suffix}")
        if active and active_real not in shown_reals:
            print(f"  * {active}  (in use, configured)")
        return 0

    if sub == "use":
        if len(rest) != 1:
            print("usage: agy-at-home browser use NAME|PATH [--no-restart]", file=sys.stderr)
            return 2
        target = rest[0].strip()
        if not target or "\n" in target or "\r" in target:
            print("agy-at-home browser use: invalid browser name or path", file=sys.stderr)
            return 2
        found = shutil.which(os.path.expanduser(target))
        if target.lower() == "ardia" or (found and bridge.is_ardia_app(found)):
            return _use_ardia(target)
        resolved = found
        if not resolved:
            print(f"agy-at-home browser use: {target!r} not found on PATH or as an executable", file=sys.stderr)
            return 1
        config.set_config_value("AGY_AT_HOME_BROWSER", target)
        print(f"Set AGY_AT_HOME_BROWSER={target} ({resolved})")
        _leave_ardia()
        return _switch_running_browser(resolved, restart=not no_restart)

    if sub == "reset":
        if rest:
            print("usage: agy-at-home browser reset [--no-restart]", file=sys.stderr)
            return 2
        config.unset_config_value("AGY_AT_HOME_BROWSER")
        _leave_ardia()
        detected = bridge.browser_binary()
        if detected:
            print(f"Cleared AGY_AT_HOME_BROWSER (back to auto-detect: {detected}).")
        else:
            print("Cleared AGY_AT_HOME_BROWSER (back to auto-detect; no browser found on PATH).")
            return 0
        return _switch_running_browser(detected, restart=not no_restart)

    if sub == "open":
        if len(rest) > 1:
            print("usage: agy-at-home browser open [URL]", file=sys.stderr)
            return 2
        url = rest[0] if rest else "https://gemini.google.com"
        try:
            bridge.ensure_browser()
        except Exception as e:
            print(f"agy-at-home browser open: {e}", file=sys.stderr)
            return 1
        if bridge.using_ardia():
            try:
                bridge.Browser(session="agyh-open").open_tab(url)
            except Exception as e:
                print(f"agy-at-home browser open: {e}", file=sys.stderr)
                return 1
            print(f"Opened {url} in Ardia.")
            return 0
        cmd = [*config.AGENT_BROWSER, "--session", "agyh-open", "--cdp", str(_cdp_port()), "tab", "new", url]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=30, env=bridge._env())
        except (OSError, subprocess.SubprocessError) as e:
            print(f"agy-at-home browser open: failed to run agent-browser: {e}", file=sys.stderr)
            return 1
        if r.returncode != 0:
            detail = (r.stderr or r.stdout or "").strip()
            print(f"agy-at-home browser open: failed to open tab ({detail or f'exit {r.returncode}'})", file=sys.stderr)
            return 1
        print(f"Opened {url} in a new tab.")
        return 0

    if sub in ("stop", "restart") and _driver() == "ardia":
        print(f"agy-at-home browser {sub}: Ardia is your own browser, so AGY at Home doesn't {sub} it. "
              "Quit or reopen it from Ardia's menu; the next chat starts it if it isn't running.", file=sys.stderr)
        return 1

    if sub == "stop":
        if rest:
            print("usage: agy-at-home browser stop", file=sys.stderr)
            return 2
        return _stop_bridge_browser()

    if sub == "restart":
        if rest:
            print("usage: agy-at-home browser restart", file=sys.stderr)
            return 2
        port = _cdp_port()
        profile = bridge.profile_dir()
        running, _ = _cdp_info(port)
        if running:
            rc = _stop_bridge_browser()
            if rc != 0:
                return rc
        try:
            bridge.ensure_browser()
        except Exception as e:
            print(f"agy-at-home browser restart: {e}", file=sys.stderr)
            return 1
        print(f"Bridge browser restarted (port {port}, profile {profile}).")
        return 0

    print(f"unknown browser command {sub!r}; choose show, list, use, reset, open, restart or stop", file=sys.stderr)
    return 2


# ---------------------------------------------------------------- account


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def cmd_account(argv: list[str]) -> int:
    from agy_at_home import bridge

    sub = argv[0] if argv else "show"
    rest = argv[1:] if argv else []

    if sub == "show":
        if rest:
            print("usage: agy-at-home account show", file=sys.stderr)
            return 2
        configured, src = _effective_setting("AGY_AT_HOME_ACCOUNT", "")
        if configured:
            print(f"Configured: {configured} ({src})")
        else:
            print("Configured: (browser default)")
        if (bridge._ardia_running() if bridge.using_ardia() else _cdp_info()[0]):
            try:
                detected = bridge.detect_signed_in_account()
            except Exception:
                detected = None
            # Read from the browser's active tab only (no new tab): it may not be a Gemini page.
            print(f"Signed in:  {detected or '(not detected: the active tab is not a signed-in Gemini page)'}")
        else:
            print("Signed in:  (browser not running)")
        return 0

    if sub == "use":
        if len(rest) != 1:
            print("usage: agy-at-home account use EMAIL", file=sys.stderr)
            return 2
        email = rest[0].strip()
        if not _EMAIL_RE.fullmatch(email):
            print(f"agy-at-home account use: invalid email {email!r}", file=sys.stderr)
            return 2
        verified = False
        if _cdp_info()[0]:
            try:
                res = bridge.probe_account(account=email)
                verified = True
                shown = res.get("account") or email
            except Exception as e:
                print(f"agy-at-home account use: verification failed: {e}", file=sys.stderr)
                return 1
        else:
            shown = email
        config.set_config_value("AGY_AT_HOME_ACCOUNT", email)
        if verified:
            print(f"Set AGY_AT_HOME_ACCOUNT={email} (verified in browser as {shown}).")
        else:
            print(f"Set AGY_AT_HOME_ACCOUNT={email} (browser not running; not verified live).")
        return 0

    if sub == "reset":
        if rest:
            print("usage: agy-at-home account reset", file=sys.stderr)
            return 2
        config.unset_config_value("AGY_AT_HOME_ACCOUNT")
        print("Cleared AGY_AT_HOME_ACCOUNT (using browser default account).")
        return 0

    print(f"unknown account command {sub!r}; choose show, use or reset", file=sys.stderr)
    return 2


# ---------------------------------------------------------------- model


_MODEL_LABELS = {"best": "Neon on a paid plan, Auto otherwise; checked every chat"}


def cmd_model(argv: list[str]) -> int:
    from agy_at_home import bridge

    allowed = tuple(config.VALID_MODELS)
    if not argv:
        current, src = _effective_setting("AGY_AT_HOME_MODEL", config.DEFAULT_MODEL)
        print(f"Current model: {current} ({src})")
        if current == "best":
            acct = (os.environ.get("AGY_AT_HOME_ACCOUNT") or "").strip()
            plan = bridge.known_plan(acct) if acct else None
            if plan:
                print(f"  {acct}: {'paid plan, so Neon' if plan == 'paid' else 'no paid plan, so Auto'}")
        print("Allowed values:")
        for m in allowed:
            label = _MODEL_LABELS.get(m) or bridge.MODELS.get(m, "")
            mark = "*" if m == current else " "
            suffix = f"  ({label})" if label else ""
            print(f"  {mark} {m}{suffix}")
        return 0

    if len(argv) != 1:
        print(f"usage: agy-at-home model [{'|'.join(allowed)}]", file=sys.stderr)
        return 2

    choice = argv[0].strip().lower()
    if choice not in allowed:
        print(
            f"agy-at-home model: unknown model {choice!r}; choose one of: {', '.join(allowed)}",
            file=sys.stderr,
        )
        return 2
    config.set_config_value("AGY_AT_HOME_MODEL", choice)
    label = _MODEL_LABELS.get(choice) or bridge.MODELS.get(choice, "")
    suffix = f" ({label})" if label else ""
    print(f"Set AGY_AT_HOME_MODEL={choice}{suffix}")
    return 0


# ---------------------------------------------------------------- connector


def cmd_connector(argv: list[str]) -> int:
    sub = argv[0] if argv else "show"
    rest = argv[1:] if argv else []

    if sub == "show":
        if rest:
            print("usage: agy-at-home connector [show | name NEW]", file=sys.stderr)
            return 2
        name, _ = _effective_setting("AGY_AT_HOME_CONNECTOR", "AGY at Home")
        srv = config.server_install()
        state = setup.load_state()
        answers = state.get("answers") or {}
        pub = (srv.get("env", {}).get("PUBLIC_URL") or answers.get("public_url") or "").rstrip("/")
        mcp_url = f"{pub}/mcp" if pub else "(not configured — run: agy-at-home setup)"
        acct, _ = _effective_setting("AGY_AT_HOME_ACCOUNT", "")
        if not acct:
            acct = str(answers.get("account") or "(your Google account)")
        url_prefix = str(answers.get("url_prefix") or setup.DEFAULT_URL_PREFIX)

        print(f"Connector name: {name}")
        print(f"MCP Server URL: {mcp_url}")
        print("Passphrase:     run `agy-at-home server passphrase` to view")
        print()
        print(
            setup.format_connector_box(
                account=acct,
                url_prefix=url_prefix,
                mcp_url=mcp_url,
                passphrase="(run: agy-at-home server passphrase)",
                connector_name=name,
                opened_in_browser=False,
                copied_to_clipboard=False,
            )
        )
        return 0

    if sub == "name":
        if not rest:
            print("usage: agy-at-home connector name NEW", file=sys.stderr)
            return 2
        new_name = " ".join(rest).strip()
        if not new_name or "\n" in new_name or "\r" in new_name:
            print("agy-at-home connector name: invalid connector name", file=sys.stderr)
            return 2
        config.set_config_value("AGY_AT_HOME_CONNECTOR", new_name)
        print(f"Set AGY_AT_HOME_CONNECTOR={new_name}")
        print(
            "Note: rename the custom app to the same name in Gemini "
            "(Customize -> Connectors -> Custom apps) so the @ menu matches."
        )
        return 0

    print(f"unknown connector command {sub!r}; choose show or name", file=sys.stderr)
    return 2


# ---------------------------------------------------------------- tunnel


def _tailscale_up(ts: str, public_url: str) -> int:
    """Bring Tailscale up without ever asking for a sudo password.

    In a terminal, `tailscale up` may print a login link and wait for the login (that's fine: the user
    is there). Without one (an agent), it never waits for a login: it prints the link and returns 1."""
    backend, dns = setup._tailscale_raw_status(ts)
    if backend == "Running" and dns:
        print(f"Tailscale is Running ({dns}).")
        return 0
    interactive = sys.stdin.isatty() and os.environ.get("AGY_AT_HOME_AGENT", "") != "1"
    me = system.current_user()
    if backend == "NeedsLogin" and not interactive:
        url = setup._tailscale_auth_url(ts)
        print("Tailscale needs a login. Tell the user: run `tailscale up` in your own terminal"
              + (f" or open {url}" if url else "") + " and sign in.", file=sys.stderr)
        return 1
    if interactive:
        rc, out = system.run_streamed([ts, "up"])
    else:
        try:
            r = subprocess.run([ts, "up", "--timeout=30s"], capture_output=True, text=True,
                               stdin=subprocess.DEVNULL, timeout=40)
            rc, out = r.returncode, (r.stdout or "") + (r.stderr or "")
        except subprocess.TimeoutExpired:
            rc, out = 1, "timed out"
    if rc != 0:
        if "access denied" in out.lower():
            print("Tailscale refused: this user may not manage it. Tell the user to run in their own terminal:\n"
                  f"  sudo tailscale set --operator={shlex.quote(me)}\n"
                  "then run `agy-at-home tunnel up` again.", file=sys.stderr)
        else:
            print(f"agy-at-home tunnel up: tailscale up failed (exit {rc}): {out.strip()[-500:]}", file=sys.stderr)
        return 1
    backend, dns = setup._poll_tailscale_running(ts)
    if backend == "Running":
        print(f"Tailscale is Running ({dns or public_url}).")
        return 0
    print(f"Tailscale state: {backend or 'unknown'}", file=sys.stderr)
    return 1


def cmd_tunnel(argv: list[str]) -> int:
    sub = argv[0] if argv else "status"
    rest = argv[1:] if argv else []

    if sub == "status":
        if rest:
            print("usage: agy-at-home tunnel status", file=sys.stderr)
            return 2
        info = _tunnel_info()
        print(f"Tunnel type: {info['type']}")
        print(f"Public URL:  {info['public_url'] or '(not configured)'}")
        print(f"State:       {info['state']}")
        if info["type"] == "tailscale":
            fp = info["funnel_present"]
            if fp is True:
                ports = ", ".join(str(p) for p in info.get("funnel_ports") or [])
                print(f"Funnel:      present (port {info['port']} -> HTTPS {ports})")
            elif fp is False:
                print(f"Funnel:      missing (no Funnel mapping for port {info['port']})")
            else:
                print("Funnel:      unknown (could not read tailscale serve status without sudo)")
        return 0

    if sub == "url":
        if rest:
            print("usage: agy-at-home tunnel url", file=sys.stderr)
            return 2
        info = _tunnel_info()
        if not info["public_url"]:
            print("agy-at-home tunnel url: public URL is not configured", file=sys.stderr)
            return 1
        print(info["public_url"])
        return 0

    if sub == "up":
        if rest:
            print("usage: agy-at-home tunnel up", file=sys.stderr)
            return 2
        info = _tunnel_info()
        t_type = info["type"]
        if t_type == "tailscale":
            ts = shutil.which("tailscale")
            if not ts:
                print("agy-at-home tunnel up: tailscale is not installed", file=sys.stderr)
                return 1
            if not setup._tailscaled_active():
                print(
                    "tailscaled is not running. Start it with:\n"
                    "  sudo systemctl enable --now tailscaled\n"
                    "Then run `agy-at-home tunnel up` again.",
                    file=sys.stderr,
                )
                return 1
            return _tailscale_up(ts, info["public_url"])
        if t_type == "cloudflare":
            unit = info["tunnel_unit"] or _tunnel_unit_name(config.server_install()["unit"])
            subprocess.run(["systemctl", "--user", "reset-failed", unit], capture_output=True)
            return subprocess.run(["systemctl", "--user", "restart", unit]).returncode
        print(
            f"agy-at-home tunnel up: no managed tunnel to start (type: {t_type}). "
            "Run `agy-at-home setup --from access_url` to configure one.",
            file=sys.stderr,
        )
        return 1

    print(f"unknown tunnel command {sub!r}; choose status, up or url", file=sys.stderr)
    return 2


# ---------------------------------------------------------------- config


def print_config(client: str) -> int:
    cmd = _self_path()
    t3 = {
        "agy-at-home": {
            "driver": "acpRegistry",
            "displayName": "AGY at Home",
            "enabled": True,
            "config": {"source": "local", "commandPath": cmd, "commandArgs": ["acp"]},
        }
    }
    zed = {
        "AGY at Home": {
            "type": "custom",
            "command": cmd,
            "args": ["acp"],
            "env": {},
        }
    }
    blocks = {
        "t3": ('T3 Code: add under "providerInstances" in ~/.t3/userdata/settings.json, then restart T3 Code', t3),
        "zed": ('Zed: add under "agent_servers" in ~/.config/zed/settings.json', zed),
    }
    if client not in (*blocks, "all"):
        print(f"unknown client {client!r}; choose t3, zed or all", file=sys.stderr)
        return 2
    for name, (title, obj) in blocks.items():
        if client in (name, "all"):
            body = json.dumps(obj, indent=2)
            print(f"{title}:\n\n{body[2:-2]}\n")
    if client == "all":
        print(f"Any other ACP client: run {cmd} acp over stdio.")
    return 0


def cmd_config(argv: list[str]) -> int:
    subcommands = ("set", "get", "unset", "list", "path", "edit")
    if not argv or argv[0] not in subcommands:
        return print_config(argv[0] if argv else "all")
    sub, rest = argv[0], argv[1:]

    if sub == "set":
        if len(rest) != 2:
            print("usage: agy-at-home config set KEY VALUE", file=sys.stderr)
            return 2
        key, value = rest
        if not config.valid_config_key(key):
            print(f"agy-at-home config: invalid key {key!r} (must match AGY_AT_HOME_*)", file=sys.stderr)
            return 2
        if "\n" in value or "\r" in value:
            print("agy-at-home config: value cannot contain newlines", file=sys.stderr)
            return 2
        config.set_config_value(key, value)
        print(f"{key}={value}")
        return 0

    if sub == "get":
        if len(rest) != 1:
            print("usage: agy-at-home config get KEY", file=sys.stderr)
            return 2
        key = rest[0]
        if not config.valid_config_key(key):
            print(f"agy-at-home config: invalid key {key!r} (must match AGY_AT_HOME_*)", file=sys.stderr)
            return 2
        entries = config.read_env_file(config.CONFIG)
        if key not in entries:
            return 1
        print(entries[key])
        return 0

    if sub == "unset":
        if len(rest) != 1:
            print("usage: agy-at-home config unset KEY", file=sys.stderr)
            return 2
        key = rest[0]
        if not config.valid_config_key(key):
            print(f"agy-at-home config: invalid key {key!r} (must match AGY_AT_HOME_*)", file=sys.stderr)
            return 2
        removed = config.unset_config_value(key)
        if removed:
            print(f"Unset {key}")
        else:
            print(f"{key} was not set in {config.CONFIG}")
        return 0

    if sub == "path":
        if rest:
            print("usage: agy-at-home config path", file=sys.stderr)
            return 2
        print(str(config.CONFIG))
        return 0

    if sub == "edit":
        if rest:
            print("usage: agy-at-home config edit", file=sys.stderr)
            return 2
        editor = os.environ.get("VISUAL") or os.environ.get("EDITOR")
        if not editor:
            editor = shutil.which("nano") or shutil.which("vi")
        if not editor:
            print("agy-at-home config edit: no editor found (set $EDITOR)", file=sys.stderr)
            return 1
        config.private_dir(config.CONFIG.parent)
        return _run_foreground([*shlex.split(editor), str(config.CONFIG)])

    # sub == "list"
    if rest:
        print("usage: agy-at-home config list", file=sys.stderr)
        return 2
    entries = config.read_env_file(config.CONFIG)
    seen: set[str] = set()
    for key, default in config.DOCUMENTED_KEYS:
        seen.add(key)
        val, src = _effective_setting(key, default)
        print(f"{key}={val}  ({src})")
    for key in sorted(k for k in entries if config.valid_config_key(k) and k not in seen):
        val, src = _effective_setting(key, "")
        print(f"{key}={val}  ({src})")
    return 0


# ---------------------------------------------------------------- server


def _server_passphrase(info: dict, rest: list[str]) -> int:
    """Read or set the server passphrase. Unlike status/start/stop this needs no systemd, so it
    works on Windows too (where the server is a plain process)."""
    state_dir = config.server_state_dir(info)
    pfile = state_dir / "passphrase"
    if rest:
        new_pass = rest[0]
        state_dir.mkdir(parents=True, exist_ok=True)
        if pfile.is_symlink():
            print(f"agy-at-home server: refusing to write through symlink {pfile}", file=sys.stderr)
            return 1
        fd = os.open(pfile, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | config.O_NOFOLLOW, 0o600)
        try:
            try:
                os.fchmod(fd, 0o600)
            except (AttributeError, OSError):  # Windows: no fchmod
                pass
            os.write(fd, new_pass.encode("utf-8"))
        finally:
            os.close(fd)
        if system.IS_WINDOWS:
            print("Passphrase saved. Restart the server to use it: server\\start-server.ps1")
            return 0
        return subprocess.run(["systemctl", "--user", "restart", info["unit"]]).returncode
    try:
        print(pfile.read_text(encoding="utf-8").strip())
        return 0
    except OSError as e:
        print(f"agy-at-home server: can't read {pfile}: {e}", file=sys.stderr)
        return 1


def cmd_server(argv: list[str]) -> int:
    if not argv:
        print("usage: agy-at-home server status|start|stop|restart|logs|passphrase [NEW]", file=sys.stderr)
        return 2
    sub, rest = argv[0], argv[1:]
    info = config.server_install()
    unit = info["unit"]
    if sub == "passphrase":
        return _server_passphrase(info, rest)
    if system.IS_WINDOWS:
        print(
            "agy-at-home on Windows runs the MCP server as a plain process, not a systemd unit; "
            "there is no `server status|start|stop|restart|logs`. Use server/start-server.ps1 and "
            f"server/start-tunnel.ps1 (passphrase and state live in {config.server_state_dir(info)}).",
            file=sys.stderr,
        )
        return 2
    tunnel = _tunnel_unit_name(unit)
    units = [unit] + (
        [tunnel]
        if subprocess.run(["systemctl", "--user", "cat", tunnel], capture_output=True).returncode == 0
        else []
    )
    if sub == "status":
        return subprocess.run(["systemctl", "--user", "status", "--no-pager", *units, *rest]).returncode
    if sub == "start":
        subprocess.run(["systemctl", "--user", "reset-failed", *units], capture_output=True)
        return subprocess.run(["systemctl", "--user", "enable", "--now", *units]).returncode
    if sub == "stop":
        return subprocess.run(["systemctl", "--user", "disable", "--now", *units]).returncode
    if sub == "restart":
        subprocess.run(["systemctl", "--user", "reset-failed", *units], capture_output=True)
        return subprocess.run(["systemctl", "--user", "restart", *units]).returncode
    if sub == "logs":
        args = [a for u in units for a in ("-u", u)]
        return subprocess.run(["journalctl", "--user", *args, "-n", "60", "--no-pager", *rest]).returncode
    print(f"unknown server command {sub!r}; choose status, start, stop, restart, logs or passphrase", file=sys.stderr)
    return 2


# ---------------------------------------------------------------- start (foreground server + tunnel)


class _StartError(RuntimeError):
    pass


_START_CREATE_NEW_PROCESS_GROUP = 0x00000200


def _parse_port(raw: str | None, default: int) -> int:
    try:
        return int(str(raw).strip()) if raw else default
    except ValueError:
        return default


def _read_pid_file(path: Path) -> int | None:
    try:
        raw = path.read_text(encoding="ascii", errors="ignore").strip()
    except OSError:
        return None
    if not raw.isdigit():
        return None
    pid = int(raw)
    return pid if pid > 0 else None


def _stop_pid(pid: int) -> bool:
    """Stop a process (Windows: its whole process tree). True if something was stopped."""
    if system.IS_WINDOWS:
        try:
            r = subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                               capture_output=True, timeout=15)
            return r.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False
    try:
        os.kill(pid, signal.SIGTERM)
        return True
    except OSError:
        return False


def _stop_pid_from_file(pid_file: Path, allowed_names: set[str]) -> int | None:
    """Stop the pid recorded in pid_file if it still looks like our program (avoids stale-pid reuse)."""
    pid = _read_pid_file(pid_file)
    if not pid:
        return None
    if system.IS_WINDOWS and _windows_process_name(pid).lower() not in allowed_names:
        return None
    return pid if _stop_pid(pid) else None


def _stop_proc_tree(proc: subprocess.Popen | None) -> bool:
    if proc is None or proc.poll() is not None:
        return False
    if system.IS_WINDOWS:
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True, timeout=15)
        except (OSError, subprocess.SubprocessError):
            try:
                proc.terminate()
            except OSError:
                pass
    else:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except OSError:
            try:
                proc.terminate()
            except OSError:
                pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        if system.IS_WINDOWS:
            try:
                proc.kill()
            except OSError:
                pass
        else:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except OSError:
                try:
                    proc.kill()
                except OSError:
                    pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
    return True


def _start_popen(cmd: list[str], *, stdout: Any, stderr: Any,
                 env: dict[str, str] | None = None, cwd: str | None = None) -> subprocess.Popen:
    """Start a child in its own process group so Ctrl+C is handled by the parent's cleanup
    (the child does not die half-way before the parent kills its whole tree)."""
    kwargs: dict[str, Any] = dict(stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                                  env=env, cwd=cwd)
    if system.IS_WINDOWS:
        kwargs["creationflags"] = _START_CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(cmd, **kwargs)


def _windows_pid_listening_on(port: int) -> int | None:
    try:
        r = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    for line in r.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[0].upper() == "TCP" and parts[3].upper() == "LISTENING":
            if parts[1].rsplit(":", 1)[-1] == str(port):
                try:
                    return int(parts[4])
                except ValueError:
                    pass
    return None


def _windows_process_name(pid: int) -> str:
    try:
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                           capture_output=True, text=True, timeout=10)
        first = r.stdout.strip().split(",")[0].strip().strip('"')
        return first if first.lower().endswith(".exe") else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _find_exe(name: str, extras: list[Path] | None = None) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    candidates: list[Path] = list(extras or [])
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.insert(0, Path(local) / name / f"{name}.exe")
    for cand in candidates:
        if cand.is_file():
            return str(cand)
    return None


def _tail_file(path: Path, lines: int = 10) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(text[-lines:])


def _read_text_quiet(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _http_health(url: str, timeout: float = 5.0, proxy: bool = False) -> tuple[int, str]:
    if proxy:
        opener = urllib.request.build_opener()
    else:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, headers={
        "User-Agent": f"agy-at-home/{VERSION}",
        "Accept": "application/json",
        "ngrok-skip-browser-warning": "1",
    })
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.status, r.read(4096).decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except (OSError, ValueError) as e:
        return 0, str(getattr(e, "reason", e))


def _health_ok(body: str) -> bool:
    try:
        data = json.loads(body)
    except ValueError:
        return False
    return isinstance(data, dict) and bool(data.get("ok"))


def _wait_healthy(url: str, timeout: float,
                  procs: tuple[subprocess.Popen | None, ...] = (),
                  proxy: bool = False) -> tuple[bool, str]:
    deadline = time.monotonic() + timeout
    last = "no response"
    while time.monotonic() < deadline:
        for proc in procs:
            if proc is not None and proc.poll() is not None:
                return False, f"process exited with code {proc.returncode}"
        code, body = _http_health(url, timeout=2.0, proxy=proxy)
        if code == 200 and _health_ok(body):
            return True, body
        last = f"HTTP {code}" if code else (body[:160] or "no response")
        time.sleep(0.4)
    return False, last


def _ngrok_public_url(port: int) -> str:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open("http://127.0.0.1:4040/api/tunnels", timeout=1.5) as r:
            data = json.load(r)
    except (OSError, ValueError):
        return ""
    for tunnel in data.get("tunnels") or []:
        if not isinstance(tunnel, dict):
            continue
        addr = str((tunnel.get("config") or {}).get("addr") or "")
        url = str(tunnel.get("public_url") or "")
        if url and addr.rsplit(":", 1)[-1] == str(port):
            return url
    return ""


def _start_tunnel(provider: str, port: int, state_dir: Path) -> tuple[subprocess.Popen, str]:
    """Start ngrok or cloudflared as a child and wait until it reports its public URL."""
    out_path = state_dir / "tunnel.out.log"
    log_path = state_dir / "tunnel.log"
    pid_file = state_dir / "tunnel.pid"

    if provider == "ngrok":
        exe = _find_exe("ngrok", [Path.home() / ".local" / "bin" / "ngrok.exe"])
        if not exe:
            raise _StartError(
                "ngrok not found. Install it (winget install Ngrok.Ngrok) or see "
                "https://ngrok.com/download/windows")
        local = os.environ.get("LOCALAPPDATA")
        if system.IS_WINDOWS and local and not (Path(local) / "ngrok" / "ngrok.yml").is_file():
            raise _StartError(
                "ngrok is not authenticated.\n"
                "  Run this once in your own terminal (do not share the token):\n"
                "    ngrok config add-authtoken <TOKEN>\n"
                "  Token: https://dashboard.ngrok.com/get-started/your-authtoken")
        cmd = [exe, "http", str(port), "--log", "stdout"]
    else:
        exe = _find_exe("cloudflared", [Path.home() / ".local" / "bin" / "cloudflared.exe"])
        if not exe:
            raise _StartError(
                "cloudflared not found. See "
                "https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/")
        cmd = [exe, "tunnel", "--url", f"http://127.0.0.1:{port}", "--no-autoupdate"]

    with open(out_path, "wb") as fo, open(log_path, "wb") as fe:
        proc = _start_popen(cmd, stdout=fo, stderr=fe, cwd=str(state_dir))
    try:
        pid_file.write_text(str(proc.pid), encoding="ascii")
    except OSError:
        pass

    url = ""
    pattern = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
    deadline = time.monotonic() + (30 if provider == "ngrok" else 40)
    try:
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise _StartError(
                    f"{provider} exited during startup (exit code {proc.returncode}).\n"
                    + "\n".join(x for x in (_tail_file(log_path), _tail_file(out_path)) if x))
            if provider == "ngrok":
                url = _ngrok_public_url(port)
            else:
                matches = pattern.findall(_read_text_quiet(log_path)) \
                    or pattern.findall(_read_text_quiet(out_path))
                if matches:
                    url = matches[-1]
            if url:
                return proc, url.rstrip("/")
            time.sleep(0.5)
        raise _StartError(
            f"{provider} did not report a public URL in time. See {log_path}")
    except BaseException:
        _stop_proc_tree(proc)
        try:
            pid_file.unlink()
        except OSError:
            pass
        raise


def _server_python(repo: Path) -> str:
    cand = (repo / "server" / ".venv" / "Scripts" / "python.exe") if system.IS_WINDOWS \
        else (repo / "server" / ".venv" / "bin" / "python")
    return str(cand) if cand.is_file() else sys.executable


def cmd_start(argv: list[str]) -> int:
    """Start the MCP server and public tunnel together in the foreground; Ctrl+C stops both.

    This is the one-command Windows workflow: no systemd, no separate tunnel/server scripts.
    """
    p = argparse.ArgumentParser(prog="agy-at-home start", add_help=False)
    p.add_argument("--provider", choices=("ngrok", "cloudflared"), default="ngrok")
    p.add_argument("--port", type=int, default=0)
    try:
        args = p.parse_args(argv)
    except SystemExit as e:
        return int(e.code) if isinstance(e.code, int) else 2

    info = config.server_install()
    file_env = {str(k): str(v) for k, v in (info.get("env") or {}).items()}
    repo = Path(__file__).resolve().parent.parent
    server_py = repo / "server" / "server.py"
    if not server_py.is_file():
        print(f"agy-at-home start: MCP server not found at {server_py}", file=sys.stderr)
        return 1

    state_dir = config.server_state_dir(info)
    state_dir.mkdir(parents=True, exist_ok=True)
    port = args.port or _parse_port(file_env.get("PORT"), system.DEFAULT_PORT)
    if not (1 <= port <= 65535):
        print(f"agy-at-home start: invalid port {port}", file=sys.stderr)
        return 2

    server_pid_file = state_dir / "server.pid"
    tunnel_pid_file = state_dir / "tunnel.pid"
    server_out = state_dir / "server.out.log"
    server_log = state_dir / "server.log"
    python = _server_python(repo)
    server_proc: subprocess.Popen | None = None
    tunnel_proc: subprocess.Popen | None = None

    def stop_children() -> None:
        stopped = False
        if _stop_proc_tree(tunnel_proc):
            stopped = True
        if _stop_proc_tree(server_proc):
            stopped = True
        for pid_file, proc in ((tunnel_pid_file, tunnel_proc), (server_pid_file, server_proc)):
            if proc is not None and _read_pid_file(pid_file) == proc.pid:
                try:
                    pid_file.unlink()
                except OSError:
                    pass
        if stopped:
            print("Stopped.")

    try:
        # Clean up processes left by an earlier start (including start-server.ps1/start-tunnel.ps1).
        stopped_server = _stop_pid_from_file(server_pid_file, {"python.exe", "pythonw.exe"})
        if stopped_server:
            print(f"Stopped previous MCP server (pid {stopped_server}).")
        try:
            server_pid_file.unlink()
        except OSError:
            pass
        stopped_tunnel = _stop_pid_from_file(tunnel_pid_file, {"ngrok.exe", "cloudflared.exe"})
        if stopped_tunnel:
            print(f"Stopped previous tunnel (pid {stopped_tunnel}).")
        try:
            tunnel_pid_file.unlink()
        except OSError:
            pass
        if args.provider == "ngrok" and system.IS_WINDOWS:
            api_pid = _windows_pid_listening_on(4040)
            if api_pid and api_pid != stopped_tunnel and _windows_process_name(api_pid).lower() == "ngrok.exe":
                if _stop_pid(api_pid):
                    print(f"Stopped previous ngrok process (pid {api_pid}).")
                    time.sleep(0.4)

        print(f"Starting {args.provider} tunnel ...")
        tunnel_proc, tunnel_url = _start_tunnel(args.provider, port, state_dir)
        print(f"Tunnel ready: {tunnel_url}")

        configured = (file_env.get("PUBLIC_URL") or "").rstrip("/")
        effective_public = tunnel_url
        if configured and configured != tunnel_url:
            print(f"Note: server.env PUBLIC_URL is {configured}, but this tunnel is {tunnel_url}.")
            print(f"      Using {tunnel_url} for this session; update PUBLIC_URL to make it permanent.")
        elif not configured:
            print(f"Note: PUBLIC_URL is not set in {info.get('env_file')}; using {tunnel_url} for this session.")

        child_env = os.environ.copy()
        child_env.update(file_env)
        child_env["PORT"] = str(port)
        child_env["PUBLIC_URL"] = effective_public
        child_env["STATE_DIR"] = str(state_dir)
        if not child_env.get("ACCESS"):
            child_env["ACCESS"] = "full"   # same default as server/start-server.ps1

        print("Starting MCP server ...")
        with open(server_out, "wb") as fo, open(server_log, "wb") as fe:
            server_proc = _start_popen([python, "-I", str(server_py)],
                                       stdout=fo, stderr=fe, env=child_env, cwd=str(repo))
        try:
            server_pid_file.write_text(str(server_proc.pid), encoding="ascii")
        except OSError:
            pass

        local_health = f"http://127.0.0.1:{port}/health"
        ok, detail = _wait_healthy(local_health, 30, (server_proc, tunnel_proc))
        if not ok:
            raise _StartError(
                f"MCP server did not answer on {local_health} ({detail}).\n"
                + "\n".join(x for x in (_tail_file(server_log), _tail_file(server_out)) if x))
        print(f"MCP server healthy: {local_health}")

        public_health = f"{effective_public}/health"
        ok, detail = _wait_healthy(public_health, 25, (server_proc, tunnel_proc), proxy=True)
        if not ok:
            raise _StartError(
                f"public URL {public_health} did not answer ({detail}).\n"
                f"Check the tunnel log: {state_dir / 'tunnel.log'}")

        print()
        print(f"MCP server:    {local_health} (pid {server_proc.pid})")
        print(f"Public URL:    {effective_public}")
        print(f"Connector URL: {effective_public}/mcp")
        print(f"Passphrase:    agy-at-home server passphrase  (file: {state_dir / 'passphrase'})")
        print(f"Logs:          {state_dir}")
        print()
        print("AGY at Home is ready. Use T3 Code (provider: AGY at Home) or `agy-at-home ask`.")
        print("Keep this window open. Press Ctrl+C to stop the server and tunnel.")
        sys.stdout.flush()

        while True:
            if server_proc.poll() is not None:
                raise _StartError(
                    f"MCP server exited unexpectedly (exit code {server_proc.returncode}).\n"
                    + "\n".join(x for x in (_tail_file(server_log), _tail_file(server_out)) if x))
            if tunnel_proc.poll() is not None:
                raise _StartError(
                    f"Tunnel exited unexpectedly (exit code {tunnel_proc.returncode}).\n"
                    + "\n".join(x for x in (_tail_file(state_dir / "tunnel.log"),
                                             _tail_file(state_dir / "tunnel.out.log")) if x))
            time.sleep(0.4)
    except KeyboardInterrupt:
        print("\nStopping...")
        return 130
    except _StartError as e:
        print(f"agy-at-home start: {e}", file=sys.stderr)
        return 1
    finally:
        stop_children()


# ---------------------------------------------------------------- logs


def _run_foreground(cmd: list[str]) -> int:
    """Run a program attached to the terminal (an editor, `journalctl -f`, `tail -f`).
    Ctrl-C ends it quietly (exit 130); a missing program is a one-line error (exit 1)."""
    try:
        return subprocess.run(cmd).returncode
    except KeyboardInterrupt:
        print()
        return 130
    except OSError as e:
        print(f"agy-at-home: could not run {cmd[0]}: {e.strerror or e}", file=sys.stderr)
        return 1


def cmd_logs(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="agy-at-home logs", add_help=False)
    p.add_argument("target", nargs="?", default="server", choices=("server", "browser", "setup"))
    p.add_argument("-n", "--lines", type=int, default=60)
    p.add_argument("-f", "--follow", action="store_true")
    try:
        args = p.parse_args(argv)
    except SystemExit as e:
        return int(e.code) if isinstance(e.code, int) else 2

    if args.lines < 0:
        print("agy-at-home logs: -n must be non-negative", file=sys.stderr)
        return 2

    if args.target == "server":
        info = config.server_install()
        unit = info["unit"]
        cmd = ["journalctl", "--user", "-u", unit, "-n", str(args.lines)]
        if args.follow:
            cmd.append("-f")
        else:
            cmd.append("--no-pager")
        return _run_foreground(cmd)

    if args.target == "browser":
        from agy_at_home import bridge

        log_path = bridge.BROWSER_LOG
        if not log_path.exists():
            print(f"No browser log found at {log_path}", file=sys.stderr)
            return 1
        if args.follow:
            return _run_foreground(["tail", "-n", str(args.lines), "-f", str(log_path)])
        for line in _tail_lines(log_path, args.lines):
            print(line)
        return 0

    # args.target == "setup"
    candidates = [
        config.CACHE_DIR / "tailscale-up.log",
        config.CACHE_DIR / "tailscale-funnel.log",
    ]
    existing = [path for path in candidates if path.exists()]
    if not existing:
        print(f"No setup tunnel logs found in {config.CACHE_DIR}", file=sys.stderr)
        return 1
    if args.follow:
        return _run_foreground(["tail", "-n", str(args.lines), "-f", *[str(x) for x in existing]])
    for i, path in enumerate(existing):
        if len(existing) > 1:
            if i:
                print()
            print(f"==> {path.name} <==")
        for line in _tail_lines(path, args.lines):
            print(line)
    return 0


# ---------------------------------------------------------------- completion


_COMPLETION_SUBCOMMANDS: dict[str, tuple[str, ...]] = {
    "setup": ("--agent", "--status", "--json", "--from", "--restart", "--yes", "--tunnel", "--account", "--port"),
    "status": ("--json",),
    "doctor": ("--live",),
    "ask": ("-C", "-m", "--model", "-c", "--continue", "--chat", "--window", "--timeout", "--account", "-q", "--quiet"),
    "acp": (),
    "bridge": ("-C", "--model", "--task", "--new", "--window", "--timeout", "--account", "--probe", "--print-prompt", "--inbox-only"),
    "config": ("t3", "zed", "all", "set", "get", "unset", "list", "path", "edit"),
    "browser": ("show", "list", "use", "reset", "open", "restart", "stop", "--no-restart"),
    "account": ("show", "use", "reset"),
    "model": config.VALID_MODELS,
    "connector": ("show", "name"),
    "start": ("--provider", "--port"),
    "server": ("status", "start", "stop", "restart", "logs", "passphrase"),
    "tunnel": ("status", "up", "url"),
    "logs": ("server", "browser", "setup", "-n", "--lines", "-f", "--follow"),
    "update": ("--check", "--to", "--main", "--force", "--yes", "--agent"),
    "completion": ("bash", "zsh", "fish"),
    "version": ("--check",),
    "uninstall": ("--yes", "-y", "--keep-config"),
    "help": (),
}


def _bash_completion(commands: list[str]) -> str:
    top = " ".join(commands)
    cases = []
    for cmd in commands:
        subs = list(_COMPLETION_SUBCOMMANDS.get(cmd, ()))
        if cmd == "help":
            subs = [c for c in commands if c != "help"]
        if subs:
            cases.append(f'        {cmd}) COMPREPLY=( $(compgen -W "{" ".join(subs)}" -- "$cur") ); return 0 ;;')
    case_block = "\n".join(cases)
    return f"""# bash completion for agy-at-home
_agy_at_home_completions() {{
    local cur prev cmd
    COMPREPLY=()
    cur="${{COMP_WORDS[COMP_CWORD]}}"
    if [[ $COMP_CWORD -eq 1 ]]; then
        COMPREPLY=( $(compgen -W "{top}" -- "$cur") )
        return 0
    fi
    cmd="${{COMP_WORDS[1]}}"
    case "$cmd" in
{case_block}
    esac
}}
complete -F _agy_at_home_completions agy-at-home
"""


def _zsh_completion(commands: list[str]) -> str:
    top_items = " ".join(f"'{c}'" for c in commands)
    cases = []
    for cmd in commands:
        subs = list(_COMPLETION_SUBCOMMANDS.get(cmd, ()))
        if cmd == "help":
            subs = [c for c in commands if c != "help"]
        if subs:
            sub_str = " ".join(f"'{s}'" for s in subs)
            cases.append(f"            {cmd}) compadd -- {sub_str} ;;")
    case_block = "\n".join(cases)
    return f"""#compdef agy-at-home
_agy_at_home() {{
    local -a commands
    commands=({top_items})
    if (( CURRENT == 2 )); then
        compadd -- $commands
        return
    fi
    case "$words[2]" in
{case_block}
    esac
}}
compdef _agy_at_home agy-at-home
"""


def _fish_completion(commands: list[str]) -> str:
    lines = ["# fish completion for agy-at-home"]
    for cmd in commands:
        lines.append(f"complete -c agy-at-home -n '__fish_use_subcommand' -a '{cmd}'")
    for cmd in commands:
        subs = list(_COMPLETION_SUBCOMMANDS.get(cmd, ()))
        if cmd == "help":
            subs = [c for c in commands if c != "help"]
        for s in subs:
            if s.startswith("--"):
                lines.append(f"complete -c agy-at-home -n '__fish_seen_subcommand_from {cmd}' -l '{s[2:]}'")
            elif s.startswith("-") and len(s) == 2:
                lines.append(f"complete -c agy-at-home -n '__fish_seen_subcommand_from {cmd}' -s '{s[1:]}'")
            else:
                lines.append(f"complete -c agy-at-home -n '__fish_seen_subcommand_from {cmd}' -a '{s}'")
    return "\n".join(lines) + "\n"


def cmd_completion(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in ("bash", "zsh", "fish"):
        print("usage: agy-at-home completion bash|zsh|fish", file=sys.stderr)
        return 2
    shell = argv[0]
    commands = list(_COMPLETION_SUBCOMMANDS.keys())
    if shell == "bash":
        sys.stdout.write(_bash_completion(commands))
    elif shell == "zsh":
        sys.stdout.write(_zsh_completion(commands))
    else:
        sys.stdout.write(_fish_completion(commands))
    return 0


# ---------------------------------------------------------------- version


def cmd_version(argv: list[str]) -> int:
    if not argv:
        print(f"agy-at-home {VERSION}")
        return 0
    if argv == ["--check"]:
        try:
            from agy_at_home import update
        except ImportError:
            print("agy-at-home version --check: update module is not available", file=sys.stderr)
            return 1
        return int(update.main(["--check"]))
    print("usage: agy-at-home version [--check]", file=sys.stderr)
    return 2
