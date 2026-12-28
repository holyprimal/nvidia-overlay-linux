"""Reusable GTK4 widgets matching the NVIDIA App overlay controls."""
from __future__ import annotations

import math

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")

from gi.repository import Gdk, GdkPixbuf, Gtk, Pango  # noqa: E402

from .icons import NvIcon  # noqa: E402

# NVIDIA accent (as measured from the reference video)
NV_GREEN = (115 / 255, 167 / 255, 0.0)
NV_GREEN_HEX = "#73a700"

_CLASS_COLORS = {
    "green-text": NV_GREEN_HEX,
    "red-text": "#e05a5f",
    "empty-icon": "#555555",
    "hud-mic": "#ffffff",
    "muted": "#9a9a9a",
}


# --------------------------------------------------------------------------- helpers
def label(text: str = "", *classes, xalign: float = 0.0, ellipsize: bool = False,
          wrap: bool = False, max_chars: int | None = None) -> Gtk.Label:
    lbl = Gtk.Label(label=text)
    lbl.set_xalign(xalign)
    if wrap:
        lbl.set_wrap(True)
        lbl.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    if ellipsize:
        lbl.set_ellipsize(Pango.EllipsizeMode.END)
    if max_chars:
        lbl.set_max_width_chars(max_chars)
    for cls in classes:
        if cls:
            lbl.add_css_class(cls)
    return lbl


def icon(name: str, size: int = 20, *classes, color: str | None = None):
    """Create an image. Names starting with nv- are Cairo-drawn; others come
    from the system icon theme."""
    if name.startswith("nv-"):
        col = color
        if col is None:
            for cls in classes:
                if cls in _CLASS_COLORS:
                    col = _CLASS_COLORS[cls]
                    break
        col = col or "#e8e8e8"
        img = NvIcon(name, size, col)
        for cls in classes:
            if cls:
                img.add_css_class(cls)
        return img
    img = Gtk.Image.new_from_icon_name(name)
    img.set_pixel_size(size)
    for cls in classes:
        if cls:
            img.add_css_class(cls)
    return img


def spacer(hexpand: bool = True, vexpand: bool = False) -> Gtk.Box:
    box = Gtk.Box()
    box.set_hexpand(hexpand)
    box.set_vexpand(vexpand)
    return box


def clear_box(container) -> None:
    child = container.get_first_child()
    while child is not None:
        nxt = child.get_next_sibling()
        container.remove(child)
        child = nxt


def draw_rounded_rect(cr, x, y, w, h, r):
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def _click_gesture(widget, callback):
    click = Gtk.GestureClick()
    click.connect("released", lambda *_a: callback())
    widget.add_controller(click)
    return click


# --------------------------------------------------------------------------- logo
class NvidiaLogo(Gtk.DrawingArea):
    """NVIDIA eye mark (bare green spiral, or white spiral on green badge)."""

    def __init__(self, size: int = 28, bare: bool = True):
        super().__init__()
        self._size = size
        self._bare = bare
        self.set_content_width(size)
        self.set_content_height(size)
        self.set_halign(Gtk.Align.CENTER)
        self.set_valign(Gtk.Align.CENTER)
        self.set_draw_func(self._draw)

    def _draw(self, _area, cr, w, h):
        if not self._bare:
            inset = w * 0.02
            draw_rounded_rect(cr, inset, inset, w - 2 * inset, h - 2 * inset, 0)
            cr.set_source_rgb(*NV_GREEN)
            cr.fill()
            cr.set_source_rgb(1, 1, 1)
        else:
            cr.set_source_rgb(*NV_GREEN)
        cx, cy = w * 0.5, h * 0.5
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.set_line_width(w * (0.15 if self._bare else 0.105))
        r0, r1 = w * 0.36, w * 0.08
        a0, a1 = math.radians(128), math.radians(128 + 360 * 1.45)
        steps = 90
        for i in range(steps + 1):
            t = i / steps
            r = r0 + (r1 - r0) * t
            a = a0 + (a1 - a0) * t
            x = cx + r * math.cos(a)
            y = cy + r * math.sin(a)
            if i == 0:
                cr.move_to(x, y)
            else:
                cr.line_to(x, y)
        cr.stroke()


