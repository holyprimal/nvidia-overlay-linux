"""Editable overlay shortcuts backed by the niri keybinds config block.

The app stores user overrides in ``config.json`` under ``keybinds`` (action id
-> key combo string, or ``None`` for unbound).  The daemon and the installer
render the managed ``// ── NVIDIA App overlay (Alt+Z) ──`` block in
``~/.config/niri/config/keybinds.kdl`` from those bindings and reload niri.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

# (action id, shortcut row title, default binding or None, CLI command)
ACTIONS = [
    ("overlay", "Open/close the in-game overlay", "Alt+Z", "toggle-overlay"),
    ("mic", "Toggle microphone on/off", "Ctrl+Alt+M", "toggle-mic"),
    ("stats_toggle", "Toggle statistics overlay on/off", "Alt+R", "toggle-stats"),
    ("stats_cycle", "Cycle through metrics shown", "Alt+Shift+R", "cycle-stats"),
    ("stats_log", "Start/stop logging", None, "toggle-logging"),
    ("record", "Toggle record on/off", "Alt+F9", "toggle-record"),
    ("replay_toggle", "Toggle Instant Replay on/off", "Alt+Shift+F10", "toggle-replay"),
    ("replay_save", "Save last {time} recorded", "Alt+F10", "save-replay"),
    ("screenshot", "Save a screenshot", "Alt+F1", "screenshot"),
]
ACTION_IDS = [a[0] for a in ACTIONS]
DEFAULTS = {a[0]: a[2] for a in ACTIONS}
COMMANDS = {a[0]: a[3] for a in ACTIONS}
TITLES = {a[0]: a[1] for a in ACTIONS}

START_MARK = "    // ── NVIDIA App overlay (Alt+Z) ────────────────────────────────"
END_MARK = "    // ── end NVIDIA App overlay ─────────────────────────────────────"

_BLOCK_RE = re.compile(
    r"\n?[ \t]*// ── NVIDIA App overlay \(Alt\+Z\) ─+.*?// ── end NVIDIA App overlay ─+[ \t]*\n?",
    re.S,
)
_LEGACY_RE = re.compile(
    r"\n?[ \t]*// ── NVIDIA App overlay \(Alt\+Z\) ─+\n(?:[ \t]+[^\n]*(?:nvidia-app|"
    r"toggle-|save-replay|screenshot|cycle-stats|photo_mode|game_filters)[^\n]*\n)+"
)


# --------------------------------------------------------------------------- bindings
def resolve(overrides) -> dict:
    """Return action id -> binding string (or ``None`` when unbound)."""
    res = dict(DEFAULTS)
    if isinstance(overrides, dict):
        for key, value in overrides.items():
            if key not in DEFAULTS:
                continue
            if value is None:
                res[key] = None
            elif isinstance(value, str):
                val = value.strip()
                res[key] = val or None
    return res


def clean_overrides(overrides) -> dict:
    """Sanitize the ``keybinds`` dict stored in config.json."""
    out: dict = {}
    if isinstance(overrides, dict):
        for key, value in overrides.items():
            if key not in DEFAULTS:
                continue
            if value is None:
                out[key] = None
            elif isinstance(value, str):
                val = value.strip()
                if not val or val.lower() in ("none", "null"):
                    out[key] = None
                else:
                    out[key] = val[:64]
    return out


def duplicate_action(bindings: dict, action: str, combo: str | None) -> str | None:
    """Return another action id already using ``combo`` (case-insensitive)."""
    if not combo:
        return None
    low = combo.lower()
    for other in ACTION_IDS:
        if other != action and (bindings.get(other) or "").lower() == low:
            return other
    return None


# --------------------------------------------------------------------------- niri block
def _config_base() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))


def keybinds_path() -> Path:
    return _config_base() / "niri" / "config" / "keybinds.kdl"


def launcher_path() -> Path:
    env = os.environ.get("NVIDIA_OVERLAY_LAUNCHER")
    if env:
        return Path(env)
    local = Path.home() / ".local" / "bin" / "nvidia-app"
    if local.exists():
        return local
    packaged = Path("/usr/bin/nvidia-overlay-linux")
    if packaged.exists():
        return packaged
    return local


def block_lines(bindings: dict, launcher: str | None = None) -> list[str]:
    launcher = launcher or str(launcher_path())
    lines = [START_MARK]
    for action in ACTION_IDS:
        combo = bindings.get(action)
        if not combo:
            continue
        cmd = COMMANDS[action]
        lines.append(f'    {combo} repeat=false {{ spawn "{launcher}" "{cmd}"; }}')
    # Keep F10 as a convenience alias for the default Ctrl-less save binding.
    used = {(bindings.get(a) or "").lower() for a in ACTION_IDS}
    if bindings.get("replay_save") == DEFAULTS["replay_save"] and "f10" not in used:
        lines.append(
            f'    F10 repeat=false {{ spawn "{launcher}" "{COMMANDS["replay_save"]}"; }}'
        )
    lines.append(END_MARK)
    return lines


def strip_block(text: str) -> str:
    text = _BLOCK_RE.sub("\n", text)
    text = _LEGACY_RE.sub("\n", text)
    return text


def render_config(text: str, bindings: dict | None, launcher: str | None = None) -> str:
    """Return keybinds.kdl content with our block replaced (bindings=None removes it)."""
    s = strip_block(text)
    if bindings is not None:
        idx = s.rstrip().rfind("}")
        block = "\n".join(block_lines(bindings, launcher))
        if idx == -1:
            s = s.rstrip() + "\n\nbinds {\n" + block + "\n}\n"
        else:
            s = s[:idx] + block + "\n" + s[idx:]
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.rstrip() + "\n"


def apply_bindings(bindings: dict | None, path: Path | None = None,
                   reload: bool = True) -> None:
    """Rewrite the niri keybinds block, validate it, and reload niri."""
    path = Path(path) if path is not None else keybinds_path()
    if not path.exists():
        raise RuntimeError(f"niri keybinds file not found: {path}")
    original = path.read_text(encoding="utf-8")
    new = render_config(original, bindings)

    # Validate against niri before touching the live file.  keybinds.kdl is a
    # standalone `binds { ... }` fragment, so `niri validate -c` works on it.
    tmp = path.with_name(path.name + ".nvidia-app.tmp")
    try:
        tmp.write_text(new, encoding="utf-8")
        res = subprocess.run(
            ["niri", "validate", "-c", str(tmp)],
            capture_output=True, text=True, timeout=15,
        )
        if res.returncode != 0:
            raise RuntimeError("niri rejected the shortcut (invalid or already used)")
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass

    if reload:
        try:
            subprocess.run(
                ["niri", "msg", "action", "load-config-file"],
                capture_output=True, text=True, timeout=10,
            )
        except Exception:
            pass


def overrides_from_config_file() -> dict:
    p = _config_base() / "nvidia-app" / "config.json"
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        return clean_overrides(raw.get("keybinds") or {}) if isinstance(raw, dict) else {}
    except Exception:
        return {}


# --------------------------------------------------------------------------- CLI (installer)
def _main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[1] not in ("apply", "remove"):
        print("usage: shortcuts.py apply|remove [keybinds.kdl]", file=sys.stderr)
        return 2
    path = Path(argv[2]) if len(argv) > 2 else keybinds_path()
    if not path.exists():
        print(f"keybinds file not found: {path}", file=sys.stderr)
        return 1
    text = path.read_text(encoding="utf-8")
    if argv[1] == "apply":
        bindings = resolve(overrides_from_config_file())
        out = render_config(text, bindings)
    else:
        out = render_config(text, None)
    path.write_text(out, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv))
