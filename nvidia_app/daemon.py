"""NVIDIA App daemon: owns recorder state, settings, IPC server and the UI."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import threading
import time
import traceback
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gtk4LayerShell", "1.0")

from gi.repository import GLib, Gtk  # noqa: E402

from . import config, gpu, shortcuts, utils  # noqa: E402
from .gsr import GsrController, GsrError  # noqa: E402


def log(*args) -> None:
    print(f"[{time.strftime('%H:%M:%S')}]", *args, flush=True)


class IpcServer(threading.Thread):
    """Tiny newline-delimited JSON server on a Unix socket."""

    def __init__(self, path: Path, handler):
        super().__init__(daemon=True, name="nvidia-app-ipc")
        self.path = Path(path)
        self.handler = handler
        self._sock: socket.socket | None = None
        self._stop = threading.Event()

    def run(self):
        try:
            self.path.unlink()
        except OSError:
            pass
        self.path.parent.mkdir(parents=True, exist_ok=True)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            srv.bind(str(self.path))
            os.chmod(str(self.path), 0o600)
            srv.listen(32)
            srv.settimeout(0.5)
        except OSError as exc:
            log("IPC server failed to start:", exc)
            return
        self._sock = srv
        log("IPC listening on", self.path)
        while not self._stop.is_set():
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket):
        try:
            conn.settimeout(15)
            data = b""
            while b"\n" not in data and len(data) < 262144:
                chunk = conn.recv(8192)
                if not chunk:
                    break
                data += chunk
            if not data.strip():
                return
            try:
                req = json.loads(data.split(b"\n", 1)[0].decode("utf-8"))
                if not isinstance(req, dict):
                    req = {}
            except Exception:
                req = {}
            try:
                reply = self.handler(req) or {}
                if "ok" not in reply:
                    reply["ok"] = True
            except Exception as exc:
                log("handler error:", traceback.format_exc())
                reply = {"ok": False, "error": str(exc)}
            conn.sendall((json.dumps(reply, default=str) + "\n").encode("utf-8"))
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def close(self):
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        try:
            self.path.unlink()
        except OSError:
            pass


class Daemon:
    def __init__(self):
        config.ensure_dirs()
        self.settings = config.load_config()
        self.op_lock = threading.RLock()
        self._screenshot_lock = threading.Lock()
        self.ctrl = GsrController(lambda: self.settings)
        self.capture_seq = 0
        self.gpu_info = gpu.query_gpu()
        self._gpu_querying = False
        self._last_gpu_poll = 0.0
        self.last_error: str | None = None
        self.audio_inputs: list[tuple[str, str]] = []
        self._last_log_time = 0.0
        self.loop: GLib.MainLoop | None = None
        self._quitting = False

        from . import ui_app  # imported late so layer-shell preload is done

        self.ui = ui_app.AppUI(self)
        self.server = IpcServer(config.DAEMON_SOCKET, self.handle_request)
        self.ui.update(self.get_state())

    # ------------------------------------------------------------------ lifecycle
    def start(self):
        self.server.start()
        threading.Thread(target=self._load_audio_inputs, daemon=True).start()
        GLib.timeout_add(60, self._startup)
        GLib.timeout_add(500, self._tick)

    def _load_audio_inputs(self):
        try:
            res = subprocess.run(
                ["flatpak", "run", "--command=" + config.GSR_FLATPAK_COMMAND,
                 config.GSR_FLATPAK_ID, "--list-audio-devices"],
                capture_output=True, text=True, timeout=20,
            )
            inputs = []
            for line in res.stdout.splitlines():
                if "|" not in line:
                    continue
                name, desc = line.split("|", 1)
                name = name.strip()
                if name.startswith(("alsa_input.", "bluez_input.", "phone_mic")) and ".monitor" not in name:
                    inputs.append((name, desc.strip()))
            if inputs:
                self.audio_inputs = inputs
                self.refresh_async()
        except Exception:
            pass

    def _startup(self):
        if self.settings.get("replay_on_startup", True) and not self.ctrl.is_replay_running():
            threading.Thread(target=self._startup_replay, daemon=True).start()
        return False

    def _startup_replay(self):
        with self.op_lock:
            if self.ctrl.is_replay_running() or self.ctrl.recording:
                return
            try:
                self.ctrl.start_replay()
                log("Instant Replay buffer started")
                self.refresh_async()
            except Exception as exc:
                self.last_error = str(exc)
                log("startup replay failed:", exc)
                self.toast_from_thread(
                    "Instant Replay couldn't start", str(exc), "error", duration=9000
                )
                self.refresh_async()

    def request_quit(self):
        GLib.idle_add(self._quit_main)

    def _quit_main(self):
        if self._quitting:
            return False
        self._quitting = True
        log("shutting down")
        try:
            self.ctrl.shutdown()
        except Exception:
            log("ctrl shutdown error:", traceback.format_exc())
        try:
            self.server.close()
        except Exception:
            pass
        try:
            self.ui.shutdown()
        except Exception:
            pass
        if self.loop is not None:
            self.loop.quit()
        return False

    # ------------------------------------------------------------------ state
    def get_state(self) -> dict:
        now = time.time()
        c = self.ctrl
        rec_start = c.recording_started
        replay_start = c.replay_started
        replay_running = c.is_replay_running()
        return {
            "recording": bool(c.recording),
            "recording_mode": c.recording_mode,
            "recording_paused": bool(c.recording_paused),
            "recording_seconds": int(now - rec_start) if c.recording and rec_start else 0,
            "replay_running": replay_running,
            "replay_elapsed": int(now - replay_start) if replay_running and replay_start else 0,
            "overlay_visible": bool(self.ui.overlay_visible),
            "settings": dict(self.settings),
            "gpu": self.gpu_info,
            "capture_seq": self.capture_seq,
            "last_error": self.last_error,
            "version": config.VERSION,
        }

    def refresh_ui(self):
        """Must run on the GTK main thread."""
        try:
            self.ui.update(self.get_state())
        except Exception:
            log("refresh_ui error:", traceback.format_exc())

    def refresh_async(self):
        GLib.idle_add(self.refresh_ui)

    def toast_from_thread(self, title: str, body: str = "", kind: str = "info",
                          thumb: str | None = None, duration: int = 4500,
                          click_path: str | None = None):
        GLib.idle_add(
            self.ui.show_toast, title, body, kind, thumb, duration, click_path
        )

    def _run_on_main_sync(self, fn, timeout: float = 4.0):
        event = threading.Event()
        box: dict = {}

        def runner():
            try:
                box["result"] = fn()
            except Exception as exc:  # pragma: no cover
                box["error"] = exc
            finally:
                event.set()
            return False

        GLib.idle_add(runner)
        if not event.wait(timeout):
            raise GsrError("UI did not respond in time")
        if "error" in box:
            raise box["error"]
        return box.get("result")

    # ------------------------------------------------------------------ operations
    def _after_change(self):
        self.refresh_async()

    def op_toggle_record(self) -> dict:
        with self.op_lock:
            if self.ctrl.recording:
                path = self.ctrl.stop_recording()
                self.capture_seq += 1
                self.last_error = None
                self.refresh_async()
                self.toast_from_thread("Recording saved", "", "record", click_path=path)
                return {"path": path, "recording": False}
            self.ctrl.start_recording()
            self.last_error = None
            self.refresh_async()
            self.toast_from_thread("Recording has started", "", "record")
            return {"recording": True}

    def op_start_record(self) -> dict:
        with self.op_lock:
            if self.ctrl.recording:
                return {"recording": True}
        return self.op_toggle_record()

    def op_stop_record(self) -> dict:
        with self.op_lock:
            if not self.ctrl.recording:
                raise GsrError("Not recording")
        return self.op_toggle_record()

    def op_set_replay(self, active: bool) -> dict:
        with self.op_lock:
            if active:
                if self.ctrl.is_replay_running():
                    return {"replay_running": True}
                if self.ctrl.recording:
                    raise GsrError("Stop recording before turning on Instant Replay")
                self.ctrl.start_replay()
                self.last_error = None
                self.refresh_async()
                self.toast_from_thread("Instant Replay is on", "", "replay")
                return {"replay_running": True}

            if not self.ctrl.is_replay_running():
                self.refresh_async()
                return {"replay_running": False}
            saved = None
            if self.ctrl.recording:
                if self.ctrl.recording_mode == "replay":
                    saved = self.ctrl.stop_recording()
                    self.capture_seq += 1
                else:
                    raise GsrError("Stop recording before turning off Instant Replay")
            self.ctrl.stop_replay()
            self.last_error = None
            self.refresh_async()
            body = "Rolling buffer stopped"
            if saved:
                body = f"Recording saved as {os.path.basename(saved)} · buffer stopped"
            self.toast_from_thread("Instant Replay is off", "", "replay")
            return {"replay_running": False, "saved": saved}

    def op_toggle_replay(self) -> dict:
        with self.op_lock:
            active = not self.ctrl.is_replay_running()
        return self.op_set_replay(active)

    def op_save_replay(self, seconds=None) -> dict:
        if seconds is not None:
            try:
                seconds = int(seconds)
            except (TypeError, ValueError):
                raise GsrError("Replay length must be a number of seconds")
        with self.op_lock:
            path = self.ctrl.save_replay(seconds)
            self.capture_seq += 1
            self.last_error = None
            self.refresh_async()
            self.toast_from_thread("Instant Replay saved", "", "replay", click_path=path)
            return {"path": path}

    def op_toggle_pause(self) -> dict:
        with self.op_lock:
            if not self.ctrl.recording:
                raise GsrError("Not recording")
            paused = not self.ctrl.recording_paused
            self.ctrl.set_paused(paused)
            self.refresh_async()
            self.toast_from_thread(
                "Recording paused" if paused else "Recording resumed", "",
                "info", duration=2000,
            )
            return {"paused": paused}

    def op_apply_settings(self, patch: dict | None) -> dict:
        patch = patch or {}
        with self.op_lock:
            old = dict(self.settings)
            candidate = dict(old)
            candidate.update(patch)
            new = config.normalize(candidate)

            capture_path = Path(new["capture_dir"]).expanduser()
            try:
                capture_path.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise GsrError(f"Can't use capture folder: {exc}")
            if not os.access(capture_path, os.W_OK | os.X_OK):
                raise GsrError(f"Capture folder is not writable: {capture_path}")
            new["capture_dir"] = str(capture_path)

            capture_changed = any(
                old.get(k) != new.get(k) for k in config.CAPTURE_KEYS
            )
            self.settings = new
            config.save_config(new)
            if old.get("capture_dir") != new.get("capture_dir"):
                self.capture_seq += 1

            restarted = False
            note = None
            if capture_changed and self.ctrl.is_replay_running():
                if self.ctrl.recording:
                    note = "Restart Instant Replay after you stop recording to apply all changes"
                else:
                    self.ctrl.stop_replay()
                    try:
                        self.ctrl.start_replay()
                        restarted = True
                    except Exception as exc:
                        # roll back capture-affecting settings and restore old buffer
                        for key in config.CAPTURE_KEYS:
                            new[key] = old[key]
                        self.settings = new
                        config.save_config(new)
                        try:
                            self.ctrl.start_replay()
                        except Exception:
                            pass
                        self.refresh_async()
                        raise GsrError(f"Couldn't apply settings: {exc}")

            self.last_error = None
            self.refresh_async()
            return {
                "settings": dict(new),
                "restarted_replay": restarted,
                "note": note,
            }

    def op_toggle_mic(self) -> dict:
        with self.op_lock:
            active = not bool(self.settings.get("audio_input", False))
            result = self.op_apply_settings({"audio_input": active})
            self.toast_from_thread(
                "Microphone is on" if active else "Microphone is off", "", "mic", duration=2400
            )
            return result

    def op_toggle_stats(self) -> dict:
        return self.op_apply_settings(
            {"stats_enabled": not bool(self.settings.get("stats_enabled", False))}
        )

    def op_set_stats(self, active: bool) -> dict:
        if bool(self.settings.get("stats_enabled", False)) == bool(active):
            return {"settings": dict(self.settings)}
        return self.op_apply_settings({"stats_enabled": bool(active)})

    def op_cycle_stats(self) -> dict:
        with self.op_lock:
            order = ["basic", "advanced", "custom"]
            cur = self.settings.get("stats_view", "basic")
            nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else "basic"
            return self.op_apply_settings({"stats_view": nxt, "stats_enabled": True})

    def op_toggle_logging(self) -> dict:
        return self.op_apply_settings(
            {"stats_logging": not bool(self.settings.get("stats_logging", False))}
        )

    def op_set_keybind(self, action, key=None) -> dict:
        action = str(action or "")
        if action not in shortcuts.DEFAULTS:
            raise GsrError(f"Unknown shortcut action: {action}")
        if isinstance(key, str):
            key = key.strip()
            if not key or key.lower() == "none":
                key = None
        else:
            key = None
        if key is not None:
            if len(key) > 64 or any(ch in key for ch in ' \t\r\n{}";'):
                raise GsrError("Invalid key combination")
        with self.op_lock:
            overrides = dict(self.settings.get("keybinds") or {})
            overrides[action] = key
            bindings = shortcuts.resolve(overrides)
            dup = shortcuts.duplicate_action(bindings, action, key)
            if dup:
                raise GsrError(f"{key} is already used by '{shortcuts.TITLES.get(dup, dup)}'")
            try:
                shortcuts.apply_bindings(bindings)
            except Exception as exc:
                raise GsrError(str(exc))
            return self.op_apply_settings({"keybinds": overrides})

    def op_reset_keybinds(self) -> dict:
        with self.op_lock:
            bindings = shortcuts.resolve({})
            try:
                shortcuts.apply_bindings(bindings)
            except Exception as exc:
                raise GsrError(str(exc))
            return self.op_apply_settings({"keybinds": {}})

    def _capture_shot(self) -> str:
        capture_dir = utils.ensure_capture_dir(self.settings["capture_dir"])
        path = utils.unique_path(
            Path(capture_dir) / utils.timestamp_name("Screenshot", ".png")
        )
        last_err = ""
        try:
            res = subprocess.run(
                [
                    "niri", "msg", "action", "screenshot-screen",
                    "--write-to-disk", "true",
                    "--path", str(path),
                    "--show-pointer", "false",
                ],
                capture_output=True, text=True, timeout=15,
            )
            if res.returncode != 0:
                last_err = (res.stderr or res.stdout).strip()
        except Exception as exc:
            last_err = str(exc)
        for _ in range(60):
            if path.exists() and path.stat().st_size > 0:
                break
            time.sleep(0.05)
        if not (path.exists() and path.stat().st_size > 0):
            # Fallback: grim (wlr-screencopy)
            try:
                res = subprocess.run(
                    ["grim", str(path)], capture_output=True, text=True, timeout=15
                )
                if res.returncode != 0 and not last_err:
                    last_err = (res.stderr or "").strip()
            except Exception as exc:
                last_err = last_err or str(exc)
        if not (path.exists() and path.stat().st_size > 0):
            raise GsrError(last_err or "Screenshot failed")
        return str(path)

    def op_screenshot(self) -> dict:
        if not self._screenshot_lock.acquire(blocking=False):
            raise GsrError("A screenshot is already being taken")
        try:
            self._run_on_main_sync(self.ui.hide_for_capture)
            time.sleep(0.22)
            path = None
            err = None
            try:
                path = self._capture_shot()
            except Exception as exc:
                err = exc
            finally:
                try:
                    self._run_on_main_sync(self.ui.end_capture)
                except Exception:
                    log("end_capture error:", traceback.format_exc())
            if err is not None:
                self.refresh_async()
                raise GsrError(str(err))
            self.capture_seq += 1
            self.last_error = None
            self.refresh_async()
            self.toast_from_thread("Screenshot saved", "", "screenshot", click_path=path)
            return {"path": path}
        finally:
            self._screenshot_lock.release()

    # ------------------------------------------------------------------ UI callbacks (main thread)
    def run_async(self, fn, *args):
        def worker():
            self._safe_op(fn, *args)
        threading.Thread(target=worker, daemon=True).start()

    def _safe_op(self, fn, *args):
        try:
            res = fn(*args)
            return True, res
        except Exception as exc:
            msg = str(exc) or exc.__class__.__name__
            self.last_error = msg
            log("operation failed:", fn.__name__, msg)
            self.refresh_async()
            self.toast_from_thread("Something went wrong", msg, "error", duration=7000)
            return False, msg

    def ui_toggle_record(self):
        self.run_async(self.op_toggle_record)

    def ui_set_replay(self, active: bool):
        self.run_async(self.op_set_replay, bool(active))

    def ui_toggle_replay(self):
        self.run_async(self.op_toggle_replay)

    def ui_save_replay(self, seconds=None):
        self.run_async(self.op_save_replay, seconds)

    def ui_toggle_pause(self):
        self.run_async(self.op_toggle_pause)

    def ui_screenshot(self):
        self.run_async(self.op_screenshot)

    def ui_apply_settings(self, patch: dict):
        self.run_async(self.op_apply_settings, dict(patch))

    def ui_set_mic(self, active: bool):
        self.run_async(self.op_apply_settings, {"audio_input": bool(active)})

    def ui_toggle_mic(self):
        self.run_async(self.op_toggle_mic)

    def ui_toggle_stats(self):
        self.run_async(self.op_toggle_stats)

    def ui_set_stats(self, active: bool):
        self.run_async(self.op_set_stats, bool(active))

    def ui_cycle_stats(self):
        self.run_async(self.op_cycle_stats)

    def ui_set_keybind(self, action: str, key: str | None):
        self.run_async(self.op_set_keybind, action, key)

    def ui_reset_keybinds(self):
        self.run_async(self.op_reset_keybinds)

    def ui_toggle_logging(self):
        self.run_async(self.op_toggle_logging)

    def ui_toggle_overlay(self, page: str | None = None):
        self.ui.toggle_overlay(page)

    def ui_open_overlay(self, page: str | None = None):
        self.ui.show_overlay(page)

    def ui_close_overlay(self):
        self.ui.hide_overlay()

    def ui_open_path(self, path: str):
        self.ui.open_path(path)

    def ui_open_folder(self):
        self.ui.open_folder(self.settings["capture_dir"])

    def ui_delete_capture(self, path: str):
        name = os.path.basename(path)
        try:
            os.remove(path)
        except OSError as exc:
            self.ui.show_toast("Couldn't delete", str(exc), kind="error")
            return
        self.capture_seq += 1
        self.refresh_async()
        self.ui.show_toast("Capture deleted", name, "info", duration=2200)

    # ------------------------------------------------------------------ IPC dispatch (worker threads)
    def handle_request(self, req: dict) -> dict:
        cmd = str(req.get("cmd") or "")
        page = req.get("page")
        if not isinstance(page, str):
            page = None

        if cmd == "ping":
            return {"ok": True, "version": config.VERSION}
        if cmd == "status":
            return {"ok": True, "data": self.get_state()}
        if cmd == "toggle-overlay":
            GLib.idle_add(self._idle_toggle_overlay, page)
            return {"ok": True}
        if cmd == "overlay":
            GLib.idle_add(self._idle_show_overlay, page)
            return {"ok": True}
        if cmd == "close-overlay":
            GLib.idle_add(self._idle_close_overlay)
            return {"ok": True}
        if cmd == "open":
            GLib.idle_add(self._idle_show_overlay, page)
            return {"ok": True}
        if cmd == "close-window":
            GLib.idle_add(self._idle_close_overlay)
            return {"ok": True}
        if cmd == "open-folder":
            GLib.idle_add(self.ui.open_folder, self.settings["capture_dir"])
            return {"ok": True}
        if cmd == "quit":
            GLib.idle_add(self._quit_main)
            return {"ok": True}
        if cmd == "version":
            return {"ok": True, "version": config.VERSION}

        if cmd == "toggle-record":
            return self._reply(self._safe_op(self.op_toggle_record))
        if cmd == "start-record":
            return self._reply(self._safe_op(self.op_start_record))
        if cmd == "stop-record":
            return self._reply(self._safe_op(self.op_stop_record))
        if cmd == "toggle-pause":
            return self._reply(self._safe_op(self.op_toggle_pause))
        if cmd == "toggle-mic":
            return self._reply(self._safe_op(self.op_toggle_mic))
        if cmd == "toggle-replay":
            return self._reply(self._safe_op(self.op_toggle_replay))
        if cmd in ("set-replay", "replay-on", "replay-off"):
            if cmd == "replay-on":
                active = True
            elif cmd == "replay-off":
                active = False
            else:
                active = bool(req.get("active"))
            return self._reply(self._safe_op(self.op_set_replay, active))
        if cmd == "save-replay":
            return self._reply(self._safe_op(self.op_save_replay, req.get("seconds")))
        if cmd == "screenshot":
            return self._reply(self._safe_op(self.op_screenshot))
        if cmd == "toggle-stats":
            return self._reply(self._safe_op(self.op_toggle_stats))
        if cmd == "set-stats":
            return self._reply(self._safe_op(self.op_set_stats, bool(req.get("active"))))
        if cmd == "cycle-stats":
            return self._reply(self._safe_op(self.op_cycle_stats))
        if cmd == "toggle-logging":
            return self._reply(self._safe_op(self.op_toggle_logging))
        if cmd == "set-keybind":
            return self._reply(self._safe_op(
                self.op_set_keybind, req.get("action"), req.get("key")))
        if cmd == "reset-keybinds":
            return self._reply(self._safe_op(self.op_reset_keybinds))
        if cmd == "apply-settings":
            patch = req.get("settings")
            if not isinstance(patch, dict):
                return {"ok": False, "error": "settings must be an object"}
            return self._reply(self._safe_op(self.op_apply_settings, patch))
        if cmd == "delete-capture":
            path = str(req.get("path") or "")
            if not path:
                return {"ok": False, "error": "path required"}
            GLib.idle_add(self.ui_delete_capture, path)
            return {"ok": True}
        return {"ok": False, "error": f"unknown command: {cmd}"}

    def _reply(self, outcome) -> dict:
        ok, value = outcome
        if ok:
            return {"ok": True, "data": value}
        return {"ok": False, "error": str(value)}

    def _idle_toggle_overlay(self, page):
        self.ui.toggle_overlay(page)
        return False

    def _idle_show_overlay(self, page):
        self.ui.show_overlay(page)
        return False

    def _idle_close_overlay(self):
        self.ui.hide_overlay()
        return False

    def _write_stats_log(self):
        g = self.gpu_info or {}
        path = config.CACHE_DIR / "stats-log.csv"
        try:
            new = not path.exists()
            with open(path, "a", encoding="utf-8") as fh:
                if new:
                    fh.write("timestamp,fps,gpu_util,gpu_temp,gpu_clock,vram_used_mb,vram_total_mb,gpu_power_w,cpu_util\n")
                fh.write(",".join(str(x) for x in (
                    time.strftime("%Y-%m-%d %H:%M:%S"), "N/A", g.get("util", ""), g.get("temp", ""),
                    g.get("clock_sm", ""), g.get("mem_used", ""), g.get("mem_total", ""),
                    g.get("power", ""), g.get("cpu", ""),
                )) + "\n")
        except OSError:
            pass

    # ------------------------------------------------------------------ periodic tick (main thread)
    def _tick(self):
        if self._quitting:
            return False
        for ev in self.ctrl.check_health():
            self.last_error = ev.get("error", "unknown error")
            if ev["kind"] == "replay_crashed":
                self.ui.show_toast(
                    "Instant Replay stopped", self.last_error, kind="error", duration=8000
                )
            else:
                self.ui.show_toast(
                    "Recording stopped unexpectedly", self.last_error,
                    kind="error", duration=8000,
                )
            self.refresh_async()

        now = time.time()
        if now - self._last_gpu_poll >= 1.0 and not self._gpu_querying:
            self._last_gpu_poll = now
            self._gpu_querying = True

            def poll():
                try:
                    info = gpu.query_gpu()
                except Exception:
                    info = None

                def apply():
                    self._gpu_querying = False
                    if info != self.gpu_info:
                        self.gpu_info = info
                        if not self._quitting:
                            self.ui.update(self.get_state())
                    return False

                GLib.idle_add(apply)

            threading.Thread(target=poll, daemon=True).start()

        if self.settings.get("stats_logging") and self.gpu_info:
            now_log = time.time()
            if now_log - self._last_log_time >= 1.0:
                self._last_log_time = now_log
                self._write_stats_log()

        state = self.get_state()
        if (
            state["recording"]
            or state["replay_running"]
            or state["overlay_visible"]
            or self.settings.get("stats_enabled")
        ):
            self.ui.update(state)
        return True
