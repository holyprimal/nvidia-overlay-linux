"""Control of gpu-screen-recorder (Flatpak build) via its IPC socket.

One persistent recorder process provides the Instant Replay rolling buffer.
Regular recordings are started inside that same process with ``-ro``
(start-replay-recording / stop-replay-recording).  When Instant Replay is off,
regular recordings run in a standalone gpu-screen-recorder process instead.
"""
from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import threading
import time
from pathlib import Path

from . import config, utils

QUALITY_CODECS = {"auto": None, "h264": "h264", "hevc": "hevc"}


class GsrError(Exception):
    """Human-readable gpu-screen-recorder error."""


class GsrController:
    def __init__(self, get_settings):
        self._get_settings = get_settings
        self._lock = threading.RLock()

        self.replay_proc: subprocess.Popen | None = None
        self.replay_sock: Path | None = None
        self.replay_started: float | None = None

        self.standalone_proc: subprocess.Popen | None = None
        self.standalone_sock: Path | None = None

        self.recording: bool = False
        self.recording_mode: str | None = None  # "replay" | "standalone"
        self.recording_paused: bool = False
        self.recording_started: float | None = None
        self._stopping_replay = False

    # ------------------------------------------------------------------ state
    @property
    def settings(self) -> dict:
        return self._get_settings()

    def is_replay_running(self) -> bool:
        return (
            self.replay_proc is not None
            and self.replay_proc.poll() is None
            and self.replay_sock is not None
        )

    @property
    def replay_proc_alive(self) -> bool:
        return self.replay_proc is not None and self.replay_proc.poll() is None

    # ------------------------------------------------------------------ helpers
    def _log_tail(self, lines: int = 8) -> str:
        try:
            with open(config.GSR_LOG_PATH, "r", encoding="utf-8", errors="replace") as fh:
                content = fh.read().splitlines()
        except OSError:
            return ""
        tail = [ln for ln in content if ln.strip()][-lines:]
        return "\n".join(tail)

    def _error_from_log(self, offset: int) -> str:
        try:
            with open(config.GSR_LOG_PATH, "r", encoding="utf-8", errors="replace") as fh:
                fh.seek(offset)
                lines = [ln.strip() for ln in fh.read().splitlines() if ln.strip()]
        except OSError:
            lines = []
        errors = [ln for ln in lines if "error" in ln.lower()]
        if errors:
            text = errors[-1]
            # gsr prefixes messages with "gsr error: "
            if text.lower().startswith("gsr error:"):
                text = text[len("gsr error:"):].strip()
            return text[:400]
        return lines[-1][:400] if lines else "gpu-screen-recorder exited unexpectedly"

    def _common_args(self) -> list[str]:
        s = self.settings
        args = [
            "-w",
            str(s.get("monitor") or "screen"),
            "-f",
            str(s["fps"]),
            "-q",
            str(s["quality"]),
            "-c",
            "mp4",
            "-cursor",
            "yes" if s.get("cursor", True) else "no",
        ]
        codec = QUALITY_CODECS.get(s.get("codec", "auto"))
        if codec:
            args += ["-k", codec]
        if s.get("audio_output", True):
            args += ["-a", "default_output"]
        if s.get("audio_input", False):
            dev = str(s.get("audio_input_device") or "").strip()
            args += ["-a", (f"device:{dev}" if dev else "default_input")]
        return args

    def _spawn(self, args: list[str]) -> tuple[subprocess.Popen, int]:
        """Start a gpu-screen-recorder Flatpak process; return (proc, log_offset)."""
        config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cmd = [
            "flatpak",
            "run",
            "--command=" + config.GSR_FLATPAK_COMMAND,
            config.GSR_FLATPAK_ID,
            *args,
        ]
        try:
            offset = config.GSR_LOG_PATH.stat().st_size
        except OSError:
            offset = 0
        try:
            log = open(config.GSR_LOG_PATH, "ab", buffering=0)
        except OSError:
            log = None
        try:
            if log is not None:
                header = f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} gsr {' '.join(args)} ===\n"
                log.write(header.encode())
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=log if log is not None else subprocess.DEVNULL,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                close_fds=True,
            )
        except FileNotFoundError as exc:
            raise GsrError(f"flatpak not found: {exc}") from exc
        finally:
            if log is not None:
                log.close()
        return proc, offset

    def _wait_socket(self, sock: Path, proc: subprocess.Popen, offset: int, timeout: float = 15.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                # Give the log a moment to flush.
                time.sleep(0.1)
                raise GsrError(self._error_from_log(offset))
            if sock.exists():
                # Make sure the recorder is actually serving it.
                try:
                    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    s.settimeout(0.5)
                    s.connect(str(sock))
                    s.close()
                    return
                except OSError:
                    pass
            time.sleep(0.05)
        self._kill_proc(proc)
        raise GsrError("GPU Screen Recorder did not start in time (see ~/.cache/nvidia-app/gsr.log)")

    def _kill_proc(self, proc: subprocess.Popen | None) -> None:
        if proc is None:
            return
        if proc.poll() is not None:
            return
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.terminate()
            except OSError:
                pass
        try:
            proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                try:
                    proc.kill()
                except OSError:
                    pass
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass

    def _wait_exit(self, proc: subprocess.Popen, timeout: float = 8.0) -> None:
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self._kill_proc(proc)

    def _unlink(self, sock: Path | None) -> None:
        if sock is None:
            return
        try:
            sock.unlink()
        except OSError:
            pass

    @staticmethod
    def _ipc(sock: Path, name: str, data=None, timeout: float = 120.0):
        if not sock or not sock.exists():
            raise GsrError("gpu-screen-recorder IPC socket is not available")
        try:
            conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            conn.settimeout(timeout)
            conn.connect(str(sock))
        except OSError as exc:
            raise GsrError(f"Could not talk to gpu-screen-recorder: {exc}") from exc
        try:
            request: dict = {"id": 1, "name": name}
            if data is not None:
                request["data"] = data
            conn.sendall((json.dumps(request) + "\n").encode("utf-8"))
            buffer = b""
            while b"\n" not in buffer:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                buffer += chunk
        except socket.timeout as exc:
            raise GsrError(f"gpu-screen-recorder did not answer '{name}' in time") from exc
        except OSError as exc:
            raise GsrError(f"gpu-screen-recorder IPC error: {exc}") from exc
        finally:
            try:
                conn.close()
            except OSError:
                pass
        if not buffer.strip():
            raise GsrError(f"gpu-screen-recorder closed the connection on '{name}'")
        try:
            reply = json.loads(buffer.split(b"\n", 1)[0].decode("utf-8", "replace"))
        except json.JSONDecodeError as exc:
            raise GsrError(f"Invalid reply from gpu-screen-recorder: {buffer[:120]!r}") from exc
        if reply.get("result") != "ok":
            raise GsrError(str(reply.get("data") or f"gpu-screen-recorder rejected '{name}'"))
        return reply.get("data")

    # ------------------------------------------------------------------ replay
    def start_replay(self) -> None:
        with self._lock:
            if self.is_replay_running():
                return
            self._stopping_replay = False
            s = self.settings
            capture_dir = utils.ensure_capture_dir(s["capture_dir"])
            sock = config.CACHE_DIR / "gsr-replay.sock"
            self._unlink(sock)
            args = self._common_args() + [
                "-r",
                str(s["replay_seconds"]),
                "-replay-storage",
                str(s["replay_storage"]),
                # Clear the buffer after every save so consecutive saves only
                # contain footage recorded since the previous save.
                "-restart-replay-on-save",
                "yes",
                "-o",
                capture_dir,
                "-ro",
                capture_dir,
                "-ipc",
                str(sock),
            ]
            proc, offset = self._spawn(args)
            try:
                self._wait_socket(sock, proc, offset)
            except Exception:
                self._unlink(sock)
                raise
            self.replay_proc = proc
            self.replay_sock = sock
            self.replay_started = time.time()

    def stop_replay(self) -> None:
        with self._lock:
            self._stopping_replay = True
            proc, sock = self.replay_proc, self.replay_sock
            try:
                if proc is not None and proc.poll() is None and sock is not None:
                    try:
                        # In replay mode 'stop' stops without saving.
                        self._ipc(sock, "stop", timeout=15)
                    except GsrError:
                        pass
                    self._wait_exit(proc, timeout=8)
                elif proc is not None:
                    self._kill_proc(proc)
            finally:
                self._unlink(sock)
                self.replay_proc = None
                self.replay_sock = None
                self.replay_started = None
                self._stopping_replay = False

    def save_replay(self, seconds: int | None = None) -> str:
        with self._lock:
            if not self.is_replay_running():
                raise GsrError(
                    "Instant Replay is off — press Alt+Shift+F10 or enable it in the overlay"
                )
            data = None
            if seconds:
                try:
                    seconds = int(seconds)
                except (TypeError, ValueError):
                    raise GsrError("Replay length must be a number of seconds")
                if seconds <= 0:
                    raise GsrError("Replay length must be greater than zero")
                data = {"seconds": seconds}
            result = self._ipc(self.replay_sock, "save-replay", data, timeout=240)
            if not isinstance(result, str) or not result:
                raise GsrError("gpu-screen-recorder did not return a saved replay path")
            return result

    # --------------------------------------------------------------- recording
    def start_recording(self) -> None:
        with self._lock:
            if self.recording:
                return
            s = self.settings
            capture_dir = utils.ensure_capture_dir(s["capture_dir"])
            if self.is_replay_running():
                self._ipc(self.replay_sock, "start-replay-recording", timeout=15)
                self.recording = True
                self.recording_mode = "replay"
                self.recording_paused = False
                self.recording_started = time.time()
                return

            sock = config.CACHE_DIR / "gsr-record.sock"
            self._unlink(sock)
            target = utils.unique_path(
                Path(capture_dir) / utils.timestamp_name("Video", ".mp4")
            )
            args = self._common_args() + [
                "-o",
                str(target),
                "-ipc",
                str(sock),
            ]
            proc, offset = self._spawn(args)
            try:
                self._wait_socket(sock, proc, offset)
            except Exception:
                self._unlink(sock)
                raise
            self.standalone_proc = proc
            self.standalone_sock = sock
            self.recording = True
            self.recording_mode = "standalone"
            self.recording_paused = False
            self.recording_started = time.time()

    def stop_recording(self) -> str:
        with self._lock:
            if not self.recording:
                raise GsrError("Not recording")
            mode = self.recording_mode
            self.recording = False
            self.recording_paused = False
            self.recording_started = None
            self.recording_mode = None
            try:
                if mode == "replay":
                    result = self._ipc(
                        self.replay_sock, "stop-replay-recording", timeout=240
                    )
                else:
                    result = self._ipc(self.standalone_sock, "stop", timeout=240)
            finally:
                if mode == "standalone":
                    proc, sock = self.standalone_proc, self.standalone_sock
                    if proc is not None:
                        self._wait_exit(proc, timeout=8)
                    self._unlink(sock)
                    self.standalone_proc = None
                    self.standalone_sock = None
            if not isinstance(result, str) or not result:
                raise GsrError("gpu-screen-recorder did not return a saved recording path")
            return result

    def set_paused(self, paused: bool) -> None:
        with self._lock:
            if not self.recording:
                raise GsrError("Not recording")
            if self.recording_mode != "standalone":
                raise GsrError("Pause is only available when Instant Replay is off")
            self._ipc(self.standalone_sock, "set-paused", bool(paused), timeout=10)
            self.recording_paused = bool(paused)

    # ---------------------------------------------------------------- health
    def check_health(self) -> list[dict]:
        """Detect recorder processes that died unexpectedly (call from main thread)."""
        events: list[dict] = []
        with self._lock:
            proc = self.replay_proc
            if proc is not None and proc.poll() is not None and not self._stopping_replay:
                sock = self.replay_sock
                self.replay_proc = None
                self.replay_sock = None
                self.replay_started = None
                self._unlink(sock)
                if self.recording and self.recording_mode == "replay":
                    self.recording = False
                    self.recording_mode = None
                    self.recording_started = None
                    self.recording_paused = False
                events.append(
                    {
                        "kind": "replay_crashed",
                        "error": self._error_from_log(max(0, config.GSR_LOG_PATH.stat().st_size - 4000))
                        if config.GSR_LOG_PATH.exists()
                        else "gpu-screen-recorder exited unexpectedly",
                    }
                )

            proc = self.standalone_proc
            if proc is not None and proc.poll() is not None and self.recording and self.recording_mode == "standalone":
                sock = self.standalone_sock
                self.standalone_proc = None
                self.standalone_sock = None
                self.recording = False
                self.recording_mode = None
                self.recording_started = None
                self.recording_paused = False
                self._unlink(sock)
                events.append(
                    {
                        "kind": "recording_crashed",
                        "error": self._error_from_log(max(0, config.GSR_LOG_PATH.stat().st_size - 4000))
                        if config.GSR_LOG_PATH.exists()
                        else "gpu-screen-recorder exited unexpectedly",
                    }
                )
        return events

    def shutdown(self) -> None:
        with self._lock:
            try:
                if self.recording:
                    self.stop_recording()
            except Exception:
                pass
            try:
                self.stop_replay()
            except Exception:
                pass
            if self.standalone_proc is not None:
                self._kill_proc(self.standalone_proc)
                self.standalone_proc = None
            self._unlink(self.standalone_sock)
            self.standalone_sock = None
