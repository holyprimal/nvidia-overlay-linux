#!/usr/bin/env bash
# NVIDIA App Overlay for Linux — installer / uninstaller
#   ./install.sh              install + enable systemd user autostart + niri keybinds
#   ./install.sh --uninstall  remove the app, service, desktop entry and keybinds
#   ./install.sh --purge      uninstall and also delete config/cache
set -euo pipefail

SRC="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
APP_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/nvidia-app"
BIN_DIR="$HOME/.local/bin"
LAUNCHER="$BIN_DIR/nvidia-app"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}"
APPS_DIR="$DATA_DIR/applications"
ICON_DIR="$DATA_DIR/icons/hicolor/scalable/apps"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
UNIT="$UNIT_DIR/nvidia-app.service"
NIRI_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/niri"
KEYBINDS="$NIRI_DIR/config/keybinds.kdl"
AUTOSTART="$NIRI_DIR/config/autostart.kdl"
BACKUP_DIR="$NIRI_DIR/backup-nvidia-app"
FLATPAK_ID="com.dec05eba.gpu_screen_recorder"

say()  { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mwarning:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31merror:\033[0m %s\n' "$*" >&2; exit 1; }

has_systemd() {
    command -v systemctl >/dev/null 2>&1 || return 1
    systemctl --user show-environment >/dev/null 2>&1
}

deps_check() {
    command -v python3 >/dev/null 2>&1 || die "python3 is required"
    if ! python3 - <<'PY' 2>/dev/null
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gtk4LayerShell", "1.0")
from gi.repository import Gtk, Gtk4LayerShell
PY
    then
        warn "PyGObject with GTK4 + Gtk4LayerShell not found (Arch: python-gobject gtk4 gtk4-layer-shell)"
    fi
    [ -f /usr/lib/libgtk4-layer-shell.so ] || warn "libgtk4-layer-shell.so not found in /usr/lib"
    if command -v flatpak >/dev/null 2>&1; then
        flatpak info "$FLATPAK_ID" >/dev/null 2>&1 || warn "Flatpak $FLATPAK_ID is not installed — run: flatpak install flathub $FLATPAK_ID"
    else
        warn "flatpak not found — GPU Screen Recorder Flatpak is required"
    fi
    command -v wpctl >/dev/null 2>&1 || warn "wpctl (wireplumber) not found — audio sliders will be display-only"
    command -v ffmpeg >/dev/null 2>&1 || warn "ffmpeg not found — gallery thumbnails for videos will not be generated"
    command -v grim >/dev/null 2>&1 || warn "grim not found — screenshot fallback unavailable (niri screenshot is used first)"
}

_daemon_pids() {
    pgrep -f 'python3? .*nvidia-app/main\.py daemon' 2>/dev/null || true
}

stop_daemon() {
    if has_systemd && systemctl --user list-unit-files nvidia-app.service >/dev/null 2>&1; then
        systemctl --user stop nvidia-app.service >/dev/null 2>&1 || true
    fi
    if [ -x "$LAUNCHER" ]; then
        timeout 8 "$LAUNCHER" quit >/dev/null 2>&1 || true
    fi
    local pids
    pids="$(_daemon_pids)"
    if [ -n "$pids" ]; then
        kill $pids 2>/dev/null || true
        for _ in $(seq 1 24); do
            sleep 0.25
            pids="$(_daemon_pids)"
            [ -z "$pids" ] && break
        done
        [ -n "$pids" ] && kill -9 $pids 2>/dev/null || true
    fi
    sleep 0.4
}

install_launcher() {
    cat > "$LAUNCHER" <<'LAUNCH'
#!/bin/sh
# NVIDIA Overlay launcher (installed by install.sh).
# Preload gtk4-layer-shell before libwayland-client (required by gtk4-layer-shell).
case ":${LD_PRELOAD:-}:" in
    *:/usr/lib/libgtk4-layer-shell.so:*) ;;
    *) export LD_PRELOAD="${LD_PRELOAD:+$LD_PRELOAD:}/usr/lib/libgtk4-layer-shell.so" ;;
esac
if [ "${1:-}" = "daemon" ]; then
    : "${XDG_RUNTIME_DIR:=/run/user/$(id -u)}"; export XDG_RUNTIME_DIR
    if [ -z "${WAYLAND_DISPLAY:-}" ]; then
        i=0
        while [ "$i" -lt 60 ]; do
            for s in "$XDG_RUNTIME_DIR"/wayland-*; do
                case "$s" in *.lock) continue ;; esac
                if [ -S "$s" ]; then
                    WAYLAND_DISPLAY="$(basename "$s")"
                    export WAYLAND_DISPLAY
                    break 2
                fi
            done
            i=$((i + 1))
            sleep 0.5
        done
    fi
    export GDK_BACKEND="${GDK_BACKEND:-wayland}"