# --------------------------------------------------------------------------- buttons
_UNSET = object()


class ActionButton(Gtk.Button):
    def __init__(self, text: str = "", icon_name: str | None = None, *classes,
                 on_click=None, icon_size: int = 16):
        super().__init__()
        self.add_css_class("btn")
        for cls in classes:
            if cls:
                self.add_css_class(cls)
        self.set_can_focus(False)
        self._icon_name = icon_name
        self._icon_size = icon_size
        self._box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=7)
        self._box.set_halign(Gtk.Align.CENTER)
        self._box.set_valign(Gtk.Align.CENTER)
        self._icon = self._make_icon()
        self._label = Gtk.Label(label=text)
        self._label.set_valign(Gtk.Align.CENTER)
        self._box.append(self._icon)
        self._box.append(self._label)
        self.set_child(self._box)
        self._on_click = on_click
        if on_click is not None:
            self.connect("clicked", lambda *_: self._on_click())

    def _icon_color(self) -> str:
        if self.has_css_class("btn-green"):
            return "#0d1008"
        if self.has_css_class("btn-red"):
            return "#ffffff"
        return "#eaeaea"

    def _make_icon(self) -> Gtk.Widget:
        if not self._icon_name:
            placeholder = Gtk.Box()
            placeholder.set_visible(False)
            return placeholder
        img = icon(self._icon_name, self._icon_size, color=self._icon_color())
        img.set_valign(Gtk.Align.CENTER)
        img.set_halign(Gtk.Align.CENTER)
        return img

    def _refresh_icon(self):
        old = self._icon
        new = self._make_icon()
        self._box.remove(old)
        self._box.prepend(new)
        self._icon = new

    def set_content(self, text: str | None = None, icon_name=_UNSET):
        if text is not None:
            self._label.set_text(text)
        if icon_name is not _UNSET and icon_name != self._icon_name:
            self._icon_name = icon_name
            self._refresh_icon()

    def set_variant(self, variant: str):
        for cls in ("btn-green", "btn-red", "btn-ghost", "btn-soft"):
            self.remove_css_class(cls)
        if variant:
            self.add_css_class(f"btn-{variant}")
        if self._icon_name:
            self._refresh_icon()


class IconButton(Gtk.Button):
    def __init__(self, icon_name: str, *classes, on_click=None, size: int = 18,
                 tooltip: str | None = None, color: str | None = None):
        super().__init__()
        self.add_css_class("btn-icon")
        for cls in classes:
            if cls:
                self.add_css_class(cls)
        self.set_can_focus(False)
        self._size = size
        self._color = color or "#e6e6e6"
        self._icon = self._make_icon(icon_name)
        self.set_child(self._icon)
        if tooltip:
            self.set_tooltip_text(tooltip)
        if on_click is not None:
            self.connect("clicked", lambda *_: on_click())

    def _make_icon(self, name: str) -> Gtk.Widget:
        if name.startswith("nv-"):
            img = NvIcon(name, self._size, self._color)
        else:
            img = Gtk.Image.new_from_icon_name(name)
            img.set_pixel_size(self._size)
        img.set_halign(Gtk.Align.CENTER)
        img.set_valign(Gtk.Align.CENTER)
        return img

    def set_icon(self, icon_name: str):
        if isinstance(self._icon, NvIcon) and icon_name.startswith("nv-"):
            self._icon.set_icon(icon_name)
        else:
            old = self._icon
            self._icon = self._make_icon(icon_name)
            self.set_child(self._icon)
            old.destroy()

    def set_color(self, color: str):
        self._color = color
        if isinstance(self._icon, NvIcon):
            self._icon.set_color(color)


