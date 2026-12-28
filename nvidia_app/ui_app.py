"""AppUI: owns the overlay, HUD, statistics overlay and toast surfaces."""
from __future__ import annotations

import os
import subprocess

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from . import utils  # noqa: E402
from .ui_layer import HudWindow, StatsWindow, ToastManager  # noqa: E402
from .ui_overlay import OverlayWindow  # noqa: E402
from .ui_thumbs import ThumbService  # noqa: E402


class AppUI:
    def __init__(self, daemon):
        self.daemon = daemon

        settings = Gtk.Settings.get_default()
        if settings is not None:
            scheme = getattr(Gtk, "InterfaceColorScheme", None)
            if scheme is not None:
                settings.set_property("gtk-interface-color-scheme", scheme.DARK)
            else:
                settings.set_property("gtk-application-prefer-dark-theme", True)

        display = Gdk.Display.get_default()
        css_path = os.path.join(os.path.dirname(__file__), "style.css")
        provider = Gtk.CssProvider()
        provider.load_from_path(css_path)
        Gtk.StyleContext.add_provider_for_display(
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        self.thumbs = ThumbService()
        self.overlay_visible = False
        self._capture_mode = False
        self.last_state: dict | None = None

        self.overlay = OverlayWindow(self, daemon)
        self.hud = HudWindow(self, daemon)
        self.stats = StatsWindow(self)
        self.toasts = ToastManager(self, daemon, self.thumbs)

    # ------------------------------------------------------------------ visibility
    def _refresh_soon(self):
        GLib.idle_add(self._refresh_cb)

    def _refresh_cb(self):
        if not self._capture_mode:
            self.daemon.refresh_ui()
        return False

    def show_overlay(self, page: str | None = None):
        if self._capture_mode:
            return
        self.overlay_visible = True
        self.overlay.show(page)
        self.hud.set_suspended(True)
        self._refresh_soon()

    def hide_overlay(self):
        was = self.overlay_visible
        self.overlay_visible = False
        self.overlay.hide()
        self.hud.set_suspended(False)
        if was:
            self._refresh_soon()
        elif self.last_state is not None:
            st = dict(self.last_state)
            st["overlay_visible"] = False
            self.hud.update(st)
            self.stats.update(st)

    def toggle_overlay(self, page: str | None = None):
        mapped = PAGE_ALIASES.get(page, page)
        cur = self.overlay.panel.stack.get_visible_child_name()
        if self.overlay_visible and (mapped is None or mapped == cur):
            self.hide_overlay()
        else:
            self.show_overlay(page)

    # ------------------------------------------------------------------ updates
    def update(self, state: dict):
        self.last_state = state
        self.overlay.panel.update(state)
        if not self._capture_mode:
            self.hud.update(state)
            self.stats.update(state)

    TITLE_FLAGS = {
        "Recording saved": "notify_recording_saved",
        "Instant Replay saved": "notify_replay_saved",
        "Screenshot saved": "notify_screenshot_saved",
        "Instant Replay is on": "notify_replay_toggle",
        "Instant Replay is off": "notify_replay_toggle",
        "Recording has started": "notify_recording_started",
    }

    def show_toast(self, title: str, body: str = "", kind: str = "info",
                   thumb: str | None = None, duration: int = 4200,
                   click_path: str | None = None):
        settings = self.daemon.settings
        if kind != "error":
            if not settings.get("show_toasts", True):
                return
            flag = self.TITLE_FLAGS.get(title)
            if flag and not settings.get(flag, True):
                return
        self.toasts.show(title, body, kind, thumb, duration, click_path)

    # ------------------------------------------------------------------ capture helpers
    def hide_for_capture(self):
        """Hide overlay/HUD/toasts so screenshots only contain the desktop."""
        self._capture_mode = True
        self.overlay_visible = False
        self.overlay.hide(immediate=True)
        self.hud.set_suspended(True)
        self.hud.set_visible(False)
        self.toasts.set_suspended(True)

    def end_capture(self):
        self._capture_mode = False
        self.toasts.set_suspended(False)
        self.hud.set_suspended(False)
        if self.last_state is not None:
            st = dict(self.last_state)
            st["overlay_visible"] = self.overlay_visible
            self.hud.update(st)
            self.stats.update(st)

    def open_path(self, path: str):
        if self.overlay_visible:
            self.hide_overlay()

        def launch():
            try:
                subprocess.Popen(
                    ["xdg-open", path],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except Exception as exc:  # pragma: no cover
                self.show_toast("Couldn't open", str(exc), kind="error")
            return False

        GLib.timeout_add(150, launch)

    def open_folder(self, path: str):
        try:
            path = utils.ensure_capture_dir(path)
        except Exception as exc:
            self.show_toast("Can't open folder", str(exc), kind="error")
            return
        self.open_path(path)

    # ------------------------------------------------------------------ teardown
    def shutdown(self):
        for win in (self.overlay, self.hud, self.stats, self.toasts.window):
            try:
                win.destroy()
            except Exception:
                pass


PAGE_ALIASES = {
    "home": "main",
    "record": "main",
    "screenshot": "main",
    "performance": "statistics",
    "stats": "statistics",
}
