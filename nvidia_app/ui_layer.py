"""HUD, statistics overlay and toast notifications, rebuilt to match the
NVIDIA App overlay reference (dark icon tiles bottom-right, single-line stats
overlay top-right, green-bar + dark-tile notifications)."""
from __future__ import annotations

import os
import textwrap
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk4LayerShell", "1.0")

from gi.repository import Gdk, GLib, Gtk, Gtk4LayerShell as L  # noqa: E402

from . import utils  # noqa: E402
from .ui_widgets import NV_GREEN_HEX, NvIcon, icon, label  # noqa: E402

STATS_BASIC = ["frame_rate", "gpu", "cpu", "lat"]
STATS_ADVANCED = ["frame_rate", "gpu", "temp", "clock", "vram", "power", "cpu", "lat"]
STATS_SHORT = {
    "frame_rate": "FPS", "gpu": "GPU", "temp": "TEMP", "clock": "CLK",
    "vram": "VRAM", "power": "PWR", "cpu": "CPU", "lat": "LAT",
}
STATS_COLORS = {"white": "#ededed", "green": "#8fd400", "yellow": "#ffd24a", "cyan": "#4fd6c8"}
STATS_COLORS_LABEL = {"white": "#dedede", "green": "#89c400", "yellow": "#e6c04a", "cyan": "#54c8bd"}
STATS_FONT_SIZES = {"small": 14, "standard": 16, "large": 19}

TOAST_DEFAULT_DURATION = 4200


def _init_layer(win: Gtk.Window, namespace: str, title: str):
    win.add_css_class("nv-layer")
    win.set_decorated(False)
    win.set_title(title)
    L.init_for_window(win)
    L.set_layer(win, L.Layer.OVERLAY)
    L.set_exclusive_zone(win, -1)
    L.set_keyboard_mode(win, L.KeyboardMode.NONE)
    L.set_namespace(win, namespace)


# =========================================================================== stats formatting
def _stats_values(gpu: dict) -> dict:
    vals = {"frame_rate": "N/A", "lat": "N/A"}
    if gpu.get("available"):
        vals["gpu"] = f"{gpu['util']} %" if gpu.get("util") is not None else "N/A"
        vals["temp"] = f"{gpu['temp']} °C" if gpu.get("temp") is not None else "N/A"
        vals["clock"] = f"{gpu['clock_sm']} MHz" if gpu.get("clock_sm") is not None else "N/A"
        mu, mt = gpu.get("mem_used"), gpu.get("mem_total")
        if mu is not None and mt is not None:
            vals["vram"] = f"{mu / 1024:.1f} / {mt / 1024:.1f} GB"
        p, lim = gpu.get("power"), gpu.get("power_limit")
        if isinstance(p, (int, float)):
            vals["power"] = f"{p:.0f} / {lim:.0f} W" if isinstance(lim, (int, float)) else f"{p:.0f} W"
    cpu = gpu.get("cpu")
    vals["cpu"] = f"{cpu} %" if isinstance(cpu, (int, float)) else "N/A"
    return vals