fi
exec python3 "$HOME/.local/share/nvidia-app/main.py" "$@"
LAUNCH
    chmod +x "$LAUNCHER"
}

install_files() {
    say "Installing files to $APP_DIR"
    rm -rf "$APP_DIR"
    mkdir -p "$APP_DIR" "$BIN_DIR" "$APPS_DIR" "$ICON_DIR"
    cp "$SRC/main.py" "$APP_DIR/main.py"
    [ -f "$SRC/README.md" ] && cp "$SRC/README.md" "$APP_DIR/README.md"
    cp -r "$SRC/nvidia_app" "$APP_DIR/nvidia_app"
    cp -r "$SRC/assets" "$APP_DIR/assets"
    find "$APP_DIR" -name '__pycache__' -type d -prune -exec rm -rf {} +
    chmod +x "$APP_DIR/main.py"
    install_launcher

    cp "$SRC/assets/nvidia-app.svg" "$ICON_DIR/nvidia-app.svg"
    cat > "$APPS_DIR/nvidia-app.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=NVIDIA App
GenericName=Screen Recorder Overlay
Comment=Record, instant replay and screenshots with an NVIDIA-style left-side overlay (Alt+Z)
Exec=$LAUNCHER overlay
Icon=$ICON_DIR/nvidia-app.svg
Terminal=false
Categories=AudioVideo;Recorder;Utility;
Keywords=nvidia;shadowplay;replay;record;screenshot;gpu-screen-recorder;capture;overlay;
StartupNotify=false
DESKTOP
    chmod 644 "$APPS_DIR/nvidia-app.desktop"
    command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
    command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -q -t "$DATA_DIR/icons/hicolor" >/dev/null 2>&1 || true
}

install_service() {
    if ! has_systemd; then
        warn "systemd user session is not available"
        return 1
    fi
    say "Installing systemd user service (autostart at login)"
    mkdir -p "$UNIT_DIR"
    cat > "$UNIT" <<'UNITEOF'
[Unit]
Description=NVIDIA Overlay daemon (Alt+Z) — gpu-screen-recorder
Documentation=file://%h/.local/share/nvidia-app/README.md
After=niri.service graphical-session.target
PartOf=graphical-session.target

[Service]
Type=simple
ExecStart=%h/.local/bin/nvidia-app daemon
Restart=on-failure
RestartSec=2

[Install]
WantedBy=graphical-session.target
UNITEOF
    systemctl --user daemon-reload
    systemctl --user enable nvidia-app.service >/dev/null
    systemctl --user restart nvidia-app.service
    for _ in $(seq 1 60); do
        if "$LAUNCHER" status >/dev/null 2>&1; then
            return 0
        fi
        sleep 0.25
    done
    warn "service started but the daemon did not answer yet (check: journalctl --user -u nvidia-app.service)"
    return 0
}

NIRI_HELPER="$SRC/.niri_install_helper.py"
niri_config_edit() {
    # $1 = install|uninstall ; $2 = use_systemd (1/0)
    python3 - "$KEYBINDS" "$AUTOSTART" "$LAUNCHER" "$1" "$2" "$APP_DIR" \
        "${XDG_CONFIG_HOME:-$HOME/.config}/nvidia-app/config.json" <<'PY'
import json, os, re, sys
keybinds, autostart, launcher, mode, use_systemd, app_dir, cfg_path = sys.argv[1:8]
use_systemd = use_systemd == "1"

sys.path.insert(0, app_dir)
from nvidia_app import shortcuts

if os.path.exists(keybinds):
    text = open(keybinds).read()
    if mode == "install":
        overrides = {}
        try:
            raw = json.load(open(cfg_path))
            if isinstance(raw, dict):
                overrides = raw.get("keybinds") or {}
        except Exception:
            pass
        text = shortcuts.render_config(text, shortcuts.resolve(overrides), launcher)
    else:
        text = shortcuts.render_config(text, None)
    open(keybinds, "w").write(text)

if os.path.exists(autostart):
    lines = open(autostart).read().splitlines()
    out = []
    for ln in lines:
        if "// NVIDIA App overlay" in ln:
            continue
        if "nvidia-app" in ln and ("daemon" in ln or "spawn-at-startup" in ln):
            if mode == "install" or mode == "uninstall":
                continue
        out.append(ln)
    if mode == "install" and not use_systemd:
        out += ["", "// NVIDIA App overlay (Alt+Z) — fallback autostart (no systemd user session)",
                f'spawn-at-startup "{launcher}" "daemon"']
    text = "\n".join(out).rstrip() + "\n"
    # collapse 3+ blank lines
    text = re.sub(r"\n{3,}", "\n\n", text)
    open(autostart, "w").write(text)
PY
}

