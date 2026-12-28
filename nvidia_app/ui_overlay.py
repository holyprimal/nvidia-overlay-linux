"""NVIDIA Overlay (Alt+Z) — left slide-out panel rebuilt 1:1 from the
NVIDIA App overlay reference (512px panel, header #393939, body #181818,
72px rows, hover #626262, all settings sub-pages, toasts, stats, HUD)."""
from __future__ import annotations

import os
import re
import subprocess
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk4LayerShell", "1.0")

from gi.repository import Gdk, Gio, GLib, Gtk, Gtk4LayerShell as L  # noqa: E402

from . import config, shortcuts, utils  # noqa: E402
from .ui_widgets import (  # noqa: E402
    ActionButton,
    CheckMark,
    IconButton,
    NvSlider,
    NvSwitch,
    Segmented,
    Stepper,
    Thumb,
    ThumbTile,
    clear_box,
    empty_state,
    icon,
    label,
    spacer,
)

PANEL_WIDTH = 512
STATS_POSITIONS = [("upper_right", "Upper right"), ("upper_left", "Upper left"),
                   ("lower_right", "Lower right"), ("lower_left", "Lower left")]
HUD_POSITIONS = [("bottom_right", "Bottom right"), ("bottom_left", "Bottom left"),
                 ("top_right", "Top right"), ("top_left", "Top left")]
FONT_SIZES = [("small", "Small"), ("standard", "Standard"), ("large", "Large")]
FONT_COLORS = [("white", "White"), ("green", "Green"), ("yellow", "Yellow"), ("cyan", "Cyan")]
LAYOUTS = [("linear", "Linear"), ("stacked", "Stacked")]
STATS_VIEWS = [("basic", "Basic"), ("advanced", "Advanced"), ("custom", "Custom")]
QUALITIES = [("medium", "Medium"), ("high", "High"), ("very_high", "Very High"), ("ultra", "Ultra")]
FPS_OPTIONS = [(30, "30 FPS"), (60, "60 FPS"), (120, "120 FPS")]

PAGE_TITLES = {
    "settings": "Settings",
    "shortcuts": "Shortcuts",
    "hud": "Heads up display",
    "notifications": "Notifications",
    "audio": "Audio",
    "video_capture": "Video capture",
    "files": "Files and disk space",
    "replay": "Instant Replay",
    "statistics": "Statistics",
    "gallery": "Gallery",
}

STATS_METRICS = [
    ("frame_rate", "Frame Rate (FPS)"),
    ("gpu", "GPU Utilization (GPU UTIL)"),
    ("temp", "GPU Temperature (GPU TEMP)"),
    ("clock", "GPU Clock (GPU CLK)"),
    ("vram", "GPU Memory (GPU MEM)"),
    ("power", "GPU Power (GPU PWR)"),
    ("cpu", "CPU Utilization (CPU UTIL)"),
    ("lat", "Average PC Latency (PCL (av))"),
]
BASIC_METRICS = ["frame_rate", "gpu", "cpu", "lat"]
CUSTOM_DEFAULT = ["gpu", "temp", "clock", "vram", "power"]

_SHOW_RE = re.compile(r"(?:Volume:\s*([0-9.]+))")


def _secs_words(seconds: int) -> str:
    seconds = max(0, int(seconds))
    m, s = divmod(seconds, 60)
    if m >= 60:
        h, m = divmod(m, 60)
        return f"{h} hrs {m} mins {s} secs"
    return f"{m} mins {s} secs"


def _fmt_mmss(seconds: int) -> str:
    seconds = max(0, int(seconds))
    m, s = divmod(seconds, 60)
    return f"{m:02d}:{s:02d}"


def _wpctl_get(target: str, default: float) -> float:
    try:
        out = subprocess.run(["wpctl", "get-volume", target], capture_output=True, text=True,
                             timeout=2).stdout
        m = _SHOW_RE.search(out)
        if m:
            return max(0.0, min(1.0, float(m.group(1))))
    except Exception:
        pass
    return default


def _wpctl_set(target: str, value: float) -> None:
    try:
        subprocess.run(["wpctl", "set-volume", target, f"{max(0.0, min(1.0, value)):.2f}"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
    except Exception:
        pass


# =========================================================================== OverlayWindow
class OverlayWindow(Gtk.Window):
    SLIDE_MS = 230

    def __init__(self, ui, daemon):
        super().__init__()
        self.ui = ui
        self._offset = float(-PANEL_WIDTH)
        self._anim_gen = 0
        self._anim_val = float(-PANEL_WIDTH)
        self.add_css_class("nv-layer")
        self.set_decorated(False)
        self.set_title("NVIDIA Overlay")

        L.init_for_window(self)
        self._layer_ok = bool(L.is_supported())
        L.set_layer(self, L.Layer.OVERLAY)
        if self._layer_ok:
            # Anchored to top, bottom and left. The left layer-shell margin is
            # animated from -PANEL_WIDTH to 0, so the compositor slides the whole
            # surface (background, header, icons and content together) in/out.
            L.set_anchor(self, L.Edge.TOP, True)
            L.set_anchor(self, L.Edge.BOTTOM, True)
            L.set_anchor(self, L.Edge.LEFT, True)
        else:
            for edge in (L.Edge.TOP, L.Edge.BOTTOM, L.Edge.LEFT, L.Edge.RIGHT):
                L.set_anchor(self, edge, True)
        L.set_exclusive_zone(self, -1)
        L.set_keyboard_mode(self, L.KeyboardMode.ON_DEMAND)
        L.set_namespace(self, "nvidia-app-overlay")

        # Full monitor width so the transparent backdrop still catches outside clicks.
        width, height = 1920, 1080
        try:
            display = Gdk.Display.get_default()
            monitors = display.get_monitors()
            monitor = monitors.get_item(0)
            if monitor is not None:
                geo = monitor.get_geometry()
                width, height = int(geo.width), int(geo.height)
        except Exception:
            pass
        self.set_default_size(width, height)
        self.set_size_request(width, -1)
        self._set_offset(-PANEL_WIDTH)

        root = Gtk.Overlay()
        backdrop = Gtk.Box()
        backdrop.set_hexpand(True)
        backdrop.set_vexpand(True)
        click = Gtk.GestureClick()
        click.connect("released", lambda *_a: self.ui.hide_overlay())
        backdrop.add_controller(click)
        root.set_child(backdrop)

        self.panel = OverlayPanel(ui, daemon, self)
        self.panel.set_halign(Gtk.Align.START)
        self.panel.set_valign(Gtk.Align.FILL)
        self.panel.set_size_request(PANEL_WIDTH, -1)
        root.add_overlay(self.panel)
        self.set_child(root)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)

    def begin_key_capture(self):
        """Grab the keyboard while recording a new shortcut (layer-shell mode)."""
        if self._layer_ok:
            try:
                L.set_keyboard_mode(self, L.KeyboardMode.EXCLUSIVE)
            except Exception:
                pass
        try:
            self.present()
        except Exception:
            pass

    def end_key_capture(self):
        if self._layer_ok:
            try:
                L.set_keyboard_mode(self, L.KeyboardMode.ON_DEMAND)
            except Exception:
                pass

    def _set_offset(self, value: float):
        self._offset = value
        if self._layer_ok:
            L.set_margin(self, L.Edge.LEFT, int(round(value)))
        else:
            self.panel.set_margin_start(int(round(value)))

    def _on_key(self, _ctrl, keyval, _keycode, state):
        if self.panel.is_capturing_keys():
            return self.panel.handle_capture_key(keyval, state)
        if keyval == Gdk.KEY_Escape:
            if not self.panel.on_back():
                self.ui.hide_overlay()
            return True
        return False

    # ------------------------------------------------------------------ slide animation
    def _animate_to(self, target: float, on_done=None, duration: int | None = None):
        self._anim_gen += 1
        gen = self._anim_gen
        start = self._anim_val
        if abs(start - target) < 0.5:
            self._anim_val = target
            self._set_offset(target)
            if on_done is not None:
                on_done()
            return
        dur = float(duration or self.SLIDE_MS)
        t0 = GLib.get_monotonic_time() / 1000.0

        def step():
            if gen != self._anim_gen:
                return False
            t = min(1.0, (GLib.get_monotonic_time() / 1000.0 - t0) / dur)
            # ease-out when opening (towards 0), ease-in when closing (towards -PANEL_WIDTH)
            e = (1.0 - (1.0 - t) ** 3) if target > start else t ** 3
            val = start + (target - start) * e
            self._anim_val = val
            self._set_offset(val)
            if t >= 1.0:
                self._anim_val = target
                self._set_offset(target)
                if on_done is not None:
                    on_done()
                return False
            return True

        GLib.timeout_add(15, step)

    def show(self, page: str | None = None):
        self.panel.cancel_capture()
        self.panel.open_page(page)
        was_visible = self.get_visible()
        if not was_visible:
            self._anim_gen += 1  # cancel any running hide animation
            self._anim_val = float(-PANEL_WIDTH)
            self._set_offset(-PANEL_WIDTH)
            self.present()
        self._animate_to(0.0)

    def hide(self, immediate: bool = False):
        self.panel.cancel_capture()
        if immediate:
            self._anim_gen += 1
            self._anim_val = float(-PANEL_WIDTH)
            self._set_offset(-PANEL_WIDTH)
            self.set_visible(False)
            return
        if not self.get_visible():
            return

        def done():
            self.set_visible(False)

        self._animate_to(float(-PANEL_WIDTH), on_done=done)


# =========================================================================== rows & helpers
def _action_button(icon_name: str, on_click, size: int = 20, tooltip: str | None = None,
                   color: str | None = None) -> IconButton:
    return IconButton(icon_name, "ov-icon-btn", size=size, on_click=on_click,
                      tooltip=tooltip, color=color)


def _static_action(icon_name: str, size: int = 18) -> Gtk.Widget:
    btn = IconButton(icon_name, "ov-icon-btn", size=size)
    btn.set_can_target(False)
    btn.set_focusable(False)
    return btn


class OvRow(Gtk.Box):
    """Row from the overlay main menu (72px, or 44px compact without subtitle)."""

    def __init__(self, icon_name: str, title: str, subtitle: str = "", on_click=None,
                 compact: bool = False):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.add_css_class("ov-row")
        self._compact = compact
        self._on_click = on_click
        self.set_size_request(-1, 44 if compact else 72)
        if on_click is not None:
            click = Gtk.GestureClick()
            click.connect("released", lambda *_a: self._on_click())
            self.add_controller(click)

        self._icon = icon(icon_name, 24, color="#e4e4e4")
        self._icon.set_valign(Gtk.Align.START)
        self._icon.set_halign(Gtk.Align.START)
        self._icon.set_margin_start(16)
        self._icon.set_margin_top(10 if compact else 14)
        self._icon.set_size_request(24, -1)
        self.append(self._icon)

        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        texts.set_hexpand(True)
        texts.set_margin_start(16)
        if compact:
            texts.set_valign(Gtk.Align.CENTER)
        else:
            texts.set_valign(Gtk.Align.START)
            texts.set_margin_top(15)
        self._title = label(title, "ov-row-title")
        self._sub = label(subtitle, "ov-row-sub")
        self._sub.set_visible(bool(subtitle) and not compact)
        texts.append(self._title)
        texts.append(self._sub)
        self.append(texts)

        self.right = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.right.set_valign(Gtk.Align.START)
        self.right.set_margin_top(5 if compact else 9)
        self.right.set_margin_end(11)
        self.append(self.right)

    def add_action(self, widget):
        widget.set_valign(Gtk.Align.CENTER)
        self.right.append(widget)
        return widget

    def set_subtitle(self, text: str):
        if self._sub.get_text() != text:
            self._sub.set_text(text)
        self._sub.set_visible(bool(text) and not self._compact)

    def set_icon_active(self, active: bool):
        if hasattr(self._icon, "set_color"):
            self._icon.set_color("#73a700" if active else "#e8e8e8")


def _row_box(top: int = 0, bottom: int = 0, start: int = 16, end: int = 16,
             spacing: int = 10) -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=spacing)
    box.set_margin_start(start)
    box.set_margin_end(end)
    box.set_margin_top(top)
    box.set_margin_bottom(bottom)
    return box