# =========================================================================== HUD (status indicator tiles)
class HudWindow(Gtk.Window):
    def __init__(self, ui, daemon):
        super().__init__()
        self.ui = ui
        self._suspended = False
        self._pos = None
        self._fade_gen = 0
        self._fade_val = 0.0
        self._show_target = False
        _init_layer(self, "nvidia-app-hud", "NVIDIA Status Indicators")

        self.box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.box.set_opacity(0.0)
        self.set_child(self.box)
        self._tiles: dict[str, Gtk.Widget] = {}

    def _make_tile(self, key: str, icon_name: str) -> Gtk.Widget:
        tile = Gtk.CenterBox()
        tile.add_css_class("hud-tile")
        tile.set_size_request(26, 26)
        tile.set_halign(Gtk.Align.CENTER)
        tile.set_valign(Gtk.Align.CENTER)
        ic = NvIcon(icon_name, 20, "#ffffff")
        ic.set_halign(Gtk.Align.CENTER)
        ic.set_valign(Gtk.Align.CENTER)
        tile.set_center_widget(ic)
        tile.set_visible(False)
        self._tiles[key] = tile
        self.box.append(tile)
        return tile

    def _apply_position(self, pos: str):
        if pos == self._pos:
            return
        self._pos = pos
        for edge in (L.Edge.TOP, L.Edge.BOTTOM, L.Edge.LEFT, L.Edge.RIGHT):
            L.set_anchor(self, edge, False)
        for edge in (L.Edge.TOP, L.Edge.BOTTOM, L.Edge.LEFT, L.Edge.RIGHT):
            L.set_margin(self, edge, 0)
        vertical, horizontal = pos.split("_")
        if vertical == "bottom":
            L.set_anchor(self, L.Edge.BOTTOM, True)
            L.set_margin(self, L.Edge.BOTTOM, 6)
        else:
            L.set_anchor(self, L.Edge.TOP, True)
            L.set_margin(self, L.Edge.TOP, 46)
        if horizontal == "right":
            L.set_anchor(self, L.Edge.RIGHT, True)
            L.set_margin(self, L.Edge.RIGHT, 6)
        else:
            L.set_anchor(self, L.Edge.LEFT, True)
            L.set_margin(self, L.Edge.LEFT, 6)

    def _fade_to(self, target: float, on_done=None, duration: float = 150.0):
        self._fade_gen += 1
        gen = self._fade_gen
        start = self._fade_val
        if abs(start - target) < 0.01:
            self._fade_val = target
            self.box.set_opacity(target)
            if on_done is not None:
                on_done()
            return
        t0 = GLib.get_monotonic_time() / 1000.0

        def step():
            if gen != self._fade_gen:
                return False
            t = min(1.0, (GLib.get_monotonic_time() / 1000.0 - t0) / duration)
            e = t * t * (3 - 2 * t)
            self._fade_val = start + (target - start) * e
            self.box.set_opacity(self._fade_val)
            if t >= 1.0:
                if on_done is not None:
                    on_done()
                return False
            return True

        GLib.timeout_add(15, step)

    def set_suspended(self, suspended: bool):
        self._suspended = suspended
        if suspended:
            self._fade_gen += 1
            self._show_target = False
            self._fade_val = 0.0
            self.box.set_opacity(0.0)
            self.set_visible(False)

    def update(self, state: dict):
        s = state["settings"]
        self._apply_position(s.get("hud_position", "bottom_right"))

        for key in list(self._tiles):
            self.box.remove(self._tiles[key])
        self._tiles = {}

        recording = bool(state.get("recording"))
        replay = bool(state.get("replay_running"))
        mic = bool(s.get("audio_input")) and (recording or replay)
        show_hud = bool(s.get("show_hud", True))

        if recording and s.get("hud_show_record", True):
            self._make_tile("record", "nv-record-symbolic")
        if replay and s.get("hud_show_replay", True):
            self._make_tile("replay", "nv-replay-symbolic")
        if mic and s.get("hud_show_microphone", True):
            self._make_tile("mic", "nv-mic-symbolic")
        for tile in self._tiles.values():
            tile.set_visible(True)

        show = bool(self._tiles) and show_hud and not self._suspended
        if show:
            if not self._show_target:
                self._show_target = True
                first = not self.get_visible()
                if first:
                    self._fade_gen += 1
                    self._fade_val = 0.0
                    self.box.set_opacity(0.0)
                    self.present()
                self.queue_resize()
                self._fade_to(1.0)
            else:
                self.queue_resize()
        elif self._show_target:
            self._show_target = False

            def done():
                if not self._show_target:
                    self.set_visible(False)

            self._fade_to(0.0, on_done=done)