# --------------------------------------------------------------------------- switch (Cairo, NVIDIA style)
class NvSwitch(Gtk.DrawingArea):
    """NVIDIA-style switch: dim track + large bright knob that overhangs it."""

    W, H = 42, 26

    def __init__(self, on_change=None, active: bool = False):
        super().__init__()
        self.set_content_width(self.W)
        self.set_content_height(self.H)
        self.set_halign(Gtk.Align.CENTER)
        self.set_valign(Gtk.Align.CENTER)
        self.set_can_focus(False)
        self.set_can_target(True)
        self.add_css_class("nv-switch")
        self._active = bool(active)
        self._on_change = on_change
        self._sensitive = True
        self.set_draw_func(self._draw)
        _click_gesture(self, self._clicked)

    def _clicked(self):
        if not self._sensitive:
            return
        self._active = not self._active
        self.queue_draw()
        if self._on_change is not None:
            self._on_change(self._active)

    def get_active(self) -> bool:
        return self._active

    def set_active(self, active: bool):
        active = bool(active)
        if active != self._active:
            self._active = active
            self.queue_draw()

    def set_silent(self, active: bool):
        self.set_active(bool(active))

    def set_sensitive(self, sensitive: bool):
        self._sensitive = bool(sensitive)
        super().set_sensitive(sensitive)

    def _draw(self, _area, cr, w, h):
        # track (pill-shaped, per reference)
        draw_rounded_rect(cr, 4, 5, 34, 16, 8)
        if self._active:
            cr.set_source_rgb(0.29, 0.42, 0.0)
        else:
            cr.set_source_rgb(0.36, 0.36, 0.36)
        cr.fill()
        # knob
        cx = 29 if self._active else 13
        cr.arc(cx, 13, 11, 0, 2 * math.pi)
        if self._active:
            cr.set_source_rgb(*NV_GREEN)
        else:
            cr.set_source_rgb(0.62, 0.62, 0.62)
        cr.fill()


# --------------------------------------------------------------------------- checkbox (Cairo)
class CheckMark(Gtk.DrawingArea):
    """NVIDIA-style checkbox: green rounded square with dark check mark."""

    def __init__(self, checked: bool = False, on_change=None, size: int = 24):
        super().__init__()
        self._size = size
        self._checked = bool(checked)
        self._on_change = on_change
        self.set_content_width(size)
        self.set_content_height(size)
        self.set_halign(Gtk.Align.CENTER)
        self.set_valign(Gtk.Align.CENTER)
        self.set_draw_func(self._draw)
        if on_change is not None:
            _click_gesture(self, self._clicked)

    def _clicked(self):
        self._checked = not self._checked
        self.queue_draw()
        if self._on_change is not None:
            self._on_change(self._checked)

    def set_checked(self, checked: bool):
        checked = bool(checked)
        if checked != self._checked:
            self._checked = checked
            self.queue_draw()

    def get_checked(self) -> bool:
        return self._checked

    def _draw(self, _area, cr, w, h):
        s = self._size
        if self._checked:
            draw_rounded_rect(cr, 1, 1, s - 2, s - 2, 0)
            cr.set_source_rgb(*NV_GREEN)
            cr.fill()
            cr.set_source_rgb(0.06, 0.08, 0.02)
            cr.set_line_width(max(2.2, s * 0.11))
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            cr.set_line_join(cairo.LINE_JOIN_ROUND)
            cr.move_to(s * 0.25, s * 0.52)
            cr.line_to(s * 0.43, s * 0.70)
            cr.line_to(s * 0.76, s * 0.33)
            cr.stroke()
        else:
            draw_rounded_rect(cr, 1.5, 1.5, s - 3, s - 3, 0)
            cr.set_source_rgb(0.60, 0.60, 0.60)
            cr.set_line_width(1.8)
            cr.stroke()


