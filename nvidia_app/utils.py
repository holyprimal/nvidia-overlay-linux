"""Small shared helpers: formatting, capture listing, thumbnails."""
from __future__ import annotations

import hashlib
import os
import subprocess
import time
from datetime import datetime
from pathlib import Path

from . import config

VIDEO_EXTS = {".mp4", ".mkv", ".webm", ".mov", ".flv"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}

THUMB_W = 400
THUMB_H = 225

_duration_cache: dict[str, float | None] = {}


def human_size(num: float | int) -> str:
    try:
        num = float(num)
    except (TypeError, ValueError):
        return "—"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if num < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(num)} {unit}"
            return f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} TB"


def format_clock(seconds: float | int) -> str:
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def format_length(seconds: int) -> str:
    """'2:00' style length for labels."""
    seconds = max(0, int(seconds))
    m, s = divmod(seconds, 60)
    if m >= 60:
        h, m = divmod(m, 60)
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def format_date(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%b %d, %H:%M")


def timestamp_name(prefix: str, ext: str) -> str:
    return f"{prefix}_{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}{ext}"


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    for i in range(1, 1000):
        candidate = path.with_name(f"{path.stem}_{i}{path.suffix}")
        if not candidate.exists():
            return candidate
    return path


def ensure_capture_dir(capture_dir: str) -> str:
    """Create the capture folder if needed and return its absolute path."""
    path = Path(capture_dir).expanduser()
    path.mkdir(parents=True, exist_ok=True)
    return str(path)


def kind_for_path(path: str | Path) -> str | None:
    suffix = Path(path).suffix.lower()
    if suffix in VIDEO_EXTS:
        return "video"
    if suffix in IMAGE_EXTS:
        return "image"
    return None


def list_captures(capture_dir: str, limit: int | None = None) -> list[dict]:
    """All image/video captures in the capture folder, newest first."""
    try:
        entries = list(Path(capture_dir).iterdir())
    except OSError:
        return []
    items: list[dict] = []
    for path in entries:
        try:
            if not path.is_file() or path.name.startswith("."):
                continue
            kind = kind_for_path(path)
            if kind is None:
                continue
            st = path.stat()
        except OSError:
            continue
        # Sort by modification time, newest first. Files with a clock-skewed
        # future mtime fall back to ctime so they don't stay pinned on top of
        # newer captures.
        mtime = st.st_mtime
        if mtime > time.time() + 60:
            mtime = min(st.st_ctime, time.time())
        items.append(
            {
                "path": str(path),
                "name": path.name,
                "kind": kind,
                "ext": path.suffix.lower().lstrip("."),
                "size": st.st_size,
                "mtime": mtime,
            }
        )
    items.sort(key=lambda it: it["mtime"], reverse=True)
    if limit is not None:
        items = items[:limit]
    return items


def thumb_path(path: str, mtime: float, size: int) -> Path:
    key = f"{path}:{mtime}:{size}".encode()
    digest = hashlib.sha1(key).hexdigest()[:12]
    stem = Path(path).stem[:40].replace(" ", "_")
    return config.THUMB_DIR / f"{stem}-{digest}.png"


def _image_thumbnail(src: str, dst_tmp: str) -> bool:
    try:
        import gi

        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf

        pb = GdkPixbuf.Pixbuf.new_from_file(src)
        pw, ph = pb.get_width(), pb.get_height()
        if pw <= 0 or ph <= 0:
            return False
        scale = max(THUMB_W / pw, THUMB_H / ph)
        nw, nh = max(1, round(pw * scale)), max(1, round(ph * scale))
        scaled = pb.scale_simple(nw, nh, GdkPixbuf.InterpType.BILINEAR)
        dx = max(0, (nw - THUMB_W) // 2)
        dy = max(0, (nh - THUMB_H) // 2)
        cropped = scaled.new_subpixbuf(dx, dy, min(THUMB_W, nw), min(THUMB_H, nh))
        cropped.savev(dst_tmp, "png", [], [])
        return os.path.exists(dst_tmp) and os.path.getsize(dst_tmp) > 0
    except Exception:
        return False


def _video_thumbnail(src: str, dst_tmp: str) -> bool:
    vf = (
        f"scale={THUMB_W}:{THUMB_H}:force_original_aspect_ratio=increase,"
        f"crop={THUMB_W}:{THUMB_H}"
    )
    for seek in ("0.8", "0"):
        cmd = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-ss",
            seek,
            "-i",
            src,
            "-frames:v",
            "1",
            "-an",
            "-vf",
            vf,
            dst_tmp,
        ]
        try:
            res = subprocess.run(
                cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=25
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if res.returncode == 0 and os.path.exists(dst_tmp) and os.path.getsize(dst_tmp) > 0:
            return True
    return False


def ensure_thumb(path: str, kind: str, mtime: float = 0.0, size: int = 0) -> str | None:
    """Return a cached 400x225 PNG thumbnail for a capture, generating it if needed."""
    try:
        if not mtime or not size:
            st = os.stat(path)
            mtime, size = st.st_mtime, st.st_size
        target = thumb_path(path, mtime, size)
        if target.exists() and target.stat().st_size > 0:
            return str(target)
        config.THUMB_DIR.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f".{target.stem}.{os.getpid()}.{time.time_ns()}.png")
        ok = (
            _image_thumbnail(path, str(tmp))
            if kind == "image"
            else _video_thumbnail(path, str(tmp))
        )
        if ok:
            os.replace(tmp, target)
            return str(target)
        try:
            tmp.unlink()
        except OSError:
            pass
    except Exception:
        pass
    return None


def thumb_for_item(item: dict) -> str | None:
    return ensure_thumb(item["path"], item["kind"], item.get("mtime", 0), item.get("size", 0))


def probe_duration(path: str) -> float | None:
    if path in _duration_cache:
        return _duration_cache[path]
    duration: float | None = None
    try:
        res = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=nw=1:nk=1",
                path,
            ],
            capture_output=True,
            text=True,
            timeout=8,
        )
        if res.returncode == 0:
            duration = float(res.stdout.strip().splitlines()[0])
    except Exception:
        duration = None
    _duration_cache[path] = duration
    return duration


def count_files(capture_dir: str) -> tuple[int, int]:
    """(videos, images) in the capture folder."""
    items = list_captures(capture_dir)
    return (
        sum(1 for it in items if it["kind"] == "video"),
        sum(1 for it in items if it["kind"] == "image"),
    )
