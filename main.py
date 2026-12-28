#!/usr/bin/env python3
"""NVIDIA App for Linux — command line entry point and daemon launcher.

Usage:
  nvidia-app toggle-overlay [page]     Alt+Z behaviour
  nvidia-app overlay [page]            show the overlay (home, record, replay,
                                       screenshot, gallery, performance, settings)
  nvidia-app open [page]               open the overlay (same as overlay)
  nvidia-app toggle-record             Alt+F9 behaviour
  nvidia-app save-replay [seconds]     Alt+F10 / F10 behaviour
  nvidia-app toggle-replay             Alt+Shift+F10 behaviour
  nvidia-app screenshot                Alt+F1 behaviour
  nvidia-app toggle-stats              Alt+R behaviour
  nvidia-app cycle-stats               Alt+Shift+R behaviour
  nvidia-app status [--json]           show daemon state
  nvidia-app configure <json|k=v...>   change settings
  nvidia-app daemon                    run the daemon in the foreground
"""
from __future__ import annotations

import ctypes
import ctypes.util
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

# gtk4-layer-shell must be loaded before libwayland-client (GTK loads it when
# Gtk is imported). Preload it globally here; the ~/.local/bin wrapper also
# exports LD_PRELOAD as a belt-and-suspenders.
def _preload_layer_shell() -> None:
    candidates = []
    found = ctypes.util.find_library("gtk4-layer-shell")
    if found:
        candidates.append(found)
    candidates += [
        "/usr/lib/libgtk4-layer-shell.so",
        "/usr/lib/libgtk4-layer-shell.so.0",
        "libgtk4-layer-shell.so.0",
        "libgtk4-layer-shell.so",
    ]
    for cand in candidates:
        try:
            ctypes.CDLL(cand, mode=ctypes.RTLD_GLOBAL)
            return
        except OSError:
            continue


_preload_layer_shell()

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from nvidia_app import config, shortcuts, utils  # noqa: E402

PAGES = ("home", "main", "record", "replay", "screenshot", "gallery", "performance", "statistics", "stats",
         "settings", "shortcuts", "hud", "notifications", "audio", "video_capture", "files")


class CliError(Exception):
    pass


# --------------------------------------------------------------------------- IPC client
def _try_connect(timeout: float):
    if not config.DAEMON_SOCKET.exists():
        return None
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(str(config.DAEMON_SOCKET))
        return s
    except OSError:
        try:
            s.close()
        except OSError:
            pass
        return None


def spawn_daemon() -> None:
    config.ensure_dirs()
    log = open(config.LOG_PATH, "ab", buffering=0)
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    try:
        subprocess.Popen(
            [sys.executable, str(HERE / "main.py"), "daemon"],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            close_fds=True,
            env=env,
            cwd=str(HERE),
        )
    finally:
        log.close()


def send(req: dict, timeout: float = 60.0, autostart: bool = True) -> dict:
    s = _try_connect(min(timeout, 10.0))
    if s is None and autostart:
        spawn_daemon()
        for _ in range(140):
            time.sleep(0.05)
            s = _try_connect(min(timeout, 10.0))
            if s is not None:
                break
    if s is None:
        raise CliError(
            "daemon is not running and could not be started — see "
            f"{config.LOG_PATH}"
        )
    try:
        s.settimeout(timeout)
        s.sendall((json.dumps(req) + "\n").encode("utf-8"))
        data = b""
        while b"\n" not in data:
            chunk = s.recv(65536)
            if not chunk:
                break
            data += chunk
    except socket.timeout as exc:
        raise CliError("timed out waiting for the daemon") from exc
    except OSError as exc:
        raise CliError(f"could not talk to the daemon: {exc}") from exc
    finally:
        try:
            s.close()
        except OSError:
            pass
    if not data.strip():
        raise CliError("empty reply from the daemon")
    try:
        reply = json.loads(data.split(b"\n", 1)[0].decode("utf-8", "replace"))
    except json.JSONDecodeError as exc:
        raise CliError("invalid reply from the daemon") from exc
    if not reply.get("ok"):
        raise CliError(str(reply.get("error") or "command failed"))
    return reply


def _need_page(value: str | None) -> str | None:
    if value is None:
        return None
    if value not in PAGES:
        raise CliError(f"unknown page '{value}' (choose from: {', '.join(PAGES)})")
    return value