# --------------------------------------------------------------------------- slider (Cairo + value box)
class NvSlider(Gtk.Box):
    """NVIDIA-style slider: thin track, round green thumb, underlined value box."""

    def __init__(self, value: float = 0.0, on_change=None, text: str = "0", width: int = 420):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._value = max(0.0, min(1.0, float(value)))
        self._start_value = self._value
        self._on_change = on_change
        self.set_hexpand(True)
        self.set_valign(Gtk.Align.CENTER)
        self._area = Gtk.DrawingArea()
        self._area.set_content_height(30)
        self._area.set_hexpand(True)
        self._area.set_valign(Gtk.Align.CENTER)
        self._area.set_draw_func(self._draw)
        self.append(self._area)
        self._label = Gtk.Label(label=text)
        self._label.add_css_class("nv-slider-val")
        self._label.set_xalign(1.0)
        self._label.set_size_request(48, -1)
        self._label.set_valign(Gtk.Align.CENTER)
        self.append(self._label)

        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._drag_begin)
        drag.connect("drag-update", self._drag_update)
        drag.connect("drag-end", self._drag_end)
        self._area.add_controller(drag)
        click = Gtk.GestureClick()
        click.connect("released", self._clicked)
        self._area.add_controller(click)

    def _x_to_value(self, x: float) -> float:
        w = self._area.get_width() or 420
        t = (x - 9.0) / max(1.0, (w - 12.0))
        return max(0.0, min(1.0, t))

    def _drag_begin(self, _gesture, x, _y):
        self._start_value = self._value
        self._apply_x(x, commit=False)

    def _drag_update(self, _gesture, dx, _dy):
        self._apply_offset(dx, commit=False)

    def _drag_end(self, _gesture, dx, _dy):
        self._apply_offset(dx, commit=False)
        self._commit()

    def _clicked(self, _gesture, _n, x, _y):
        self._apply_x(x, commit=False)
        self._commit()

    def _apply_x(self, x, commit=False):
        self._value = self._x_to_value(x)
        self._area.queue_draw()
        if commit:
            self._commit()

    def _apply_offset(self, dx, commit=False):
        w = self._area.get_width() or 420
        self._value = max(0.0, min(1.0, self._start_value + dx / max(1.0, w - 12.0)))
        self._area.queue_draw()
        if commit:
            self._commit()

    def _commit(self):
        if abs(self._value - self._start_value) > 1e-4 and self._on_change is not None:
            self._change_value = self._value
            self._on_change(self._value)

    def set_value(self, value: float, text: str | None = None):
        self._value = max(0.0, min(1.0, float(value)))
        self._start_value = self._value
        if text is not None:
            self._label.set_text(text)
        self._area.queue_draw()

    def set_text(self, text: str):
        self._label.set_text(text)

    def get_value(self) -> float:
        return self._value

    def _draw(self, _area, cr, w, h):
        cy = h / 2.0
        x0, x1 = 9.0, max(12.0, w - 3.0)
        tx = x0 + self._value * (x1 - x0)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        # remaining track
        cr.set_source_rgb(0.58, 0.58, 0.58)
        cr.set_line_width(2.0)
        cr.move_to(x0, cy)
        cr.line_to(x1, cy)
        cr.stroke()
        # filled track
        cr.set_source_rgb(*NV_GREEN)
        cr.move_to(x0, cy)
        cr.line_to(tx, cy)
        cr.stroke()
        # thumb
        cr.arc(tx, cy, 7.0, 0, 2 * math.pi)
        cr.fill()


# --------------------------------------------------------------------------- stepper
class Stepper(Gtk.Box):
    """'< Value >' selector with chevrons, matching the NVIDIA overlay."""

    def __init__(self, options: list, index: int = 0, on_change=None, width: int = 208):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.set_size_request(width, 34)
        self.set_valign(Gtk.Align.CENTER)
        self.set_halign(Gtk.Align.END)
        self._options = list(options)
        self._index = max(0, min(len(self._options) - 1, int(index)))
        self._on_change = on_change
        self._left = IconButton("nv-chevron-left-symbolic", "ov-step-btn", size=16,
                                on_click=lambda: self._step(-1))
        self._left.set_valign(Gtk.Align.CENTER)
        self.append(self._left)
        self._label = Gtk.Label(label="")
        self._label.add_css_class("ov-step-value")
        self._label.set_hexpand(True)
        self._label.set_halign(Gtk.Align.CENTER)
        self._label.set_valign(Gtk.Align.CENTER)
        self.append(self._label)
        self._right = IconButton("nv-chevron-right-symbolic", "ov-step-btn", size=16,
                                 on_click=lambda: self._step(1))
        self._right.set_valign(Gtk.Align.CENTER)
        self.append(self._right)
        self._update_label()

    def _update_label(self):
        opt = self._options[self._index]
        self._label.set_text(str(opt[1] if isinstance(opt, (tuple, list)) else opt))

    def _step(self, delta: int):
        n = len(self._options)
        if n == 0:
            return
        new_index = (self._index + delta) % n
        if new_index == self._index:
            return
        self._index = new_index
        self._update_label()
        if self._on_change is not None:
            opt = self._options[self._index]
            self._on_change(opt[0] if isinstance(opt, (tuple, list)) else opt)

    def set_index(self, index: int):
        index = max(0, min(len(self._options) - 1, int(index)))
        if index != self._index:
            self._index = index
            self._update_label()

    def get_index(self) -> int:
        return self._index

    def set_value(self, value):
        for i, opt in enumerate(self._options):
            v = opt[0] if isinstance(opt, (tuple, list)) else opt
            if v == value:
                self.set_index(i)
                return

    def get_value(self):
        opt = self._options[self._index]
        return opt[0] if isinstance(opt, (tuple, list)) else opt


