"""NVIDIA GPU telemetry via nvidia-smi (optional; degrades gracefully)."""
from __future__ import annotations

import shutil
import subprocess

FIELDS = (
    "name",
    "driver_version",
    "utilization.gpu",
    "memory.used",
    "memory.total",
    "temperature.gpu",
    "power.draw",
    "power.limit",
    "clocks.sm",
    "clocks.mem",
)

_FLOAT_FIELDS = {
    "utilization.gpu": "util",
    "memory.used": "mem_used",
    "memory.total": "mem_total",
    "temperature.gpu": "temp",
    "power.draw": "power",
    "power.limit": "power_limit",
    "clocks.sm": "clock_sm",
    "clocks.mem": "clock_mem",
}


def _num(value: str):
    value = value.strip()
    if not value or "N/A" in value or "Not Supported" in value:
        return None
    try:
        f = float(value)
        return int(f) if f.is_integer() else f
    except ValueError:
        return None


_prev_cpu: tuple[int, int] | None = None


def _cpu_percent():
    """CPU utilization since the previous call (from /proc/stat)."""
    global _prev_cpu
    try:
        with open("/proc/stat", "r", encoding="ascii") as fh:
            parts = [int(x) for x in fh.readline().split()[1:]]
    except (OSError, ValueError):
        return None
    if len(parts) < 4:
        return None
    idle = parts[3] + (parts[4] if len(parts) > 4 else 0)
    total = sum(parts)
    prev = _prev_cpu
    _prev_cpu = (total, idle)
    if prev is None:
        return None
    dt = total - prev[0]
    di = idle - prev[1]
    if dt <= 0:
        return None
    return int(round(100.0 * (dt - di) / dt))


def query_gpu() -> dict | None:
    """Return dict of GPU/CPU stats or None when nothing is available."""
    cpu = _cpu_percent()
    if not shutil.which("nvidia-smi"):
        return {"available": False, "cpu": cpu}
    try:
        res = subprocess.run(
            [
                "nvidia-smi",
                f"--query-gpu={','.join(FIELDS)}",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {"available": False, "cpu": cpu}
    if res.returncode != 0:
        return {"available": False, "cpu": cpu}
    line = res.stdout.strip().splitlines()
    if not line:
        return {"available": False, "cpu": cpu}
    parts = [p.strip() for p in line[0].split(",")]
    if len(parts) < len(FIELDS):
        return {"available": False, "cpu": cpu}
    info: dict = {
        "name": parts[0] or "NVIDIA GPU",
        "driver": parts[1] or "",
        "available": True,
        "cpu": cpu,
    }
    for field, value in zip(FIELDS[2:], parts[2:]):
        info[_FLOAT_FIELDS.get(field, field)] = _num(value)
    return info