# --------------------------------------------------------------------------- status
def print_status(state: dict, as_json: bool = False) -> None:
    if as_json:
        print(json.dumps(state, indent=2, sort_keys=True))
        return
    s = state["settings"]
    rec = state["recording"]
    print(f"NVIDIA App {state.get('version', config.VERSION)}")
    if rec:
        mode = "Instant Replay" if state.get("recording_mode") == "replay" else "standalone"
        extra = ", paused" if state.get("recording_paused") else ""
        print(
            f"Recording: yes — {utils.format_clock(state.get('recording_seconds', 0))} "
            f"({mode}{extra})"
        )
    else:
        print("Recording: no")
    if state.get("replay_running"):
        print(
            "Instant Replay: on — buffer "
            f"{utils.format_clock(min(state.get('replay_elapsed', 0), int(s['replay_seconds'])))}"
            f" of {utils.format_length(int(s['replay_seconds']))} "
            f"({s['replay_storage']})"
        )
    else:
        print("Instant Replay: off")
    print(f"Overlay: {'visible' if state.get('overlay_visible') else 'hidden'}")
    print(f"Capture folder: {s['capture_dir']}")
    print(
        f"Video: {s['fps']} FPS · {s['quality']} · codec {s['codec']} · "
        f"desktop audio {'on' if s.get('audio_output') else 'off'} · "
        f"mic {'on' if s.get('audio_input') else 'off'}"
    )
    g = state.get("gpu") or {}
    if g.get("available"):
        print(
            f"GPU: {g.get('name')} — {g.get('util')}% · "
            f"{g.get('mem_used')}/{g.get('mem_total')} MiB · {g.get('temp')} °C"
        )
    if state.get("last_error"):
        print(f"Last error: {state['last_error']}")


# --------------------------------------------------------------------------- CLI
HELP = """NVIDIA App for Linux — NVIDIA-style recording overlay for niri (Alt+Z)

Overlay
  toggle-overlay [page]     Toggle the left-side overlay (optional page)
  overlay [page]            Show the overlay
  open [page]               Same as overlay
  close-overlay             Hide the overlay
  status [--json]           Print daemon state
  quit                      Quit the background daemon
  daemon                    Run the daemon in the foreground
  setup                     Add/reload niri keybindings and enable the service

Pages for overlay/open:
  home, settings, shortcuts, hud, notifications, audio, video_capture,
  files, replay (Instant Replay), statistics, gallery

Capture
  toggle-record             Start / stop recording (Alt+F9)
  start-record | stop-record
  toggle-pause              Pause / resume (only when Instant Replay is off)
  toggle-replay             Turn Instant Replay on / off (Alt+Shift+F10)
  replay-on | replay-off
  save-replay [seconds]     Save a replay clip (Alt+F10 / F10)
  screenshot                Take a PNG screenshot (Alt+F1)
  toggle-stats              Toggle the statistics overlay (Alt+R)
  stats on|off              Set the statistics overlay
  cycle-stats               Cycle statistics view (Alt+Shift+R)
  toggle-logging            Start / stop statistics logging
  toggle-mic                Toggle the microphone (Ctrl+Alt+M)
  mic on|off                Set the microphone
  configure '<json>' | key=value ...   Change settings
  bind <action> <key|none>  Change a shortcut (actions: overlay, mic,
                            stats_toggle, stats_cycle, stats_log, record,
                            replay_toggle, replay_save, screenshot)
  reset-binds               Reset all shortcuts to defaults
  open-folder               Open the capture folder
  version | help
"""