# --------------------------------------------------------------------------- simple widgets
class Segmented(Gtk.Box):
    def __init__(self, options: list[tuple[object, str]], on_select=None, value=None):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        self.add_css_class("segmented")
        self.set_valign(Gtk.Align.CENTER)
        self.set_halign(Gtk.Align.START)
        self._on_select = on_select
        self._buttons: dict[object, Gtk.Button] = {}
        self._value = value
        for val, text in options:
            btn = Gtk.Button(label=text)
            btn.add_css_class("seg-btn")
            btn.set_can_focus(False)
            btn.connect("clicked", self._clicked, val)
            self.append(btn)
            self._buttons[val] = btn
        self.set_value(value)

    def _clicked(self, _btn, val):
        if val == self._value:
            return
        self.set_value(val)
        if self._on_select is not None:
            self._on_select(val)

    def set_value(self, value):
        self._value = value
        for val, btn in self._buttons.items():
            if val == value:
                btn.add_css_class("active")
            else:
                btn.remove_css_class("active")

    def get_value(self):
        return self._value


class IconBadge(Gtk.Box):
    _TONE_COLORS = {"green": NV_GREEN_HEX, "red": "#e05a5f", "neutral": "#dedede"}

    def __init__(self, icon_name: str, tone: str = "green", size: int = 40, icon_size: int = 20):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL)
        self.add_css_class("icon-badge")
        self.add_css_class(f"tone-{tone}")
        self.set_halign(Gtk.Align.CENTER)
        self.set_valign(Gtk.Align.CENTER)
        self.set_size_request(size, size)
        img = icon(icon_name, icon_size, color=self._TONE_COLORS.get(tone, "#dedede"))
        img.set_hexpand(True)
        img.set_halign(Gtk.Align.CENTER)
        img.set_valign(Gtk.Align.CENTER)
        self.append(img)


class HotkeyChip(Gtk.Label):
    def __init__(self, text: str):
        super().__init__(label=text)
        self.add_css_class("hotkey")
        self.set_valign(Gtk.Align.CENTER)


class Dot(Gtk.Label):
    def __init__(self, tone: str = "green"):
        super().__init__(label="●")
        self.add_css_class("dot")
        self.add_css_class(f"dot-{tone}")

    def set_tone(self, tone: str):
        for t in ("green", "red", "muted", "amber"):
            self.remove_css_class(f"dot-{t}")
        self.add_css_class(f"dot-{tone}")