# =========================================================================== statistics overlay
class StatsWindow(Gtk.Window):
    def __init__(self, ui):
        super().__init__()
        self.ui = ui
        self._pos_sig = None
        self._view_sig = None
        self._opacity = -1
        self._rows: dict[str, Gtk.Label] = {}
        _init_layer(self, "nvidia-app-stats", "NVIDIA Performance Overlay")
        self._css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), self._css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1
        )
        self.root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.root.add_css_class("stats-box")
        self.root.set_opacity(0.0)
        self.set_child(self.root)
        self._fade_gen = 0
        self._fade_val = 0.0
        self._show_target = False

    def _fade_to(self, target: float, on_done=None, duration: float = 150.0):
        self._fade_gen += 1
        gen = self._fade_gen
        start = self._fade_val
        if abs(start - target) < 0.01:
            self._fade_val = target
            self.root.set_opacity(target)
            if on_done is not None:
                on_done()
            return
        t0 = GLib.get_monotonic_time() / 1000.0

        def step():
            if gen != self._fade_gen:
                return False
            t = min(1.0, (GLib.get_monotonic_time() / 1000.0 - t0) / duration)
            e = t * t * (3 - 2 * t)
            self._fade_val = start + (target - start) * e
            self.root.set_opacity(self._fade_val)
            if t >= 1.0:
                if on_done is not None:
                    on_done()
                return False
            return True

        GLib.timeout_add(15, step)

    # ------------------------------------------------------------------ layout helpers
    def _apply_position(self, s: dict):
        pos = s.get("stats_position", "upper_right")
        x = int(s.get("stats_x", 100))
        y = int(s.get("stats_y", 0))
        sig = (pos, x, y)
        if sig == self._pos_sig:
            return
        self._pos_sig = sig
        for edge in (L.Edge.TOP, L.Edge.BOTTOM, L.Edge.LEFT, L.Edge.RIGHT):
            L.set_anchor(self, edge, False)
        vertical, horizontal = pos.split("_")
        if vertical in ("top", "upper"):
            L.set_anchor(self, L.Edge.TOP, True)
            L.set_margin(self, L.Edge.TOP, 46 + int(y * 2.2))
        else:
            L.set_anchor(self, L.Edge.BOTTOM, True)
            L.set_margin(self, L.Edge.BOTTOM, 24 + int(y * 1.6))
        if horizontal == "right":
            L.set_anchor(self, L.Edge.RIGHT, True)
            L.set_margin(self, L.Edge.RIGHT, 16 + int((100 - x) * 2.2))
        else:
            L.set_anchor(self, L.Edge.LEFT, True)
            L.set_margin(self, L.Edge.LEFT, 16 + int((100 - x) * 2.2))

    def _apply_css(self, opacity: int, font_size: str, color: str):
        op = max(0, min(100, int(opacity)))
        if op != self._opacity:
            self._opacity = op
            pad_css = (
                "padding: 8px 12px;" if op > 0 else "padding: 0;"
            )
            try:
                self._css.load_from_data(
                    (".stats-box { background-color: rgba(0, 0, 0, %.2f); border-radius: 0; %s }"
                     % (op / 100.0 * 0.85, pad_css)).encode()
                )
            except Exception:
                pass

    def _label_color(self, color: str, is_value: bool) -> str:
        c = STATS_COLORS.get(color, "#ffffff") if is_value else STATS_COLORS_LABEL.get(color, "#d4d4d4")
        return c

    def _make_label(self, text: str, size: str, color: str, is_value: bool, css: str) -> Gtk.Label:
        fs = STATS_FONT_SIZES.get(size, 16)
        lbl = Gtk.Label(label=text)
        lbl.add_css_class(css)
        try:
            lbl.set_markup(
                f'<span font_desc="Adwaita Sans {fs}px" foreground="{self._label_color(color, is_value)}" '
                f'weight="{"bold" if is_value else "normal"}">{GLib.markup_escape_text(text)}</span>'
            )
        except Exception:
            pass
        return lbl

    def _set_label(self, lbl: Gtk.Label, text: str, size: str, color: str, is_value: bool, css: str):
        fs = STATS_FONT_SIZES.get(size, 16)
        try:
            lbl.set_markup(
                f'<span font_desc="Adwaita Sans {fs}px" foreground="{self._label_color(color, is_value)}" '
                f'weight="{"bold" if is_value else "normal"}">{GLib.markup_escape_text(text)}</span>'
            )
        except Exception:
            lbl.set_text(text)

    def _rebuild(self, keys: list[str], layout: str, size: str, color: str):
        # remove old children
        child = self.root.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.root.remove(child)
            child = nxt
        self._rows = {}
        if layout == "linear":
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
            row.set_valign(Gtk.Align.CENTER)
            for i, key in enumerate(keys):
                if i:
                    sep = Gtk.Box()
                    sep.add_css_class("stats-sep")
                    sep.set_size_request(1, max(14, STATS_FONT_SIZES.get(size, 16) + 1))
                    sep.set_valign(Gtk.Align.CENTER)
                    sep.set_margin_start(10)
                    sep.set_margin_end(10)
                    row.append(sep)
                lbl = self._make_label(STATS_SHORT.get(key, key.upper()), size, color, False, "stats-label")
                lbl.set_valign(Gtk.Align.CENTER)
                lbl.set_margin_end(6)
                row.append(lbl)
                val = self._make_label("N/A", size, color, True, "stats-value")
                val.set_valign(Gtk.Align.CENTER)
                row.append(val)
                self._rows[key] = val
            self.root.append(row)
        else:
            for key in keys:
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
                lbl = self._make_label(STATS_SHORT.get(key, key.upper()), size, color, False, "stats-label")
                lbl.set_hexpand(True)
                lbl.set_xalign(0.0)
                row.append(lbl)
                val = self._make_label("N/A", size, color, True, "stats-value")
                val.set_xalign(1.0)
                row.append(val)
                self.root.append(row)
                self._rows[key] = val

    # ------------------------------------------------------------------ update
    def update(self, state: dict):
        s = state["settings"]
        overlay_visible = bool(state.get("overlay_visible"))
        visible = bool(s.get("stats_enabled", False)) and not overlay_visible
        view = s.get("stats_view", "basic")
        layout = s.get("stats_layout", "linear")
        size = s.get("stats_font_size", "standard")
        color = s.get("stats_font_color", "white")
        if view == "basic":
            keys = list(STATS_BASIC)
        elif view == "advanced":
            keys = list(STATS_ADVANCED)
        else:
            custom = [x for x in str(s.get("stats_custom", "")).split(",") if x]
            keys = [k for k in STATS_ADVANCED if k in custom]
            if not keys:
                keys = ["gpu"]

        self._apply_position(s)
        self._apply_css(int(s.get("stats_bg_opacity", 0)), size, color)
        sig = (tuple(keys), layout, size, color)
        if sig != self._view_sig:
            self._view_sig = sig
            self._rebuild(keys, layout, size, color)

        vals = _stats_values(state.get("gpu") or {})
        for key, lbl in self._rows.items():
            self._set_label(lbl, vals.get(key, "N/A"), size, color, True, "stats-value")

        if visible:
            if not self._show_target:
                self._show_target = True
                if not self.get_visible():
                    self._fade_gen += 1
                    self._fade_val = 0.0
                    self.root.set_opacity(0.0)
                    self.present()
                self._fade_to(1.0)
            self.queue_resize()
        elif self._show_target or self.get_visible():
            if self._show_target:
                self._show_target = False

                def done():
                    if not self._show_target:
                        self.set_visible(False)

                self._fade_to(0.0, on_done=done)