def build_request(args: list[str]) -> tuple[dict | None, float]:
    """Return (request, timeout). request None means handled locally."""
    cmd = args[0]
    rest = args[1:]

    simple = {
        "toggle-overlay": "toggle-overlay",
        "overlay": "overlay",
        "open": "overlay",
        "close-overlay": "close-overlay",
        "close-window": "close-overlay",
        "toggle-record": "toggle-record",
        "start-record": "start-record",
        "stop-record": "stop-record",
        "toggle-pause": "toggle-pause",
        "toggle-replay": "toggle-replay",
        "replay-on": "replay-on",
        "replay-off": "replay-off",
        "screenshot": "screenshot",
        "toggle-stats": "toggle-stats",
        "cycle-stats": "cycle-stats",
        "toggle-logging": "toggle-logging",
        "toggle-mic": "toggle-mic",
        "open-folder": "open-folder",
    }
    if cmd in ("toggle-overlay", "overlay", "open"):
        req = {"cmd": simple[cmd]}
        page = _need_page(rest[0] if rest else None)
        if page:
            req["page"] = page
        return req, 15.0
    if cmd in simple:
        req = {"cmd": simple[cmd]}
        if cmd == "toggle-mic":
            return {"cmd": "toggle-mic"}, 90.0
        return req, 10.0 if cmd not in ("screenshot",) else 120.0

    if cmd == "status":
        return {"cmd": "status"}, 10.0
    if cmd == "quit":
        return {"cmd": "quit"}, 10.0
    if cmd == "version":
        return {"cmd": "version"}, 10.0

    if cmd == "save-replay":
        req: dict = {"cmd": "save-replay"}
        if rest:
            try:
                req["seconds"] = int(rest[0])
            except ValueError:
                raise CliError("seconds must be an integer")
        return req, 300.0

    if cmd == "bind":
        if len(rest) != 2:
            raise CliError("usage: nvidia-app bind <action> <key|none>")
        action, key = rest[0], rest[1]
        if key.lower() == "none":
            key = None
        return {"cmd": "set-keybind", "action": action, "key": key}, 25.0

    if cmd == "reset-binds":
        return {"cmd": "reset-keybinds"}, 25.0

    if cmd == "stats":
        if rest and rest[0] in ("on", "off"):
            return {"cmd": "set-stats", "active": rest[0] == "on"}, 60.0
        if not rest:
            return {"cmd": "toggle-stats"}, 60.0
        raise CliError("usage: nvidia-app stats [on|off]")

    if cmd == "mic":
        if rest and rest[0] in ("on", "off"):
            return {"cmd": "apply-settings", "settings": {"audio_input": rest[0] == "on"}}, 90.0
        if not rest:
            return {"cmd": "toggle-mic"}, 90.0
        raise CliError("usage: nvidia-app mic [on|off]")

    if cmd == "configure":
        if not rest:
            raise CliError("usage: nvidia-app configure '{\"fps\": 30}' or key=value ...")
        if len(rest) == 1 and rest[0].lstrip().startswith("{"):
            try:
                patch = json.loads(rest[0])
            except json.JSONDecodeError as exc:
                raise CliError(f"invalid JSON: {exc}")
            if not isinstance(patch, dict):
                raise CliError("configuration must be a JSON object")
        else:
            patch = {}
            for item in rest:
                if "=" not in item:
                    raise CliError(f"expected key=value, got '{item}'")
                key, value = item.split("=", 1)
                try:
                    parsed = json.loads(value)
                except json.JSONDecodeError:
                    parsed = value
                patch[key.strip()] = parsed
        return {"cmd": "apply-settings", "settings": patch}, 120.0

    raise CliError(f"unknown command '{cmd}' — try `nvidia-app help`")


def _setup_niri_keybinds() -> bool:
    path = shortcuts.keybinds_path()
    if not path.parent.exists():
        print(f"niri keybinds folder not found: {path.parent} — skipping hotkeys")
        return False
    settings = config.load_config()
    bindings = shortcuts.resolve(settings.get("keybinds") or {})
    try:
        shortcuts.apply_bindings(bindings)
    except Exception as exc:
        print(f"couldn't update niri keybindings ({path}): {exc}")
        return False
    print(f"niri keybindings written to {path}")
    return True


def _setup_service() -> bool:
    unit = None
    for name in ("nvidia-overlay-linux.service", "nvidia-app.service"):
        if (
            (Path("/usr/lib/systemd/user") / name).exists()
            or (Path("/etc/systemd/user") / name).exists()
            or (Path.home() / ".config/systemd/user" / name).exists()
        ):
            unit = name
            break
    if unit is None:
        print("systemd user service not found — run the daemon manually: "
              "nvidia-overlay-linux daemon")
        return False
    if not shutil.which("systemctl"):
        print(f"systemctl not found — enable {unit} manually")
        return False
    try:
        subprocess.run(["systemctl", "--user", "daemon-reload"],
                       capture_output=True, text=True, timeout=15)
        res = subprocess.run(["systemctl", "--user", "enable", "--now", unit],
                             capture_output=True, text=True, timeout=30)
        if res.returncode == 0:
            print(f"systemd user service enabled: {unit}")
            return True
        print((res.stderr or res.stdout).strip() or f"couldn't enable {unit}")
    except Exception as exc:
        print(f"couldn't enable {unit}: {exc}")
    return False


