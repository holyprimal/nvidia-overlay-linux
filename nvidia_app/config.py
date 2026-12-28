"""Settings, paths and small helpers for NVIDIA App for Linux."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

from . import shortcuts as _shortcuts

APP_ID = "nvidia-app"
VERSION = "1.0.0"

_HOME = Path.home()


def _xdg(env: str, default: Path) -> Path:
    value = os.environ.get(env)
    return Path(value) if value else default


CONFIG_DIR = _xdg("XDG_CONFIG_HOME", _HOME / ".config") / APP_ID
CACHE_DIR = _xdg("XDG_CACHE_HOME", _HOME / ".cache") / APP_ID
RUNTIME_DIR = _xdg("XDG_RUNTIME_DIR", Path(f"/run/user/{os.getuid()}"))
CONFIG_PATH = CONFIG_DIR / "config.json"

# Daemon IPC socket (host side, niri-spawned CLI clients connect here).
DAEMON_SOCKET = RUNTIME_DIR / f"{APP_ID}.sock"
# Fallback if XDG_RUNTIME_DIR is missing / too long.
if len(str(DAEMON_SOCKET)) > 100:
    DAEMON_SOCKET = CACHE_DIR / "daemon.sock"

LOG_PATH = CACHE_DIR / "daemon.log"
GSR_LOG_PATH = CACHE_DIR / "gsr.log"
THUMB_DIR = CACHE_DIR / "thumbs"

# gpu-screen-recorder installed as a Flatpak. Its bundled FFmpeg works with the
# NVENC API exposed by the nvidia-580xx (Pascal) driver, unlike Arch's FFmpeg 9.
GSR_FLATPAK_ID = "com.dec05eba.gpu_screen_recorder"
GSR_FLATPAK_COMMAND = "gpu-screen-recorder"

DEFAULTS: dict = {
    "capture_dir": "~/Recordings",
    "fps": 60,
    "quality": "high",
    "codec": "auto",
    "audio_output": True,
    "audio_input": False,
    "replay_seconds": 120,
    "replay_storage": "ram",
    "replay_on_startup": True,
    "show_hud": True,
    "show_toasts": True,
    "cursor": True,
    "monitor": "screen",
    "stats_enabled": False,
    "stats_mode": 0,
    "audio_input_device": "",
    "notify_open_overlay": True,
    "notify_recording_saved": True,
    "notify_replay_saved": True,
    "notify_screenshot_saved": True,
    "notify_replay_toggle": True,
    "notify_recording_started": True,
    "stats_view": "basic",
    "stats_layout": "linear",
    "stats_position": "upper_right",
    "stats_bg_opacity": 0,
    "stats_x": 100,
    "stats_y": 0,
    "stats_font_size": "standard",
    "stats_font_color": "white",
    "stats_custom": "gpu,temp,clock,vram,power",
    "stats_logging": False,
    "hud_position": "bottom_right",
    "hud_show_record": True,
    "hud_show_replay": True,
    "hud_show_microphone": True,
    "keybinds": {},
}

# Settings that require restarting the gpu-screen-recorder replay buffer.
CAPTURE_KEYS = {
    "capture_dir",
    "fps",
    "quality",
    "codec",
    "audio_output",
    "audio_input",
    "audio_input_device",
    "replay_seconds",
    "replay_storage",
    "cursor",
    "monitor",
}

FPS_CHOICES = (30, 60, 120)
QUALITY_CHOICES = ("medium", "high", "very_high", "ultra")
CODEC_CHOICES = ("auto", "h264", "hevc")
STORAGE_CHOICES = ("ram", "disk")
REPLAY_SECONDS_CHOICES = (30, 60, 120, 300, 600)


def expand_dir(value: str) -> str:
    """Expand ~ and return an absolute, normalised directory path."""
    return str(Path(value).expanduser())


def normalize(raw: dict | None) -> dict:
    """Merge raw settings over defaults and coerce/validate every value."""
    s = copy.deepcopy(DEFAULTS)
    if isinstance(raw, dict):
        for key in DEFAULTS:
            if key in raw:
                s[key] = raw[key]

    s["capture_dir"] = expand_dir(str(s.get("capture_dir") or DEFAULTS["capture_dir"]))
    if not s["capture_dir"].startswith("/"):
        s["capture_dir"] = str(_HOME / s["capture_dir"])

    try:
        s["fps"] = int(s["fps"])
    except (TypeError, ValueError):
        s["fps"] = DEFAULTS["fps"]
    if s["fps"] not in FPS_CHOICES:
        s["fps"] = min(FPS_CHOICES, key=lambda v: abs(v - s["fps"]))

    if s.get("quality") not in QUALITY_CHOICES:
        s["quality"] = DEFAULTS["quality"]
    if s.get("codec") not in CODEC_CHOICES:
        s["codec"] = DEFAULTS["codec"]
    if s.get("replay_storage") not in STORAGE_CHOICES:
        s["replay_storage"] = DEFAULTS["replay_storage"]

    try:
        s["replay_seconds"] = int(s["replay_seconds"])
    except (TypeError, ValueError):
        s["replay_seconds"] = DEFAULTS["replay_seconds"]
    s["replay_seconds"] = max(2, min(86400, s["replay_seconds"]))

    for key in (
        "audio_output",
        "audio_input",
        "replay_on_startup",
        "show_hud",
        "show_toasts",
        "cursor",
        "stats_enabled",
        "notify_open_overlay",
        "notify_recording_saved",
        "notify_replay_saved",
        "notify_screenshot_saved",
        "notify_replay_toggle",
        "notify_recording_started",
        "stats_logging",
        "hud_show_record",
        "hud_show_replay",
        "hud_show_microphone",
    ):
        s[key] = bool(s.get(key))

    for key, allowed, default in (
        ("stats_view", ("basic", "advanced", "custom"), "basic"),
        ("stats_layout", ("linear", "stacked"), "linear"),
        ("stats_position", ("upper_right", "upper_left", "lower_right", "lower_left"), "upper_right"),
        ("stats_font_size", ("small", "standard", "large"), "standard"),
        ("stats_font_color", ("white", "green", "yellow", "cyan"), "white"),
        ("hud_position", ("bottom_right", "bottom_left", "top_right", "top_left"), "bottom_right"),
    ):
        if s.get(key) not in allowed:
            s[key] = default

    for key, default in (("stats_bg_opacity", 0), ("stats_x", 100), ("stats_y", 0)):
        try:
            s[key] = max(0, min(100, int(s.get(key, default))))
        except (TypeError, ValueError):
            s[key] = default

    s["audio_input_device"] = str(s.get("audio_input_device") or "")
    s["keybinds"] = _shortcuts.clean_overrides(s.get("keybinds"))
    valid_metrics = {"frame_rate", "gpu", "temp", "clock", "vram", "power", "cpu", "lat"}
    aliases = {"fps": "frame_rate", "frame_rate": "frame_rate", "util": "gpu", "gpu": "gpu",
               "temp": "temp", "clock_sm": "clock", "clock": "clock", "vram": "vram",
               "power": "power", "cpu": "cpu", "lat": "lat"}
    cleaned = []
    for tok in str(s.get("stats_custom") or "").split(","):
        mapped = aliases.get(tok.strip())
        if mapped in valid_metrics and mapped not in cleaned:
            cleaned.append(mapped)
    if not cleaned:
        cleaned = ["gpu", "temp", "clock", "vram", "power"]
    s["stats_custom"] = ",".join(cleaned)

    try:
        s["stats_mode"] = int(s["stats_mode"]) % 2
    except (TypeError, ValueError):
        s["stats_mode"] = 0

    monitor = str(s.get("monitor") or "screen")
    s["monitor"] = monitor
    return s


def load_config() -> dict:
    raw = None
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except FileNotFoundError:
        pass
    except (OSError, json.JSONDecodeError):
        raw = None
    return normalize(raw)


def save_config(settings: dict) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(normalize(settings), fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, CONFIG_PATH)


def ensure_dirs() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    THUMB_DIR.mkdir(parents=True, exist_ok=True)
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
