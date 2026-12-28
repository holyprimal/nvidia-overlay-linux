"""Background thumbnail generation (ffmpeg for videos, GdkPixbuf for images)."""
from __future__ import annotations

import queue
import threading

from gi.repository import GLib

from . import utils


class ThumbService:
    """Single background worker so the UI thread never blocks on ffmpeg."""

    def __init__(self):
        self._queue: queue.Queue = queue.Queue()
        self._cache: dict[tuple, str | None] = {}
        self._lock = threading.Lock()
        threading.Thread(target=self._work, name="thumb-worker", daemon=True).start()

    def _work(self):
        while True:
            item, callback = self._queue.get()
            key = (item["path"], item.get("mtime"), item.get("size"))
            result = utils.ensure_thumb(
                item["path"], item["kind"], item.get("mtime", 0), item.get("size", 0)
            )
            with self._lock:
                self._cache[key] = result
            GLib.idle_add(callback, result)

    def request(self, item: dict, thumb_widget):
        """Load the thumbnail for ``item`` into ``thumb_widget`` (main thread)."""
        key = (item["path"], item.get("mtime"), item.get("size"))
        with self._lock:
            if key in self._cache:
                cached = self._cache[key]
                if cached:
                    thumb_widget.set_path(cached)
                return
        def done(result, widget=thumb_widget):
            try:
                widget.set_path(result)
            except Exception:
                pass
            return False
        self._queue.put((item, done))