# --------------------------------------------------------------------------- thumbnails
class Thumb(Gtk.DrawingArea):
    def __init__(self, width: int = 180, height: int = 101, radius: int = 0, kind: str = "video"):
        super().__init__()
        self._w, self._h, self._r = width, height, 0
        self._kind = kind
        self._pixbuf: GdkPixbuf.Pixbuf | None = None
        self.set_content_width(width)
        self.set_content_height(height)
        self.set_hexpand(False)
        self.set_vexpand(False)
        self.set_draw_func(self._draw)

    def set_path(self, path: str | None):
        self._pixbuf = None
        if path:
            try:
                self._pixbuf = GdkPixbuf.Pixbuf.new_from_file(path)
            except Exception:
                self._pixbuf = None
        self.queue_draw()

    def _draw(self, _area, cr, w, h):
        if self._r > 0:
            draw_rounded_rect(cr, 0, 0, w, h, self._r)
            cr.clip()
        if self._pixbuf is not None:
            pw, ph = self._pixbuf.get_width(), self._pixbuf.get_height()
            if pw > 0 and ph > 0:
                scale = max(w / pw, h / ph)
                sw, sh = max(1, round(pw * scale)), max(1, round(ph * scale))
                pb = self._pixbuf.scale_simple(sw, sh, GdkPixbuf.InterpType.BILINEAR)
                Gdk.cairo_set_source_pixbuf(cr, pb, (w - sw) / 2, (h - sh) / 2)
                cr.paint()
                return
        cr.set_source_rgb(0.10, 0.10, 0.10)
        cr.paint()
        cr.set_source_rgba(0.55, 0.55, 0.55, 0.5)
        if self._kind == "video":
            s = min(w, h) * 0.2
            cx, cy = w / 2, h / 2
            cr.move_to(cx - s * 0.6, cy - s)
            cr.line_to(cx + s, cy)
            cr.line_to(cx - s * 0.6, cy + s)
            cr.close_path()
            cr.fill()
        else:
            s = min(w, h) * 0.28
            cx, cy = w / 2, h / 2
            draw_rounded_rect(cr, cx - s, cy - s * 0.75, s * 2, s * 1.5, 0)
            cr.set_line_width(max(1.5, s * 0.14))
            cr.stroke()
            cr.arc(cx - s * 0.4, cy - s * 0.25, s * 0.18, 0, 2 * math.pi)
            cr.fill()


class ThumbTile(Gtk.Overlay):
    """Thumbnail with optional duration badge (reference: dark badge at top-left)."""

    def __init__(self, width: int = 80, height: int = 80, radius: int = 0,
                 kind: str = "video", badge: str | None = None, badge_align: str = "start"):
        super().__init__()
        self.thumb = Thumb(width, height, radius=radius, kind=kind)
        self.set_child(self.thumb)
        self.badge = None
        self._badge_align = badge_align
        if badge:
            self.set_badge(badge)

    def set_badge(self, text: str):
        if self.badge is None:
            self.badge = Gtk.Label(label=text)
            self.badge.add_css_class("ov-duration")
            if self._badge_align == "start":
                self.badge.set_halign(Gtk.Align.START)
                self.badge.set_valign(Gtk.Align.START)
                self.badge.set_margin_start(4)
                self.badge.set_margin_top(4)
            else:
                self.badge.set_halign(Gtk.Align.END)
                self.badge.set_valign(Gtk.Align.END)
                self.badge.set_margin_end(3)
                self.badge.set_margin_bottom(3)
            self.add_overlay(self.badge)
        else:
            self.badge.set_text(text)


# --------------------------------------------------------------------------- misc
def empty_state(icon_name: str, title: str, desc: str) -> Gtk.Box:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
    box.set_halign(Gtk.Align.CENTER)
    box.set_valign(Gtk.Align.CENTER)
    box.set_hexpand(True)
    box.set_vexpand(True)
    img = icon(icon_name, 34, "empty-icon")
    img.set_halign(Gtk.Align.CENTER)
    box.append(img)
    t = label(title, "empty-title", xalign=0.5)
    t.set_halign(Gtk.Align.CENTER)
    box.append(t)
    d = label(desc, "empty-desc", xalign=0.5, wrap=True)
    d.set_halign(Gtk.Align.CENTER)
    d.set_justify(Gtk.Justification.CENTER)
    box.append(d)
    return box


class ProgressBar(Gtk.ProgressBar):
    def __init__(self):
        super().__init__()
        self.add_css_class("nv-bar")
        self.set_show_text(False)
        self.set_valign(Gtk.Align.CENTER)
        self.set_hexpand(True)