def _copies_section(text: str, top: int = 12, bottom: int = 4) -> Gtk.Label:
    lbl = label(text, "ov-sec-label")
    lbl.set_margin_start(16)
    lbl.set_margin_end(16)
    lbl.set_margin_top(top)
    lbl.set_margin_bottom(bottom)
    return lbl


def _texts(title: str, desc: str | None = None, title_cls: str = "ov-label",
           desc_cls: str = "ov-desc") -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    box.set_hexpand(True)
    box.set_valign(Gtk.Align.CENTER)
    box.append(label(title, title_cls))
    if desc:
        box.append(label(desc, desc_cls, wrap=True))
    return box


def _info_row(text: str, top: int = 10, bottom: int = 4) -> Gtk.Box:
    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
    row.set_margin_start(16)
    row.set_margin_end(16)
    row.set_margin_top(top)
    row.set_margin_bottom(bottom)
    ic = icon("nv-info-symbolic", 26, color="#ababab")
    ic.set_valign(Gtk.Align.START)
    ic.set_margin_top(1)
    row.append(ic)
    lbl = label(text, "ov-info", wrap=True)
    lbl.set_margin_start(16)
    lbl.set_hexpand(True)
    row.append(lbl)
    return row


# =========================================================================== OverlayPanel
class OverlayPanel(Gtk.Box):
    def __init__(self, ui, daemon, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.ui = ui
        self.daemon = daemon
        self.window = window
        self.add_css_class("ov-panel")
        self.last_state: dict | None = None
        self._seen_capture_seq = None
        self._history: list[str] = []
        self._current = "main"
        self._gallery_filter = "all"
        self._notify_extra = {}
        self._list_sig = None
        self._metric_rows = {}
        self._capturing_action: str | None = None
        self._shortcut_pills: dict[str, Gtk.Label] = {}
        self._shortcut_btns: dict[str, Gtk.Button] = {}
        self._build_header()
        self._build_stack()
        self.show_page("main", push=False)

    # ------------------------------------------------------------------ header
    def _build_header(self):
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        header.add_css_class("ov-header")
        self.append(header)

        self.header_main_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.header_main_box.set_hexpand(True)
        self.header_main_box.set_valign(Gtk.Align.CENTER)
        brand = label("NVIDIA", "ov-brand")
        brand.set_margin_start(10)
        self.header_main_box.append(brand)
        header.append(self.header_main_box)

        self.header_sub_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.header_sub_box.set_hexpand(True)
        self.header_sub_box.set_valign(Gtk.Align.CENTER)
        self.back_btn = _action_button("nv-back-symbolic", self.go_back, size=23, tooltip="Back",
                                       color="#c9c9c9")
        self.header_sub_box.append(self.back_btn)
        self.header_title = label("Settings", "ov-title")
        self.header_title.set_margin_start(12)
        self.header_sub_box.append(self.header_title)
        self.header_sub_box.set_visible(False)
        header.append(self.header_sub_box)

        self.gear_btn = _action_button("nv-gear-symbolic", lambda: self.show_page("settings"),
                                       size=24, tooltip="Settings", color="#c4c4c4")
        self.gear_btn.set_margin_end(13)
        header.append(self.gear_btn)
        close_btn = _action_button("nv-close-symbolic", self.ui.hide_overlay, size=27,
                                   tooltip="Close (Alt+Z)", color="#c4c4c4")
        header.append(close_btn)

    # ------------------------------------------------------------------ stack
    def _build_stack(self):
        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        self.stack.set_transition_duration(220)
        self.stack.set_vexpand(True)
        self.append(self.stack)

        builder = {
            "main": self._build_main,
            "settings": self._build_settings,
            "shortcuts": self._build_shortcuts,
            "hud": self._build_hud,
            "notifications": self._build_notifications,
            "audio": self._build_audio,
            "video_capture": self._build_video_capture,
            "files": self._build_files,
            "replay": self._build_replay,
            "statistics": self._build_statistics,
            "gallery": self._build_gallery,
        }
        for name, fn in builder.items():
            self.stack.add_named(fn(), name)

    def _scroller(self):
        sc = Gtk.ScrolledWindow()
        sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sc.set_vexpand(True)
        sc.set_hexpand(True)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        sc.set_child(box)
        return sc, box

    # ================================================================== MAIN PAGE
    def _build_main(self) -> Gtk.Widget:
        sc, page = self._scroller()

        self.gallery_row = OvRow("nv-gallery-symbolic", "Gallery",
                                 on_click=lambda: self.show_page("gallery"), compact=True)
        self.gallery_row.set_margin_top(16)
        self.gallery_row.add_action(_action_button("nv-chevron-right-symbolic",
                                                   lambda: self.show_page("gallery"), size=15))
        page.append(self.gallery_row)

        # gallery strip
        self.strip_empty = label(
            "No captures yet — press Alt+F9 to record or Alt+F1 for a screenshot.",
            "ov-gallery-empty", wrap=True, max_chars=44,
        )
        self.strip_empty.set_margin_start(72)
        self.strip_empty.set_margin_end(16)
        self.strip_empty.set_margin_top(32)
        self.strip_empty.set_margin_bottom(26)
        page.append(self.strip_empty)

        strip_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        strip_row.set_margin_top(10)
        strip_row.set_margin_bottom(22)
        self.strip_left = _action_button("nv-chevron-left-symbolic", lambda: self._scroll_strip(-200),
                                         size=18, color="#c9c9c9")
        self.strip_left.set_size_request(34, 80)
        self.strip_left.set_margin_start(33)
        strip_row.append(self.strip_left)

        self.strip_scroller = Gtk.ScrolledWindow()
        self.strip_scroller.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.NEVER)
        self.strip_scroller.set_hexpand(True)
        self.strip_scroller.set_size_request(-1, 80)
        self.strip_inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        self.strip_inner.set_valign(Gtk.Align.CENTER)
        self.strip_inner.set_margin_start(5)
        wrap = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        wrap.append(self.strip_inner)
        self.strip_scroller.set_child(wrap)
        strip_row.append(self.strip_scroller)

        self.strip_right = _action_button("nv-chevron-right-symbolic", lambda: self._scroll_strip(200),
                                          size=18, color="#c9c9c9")
        self.strip_right.set_size_request(34, 80)
        self.strip_right.set_margin_end(35)
        strip_row.append(self.strip_right)
        self.strip_row = strip_row
        page.append(strip_row)

        page.append(self._sep(top=0, bottom=0))

        rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        rows.set_margin_top(17)
        page.append(rows)

        # Record
        self.rec_row = OvRow("nv-record-symbolic", "Record", "Alt+F9 - Start",
                             on_click=self.daemon.ui_toggle_record)
        self.rec_timer = label("00:00:00", "ov-row-timer")
        self.rec_timer.set_valign(Gtk.Align.CENTER)
        self.rec_timer.set_margin_end(4)
        self.rec_timer.set_visible(False)
        self.rec_row.add_action(self.rec_timer)
        self.rec_action = _action_button("nv-play-symbolic", self.daemon.ui_toggle_record, size=24,
                                         tooltip="Start / stop recording (Alt+F9)")
        self.rec_row.add_action(self.rec_action)
        rows.append(self.rec_row)

        # Instant Replay
        self.rp_row = OvRow("nv-replay-symbolic", "Instant Replay", "Alt+Shift+F10 - Toggle on/off",
                            on_click=lambda: self.show_page("replay"))
        self.rp_save_btn = _action_button("nv-save-symbolic", self.daemon.ui_save_replay, size=27,
                                          tooltip="Save instant replay (Alt+F10)")
        self.rp_save_btn.set_margin_end(5)
        self.rp_save_btn.set_visible(False)
        self.rp_row.add_action(self.rp_save_btn)
        self.rp_row.add_action(_action_button("nv-chevron-right-symbolic",
                                              lambda: self.show_page("replay"), size=15))
        rows.append(self.rp_row)

        # Screenshot
        self.shot_row = OvRow("nv-screenshot-symbolic", "Screenshot", "Alt+F1 - Save a screenshot",
                              on_click=self.daemon.ui_screenshot)
        self.shot_row.add_action(_action_button("nv-camera-symbolic", self.daemon.ui_screenshot,
                                                size=25, tooltip="Take screenshot (Alt+F1)"))
        rows.append(self.shot_row)

        rows.set_margin_bottom(15)
        page.append(self._sep())

        # Microphone row (711..783)
        self.mic_row = OvRow("nv-mic-symbolic", "Microphone", "Ctrl+Alt+M - Toggle on/off",
                             on_click=self.daemon.ui_toggle_mic)
        self.mic_row.set_margin_top(17)
        self.mic_row.set_margin_bottom(0)
        mic_group = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        mic_group.set_size_request(220, 34)
        mic_left = _action_button("nv-chevron-left-symbolic", self.daemon.ui_toggle_mic, size=17)
        self.mic_state = label("Off", "ov-mic-state", xalign=0.5)
        self.mic_state.set_hexpand(True)
        self.mic_state.set_halign(Gtk.Align.CENTER)
        mic_right = _action_button("nv-chevron-right-symbolic", self.daemon.ui_toggle_mic, size=17)
        mic_group.append(mic_left)
        mic_group.append(self.mic_state)
        mic_group.append(mic_right)
        self.mic_row.add_action(mic_group)
        page.append(self.mic_row)

        page.append(spacer(hexpand=False, vexpand=True))
        page.append(self._sep())

        # Statistics row (991..1063)
        self.st_row = OvRow("nv-stats-symbolic", "Statistics",
                            "Alt+R - Toggle statistics overlay on/off",
                            on_click=lambda: self.show_page("statistics"))
        self.st_row.set_margin_top(15)
        self.st_row.set_margin_bottom(16)
        self.st_row.add_action(_action_button("nv-chevron-right-symbolic",
                                              lambda: self.show_page("statistics"), size=15))
        page.append(self.st_row)
        return sc

    def _sep(self, top: int = 0, bottom: int = 0) -> Gtk.Widget:
        sep = Gtk.Box()
        sep.add_css_class("ov-sep")
        sep.set_margin_top(top)
        sep.set_margin_bottom(bottom)
        return sep

    def _toast(self, title: str, msg: str = ""):
        self.ui.show_toast(title, msg, kind="info", duration=4000)

    def _scroll_strip(self, delta: float):
        adj = self.strip_scroller.get_hadjustment()
        if adj is None:
            return
        target = max(0.0, min(adj.get_upper() - adj.get_page_size(), adj.get_value() + delta))
        adj.set_value(target)

    # ================================================================== SETTINGS (root)
    def _build_settings(self) -> Gtk.Widget:
        sc, page = self._scroller()
        page.set_margin_top(10)

        def nav(icon_name, title, target):
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
            row.add_css_class("ov-row")
            row.set_size_request(-1, 56)
            ic = icon(icon_name, 22, color="#d2d2d2")
            ic.set_valign(Gtk.Align.CENTER)
            ic.set_margin_start(17)
            ic.set_size_request(20, -1)
            row.append(ic)
            lbl = label(title, "ov-nav-label")
            lbl.set_margin_start(17)
            lbl.set_valign(Gtk.Align.CENTER)
            lbl.set_hexpand(True)
            row.append(lbl)
            arrow = icon("nv-chevron-right-symbolic", 18, color="#d0d0d0")
            arrow.set_valign(Gtk.Align.CENTER)
            arrow.set_margin_end(18)
            row.append(arrow)
            click = Gtk.GestureClick()
            click.connect("released", lambda *_a: self.show_page(target))
            row.add_controller(click)
            return row

        page.append(nav("nv-keyboard-symbolic", "Shortcuts", "shortcuts"))
        page.append(nav("nv-hud-symbolic", "Heads up display", "hud"))
        page.append(nav("nv-bell-symbolic", "Notifications", "notifications"))
        sep = self._sep()
        sep.set_margin_top(20)
        sep.set_margin_bottom(20)
        page.append(sep)
        page.append(nav("nv-audio-symbolic", "Audio", "audio"))
        page.append(nav("nv-video-capture-symbolic", "Video capture", "video_capture"))
        page.append(nav("nv-files-symbolic", "Files and disk space", "files"))
        return sc

    # ================================================================== SHORTCUTS
    def _build_shortcuts(self) -> Gtk.Widget:
        sc, page = self._scroller()
        page.set_margin_top(4)

        hint = label("Click a shortcut, then press the new key combination. Esc sets it to None.",
                     "ov-desc", wrap=True)
        hint.set_margin_start(16)
        hint.set_margin_end(16)
        hint.set_margin_top(8)
        hint.set_margin_bottom(2)
        page.append(hint)

        def section(title, first=False):
            lbl = label(title, "ov-sec-label")
            lbl.set_margin_start(16)
            lbl.set_margin_top(16 if first else 12)
            lbl.set_margin_bottom(11)
            page.append(lbl)

        def row(action):
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            box.set_size_request(-1, 55)
            box.set_margin_start(16)
            box.set_margin_end(16)
            lbl = label(shortcuts.TITLES[action], "ov-label")
            lbl.set_hexpand(True)
            lbl.set_valign(Gtk.Align.CENTER)
            box.append(lbl)
            btn = Gtk.Button()
            btn.add_css_class("ov-pill")
            btn.add_css_class("ov-pill-btn")
            btn.set_valign(Gtk.Align.CENTER)
            btn.set_size_request(119, 38)
            btn.set_can_focus(False)
            btn.set_tooltip_text("Click, then press the new key combination (Esc = None)")
            klbl = label("", "ov-pill-label")
            klbl.set_halign(Gtk.Align.FILL)
            klbl.set_valign(Gtk.Align.CENTER)
            klbl.set_xalign(0.0)
            klbl.set_margin_start(12)
            klbl.set_margin_end(8)
            btn.set_child(klbl)
            btn.connect("clicked", lambda _b, a=action: self._begin_capture(a))
            box.append(btn)
            page.append(box)
            self._shortcut_pills[action] = klbl
            self._shortcut_btns[action] = btn
            return lbl

        section("General", first=True)
        row("overlay")
        row("mic")

        section("Statistics monitor")
        row("stats_toggle")
        row("stats_cycle")
        row("stats_log")

        section("Record")
        row("record")
        row("replay_toggle")
        self._shortcut_save_row = row("replay_save")

        section("Capture")
        row("screenshot")

        sep = self._sep()
        sep.set_margin_top(19)
        page.append(sep)

        reset = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        reset.add_css_class("ov-row")
        reset.set_size_request(-1, 54)
        reset.set_margin_top(12)
        ric = icon("nv-reset-symbolic", 22, color="#d2d2d2")
        ric.set_valign(Gtk.Align.CENTER)
        ric.set_margin_start(18)
        reset.append(ric)
        rlbl = label("Reset to defaults", "ov-label")
        rlbl.set_margin_start(16)
        rlbl.set_valign(Gtk.Align.CENTER)
        reset.append(rlbl)
        click = Gtk.GestureClick()
        click.connect("released", lambda *_a: self._reset_shortcuts())
        reset.add_controller(click)
        page.append(reset)
        page.set_margin_bottom(4)
        return sc

    # ------------------------------------------------------------------ shortcut capture
    _IGNORE_KEY = object()

    def is_capturing_keys(self) -> bool:
        return self._capturing_action is not None

    def _refresh_shortcut_pills(self):
        overrides = {}
        if self.last_state is not None:
            overrides = (self.last_state.get("settings") or {}).get("keybinds") or {}
        binds = shortcuts.resolve(overrides)
        for action, lbl in self._shortcut_pills.items():
            if action == self._capturing_action:
                continue
            lbl.set_text(binds.get(action) or "None")

    def _reset_shortcuts(self):
        self.cancel_capture()
        self.daemon.ui_reset_keybinds()
        self._toast("Keyboard shortcuts", "Reset to defaults.")

    def _begin_capture(self, action: str):
        prev = self._capturing_action
        if prev == action:
            return
        if prev is not None:
            btn = self._shortcut_btns.get(prev)
            if btn is not None:
                btn.remove_css_class("capturing")
        self._capturing_action = action
        btn = self._shortcut_btns.get(action)
        if btn is not None:
            btn.add_css_class("capturing")
        lbl = self._shortcut_pills.get(action)
        if lbl is not None:
            lbl.set_text("Press keys")
        self.window.begin_key_capture()

    def cancel_capture(self):
        action = self._capturing_action
        if action is None:
            return
        self._capturing_action = None
        btn = self._shortcut_btns.get(action)
        if btn is not None:
            btn.remove_css_class("capturing")
        self._refresh_shortcut_pills()
        self.window.end_key_capture()

    @staticmethod
    def _combo_from_key(keyval, state):
        mod_keyvals = set()
        for nm in (
            "KEY_Shift_L", "KEY_Shift_R", "KEY_Control_L", "KEY_Control_R",
            "KEY_Alt_L", "KEY_Alt_R", "KEY_Meta_L", "KEY_Meta_R",
            "KEY_Super_L", "KEY_Super_R", "KEY_Hyper_L", "KEY_Hyper_R",
            "KEY_Caps_Lock", "KEY_Shift_Lock", "KEY_Num_Lock",
            "KEY_ISO_Level3_Shift", "KEY_ISO_Level5_Shift", "KEY_Mode_switch",
        ):
            kv = getattr(Gdk, nm, None)
            if kv is not None:
                mod_keyvals.add(kv)
        if keyval in mod_keyvals:
            return OverlayPanel._IGNORE_KEY
        if keyval == Gdk.KEY_Escape:
            return None
        name = Gdk.keyval_name(keyval)
        if not name:
            return OverlayPanel._IGNORE_KEY
        if len(name) == 1:
            name = name.upper()
        elif name[0].islower() and not name.startswith("XF86"):
            name = name[0].upper() + name[1:]
        st = int(state)
        mods = []
        if st & int(Gdk.ModifierType.CONTROL_MASK):
            mods.append("Ctrl")
        if st & int(Gdk.ModifierType.ALT_MASK):
            mods.append("Alt")
        if st & int(Gdk.ModifierType.SHIFT_MASK):
            mods.append("Shift")
        super_mask = int(getattr(Gdk.ModifierType, "SUPER_MASK", 0)) | int(getattr(Gdk.ModifierType, "META_MASK", 0))
        if st & super_mask:
            mods.append("Super")
        return "+".join(mods + [name])

    def handle_capture_key(self, keyval, state) -> bool:
        action = self._capturing_action
        if action is None:
            return False
        combo = self._combo_from_key(keyval, state)
        if combo is OverlayPanel._IGNORE_KEY:
            return True
        self._capturing_action = None
        btn = self._shortcut_btns.get(action)
        if btn is not None:
            btn.remove_css_class("capturing")
        self.window.end_key_capture()
        lbl = self._shortcut_pills.get(action)
        if lbl is not None:
            lbl.set_text(combo or "None")
        self.daemon.ui_set_keybind(action, combo)
        return True

    # ================================================================== HEADS UP DISPLAY
    def _build_hud(self) -> Gtk.Widget:
        sc, page = self._scroller()
        page.set_margin_top(18)

        def apply(patch):
            self.daemon.ui_apply_settings(patch)

        def slider_block(title, top):
            lbl = label(title, "ov-label")
            lbl.set_margin_start(16)
            lbl.set_margin_top(top)
            page.append(lbl)

        def stepper_row(title, options, setting, top, bottom, width=208):
            row = _row_box(top=top, bottom=bottom, end=21)
            lbl = label(title, "ov-label")
            lbl.set_hexpand(True)
            lbl.set_valign(Gtk.Align.CENTER)
            row.append(lbl)
            st = Stepper(options, on_change=lambda v: apply({setting: v}), width=width)
            row.append(st)
            page.append(row)
            return st

        lbl = label("Statistics", "ov-sec-label")
        lbl.set_margin_start(16)
        lbl.set_margin_top(12)
        lbl.set_margin_bottom(0)
        page.append(lbl)
        self.hud_stats_pos = stepper_row("Statistics overlay", STATS_POSITIONS, "stats_position",
                                         top=19, bottom=12)
        slider_block("Horizontal position", top=15)
        self.hud_x_slider = NvSlider(on_change=lambda v: apply({"stats_x": int(round(v * 100))}), text="100")
        for m, val in (("start", 16), ("end", 20), ("top", 6), ("bottom", 10)):
            getattr(self.hud_x_slider, f"set_margin_{m}")(val)
        page.append(self.hud_x_slider)
        slider_block("Vertical position", top=8)
        self.hud_y_slider = NvSlider(on_change=lambda v: apply({"stats_y": int(round(v * 100))}), text="0")
        for m, val in (("start", 16), ("end", 20), ("top", 6), ("bottom", 12)):
            getattr(self.hud_y_slider, f"set_margin_{m}")(val)
        page.append(self.hud_y_slider)
        self.hud_layout = stepper_row("Layout", LAYOUTS, "stats_layout", top=14, bottom=12)
        slider_block("Background opacity", top=14)
        self.hud_opacity = NvSlider(on_change=lambda v: apply({"stats_bg_opacity": int(round(v * 100))}),
                                    text="0")
        for m, val in (("start", 16), ("end", 20), ("top", 4), ("bottom", 10)):
            getattr(self.hud_opacity, f"set_margin_{m}")(val)
        page.append(self.hud_opacity)
        self.hud_font_size = stepper_row("Font Size", FONT_SIZES, "stats_font_size", top=16, bottom=12)
        self.hud_font_color = stepper_row("Font color", FONT_COLORS, "stats_font_color",
                                          top=6, bottom=16)

        sep = self._sep()
        sep.set_margin_top(8)
        page.append(sep)
        lbl = label("Status indicators", "ov-sec-label")
        lbl.set_margin_start(16)
        lbl.set_margin_top(26)
        lbl.set_margin_bottom(14)
        page.append(lbl)
        self.hud_pos_steppers = []
        for title in ("Record", "Instant Replay", "Microphone", "Statistics logging"):
            self.hud_pos_steppers.append(
                stepper_row(title, HUD_POSITIONS, "hud_position", top=9, bottom=9)
            )
        lbl = label("Preview", "ov-sec-label")
        lbl.set_margin_start(16)
        lbl.set_margin_top(27)
        lbl.set_margin_bottom(11)
        page.append(lbl)
        preview = Gtk.Overlay()
        preview.add_css_class("ov-preview")
        preview.set_size_request(-1, 96)
        preview.set_margin_start(16)
        preview.set_margin_end(16)
        preview.set_margin_bottom(12)
        tile = Gtk.CenterBox()
        tile.add_css_class("ov-preview-tile")
        tile.set_size_request(26, 26)
        tile.set_halign(Gtk.Align.END)
        tile.set_valign(Gtk.Align.START)
        tile.set_margin_top(8)
        tile.set_margin_end(8)
        ic = icon("nv-stats-symbolic", 18, color="#ffffff")
        ic.set_halign(Gtk.Align.CENTER)
        ic.set_valign(Gtk.Align.CENTER)
        tile.set_center_widget(ic)
        preview.add_overlay(tile)
        page.append(preview)
        return sc

    # ================================================================== NOTIFICATIONS
    def _build_notifications(self) -> Gtk.Widget:
        sc, page = self._scroller()
        page.set_margin_top(28)

        head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=13)
        head.set_margin_start(16)
        head.set_margin_end(20)
        r = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        lbl = label("Show notifications", "ov-label")
        lbl.set_hexpand(True)
        lbl.set_valign(Gtk.Align.CENTER)
        r.append(lbl)
        self.notify_master = NvSwitch(on_change=lambda v: self.daemon.ui_apply_settings({"show_toasts": v}))
        r.append(self.notify_master)
        head.append(r)
        head.append(label("Turn off to disable all notification at once", "ov-desc"))
        page.append(head)

        sep = self._sep()
        sep.set_margin_top(28)
        sep.set_margin_bottom(0)
        page.append(sep)

        self._notify_checks: dict[str, CheckMark] = {}

        def section(title, first=False):
            lbl = label(title, "ov-sec-label")
            lbl.set_margin_start(16)
            lbl.set_margin_top(34 if first else 15)
            lbl.set_margin_bottom(13)
            page.append(lbl)

        def check_row(title, key=None):
            row = _row_box(top=12, bottom=12, spacing=0)
            if key is not None:
                chk = CheckMark(True, on_change=lambda v, k=key: self.daemon.ui_apply_settings({k: v}))
                self._notify_checks[key] = chk
            else:
                chk = CheckMark(self._notify_extra.get(title, True),
                                on_change=lambda v, t=title: self._notify_extra.__setitem__(t, v))
            chk.set_valign(Gtk.Align.CENTER)
            row.append(chk)
            lbl = label(title, "ov-label")
            lbl.set_margin_start(17)
            lbl.set_valign(Gtk.Align.CENTER)
            lbl.set_hexpand(True)
            row.append(lbl)
            page.append(row)

        section("General", first=True)
        check_row("Open/close in-game overlay", "notify_open_overlay")
        section("Gallery")
        check_row("Recording saved", "notify_recording_saved")
        check_row("Instant Replay saved", "notify_replay_saved")
        check_row("Screenshot saved", "notify_screenshot_saved")
        section("Record and Instant Replay")
        check_row("Instant Replay is on/off", "notify_replay_toggle")
        check_row("Recording has started", "notify_recording_started")
        section("High dynamic range (HDR)")
        check_row("Turn off HDR to record a video")
        check_row("Turn off HDR to take a screenshot")
        page.set_margin_bottom(12)
        return sc

    # ================================================================== AUDIO
    def _build_audio(self) -> Gtk.Widget:
        sc, page = self._scroller()
        page.set_margin_top(24)

        page.append(_copies_section("System sounds", top=4, bottom=2))
        lbl = label("Volume", "ov-label")
        lbl.set_margin_start(16)
        lbl.set_margin_top(28)
        page.append(lbl)
        self.audio_out_slider = NvSlider(value=1.0, text="100 %",
                                         on_change=lambda v: self._set_audio_volume("sink", v))
        for m, val in (("start", 16), ("end", 20), ("top", 12), ("bottom", 0)):
            getattr(self.audio_out_slider, f"set_margin_{m}")(val)
        page.append(self.audio_out_slider)

        sep = self._sep()
        sep.set_margin_top(17)
        sep.set_margin_bottom(0)
        page.append(sep)

        page.append(_copies_section("Microphone", top=28, bottom=2))
        src_lbl = label("Source", "ov-label")
        src_lbl.set_margin_start(16)
        src_lbl.set_margin_top(27)
        src_lbl.set_margin_bottom(13)
        page.append(src_lbl)

        self.audio_source_btn = Gtk.Button()
        self.audio_source_btn.add_css_class("ov-dropdown")
        self.audio_source_btn.set_can_focus(False)
        srow = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        srow.set_margin_start(16)
        srow.set_margin_end(16)
        self.audio_source_label = label("Default input device", "ov-dropdown-label")
        self.audio_source_label.set_hexpand(True)
        self.audio_source_label.set_valign(Gtk.Align.CENTER)
        srow.append(self.audio_source_label)
        chev = icon("nv-chevron-down-symbolic", 16, color="#d8d8d8")
        chev.set_valign(Gtk.Align.CENTER)
        srow.append(chev)
        self.audio_source_btn.set_child(srow)
        self.audio_source_btn.connect("clicked", lambda *_: self._toggle_source_list())
        page.append(self.audio_source_btn)

        self.audio_source_revealer = Gtk.Revealer()
        self.audio_source_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.audio_source_revealer.set_transition_duration(120)
        self.audio_source_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.audio_source_revealer.set_child(self.audio_source_list)
        page.append(self.audio_source_revealer)

        lbl = label("Volume", "ov-label")
        lbl.set_margin_start(16)
        lbl.set_margin_top(27)
        page.append(lbl)
        self.audio_mic_slider = NvSlider(value=1.0, text="100 %",
                                         on_change=lambda v: self._set_audio_volume("source", v))
        for m, val in (("start", 16), ("end", 20), ("top", 12), ("bottom", 0)):
            getattr(self.audio_mic_slider, f"set_margin_{m}")(val)
        page.append(self.audio_mic_slider)

        boost = label("Boost", "ov-label")
        boost.set_margin_start(16)
        boost.set_margin_top(24)
        page.append(boost)
        self.audio_boost = NvSlider(value=0.0, text="0 %", on_change=lambda v: None)
        for m, val in (("start", 16), ("end", 20), ("top", 12), ("bottom", 0)):
            getattr(self.audio_boost, f"set_margin_{m}")(val)
        self.audio_boost.set_opacity(0.5)
        self.audio_boost.set_can_target(False)
        page.append(self.audio_boost)

        sep = self._sep()
        sep.set_margin_top(17)
        sep.set_margin_bottom(0)
        page.append(sep)

        self.audio_tracks_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.audio_tracks_box.append(_copies_section("Audio tracks", top=28, bottom=0))
        fbox = _row_box(top=30, bottom=0)
        ftexts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        ftexts.set_hexpand(True)
        ftexts.set_valign(Gtk.Align.CENTER)
        ftexts.append(label("Format", "ov-label"))
        ftexts.append(label("Create one audio track that combines system sounds and microphone audio",
                            "ov-desc", wrap=True))
        fbox.append(ftexts)
        fst = Stepper([("single", "Single track")], width=208)
        fst.set_can_target(False)
        fbox.append(fst)
        self.audio_tracks_box.append(fbox)
        page.append(self.audio_tracks_box)

        self.audio_info = _info_row(
            "Stop Instant Replay and recording to change these settings.",
            top=22, bottom=10)
        page.append(self.audio_info)
        page.set_margin_bottom(10)
        return sc

    def _set_audio_volume(self, kind: str, value: float):
        target = "@DEFAULT_AUDIO_SINK@" if kind == "sink" else "@DEFAULT_AUDIO_SOURCE@"
        _wpctl_set(target, value)

    def refresh_audio_volumes(self):
        sink = _wpctl_get("@DEFAULT_AUDIO_SINK@", 1.0)
        src = _wpctl_get("@DEFAULT_AUDIO_SOURCE@", 1.0)
        self.audio_out_slider.set_value(sink, f"{int(round(sink * 100))} %")
        self.audio_mic_slider.set_value(src, f"{int(round(src * 100))} %")
        self.audio_boost.set_value(0.0, "0 %")

    def _source_options(self):
        opts = [("", "Default input device")]
        for name, desc in getattr(self.daemon, "audio_inputs", []) or []:
            opts.append((name, desc))
        return opts

    def _toggle_source_list(self):
        show = not self.audio_source_revealer.get_reveal_child()
        if show:
            self._rebuild_source_list()
        self.audio_source_revealer.set_reveal_child(show)

    def _rebuild_source_list(self):
        clear_box(self.audio_source_list)
        current = self.daemon.settings.get("audio_input_device", "")
        for name, desc in self._source_options():
            btn = Gtk.Button()
            btn.add_css_class("ov-dropdown-item")
            btn.set_can_focus(False)
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
            row.set_margin_start(28)
            row.set_margin_end(16)
            lbl = label(desc, "ov-dropdown-label")
            if name == current:
                lbl.add_css_class("selected")
            lbl.set_valign(Gtk.Align.CENTER)
            row.append(lbl)
            btn.set_child(row)
            btn.connect("clicked", lambda _b, n=name: self._select_source(n))
            self.audio_source_list.append(btn)

    def _select_source(self, name: str):
        self.audio_source_revealer.set_reveal_child(False)
        self.daemon.ui_apply_settings({"audio_input_device": name})

    # ================================================================== VIDEO CAPTURE
    def _build_video_capture(self) -> Gtk.Widget:
        sc, page = self._scroller()
        page.set_margin_top(22)

        def apply(patch):
            self.daemon.ui_apply_settings(patch)

        self.vc_desktop_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        row = _row_box(top=6, bottom=0)
        row.set_valign(Gtk.Align.START)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        texts.set_hexpand(True)
        texts.append(label("Desktop capture", "ov-label"))
        texts.append(label("Turn off to stop capturing the entire desktop in video recordings and screenshots",
                           "ov-desc", wrap=True))
        row.append(texts)
        self.vc_desktop_sw = NvSwitch(active=True, on_change=self._desktop_capture_toggled)
        self.vc_desktop_sw.set_valign(Gtk.Align.START)
        row.append(self.vc_desktop_sw)
        self.vc_desktop_box.append(row)
        page.append(self.vc_desktop_box)

        self.vc_info_1 = _info_row("Stop recording to change this setting.",
                                   top=38, bottom=11)
        page.append(self.vc_info_1)

        sep = self._sep()
        sep.set_margin_top(36)
        sep.set_margin_bottom(0)
        page.append(sep)

        lbl = label("Instant Replay length", "ov-label")
        lbl.set_margin_start(16)
        lbl.set_margin_top(31)
        page.append(lbl)
        sub = label("Records up to 20 minutes", "ov-desc")
        sub.set_margin_start(16)
        sub.set_margin_top(2)
        page.append(sub)
        self.vc_ir_slider = NvSlider(value=300 / 1200.0, text="05:00", on_change=self._vc_ir_changed)
        for m, val in (("start", 16), ("end", 20), ("top", 8), ("bottom", 0)):
            getattr(self.vc_ir_slider, f"set_margin_{m}")(val)
        page.append(self.vc_ir_slider)

        sep = self._sep()
        sep.set_margin_top(16)
        sep.set_margin_bottom(0)
        page.append(sep)

        self.vc_output_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        out_lbl = label("Output format", "ov-label")
        out_lbl.set_margin_start(16)
        out_lbl.set_margin_top(30)
        self.vc_output_box.append(out_lbl)
        out_sub = label("Adjusts how Instant Replay and record create videos.", "ov-desc")
        out_sub.set_margin_start(16)
        out_sub.set_margin_top(2)
        self.vc_output_box.append(out_sub)

        def step_row(title, options, setting, top, bottom):
            r = _row_box(top=top, bottom=bottom)
            l = label(title, "ov-label")
            l.set_hexpand(True)
            l.set_valign(Gtk.Align.CENTER)
            r.append(l)
            st = Stepper(options, on_change=lambda v: apply({setting: v}), width=208)
            r.append(st)
            self.vc_output_box.append(r)
            return st

        self.vc_quality = step_row("Quality", QUALITIES, "quality", top=20, bottom=2)
        self.vc_resolution = step_row("Resolution", [("ingame", "In-game")], "monitor", top=16, bottom=6)
        self.vc_fps = step_row("Frame rate", FPS_OPTIONS, "fps", top=10, bottom=10)

        br = label("Bit rate (Mbps)", "ov-label")
        br.set_margin_start(16)
        br.set_margin_top(18)
        self.vc_output_box.append(br)
        self.vc_bitrate = NvSlider(value=90 / 200.0, text="90", on_change=lambda v: None)
        for m, val in (("start", 16), ("end", 20), ("top", 12), ("bottom", 0)):
            getattr(self.vc_bitrate, f"set_margin_{m}")(val)
        self.vc_bitrate.set_opacity(0.5)
        self.vc_bitrate.set_can_target(False)
        self.vc_output_box.append(self.vc_bitrate)
        page.append(self.vc_output_box)

        self.vc_info_2 = _info_row(
            "Stop recording to change Output Format settings",
            top=20, bottom=10)
        page.append(self.vc_info_2)
        page.set_margin_bottom(10)
        return sc

    def _desktop_capture_toggled(self, active: bool):
        if not active:
            self.vc_desktop_sw.set_silent(True)
            self._toast("Desktop capture",
                        "GPU Screen Recorder always captures the screen — desktop capture stays on.")

    def _vc_ir_changed(self, value: float):
        seconds = int(round(value * 1200 / 30.0)) * 30
        seconds = max(30, min(1200, seconds))
        self.vc_ir_slider.set_text(_fmt_mmss(seconds))
        self.daemon.ui_apply_settings({"replay_seconds": seconds})

    # ================================================================== FILES AND DISK SPACE
    def _build_files(self) -> Gtk.Widget:
        sc, page = self._scroller()
        page.set_margin_top(14)

        row = _row_box(top=6, bottom=0)
        row.set_valign(Gtk.Align.START)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        texts.set_hexpand(True)
        texts.append(label("Disk space limit", "ov-label"))
        texts.append(label("Limit storage consumed by Instant Replay, screenshot and record",
                           "ov-desc", wrap=True))
        row.append(texts)
        sw = NvSwitch(active=False)
        sw.set_can_target(False)
        sw.set_valign(Gtk.Align.START)
        row.append(sw)
        page.append(row)

        def loc_row(title, top):
            r = _row_box(top=top, bottom=0, end=12)
            tv = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            tv.set_hexpand(True)
            tv.append(label(title, "ov-label"))
            path = label("", "ov-desc")
            tv.append(path)
            r.append(tv)
            btn = _action_button("nv-folder-symbolic", lambda: None, size=24, color="#ececec")
            btn.set_valign(Gtk.Align.CENTER)
            r.append(btn)
            page.append(r)
            return path, btn

        self.files_temp_path, self.files_temp_btn = loc_row("Temporary files location", top=48)
        self.files_gallery_path, self.files_gallery_btn = loc_row("Gallery location", top=38)
        self.files_temp_btn.connect("clicked", lambda *_: self.ui.open_folder(str(config.CACHE_DIR)))
        self.files_gallery_btn.connect("clicked", lambda *_: self.daemon.ui_open_folder())

        page.append(spacer(hexpand=False, vexpand=True))

        self.files_note = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.files_note.add_css_class("ov-note-bar")
        self.files_note.set_size_request(-1, 40)
        self.files_note.set_margin_start(24)
        self.files_note.set_margin_end(24)
        self.files_note.set_margin_bottom(28)
        txt = label("Stop recording to change these settings",
                    "ov-note-text", xalign=0.5)
        txt.set_hexpand(True)
        txt.set_halign(Gtk.Align.CENTER)
        self.files_note.append(txt)
        page.append(self.files_note)
        return sc

    # ================================================================== INSTANT REPLAY PAGE
    def _build_replay(self) -> Gtk.Widget:
        sc, page = self._scroller()
        page.set_margin_top(25)

        row = _row_box(top=6, bottom=4)
        row.set_valign(Gtk.Align.START)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        texts.set_hexpand(True)
        texts.append(label("Instant Replay", "ov-label"))
        self.rp_page_desc = label("Turn on to continuously capture your gameplay", "ov-desc")
        texts.append(self.rp_page_desc)
        row.append(texts)
        self.rp_page_sw = NvSwitch(on_change=lambda active: self.daemon.ui_set_replay(active))
        self.rp_page_sw.set_valign(Gtk.Align.START)
        row.append(self.rp_page_sw)
        page.append(row)

        cfg = _row_box(top=28, bottom=6, end=12)
        cfg.set_valign(Gtk.Align.CENTER)
        ctexts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        ctexts.set_hexpand(True)
        ctexts.append(label("Configure video capture", "ov-label"))
        ctexts.append(label("Instant Replay length, output format", "ov-desc"))
        cfg.append(ctexts)
        gear = _action_button("nv-gear-symbolic", lambda: self.show_page("video_capture"), size=24,
                              color="#ededed")
        cfg.append(gear)
        page.append(cfg)
        page.append(spacer(hexpand=False, vexpand=True))
        return sc

    # ================================================================== STATISTICS PAGE
    def _build_statistics(self) -> Gtk.Widget:
        sc, page = self._scroller()
        page.set_margin_top(16)
        page.append(_copies_section("Statistics overlay", top=12, bottom=0))

        row = _row_box(top=21, bottom=12)
        row.set_valign(Gtk.Align.START)
        self.st_sw = NvSwitch(on_change=lambda active: self.daemon.ui_set_stats(active))
        row.append(_texts("Show statistics in heads up display", "Alt+R - Toggle on/off"))
        self.st_sw.set_valign(Gtk.Align.START)
        row.append(self.st_sw)
        page.append(row)

        sep = self._sep()
        sep.set_margin_top(31)
        sep.set_margin_bottom(0)
        page.append(sep)

        cfg_row = _row_box(top=24, bottom=6, end=12)
        cfg_row.set_size_request(-1, 34)
        cfg_row.set_valign(Gtk.Align.CENTER)
        lbl = label("Configure heads up display", "ov-label")
        lbl.set_hexpand(True)
        lbl.set_valign(Gtk.Align.CENTER)
        cfg_row.append(lbl)
        cfg_row.append(_action_button("nv-gear-symbolic", lambda: self.show_page("hud"), size=24,
                                      color="#ededed"))
        cl = Gtk.GestureClick()
        cl.connect("released", lambda *_a: self.show_page("hud"))
        cfg_row.add_controller(cl)
        page.append(cfg_row)

        sep = self._sep()
        sep.set_margin_top(13)
        sep.set_margin_bottom(0)
        page.append(sep)

        view_row = _row_box(top=24, bottom=0)
        view_row.set_valign(Gtk.Align.START)
        vtexts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        vtexts.set_hexpand(True)
        vtexts.append(label("Statistics view", "ov-label"))
        vtexts.append(label("Alt+Shift+R - Cycle through metrics", "ov-desc"))
        view_row.append(vtexts)
        self.st_view = Stepper(STATS_VIEWS, on_change=lambda v: self.daemon.ui_apply_settings({"stats_view": v}),
                               width=208)
        view_row.append(self.st_view)
        page.append(view_row)

        self.st_metrics_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.st_metrics_box.set_margin_top(28)
        page.append(self.st_metrics_box)
        self._metrics_signature = None

        sep = self._sep()
        sep.set_margin_top(16)
        sep.set_margin_bottom(0)
        page.append(sep)

        page.append(_copies_section("Statistics logging", top=34, bottom=4))
        log_row = _row_box(top=16, bottom=16, end=12)
        lbl = label("Start/stop logging", "ov-label")
        lbl.set_hexpand(True)
        lbl.set_valign(Gtk.Align.CENTER)
        log_row.append(lbl)
        self.st_log_btn = _action_button("nv-play-symbolic", self._toggle_logging, size=20,
                                         color="#ededed")
        log_row.append(self.st_log_btn)
        page.append(log_row)

        loc_row = _row_box(top=6, bottom=4, spacing=8, end=12)
        lv = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        lv.set_hexpand(True)
        lv.append(label("Log file location", "ov-label"))
        log_path = str(config.CACHE_DIR).replace(str(os.path.expanduser("~")), "~", 1)
        lv.append(label(log_path, "ov-desc"))
        loc_row.append(lv)
        folder_btn = _action_button("nv-folder-symbolic",
                                    lambda: self.ui.open_folder(str(config.CACHE_DIR)),
                                    size=24, color="#ececec")
        loc_row.append(folder_btn)
        page.append(loc_row)

        sep = self._sep()
        sep.set_margin_top(34)
        sep.set_margin_bottom(0)
        page.append(sep)

        page.append(_copies_section("Latency analysis", top=26, bottom=4))
        reflex = _row_box(top=23, bottom=10, end=12)
        rv = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        rv.set_hexpand(True)
        rv.append(label("Reflex Analyzer", "ov-label"))
        rv.append(label("Monitoring rectangle, flash indicator and latency samples", "ov-desc"))
        reflex.append(rv)
        reflex.append(_action_button("nv-chevron-right-symbolic", lambda: self._toast(
            "Reflex Analyzer",
            "NVIDIA Reflex latency analysis needs driver support and isn't available on Linux."),
            size=15, color="#d0d0d0"))
        page.append(reflex)
        page.set_margin_bottom(12)
        return sc

    def _toggle_logging(self):
        self.daemon.ui_apply_settings({"stats_logging": not bool(self.daemon.settings.get("stats_logging"))})

    # ================================================================== GALLERY PAGE
    def _build_gallery(self) -> Gtk.Widget:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        controls.set_margin_start(16)
        controls.set_margin_end(16)
        controls.set_margin_top(10)
        controls.set_margin_bottom(8)
        self.gal_filter = Segmented(
            [("all", "All"), ("video", "Videos"), ("image", "Screenshots")],
            on_select=self._set_gallery_filter,
            value="all",
        )
        controls.append(self.gal_filter)
        controls.append(spacer())
        controls.append(_action_button("view-refresh-symbolic", self.refresh_all, size=17))
        controls.append(ActionButton("Open Folder", "nv-folder-symbolic", "btn-ghost", "btn-sm",
                                     on_click=self.daemon.ui_open_folder, icon_size=15))
        page.append(controls)

        self.gal_scroller = Gtk.ScrolledWindow()
        self.gal_scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.gal_scroller.set_vexpand(True)
        self.gal_grid = Gtk.Grid()
        self.gal_grid.set_column_homogeneous(True)
        self.gal_grid.set_column_spacing(10)
        self.gal_grid.set_row_spacing(10)
        self.gal_grid.set_margin_start(16)
        self.gal_grid.set_margin_end(16)
        self.gal_grid.set_margin_top(4)
        self.gal_grid.set_margin_bottom(16)
        self.gal_grid.set_valign(Gtk.Align.START)
        self.gal_scroller.set_child(self.gal_grid)
        page.append(self.gal_scroller)
        return page

    def _set_gallery_filter(self, value: str):
        self._gallery_filter = value
        self._rebuild_gallery()

    # ------------------------------------------------------------------ navigation
    ALIASES = {"home": "main", "record": "main", "screenshot": "main",
               "performance": "statistics", "stats": "statistics"}

    def open_page(self, page: str | None = None):
        page = self.ALIASES.get(page, page)
        target = page if page in PAGE_TITLES or page == "main" else "main"
        self._history = []
        self._show(target)

    def show_main(self):
        self.show_page("main", push=True)

    def go_back(self):
        if self._history:
            prev = self._history.pop()
            self._show(prev, push=False)
        else:
            self._show("main", push=False)

    def on_back(self) -> bool:
        if self._current != "main":
            self.go_back()
            return True
        return False

    def show_page(self, name: str, push: bool = True):
        if name == self._current:
            return
        if push and self._current:
            self._history.append(self._current)
        self._show(name, push=False)

    def _show(self, name: str, push: bool = False):
        if self._capturing_action is not None:
            self.cancel_capture()
        name = self.ALIASES.get(name, name)
        if name not in PAGE_TITLES and name != "main":
            name = "main"
        self._current = name
        self.stack.set_visible_child_name(name)
        is_main = name == "main"
        self.header_main_box.set_visible(is_main)
        self.header_sub_box.set_visible(not is_main)
        self.gear_btn.set_visible(is_main)
        if not is_main:
            self.header_title.set_text(PAGE_TITLES.get(name, ""))
        if name == "gallery":
            self._rebuild_gallery()
        elif name == "audio":
            self.refresh_audio_volumes()
            self.audio_source_revealer.set_reveal_child(False)
        if self.last_state is not None:
            self._update_pages(self.last_state)

    # ------------------------------------------------------------------ data refresh
    def _items(self) -> list[dict]:
        try:
            return utils.list_captures(self.daemon.settings["capture_dir"])
        except Exception:
            return []

    def refresh_all(self):
        items = self._items()
        self._build_strip(items)
        if self._current == "gallery":
            self._rebuild_gallery(items)

    def _build_strip(self, items: list[dict]):
        clear_box(self.strip_inner)
        shown = items[:14]
        has = bool(shown)
        self.strip_empty.set_visible(not has)
        self.strip_row.set_visible(has)
        if not has:
            return
        for item in shown:
            tile = ThumbTile(80, 80, radius=0, kind=item["kind"], badge_align="start")
            self.ui.thumbs.request(item, tile.thumb)
            if item["kind"] == "video":
                self._add_duration_badge(tile, item)
            btn = Gtk.Button()
            btn.add_css_class("ov-thumb-btn")
            btn.set_can_focus(False)
            btn.set_child(tile)
            btn.set_tooltip_text(item["name"])
            btn.connect("clicked", lambda _b, p=item["path"]: self.daemon.ui_open_path(p))
            self.strip_inner.append(btn)

    def _add_duration_badge(self, tile: ThumbTile, item: dict):
        def worker():
            d = utils.probe_duration(item["path"])
            GLib.idle_add(self._apply_badge, tile, d)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_badge(self, tile: ThumbTile, duration):
        try:
            if duration and tile.badge is None and tile.get_parent() is not None:
                tile.set_badge(utils.format_clock(duration))
        except Exception:
            pass
        return False

    def _rebuild_gallery(self, items: list[dict] | None = None):
        if items is None:
            items = self._items()
        clear_box(self.gal_grid)
        if self._gallery_filter == "all":
            shown = items
        else:
            shown = [it for it in items if it["kind"] == self._gallery_filter]
        if not shown:
            empty = empty_state(
                "nv-gallery-symbolic",
                "Nothing here yet",
                "Captures you take with Alt+F9, Alt+F10 and Alt+F1 show up here.",
            )
            empty.set_margin_top(60)
            self.gal_grid.attach(empty, 0, 0, 2, 1)
            return
        for i, item in enumerate(shown):
            self.gal_grid.attach(self._build_gallery_card(item), i % 2, i // 2, 1, 1)

    def _build_gallery_card(self, item: dict) -> Gtk.Widget:
        overlay = Gtk.Overlay()
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        body.add_css_class("gallery-card")
        thumb = Thumb(224, 126, radius=0, kind=item["kind"])
        self.ui.thumbs.request(item, thumb)
        body.append(thumb)
        body.append(label(item["name"], "gallery-name", ellipsize=True, max_chars=28))
        body.append(label(f"{item['ext'].upper()} · {utils.human_size(item['size'])} · {utils.format_date(item['mtime'])}",
                          "gallery-meta", ellipsize=True, max_chars=32))
        click = Gtk.GestureClick()
        click.connect("released", lambda *_a, p=item["path"]: self.daemon.ui_open_path(p))
        body.add_controller(click)
        overlay.set_child(body)

        state = {"armed": False, "timer": 0, "path": item["path"]}
        del_btn = IconButton("user-trash-symbolic", "card-delete", size=13, tooltip="Delete")
        del_btn.set_halign(Gtk.Align.END)
        del_btn.set_valign(Gtk.Align.START)
        del_btn.set_margin_top(12)
        del_btn.set_margin_end(12)

        def disarm(card_state=state, button=del_btn):
            card_state["armed"] = False
            card_state["timer"] = 0
            button.remove_css_class("armed")
            button.set_icon("user-trash-symbolic")
            return False

        def on_delete(card_state=state, button=del_btn):
            if not card_state["armed"]:
                card_state["armed"] = True
                button.add_css_class("armed")
                button.set_icon("nv-check-symbolic")
                card_state["timer"] = GLib.timeout_add(2500, disarm, card_state, button)
            else:
                if card_state["timer"]:
                    GLib.source_remove(card_state["timer"])
                    card_state["timer"] = 0
                self.daemon.ui_delete_capture(card_state["path"])

        del_btn.connect("clicked", lambda *_a: on_delete())
        overlay.add_overlay(del_btn)
        return overlay

    # ------------------------------------------------------------------ state updates
    def update(self, state: dict):
        self.last_state = state
        seq = state.get("capture_seq")
        if seq != self._seen_capture_seq:
            self._seen_capture_seq = seq
            self.refresh_all()
        self._update_pages(state)

    def _update_pages(self, state: dict):
        s = state["settings"]
        recording = bool(state["recording"])
        paused = bool(state.get("recording_paused", False))
        replay_on = bool(state["replay_running"])
        gpu = state.get("gpu") or {}

        # ---------------- main page
        binds = shortcuts.resolve(s.get("keybinds"))

        def bind_sub(action: str, text: str) -> str:
            combo = binds.get(action)
            return f"{combo} - {text}" if combo else text

        if recording:
            self.rec_row.set_subtitle(bind_sub("record", "Stop and save"))
            secs = int(state.get("recording_seconds", 0))
            hh, rem = divmod(secs, 3600)
            mm, ss = divmod(rem, 60)
            self.rec_timer.set_text(f"{hh:02d}:{mm:02d}:{ss:02d}")
            self.rec_timer.set_visible(True)
            self.rec_action.set_icon("nv-stop-symbolic")
            self.rec_action.set_color("#f0f0f0")
        else:
            self.rec_row.set_subtitle(bind_sub("record", "Start"))
            self.rec_timer.set_visible(False)
            self.rec_action.set_icon("nv-play-symbolic")
            self.rec_action.set_color("#e8e8e8")

        if replay_on:
            self.rp_row.set_subtitle(bind_sub(
                "replay_save", f"Save last {_secs_words(int(s['replay_seconds']))}"
            ))
        else:
            self.rp_row.set_subtitle(bind_sub("replay_toggle", "Toggle on/off"))
        self.rp_save_btn.set_visible(replay_on)

        self.shot_row.set_subtitle(bind_sub("screenshot", "Save a screenshot"))
        self.mic_row.set_subtitle(bind_sub("mic", "Toggle on/off"))
        self.st_row.set_subtitle(bind_sub("stats_toggle", "Toggle statistics overlay on/off"))

        mic_on = bool(s.get("audio_input", False))
        self.mic_state.set_text("Always on" if mic_on else "Off")
        self.mic_row.set_icon_active(mic_on)

        # ---------------- shortcuts
        for action, lbl in self._shortcut_pills.items():
            if action != self._capturing_action:
                lbl.set_text(binds.get(action) or "None")
        try:
            self._shortcut_save_row.set_text(
                f"Save last {_secs_words(int(s['replay_seconds']))} recorded"
            )
        except Exception:
            pass

        # ---------------- notifications
        self.notify_master.set_silent(bool(s.get("show_toasts", True)))
        for key, chk in self._notify_checks.items():
            chk.set_checked(bool(s.get(key, True)))

        # ---------------- replay page
        self.rp_page_sw.set_silent(replay_on)
        self.rp_page_desc.set_text(
            "Turn off to stop continuously capturing your gameplay" if replay_on
            else "Turn on to continuously capture your gameplay"
        )

        # ---------------- video capture page
        dim = 0.5 if recording else 1.0
        self.vc_desktop_box.set_opacity(dim)
        self.vc_output_box.set_opacity(dim)
        self.vc_info_1.set_visible(recording)
        self.vc_info_2.set_visible(recording)
        self.vc_quality.set_value(s["quality"])
        self.vc_fps.set_value(int(s["fps"]))
        length = int(s["replay_seconds"])
        self.vc_ir_slider.set_value(min(1.0, length / 1200.0), _fmt_mmss(length))

        # ---------------- audio page
        audio_locked = recording or replay_on
        self.audio_tracks_box.set_opacity(0.5 if audio_locked else 1.0)
        self.audio_info.set_visible(audio_locked)
        self.audio_boost.set_opacity(0.5)
        desc = "Default input"
        dev = s.get("audio_input_device", "")
        if dev:
            desc = dev
            for name, d in getattr(self.daemon, "audio_inputs", []) or []:
                if name == dev:
                    desc = d
                    break
        else:
            desc = "Default input device"
        if self.audio_source_label.get_text() != desc:
            self.audio_source_label.set_text(desc)
        if self.audio_source_revealer.get_reveal_child():
            sig = tuple((n, d) for n, d in self._source_options()) + (dev,)
            if sig != self._list_sig:
                self._rebuild_source_list()
        self._list_sig = tuple((n, d) for n, d in self._source_options()) + (dev,)

        # ---------------- files page
        temp_path = str(config.CACHE_DIR).replace(str(os.path.expanduser("~")), "~", 1) + "/"
        self.files_temp_path.set_text(temp_path)
        gal = s["capture_dir"].replace(str(os.path.expanduser("~")), "~", 1)
        self.files_gallery_path.set_text(gal)
        self.files_note.set_visible(recording)

        # ---------------- hud page
        self.hud_stats_pos.set_value(s["stats_position"])
        self.hud_x_slider.set_value(int(s.get("stats_x", 100)) / 100.0, str(int(s.get("stats_x", 100))))
        self.hud_y_slider.set_value(int(s.get("stats_y", 0)) / 100.0, str(int(s.get("stats_y", 0))))
        self.hud_layout.set_value(s["stats_layout"])
        self.hud_opacity.set_value(int(s["stats_bg_opacity"]) / 100.0, str(int(s["stats_bg_opacity"])))
        self.hud_font_size.set_value(s["stats_font_size"])
        self.hud_font_color.set_value(s["stats_font_color"])
        for st in self.hud_pos_steppers:
            st.set_value(s["hud_position"])

        # ---------------- statistics page
        self.st_sw.set_silent(bool(s.get("stats_enabled", False)))
        view = s.get("stats_view", "basic")
        self.st_view.set_value(view)
        enabled = bool(s.get("stats_enabled", False))
        self.st_log_btn.set_icon("nv-stop-symbolic" if s.get("stats_logging") else "nv-play-symbolic")
        self._update_stat_metrics(s, gpu, view)

    def _stat_values(self, gpu: dict) -> dict:
        vals = {"frame_rate": "N/A", "lat": "N/A"}
        if gpu.get("available"):
            vals["gpu"] = f"{gpu['util']} %" if gpu.get("util") is not None else "N/A"
            vals["temp"] = f"{gpu['temp']} °C" if gpu.get("temp") is not None else "N/A"
            vals["clock"] = f"{gpu['clock_sm']} MHz" if gpu.get("clock_sm") is not None else "N/A"
            mu, mt = gpu.get("mem_used"), gpu.get("mem_total")
            if mu is not None and mt is not None:
                vals["vram"] = f"{mu:.0f} MB"
            p = gpu.get("power")
            vals["power"] = f"{p:.0f} W" if isinstance(p, (int, float)) else "N/A"
        cpu = gpu.get("cpu")
        vals["cpu"] = f"{cpu} %" if isinstance(cpu, (int, float)) else "N/A"
        return vals

    def _update_stat_metrics(self, s: dict, gpu: dict, view: str):
        vals = self._stat_values(gpu)
        if view == "basic":
            keys = BASIC_METRICS
        else:
            keys = [k for k, _ in STATS_METRICS]
        custom_on = [x for x in str(s.get("stats_custom", "")).split(",") if x]
        labels = dict(STATS_METRICS)
        sig = (view, tuple(custom_on))
        if sig != self._metrics_signature:
            self._metrics_signature = sig
            clear_box(self.st_metrics_box)
            self._metric_rows = {}
            for key in keys:
                row = _row_box(top=12, bottom=12, spacing=0)
                if view == "custom":
                    chk = CheckMark(key in custom_on, on_change=lambda v, k=key: self._toggle_custom_metric(k, v))
                    chk.set_valign(Gtk.Align.CENTER)
                    row.append(chk)
                lbl = label(labels[key], "ov-label")
                lbl.set_hexpand(True)
                lbl.set_valign(Gtk.Align.CENTER)
                if view == "custom":
                    lbl.set_margin_start(14)
                row.append(lbl)
                value = label(vals.get(key, "N/A"), "ov-metric-value", xalign=1.0)
                value.set_valign(Gtk.Align.CENTER)
                row.append(value)
                self.st_metrics_box.append(row)
                self._metric_rows[key] = value
        for key, value in getattr(self, "_metric_rows", {}).items():
            value.set_text(vals.get(key, "N/A"))

    def _toggle_custom_metric(self, key: str, enabled: bool):
        current = [x for x in str(self.daemon.settings.get("stats_custom", "")).split(",") if x]
        if enabled and key not in current:
            current.append(key)
        if not enabled and key in current:
            current.remove(key)
        self._metrics_signature = None
        self.daemon.ui_apply_settings({"stats_custom": ",".join(current)})
