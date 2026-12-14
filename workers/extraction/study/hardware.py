"""What the computer is: goes into every run and into the report."""

import platform
import subprocess
import sys
from pathlib import Path
from typing import Any

import psutil


def describe() -> dict[str, Any]:
    gpu = _command(
        "nvidia-smi",
        "--id=0",
        "--query-gpu=name,memory.total,driver_version,power.limit",
        "--format=csv,noheader,nounits",
    )
    name, memory, driver, power = ([c.strip() for c in gpu.split(",")] + [""] * 4)[:4]
    return {
        "computer": _computer(),
        "cpu": _cpu(),
        "cpu_cores": psutil.cpu_count(logical=False),
        "cpu_threads": psutil.cpu_count(),
        "ram_gb": round(psutil.virtual_memory().total / 2**30),
        "gpu": name or None,
        "gpu_memory_gb": round(float(memory) / 1024) if memory.isdigit() else None,
        "gpu_power_limit_w": _watts(power),
        "gpu_driver": driver or None,
        "system": _system(),
        "python": platform.python_version(),
        "lm_studio": _lm_studio(),
    }


def _watts(value: str) -> int | None:
    try:
        return round(float(value))
    except ValueError:
        return None


def _computer() -> str | None:
    if sys.platform == "win32":
        return _powershell("$c=Get-CimInstance Win32_ComputerSystem; $c.Manufacturer+' '+$c.Model")
    parts = [_text(f"/sys/devices/virtual/dmi/id/{n}") for n in ("sys_vendor", "product_name")]
    return " ".join(p for p in parts if p) or None


def _cpu() -> str | None:
    if sys.platform == "win32":
        return _powershell("(Get-CimInstance Win32_Processor | Select-Object -First 1).Name")
    for line in _text("/proc/cpuinfo").splitlines():
        if line.startswith("model name"):
            return line.partition(":")[2].strip()
    return platform.processor() or None


def _system() -> str:
    if sys.platform == "win32":
        caption = _powershell("(Get-CimInstance Win32_OperatingSystem).Caption")
        return f"{(caption or 'Windows').removeprefix('Microsoft ')}, {platform.version()}"
    for line in _text("/etc/os-release").splitlines():
        if line.startswith("PRETTY_NAME="):
            return f"{line.partition('=')[2].strip(chr(34))}, {platform.release()}"
    return platform.platform()


def _lm_studio() -> str | None:
    if sys.platform != "win32":
        return None
    return _powershell(
        "$p=@((Get-Process 'LM Studio' -ErrorAction SilentlyContinue | Select-Object -First 1)"
        '.Path, "$env:LOCALAPPDATA\\Programs\\LM Studio\\LM Studio.exe") | '
        "Where-Object {$_ -and (Test-Path $_)} | Select-Object -First 1; "
        "if ($p) {(Get-Item $p).VersionInfo.ProductVersion}"
    )


def _powershell(script: str) -> str | None:
    return _command("powershell", "-NoProfile", "-Command", script) or None


def _command(*args: str) -> str:
    try:
        return subprocess.run(
            args, capture_output=True, text=True, errors="replace", timeout=60
        ).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _text(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return ""