def run_setup() -> int:
    config.ensure_dirs()
    _setup_niri_keybinds()
    _setup_service()
    bind = shortcuts.resolve(config.load_config().get("keybinds") or {}).get("overlay") or "Alt+Z"
    print(f"Setup complete — press {bind} to open the overlay.")
    return 0


def run_cli(argv: list[str]) -> int:
    if not argv or argv[0] in ("help", "-h", "--help"):
        print(HELP)
        return 0
    if argv[0] == "setup":
        return run_setup()
    if argv[0] == "logs":
        print(f"daemon log: {config.LOG_PATH}")
        print(f"gsr log:    {config.GSR_LOG_PATH}")
        for label, path in (("daemon", config.LOG_PATH), ("gsr", config.GSR_LOG_PATH)):
            print(f"\n--- last {label} lines ---")
            try:
                lines = path.read_text(errors="replace").splitlines()
                print("\n".join(lines[-25:]))
            except OSError as exc:
                print(f"(no log: {exc})")
        return 0

    cmd = argv[0]
    try:
        req, timeout = build_request(argv)
        reply = send(req, timeout=timeout, autostart=cmd not in ("status", "quit"))
        data = reply.get("data")
        if cmd == "status":
            print_status(data, as_json="--json" in argv[1:])
        elif cmd == "version":
            print(reply.get("version"))
        elif cmd == "save-replay" and isinstance(data, dict):
            print(data.get("path", ""))
        elif cmd == "screenshot" and isinstance(data, dict):
            print(data.get("path", ""))
        elif cmd == "toggle-record" and isinstance(data, dict):
            if data.get("recording"):
                print("recording started")
            else:
                print(f"saved: {data.get('path', '')}")
        elif cmd == "start-record" and isinstance(data, dict):
            print("recording" if data.get("recording") else "")
        elif cmd == "stop-record" and isinstance(data, dict):
            print(f"saved: {data.get('path', '')}")
        elif cmd == "toggle-replay" and isinstance(data, dict):
            print("Instant Replay on" if data.get("replay_running") else "Instant Replay off")
        elif cmd == "toggle-mic":
            print("microphone toggled")
        elif cmd == "bind" and isinstance(data, dict):
            binds = (data.get("settings") or {}).get("keybinds") or {}
            print(f"shortcut updated ({argv[1] if len(argv) > 1 else ''})")
        elif cmd == "reset-binds":
            print("shortcuts reset to defaults")
        elif cmd == "configure" and isinstance(data, dict):
            print("settings saved" + (" — Instant Replay restarted" if data.get("restarted_replay") else ""))
            if data.get("note"):
                print(data["note"])
        return 0
    except CliError as exc:
        print(f"nvidia-app: {exc}", file=sys.stderr)
        return 1


# --------------------------------------------------------------------------- daemon mode
def run_daemon() -> int:
    # Single-instance guard: if another daemon already owns the lock, exit so
    # the CLI (or niri autostart) never ends up with two daemons.
    import fcntl

    config.ensure_dirs()
    lock_fh = open(config.CACHE_DIR / "daemon.lock", "w")
    try:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("nvidia-app daemon already running", flush=True)
        return 0

    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Gtk4LayerShell", "1.0")
    from gi.repository import GLib, Gtk
    try:
        from gi.repository import GLibUnix
    except ImportError:
        GLibUnix = None

    if not Gtk.init_check():
        print("nvidia-app: cannot open display (is WAYLAND_DISPLAY set?)", flush=True)
        return 1

    from nvidia_app.daemon import Daemon

    daemon = Daemon()
    loop = GLib.MainLoop()
    daemon.loop = loop
    daemon.start()

    def on_signal(*_args):
        daemon.request_quit()
        return False

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        if GLibUnix is not None:
            GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, sig, on_signal)
        else:
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, on_signal)

    print(f"nvidia-app daemon {config.VERSION} started (pid {os.getpid()})", flush=True)
    loop.run()
    print("nvidia-app daemon stopped", flush=True)
    return 0


def main() -> int:
    argv = sys.argv[1:]
    if argv and argv[0] == "daemon":
        try:
            return run_daemon()
        except Exception:
            import traceback

            traceback.print_exc()
            return 1
    return run_cli(argv)


if __name__ == "__main__":
    sys.exit(main())