configure_niri() {
    local use_systemd="$1"
    if ! command -v niri >/dev/null 2>&1; then
        warn "niri not found — skipping keybinding setup"
        return 0
    fi
    [ -f "$KEYBINDS" ] || { warn "no niri keybinds file at $KEYBINDS — skipping keybinding setup"; return 0; }
    mkdir -p "$BACKUP_DIR"
    [ -f "$BACKUP_DIR/keybinds.kdl.bak" ] || cp "$KEYBINDS" "$BACKUP_DIR/keybinds.kdl.bak"
    [ -f "$AUTOSTART" ] && { [ -f "$BACKUP_DIR/autostart.kdl.bak" ] || cp "$AUTOSTART" "$BACKUP_DIR/autostart.kdl.bak"; }
    niri_config_edit install "$use_systemd"
    if niri validate >/dev/null 2>&1; then
        say "niri keybindings installed (view or change them in Settings → Shortcuts)"
        niri msg action load-config-file >/dev/null 2>&1 || true
    else
        warn "edited niri config failed validation — restoring backup"
        [ -f "$BACKUP_DIR/keybinds.kdl.bak" ] && cp "$BACKUP_DIR/keybinds.kdl.bak" "$KEYBINDS"
        [ -f "$BACKUP_DIR/autostart.kdl.bak" ] && [ -f "$AUTOSTART" ] && cp "$BACKUP_DIR/autostart.kdl.bak" "$AUTOSTART"
    fi
}

do_install() {
    say "NVIDIA Overlay installer — source: $SRC"
    deps_check
    stop_daemon
    install_files
    local use_systemd=0
    if install_service; then
        use_systemd=1
        say "systemd user service 'nvidia-app.service' enabled (autostart at login)"
    fi
    configure_niri "$use_systemd"
    say "Installed."
    if "$LAUNCHER" status >/dev/null 2>&1; then
        say "Daemon is running:"
        "$LAUNCHER" status | sed 's/^/    /'
    else
        warn "Daemon is not running yet — start it with: systemctl --user start nvidia-app.service"
    fi
    say "Press Alt+Z to open the overlay."
}

do_uninstall() {
    local purge="${1:-0}"
    say "Uninstalling NVIDIA Overlay"
    stop_daemon
    if has_systemd; then
        systemctl --user disable --now nvidia-app.service >/dev/null 2>&1 || true
        rm -f "$UNIT"
        systemctl --user daemon-reload >/dev/null 2>&1 || true
    fi
    rm -f "$UNIT" "$LAUNCHER" "$APPS_DIR/nvidia-app.desktop" "$ICON_DIR/nvidia-app.svg"
    if [ -f "$KEYBINDS" ]; then
        niri_config_edit uninstall 0
        niri validate >/dev/null 2>&1 && niri msg action load-config-file >/dev/null 2>&1 || true
    fi
    rm -rf "$APP_DIR"
    if [ "$purge" = "1" ]; then
        rm -rf "${XDG_CONFIG_HOME:-$HOME/.config}/nvidia-app" "${XDG_CACHE_HOME:-$HOME/.cache}/nvidia-app"
        say "Removed config and cache"
    fi
    say "Uninstalled (capture folder ~/Recordings and config are kept unless --purge)."
}

case "${1:-install}" in
    install|"") do_install ;;
    --uninstall|uninstall) do_uninstall 0 ;;
    --purge|purge) do_uninstall 1 ;;
    -h|--help|help)
        sed -n '2,6p' "$0" | sed 's/^# \{0,1\}//'
        ;;
    *) die "unknown option: $1 (use --help)" ;;
esac
