"""Cairo-drawn NVIDIA-style icons, rendered to pixbufs (no SVG/theme dependency)."""
from __future__ import annotations

import math
import warnings

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")

from gi.repository import Gdk, Gtk  # noqa: E402


def _rgb(color: str):
    c = color.lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    return tuple(int(c[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def _rr(cr, x, y, w, h, r):
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def _circle(cr, cx, cy, r):
    cr.new_sub_path()
    cr.arc(cx, cy, r, 0, 2 * math.pi)


def _poly(cr, pts, close=False):
    cr.move_to(*pts[0])
    for p in pts[1:]:
        cr.line_to(*p)
    if close:
        cr.close_path()


_ICON_OFFSETS = {
    "photo-mode": (0.25, -0.5),
    "filter": (-0.25, -1.4),
    "mic": (0.25, 0.5),
    "home": (0.25, 0.8),
    "open": (0.0, 0.5),
    "video-capture": (0.7, 0.25),
    "bell": (0.25, 1.4),
    "reset": (0.5, 0.25),
    "chevron-left": (0.65, 0.25),
}


def _paint(cr, name: str, fg):
    cr.set_source_rgba(*fg)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    _dx, _dy = _ICON_OFFSETS.get(name, (0.0, 0.0))
    if _dx or _dy:
        cr.translate(_dx, _dy)

    def st(lw=1.9):
        cr.set_line_width(lw)
        cr.stroke()

    if name == "gallery":
        _rr(cr, 3, 8, 18, 12, 1.4)
        st()
        _poly(cr, [(3.2, 8), (4.4, 4.6), (20.8, 4.6), (21, 8)])
        st()
        for a, b in (((8.5, 4.6), (7, 8)), ((13.5, 4.6), (12, 8)), ((18, 4.6), (16.6, 8))):
            _poly(cr, [a, b])
            st()
        _poly(cr, [(4, 17.5), (8.5, 13), (11.5, 16), (14.5, 13), (20, 18)])
        st()
        _circle(cr, 7.2, 11.2, 1.0)
        cr.fill()
    elif name in ("record", "replay"):
        import math as _m
        a0, a1 = 0.80, -0.22 + 2 * _m.pi
        cr.arc(12, 12, 8.3, a0, a1)
        st(2.2)
        # arrow head at the end of the arc (upper right, pointing clockwise)
        th = -0.22
        px, py = 12 + 8.3 * _m.cos(th), 12 + 8.3 * _m.sin(th)
        tx, ty = -_m.sin(th), _m.cos(th)
        nx, ny = _m.cos(th), _m.sin(th)
        _poly(cr, [(px + tx * 3.8, py + ty * 3.8),
                   (px + nx * 2.5, py + ny * 2.5),
                   (px - nx * 2.5, py - ny * 2.5)], close=True)
        cr.fill()
        if name == "record":
            _circle(cr, 12, 12, 3.9)
            cr.fill()
        else:
            _circle(cr, 12, 12, 4.6)
            st(2.0)
            _circle(cr, 12, 12, 1.6)
            cr.fill()
    elif name == "screenshot":
        _rr(cr, 3, 4.8, 18, 14.6, 1.5)
        st()
        _circle(cr, 8.2, 9.5, 1.45)
        cr.fill()
        _poly(cr, [(3.6, 17.2), (9, 11.8), (12.8, 15.5), (16.2, 12.2), (20.4, 16.6)])
        st()
    elif name in ("photo-mode", "camera"):
        _poly(cr, [(3, 8.4), (6.4, 8.4), (7.9, 6), (16.1, 6), (17.6, 8.4), (21, 8.4),
                   (21, 19.4), (3, 19.4)], close=True)
        st()
        _circle(cr, 12, 13.6, 3.3)
        st()
    elif name == "photo-off":
        _poly(cr, [(3, 8.4), (6.4, 8.4), (7.9, 6), (16.1, 6), (17.6, 8.4), (21, 8.4),
                   (21, 19.4), (3, 19.4)], close=True)
        st()
        _circle(cr, 12, 13.6, 3.3)
        st()
        _poly(cr, [(4, 4.8), (20, 20.2)])
        st(2.2)
    elif name == "highlights":
        _rr(cr, 3, 8, 18, 12, 1.4)
        st()
        _poly(cr, [(3.2, 8), (4.4, 4.6), (20.8, 4.6), (21, 8)])
        st()
        for a, b in (((8.5, 4.6), (7, 8)), ((13.5, 4.6), (12, 8)), ((18, 4.6), (16.6, 8))):
            _poly(cr, [a, b])
            st()
        _poly(cr, [(10.2, 11.2), (15.2, 14), (10.2, 16.8)], close=True)
        cr.fill()
    elif name == "filter":
        _poly(cr, [(4, 7.5), (18.5, 7.5), (18.5, 20.5), (4, 20.5)], close=True)
        st()
        _poly(cr, [(12.5, 15.5), (20.5, 7.5)])
        st(2.4)
        _poly(cr, [(11.2, 16.8), (13.8, 16.2)])
        st(2.0)
    elif name == "mic":
        _rr(cr, 9, 2.8, 6, 11, 3)
        st()
        cr.arc_negative(12, 11.3, 6.6, math.pi, 0)
        st()
        _poly(cr, [(12, 17.9), (12, 21)])
        st()
        _poly(cr, [(8.2, 21), (15.8, 21)])
        st()
    elif name == "stats":
        _rr(cr, 3.5, 4.5, 17, 15, 1.6)
        st()
        for x, ytop in ((8.3, 11.2), (12, 8.4), (15.7, 6.2)):
            _poly(cr, [(x, 15.4), (x, ytop)])
            st(1.9)
    elif name == "keyboard":
        _rr(cr, 2, 5.8, 20, 12.4, 1.8)
        st()
        for x in (6.2, 9.4, 12.6, 15.8, 18.2):
            _circle(cr, x, 9.4, 0.75)
            cr.fill()
        for x in (6.2, 9.4, 12.6, 15.8, 18.2):
            _circle(cr, x, 12.4, 0.75)
            cr.fill()
        _poly(cr, [(8.2, 15.3), (15.8, 15.3)])
        st(1.8)
    elif name == "hud":
        _rr(cr, 3, 4.2, 18, 12.2, 1.4)
        st()
        _poly(cr, [(9, 19.8), (15, 19.8)])
        st()
        _poly(cr, [(12, 16.4), (12, 19.8)])
        st()
        _poly(cr, [(8, 13.2), (8, 11.2)])
        st(1.7)
        _poly(cr, [(12, 13.2), (12, 9.0)])
        st(1.7)
        _poly(cr, [(16, 13.2), (16, 10.2)])
        st(1.7)
    elif name == "bell":
        cr.move_to(12, 3.2)
        cr.curve_to(9.2, 3.2, 7.8, 5.6, 7.8, 8.8)
        cr.line_to(7.8, 13.2)
        cr.line_to(5.8, 15.6)
        cr.line_to(18.2, 15.6)
        cr.line_to(16.2, 13.2)
        cr.line_to(16.2, 8.8)
        cr.curve_to(16.2, 5.6, 14.8, 3.2, 12, 3.2)
        cr.close_path()
        st()
        _poly(cr, [(12, 2.0), (12, 3.4)])
        st(1.8)
        cr.arc(12, 17.2, 2.0, 0.15, math.pi - 0.15)
        st(1.9)
    elif name == "audio":
        for x, yk in ((6.2, 9.6), (12, 14.2), (17.8, 7.8)):
            _poly(cr, [(x, 4.8), (x, 19.2)])
            st(1.8)
            _circle(cr, x, yk, 2.3)
            cr.fill()
    elif name == "video-capture":
        _rr(cr, 2.8, 7.2, 11.4, 9.8, 1.4)
        st()
        _poly(cr, [(15.2, 11.0), (21.2, 7.4), (21.2, 16.8), (15.2, 13.2)], close=True)
        cr.fill()
    elif name == "files":
        for y in (5.6, 10.5, 15.4):
            _rr(cr, 3.4, y, 17.2, 2.9, 1.2)
            cr.fill()
    elif name == "folder":
        _poly(cr, [(2.8, 6.2), (9.2, 6.2), (11.2, 8.4), (21.2, 8.4), (21.2, 18.8), (2.8, 18.8)],
              close=True)
        cr.fill()
    elif name == "info":
        _circle(cr, 12, 12, 9.4)
        cr.fill()
        cr.save()
        cr.set_operator(cairo.OPERATOR_CLEAR)
        _rr(cr, 10.9, 6.6, 2.2, 7.4, 1.0)
        cr.fill()
        _circle(cr, 12, 16.6, 1.35)
        cr.fill()
        cr.restore()
    elif name == "reset":
        cr.arc(12, 12, 7.2, -2.2, math.pi * 0.72)
        st(1.9)
        _poly(cr, [(4.0, 4.6), (5.0, 9.6), (9.6, 7.6)])
        st(2.0)
    elif name == "chevron-down":
        _poly(cr, [(6.5, 9.5), (12, 15), (17.5, 9.5)])
        st(2.0)
    elif name == "play":
        _poly(cr, [(6.9, 4.8), (18.6, 12), (6.9, 19.2)], close=True)
        cr.fill()
    elif name == "stop":
        _rr(cr, 5.8, 5.8, 12.4, 12.4, 1.6)
        cr.fill()
    elif name == "save":
        _poly(cr, [(4, 4), (16.6, 4), (20, 7.4), (20, 20), (4, 20)], close=True)
        st()
        _poly(cr, [(7.8, 4), (7.8, 9.2), (15.5, 9.2), (15.5, 4)])
        st()
        _poly(cr, [(7.5, 13), (16.5, 13), (16.5, 18.2), (7.5, 18.2)], close=True)
        st()
    elif name == "close":
        _poly(cr, [(5.8, 5.8), (18.2, 18.2)])
        st(2.0)
        _poly(cr, [(18.2, 5.8), (5.8, 18.2)])
        st(2.0)
    elif name == "back":
        _poly(cr, [(19.5, 12), (5, 12)])
        st(2.0)
        _poly(cr, [(11.2, 5.8), (5, 12), (11.2, 18.2)])
        st(2.0)
    elif name == "chevron-right":
        _poly(cr, [(9, 5.2), (15.8, 12), (9, 18.8)])
        st(2.0)
    elif name == "chevron-left":
        _poly(cr, [(15, 5.2), (8.2, 12), (15, 18.8)])
        st(2.0)
    elif name == "gear":
        _circle(cr, 12, 12, 6.4)
        st()
        _circle(cr, 12, 12, 2.5)
        st()
        for k in range(8):
            a = math.radians(k * 45)
            _poly(cr, [(12 + 6.4 * math.cos(a), 12 + 6.4 * math.sin(a)),
                       (12 + 9.3 * math.cos(a), 12 + 9.3 * math.sin(a))])
            st(2.0)
    elif name == "check":
        _poly(cr, [(4.8, 12.6), (9.6, 17.4), (19.2, 6.8)])
        st(2.6)
    elif name == "home":
        _poly(cr, [(12, 2.8), (21.2, 11.2), (18.6, 11.2), (18.6, 20), (14, 20),
                   (14, 14.2), (10, 14.2), (10, 20), (5.4, 20), (5.4, 11.2), (2.8, 11.2)],
              close=True)
        cr.fill()
    elif name == "screen":
        _rr(cr, 3, 4.5, 18, 12.5, 1.5)
        st()
        _poly(cr, [(9, 20.5), (15, 20.5)])
        st()
        _poly(cr, [(12, 17), (12, 20.5)])
        st()
    elif name == "trash":
        _poly(cr, [(4.5, 6.8), (19.5, 6.8)])
        st()
        _poly(cr, [(9.2, 6.8), (9.2, 4.4), (14.8, 4.4), (14.8, 6.8)])
        st()
        _poly(cr, [(6.4, 6.8), (7.4, 20), (16.6, 20), (17.6, 6.8)])
        st()
        _poly(cr, [(10, 10.4), (10, 16.6)])
        st()
        _poly(cr, [(14, 10.4), (14, 16.6)])
        st()
    elif name == "open":
        _poly(cr, [(13.5, 4.5), (19.5, 4.5), (19.5, 10.5)])
        st()
        _poly(cr, [(19.5, 4.5), (11, 13)])
        st()
        _poly(cr, [(9, 6), (5, 6), (5, 19), (18, 19), (18, 15)])
        st()
    elif name == "pause":
        _rr(cr, 7, 5, 3.4, 14, 0.8)
        cr.fill()
        _rr(cr, 13.6, 5, 3.4, 14, 0.8)
        cr.fill()


_cache: dict[tuple, object] = {}


def render_pixbuf(name: str, size: int, color: str):
    key = (name, size, color)
    cached = _cache.get(key)
    if cached is not None:
        return cached
    px = max(1, int(size))
    short = name[3:] if name.startswith("nv-") else name
    if short.endswith("-symbolic"):
        short = short[: -len("-symbolic")]
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, px, px)
    cr = cairo.Context(surf)
    cr.scale(px / 24.0, px / 24.0)
    _paint(cr, short, _rgb(color))
    surf.flush()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        pb = Gdk.pixbuf_get_from_surface(surf, 0, 0, px, px)
    _cache[key] = pb
    return pb


class NvIcon(Gtk.Image):
    """Gtk.Image backed by a Cairo-rendered icon in a settable colour."""

    def __init__(self, name: str, size: int = 20, color: str = "#e6e6e6"):
        super().__init__()
        self._name = name
        self._size = size
        self._color = color
        self._apply()

    def _apply(self):
        self.set_from_pixbuf(render_pixbuf(self._name, self._size, self._color))
        self.set_pixel_size(self._size)

    def set_color(self, color: str):
        if color != self._color:
            self._color = color
            self._apply()

    def set_icon(self, name: str):
        if name != self._name:
            self._name = name
            self._apply()

    def get_icon_name(self):
        return self._name
