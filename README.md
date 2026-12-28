# NVIDIA App Overlay for Linux (niri)

A 1:1 recreation of the **NVIDIA App overlay** (Alt+Z) for niri/Wayland, backed by
`gpu-screen-recorder`. Pressing **Alt+Z** slides out the black overlay panel from the
left edge of the screen with the same layout as the Windows NVIDIA App:

- Header (`NVIDIA`, settings gear, close) on `#393939`, body `#181818`, 512 px panel
- Gallery row with 80×80 thumbnails, duration badges and left/right scrolling
- Rows: Record, Instant Replay, Screenshot, Microphone stepper, Statistics —
  including the recording timer + stop square and the Instant Replay save icon +
  "Save last N mins 0 secs" subtitle
- Sub-pages (same panel, back arrow + title header):
  - **Settings**: Shortcuts (click any shortcut then press a new key combination;
    Esc sets it to None; stored in `config.json` and written to the managed niri
    keybinds block + reloaded), Heads up display, Notifications, Audio, Video capture,
    Files and disk space
  - **Instant Replay**: enable/disable + Configure video capture
  - **Statistics**: show overlay switch, Configure heads up display, Statistics view
    (Basic / Advanced / Custom), Start/stop logging, log location, Reflex Analyzer
  - **Gallery**: two-column capture grid sorted by modification time (newest first),
  filters, delete, Open Folder
- **Notifications**: sharp-cornered black card with green accent bar, dark icon tile
  and centered text, flush to the right screen edge, sliding in/out
  (`Recording has started`, `Recording saved`,
  `Instant Replay is on/off`, `Instant Replay saved`, `Screenshot saved`,
  `Microphone is on/off`, errors with red accent)
- **Statistics overlay** (Alt+R): single line `FPS N/A | GPU 14 % | CPU 48 % | LAT N/A`
  at the top-right; Alt+Shift+R cycles Basic → Advanced → Custom; position, layout,
  opacity, font size/colour configurable in Heads up display
- **Status indicators** (HUD): small dark icon tiles bottom-right (record / replay / mic)
- **Animations**: the panel slides in/out from the left edge (ease-out opening, ease-in
  closing, 230 ms), pages slide between states, notifications slide in/out, HUD and
  statistics overlay fade in/out.

## Hotkeys (defaults set in niri, matching NVIDIA)

| Action | Keys |
| --- | --- |
| Show/hide overlay | `Alt+Z` |
| Start/stop recording | `Alt+F9` |
| Save Instant Replay | `Alt+F10` (and `F10`) |
| Toggle Instant Replay | `Alt+Shift+F10` |
| Save screenshot (PNG) | `Alt+F1` |
| Toggle statistics overlay | `Alt+R` |
| Cycle statistics view | `Alt+Shift+R` |
| Toggle microphone | `Ctrl+Alt+M` |

They live in the `// ── NVIDIA App overlay (Alt+Z)` block of
`~/.config/niri/config/keybinds.kdl` (generated from `keybinds` in
`~/.config/nvidia-app/config.json`), so they can be changed from Settings →
Shortcuts inside the overlay or with `nvidia-app bind` / `reset-binds`; the
installer preserves custom bindings. Original files are backed up in
`~/.config/niri/backup-nvidia-app/`. The daemon is started at login by the
systemd user service (and auto-spawned by the CLI if not running).

## Command line

```
nvidia-app toggle-overlay [page]   # Alt+Z
nvidia-app overlay [page]          # show overlay (page: home, settings, shortcuts, hud,
                                   # notifications, audio, video_capture, files, replay,
                                   # statistics, gallery)
nvidia-app open [page]             # alias for overlay
nvidia-app toggle-record | start-record | stop-record | toggle-pause
nvidia-app toggle-replay | replay-on | replay-off
nvidia-app save-replay [seconds]   # Alt+F10
nvidia-app screenshot              # Alt+F1
nvidia-app toggle-stats | stats on|off | cycle-stats
nvidia-app toggle-logging
nvidia-app toggle-mic | mic on|off
nvidia-app bind <action> <key|none> # change a shortcut (actions: overlay, mic,
                                   # stats_toggle, stats_cycle, stats_log, record,
                                   # replay_toggle, replay_save, screenshot)
nvidia-app reset-binds             # restore default shortcuts
nvidia-app configure '<json>' | key=value ...
nvidia-app status [--json]
nvidia-app open-folder
nvidia-app quit | daemon | version | help
```

## Installation

```sh
cd ~/nvidia-app
./install.sh              # install to ~/.local/share/nvidia-app, enable systemd user autostart,
                          # install niri keybinds and reload niri
./install.sh --uninstall  # remove app, service, desktop entry and keybinds (keeps config)
./install.sh --purge      # uninstall + delete ~/.config/nvidia-app and ~/.cache/nvidia-app
```