# =========================================================================== toasts
class ToastManager:
    ICONS = {
        "record": "nv-record-symbolic",
        "replay": "nv-replay-symbolic",
        "screenshot": "nv-screenshot-symbolic",
        "mic": "nv-mic-symbolic",
        "info": "nv-info-symbolic",
        "error": "nv-info-symbolic",
    }

    def __init__(self, ui, daemon, thumbs):
        self.ui = ui
        self.daemon = daemon
        self.thumbs = thumbs
        self._toasts: list[dict] = []
        self._suspended = False

        self.window = Gtk.Window()
        _init_layer(self.window, "nvidia-app-toasts", "NVIDIA Notifications")
        L.set_anchor(self.window, L.Edge.TOP, True)
        L.set_anchor(self.window, L.Edge.RIGHT, True)
        L.set_margin(self.window, L.Edge.TOP, 105)
        L.set_margin(self.window, L.Edge.RIGHT, 0)
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=22)
        self.window.set_child(self.box)

    def _resize_window(self):
        self.window.queue_resize()

    def set_suspended(self, suspended: bool):
        self._suspended = suspended
        if suspended:
            self.window.set_visible(False)
        elif self._toasts:
            self.window.present()

    def show(self, title: str, body: str = "", kind: str = "info", thumb_path: str | None = None,
             duration: int = TOAST_DEFAULT_DURATION, click_path: str | None = None):
        if self._suspended:
            return
        is_error = kind == "error"
        if kind not in self.ICONS:
            kind = "info"
        icon_name = self.ICONS[kind]
        fg = "#e05a5f" if is_error else NV_GREEN_HEX

        # Notification matching the NVIDIA overlay geometry: opaque black
        # sharp-cornered card sized to its content, flush with the screen edge,
        # with a 5x90 green accent bar, 80x80 dark icon tile and text.
        card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        card.add_css_class("toast-card")
        if is_error:
            card.add_css_class("toast-card-error")
        card.set_valign(Gtk.Align.CENTER)
        card.set_halign(Gtk.Align.END)
        card.set_size_request(-1, 90)
        card.set_overflow(Gtk.Overflow.HIDDEN)

        bar = Gtk.Box()
        bar.add_css_class("toast-bar-red" if is_error else "toast-bar")
        bar.set_size_request(5, 90)
        bar.set_valign(Gtk.Align.CENTER)
        card.append(bar)

        # 80x80 dark icon tile (reference geometry) next to the green bar.
        tile = Gtk.CenterBox()
        tile.add_css_class("toast-tile")
        tile.set_size_request(80, 80)
        tile.set_valign(Gtk.Align.CENTER)
        tile.set_halign(Gtk.Align.START)
        ic = NvIcon(icon_name, 46, fg)
        ic.set_halign(Gtk.Align.CENTER)
        ic.set_valign(Gtk.Align.CENTER)
        tile.set_center_widget(ic)
        card.append(tile)

        if body:
            texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            texts.set_valign(Gtk.Align.CENTER)
            texts.set_hexpand(True)
            texts.set_margin_start(23)
            texts.set_margin_end(46)
            t = Gtk.Label(label=title)
            t.add_css_class("toast-text")
            t.set_xalign(0.0)
            texts.append(t)
            wrapped = "\n".join(textwrap.wrap(body, width=42)) if body else ""
            b = Gtk.Label(label=wrapped)
            b.add_css_class("toast-text-sub")
            b.set_xalign(0.0)
            texts.append(b)
        else:
            texts = Gtk.Label(label=title)
            texts.add_css_class("toast-text")
            texts.set_valign(Gtk.Align.CENTER)
            texts.set_hexpand(True)
            texts.set_margin_start(23)
            texts.set_margin_end(46)
            texts.set_xalign(0.0)
        card.append(texts)

        if click_path:
            click = Gtk.GestureClick()
            click.connect("released", lambda *_a, p=click_path: self.daemon.ui_open_path(p))
            card.add_controller(click)

        revealer = Gtk.Revealer()
        revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_LEFT)
        revealer.set_transition_duration(210)
        revealer.set_reveal_child(False)
        revealer.set_halign(Gtk.Align.END)
        revealer.set_child(card)

        entry = {"revealer": revealer, "timeout": 0, "removed": False}

        def remove(ent=entry):
            if ent["removed"]:
                return False
            ent["removed"] = True
            if ent["timeout"]:
                try:
                    GLib.source_remove(ent["timeout"])
                except Exception:
                    pass
                ent["timeout"] = 0
            try:
                self.box.remove(ent["revealer"])
            except Exception:
                pass
            if ent in self._toasts:
                self._toasts.remove(ent)
            if not self._toasts and not self._suspended:
                self.window.set_visible(False)
            return False

        def dismiss(ent=entry):
            ent["timeout"] = 0
            try:
                ent["revealer"].set_reveal_child(False)
            except Exception:
                pass
            GLib.timeout_add(190, remove)
            return False

        entry["dismiss"] = dismiss

        while len(self._toasts) >= 3:
            oldest = self._toasts[0]
            oldest["dismiss"]()
            self._toasts.pop(0)

        self._toasts.append(entry)
        self.box.append(revealer)
        if not self._suspended:
            self._resize_window()
            if not self.window.get_visible():
                self.window.present()
            GLib.timeout_add(16, lambda r=revealer: (r.set_reveal_child(True), False)[1])
        entry["timeout"] = GLib.timeout_add(duration if not is_error else max(duration, 6500), dismiss)
        return entry