The installer:
- copies the app to `~/.local/share/nvidia-app`, creates `~/.local/bin/nvidia-app`,
  the desktop entry and icon;
- installs and enables `~/.config/systemd/user/nvidia-app.service`
  (`WantedBy=graphical-session.target`, `After=niri.service`), started at login;
  the launcher auto-detects `WAYLAND_DISPLAY` when run by systemd;
- idempotently adds the `NVIDIA App overlay` keybind block to
  `~/.config/niri/config/keybinds.kdl` (backups in `~/.config/niri/backup-nvidia-app/`),
  removes the old niri autostart line when systemd is used, validates and reloads niri.

Useful commands: `systemctl --user status nvidia-app.service`,
`systemctl --user restart nvidia-app.service`,
`journalctl --user -u nvidia-app.service -f`.

### Arch Linux (AUR package)

Packaging for the AUR lives in `packaging/aur/` (`nvidia-overlay-linux-git`).
When installed from the package, run once as your user:
```sh
nvidia-overlay-linux setup   # writes niri keybindings + enables the user service
```
(and make sure the `com.dec05eba.gpu_screen_recorder` Flatpak is installed).
Uninstall the user-local install first if you previously used `install.sh`.

## Files (source tree)

```
~/nvidia-app/
  main.py                 CLI entry point + daemon launcher
  nvidia_app/
    config.py             settings + paths (~/.config/nvidia-app/config.json)
    daemon.py             IPC server, operations, logging, startup
    gsr.py                gpu-screen-recorder (Flatpak) process + IPC control
    gpu.py                nvidia-smi + /proc/stat polling (GPU, CPU)
    icons.py              Cairo-drawn NVIDIA-style icons
    ui_widgets.py         buttons, switch, slider, stepper, checkbox, thumbnails
    ui_overlay.py         the overlay panel and all pages
    ui_layer.py           HUD tiles, statistics overlay, toast notifications
    ui_app.py             window/surface orchestration
    style.css             theme
  assets/nvidia-app.svg   desktop icon
~/.local/bin/nvidia-app   launcher (preloads gtk4-layer-shell)
~/.local/share/applications/nvidia-app.desktop
```

## Backend notes

- Recording uses the **Flatpak** `com.dec05eba.gpu_screen_recorder` CLI
  (`flatpak run --command=gpu-screen-recorder …`): Arch's native build links
  FFmpeg 9.1 which requires NVENC API 13.1, while the `nvidia-580xx` driver for the
  Pascal GTX 1050 Ti exposes 13.0. The Flatpak bundles a compatible FFmpeg.
- Instant Replay runs as one persistent gpu-screen-recorder replay-buffer process
  (`-r <replay_seconds>`) with an IPC socket in `~/.cache/nvidia-app/`; recordings are
  toggled inside it with `-ro` (`start/stop-replay-recording`). The buffer uses
  `-restart-replay-on-save yes`, so each save writes at most the configured length
  and then clears the buffer — a second save only contains footage since the first.
  When Instant Replay is off, recordings use a standalone gpu-screen-recorder process.
- Screenshots use `niri msg action screenshot-screen --write-to-disk --path …` (with a
  `grim` fallback), hiding the overlay/HUD/toasts for a clean shot.
- Audio sliders use `wpctl` (`@DEFAULT_AUDIO_SINK@` / `@DEFAULT_AUDIO_SOURCE@`); the
  microphone source list comes from `gpu-screen-recorder --list-audio-devices`.
- Default capture folder is `~/Recordings`; settings are stored in
  `~/.config/nvidia-app/config.json`. Logs: `~/.cache/nvidia-app/{daemon,gsr}.log`.
- Default Instant Replay length is 2 minutes (RAM buffer) — change it in
  Settings → Video capture (up to 20 minutes) or Settings → Instant Replay.

## Known limitations / placeholders

- Highlights, Photo mode and Game filters were removed: they require NVIDIA
  driver/game-level hooks (ShadowPlay highlights, Ansel, Freestyle) that do not exist
  on Linux and cannot be provided by gpu-screen-recorder.
- Pause is only available while Instant Replay is off (gpu-screen-recorder limit).
- The statistics "Frame Rate" and "Average PC Latency" values are `N/A` (no FPS/latency
  source without compositor/game integration).
- Desktop capture toggle, Disk space limit and Audio tracks format are display-only,
  matching the NVIDIA layout; the rest of the controls are functional.

## Disclaimer

Unofficial community project, not affiliated with or endorsed by NVIDIA
Corporation. NVIDIA, the NVIDIA logo and NVIDIA App are trademarks of NVIDIA
Corporation; this overlay is an independent recreation built on
[gpu-screen-recorder](https://git.dec05eba.com/gpu-screen-recorder/).

## License

GPL-3.0-or-later — see [LICENSE](LICENSE).
