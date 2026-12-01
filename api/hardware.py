"""
What this machine can actually run.

Locket is built around Inkling, but Inkling is a 20 GB model — it needs a
machine with real memory behind it. On a 16 GB laptop it would thrash. So
the app measures the machine it is running on and recommends the best model
that machine can carry, with Inkling at the top of the ladder.

Nothing here reaches the network. It is all local facts about the host.
"""
from __future__ import annotations

import os
import platform
import subprocess
import sys

# Ordered by minimum RAM. The first tier the machine clears is the one we
# recommend. Sizes are the real on-disk size of the Ollama blobs.
MODEL_TIERS = [
    {
        "min_ram_gb": 0,
        "model": "llama3.2:3b",
        "label": "Llama 3.2 (3B)",
        "size_gb": 2.0,
        "ram_needed": "4GB+",
        "why": "Small and quick. It will not hold a long thread beautifully, but it holds a conversation.",
    },
    {
        "min_ram_gb": 8,
        "model": "qwen3:8b",
        "label": "Qwen 3 (8B)",
        "size_gb": 5.2,
        "ram_needed": "8GB+",
        "why": "A good balance. Comfortable on a laptop with 8–16 GB of memory.",
    },
    {
        "min_ram_gb": 16,
        "model": "qwen3:14b",
        "label": "Qwen 3 (14B)",
        "size_gb": 9.3,
        "ram_needed": "16GB+",
        "why": "Holds a voice across a long conversation without drifting.",
    },
    {
        "min_ram_gb": 24,
        "model": "inkling-2-mini:latest",
        "label": "Inkling 2 Mini",
        "size_gb": 20.2,
        "ram_needed": "24GB+",
        "why": "The model Locket is built around. It keeps a voice for a long time and stays in character.",
    },
]

MEMORY_MODEL = "nomic-embed-text:latest"


def total_ram_bytes() -> int:
    """Total physical memory of this machine, in bytes. 0 if unknown."""
    system = platform.system()
    try:
        if system == "Darwin":
            out = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True,
                                 timeout=5, check=False).stdout.decode().strip()
            return int(out) if out.isdigit() else 0
        if system == "Linux":
            with open("/proc/meminfo", "r") as f:
                for line in f:
                    if line.startswith("MemTotal:"):
                        return int(line.split()[1]) * 1024
            return 0
        if system == "Windows":
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
            return int(stat.ullTotalPhys)
    except Exception:
        return 0
    return 0


def available_ram_bytes() -> int:
    """Memory available right now, if the OS will tell us. 0 if unknown."""
    system = platform.system()
    try:
        if system == "Darwin":
            out = subprocess.run(["vm_stat"], capture_output=True, timeout=5,
                                 check=False).stdout.decode()
            page_size = 4096
            for line in out.splitlines():
                if line.startswith("Mach Virtual Memory Statistics"):
                    continue
                if "page size of" in line:
                    page_size = int(line.split("page size of")[1].split()[0])
                    break
            free = 0
            for line in out.splitlines():
                if "Pages free" in line:
                    free = int(line.split(":")[1].strip().rstrip("."))
            return free * page_size
        if system == "Linux":
            with open("/proc/meminfo", "r") as f:
                for line in f:
                    if line.startswith("MemAvailable:"):
                        return int(line.split()[1]) * 1024
            return 0
        if system == "Windows":
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
            return int(stat.ullAvailPhys)
    except Exception:
        return 0
    return 0


def gpu_hint() -> str:
    """A human hint about the graphics situation, which decides the speed."""
    system = platform.system()
    if system == "Darwin":
        model = platform.machine()
        if model in ("arm64", "aarch64"):
            return "Apple Silicon — the GPU is used automatically, which is the fast path."
        return "Intel Mac — model runs on the CPU. Expect it to be slower."
    if system == "Windows":
        return "NVIDIA or AMD GPU is used automatically if the drivers are installed."
    return "Check that your GPU drivers are installed — Ollama uses the GPU when it can."


def tier_for_ram(ram_gb: float) -> dict:
    """The tier this machine belongs in."""
    chosen = MODEL_TIERS[0]
    for tier in MODEL_TIERS:
        if ram_gb >= tier["min_ram_gb"]:
            chosen = tier
    return chosen


def recommended_model() -> str:
    """The model this machine should use by default."""
    ram_gb = total_ram_bytes() / (1024 ** 3)
    if ram_gb <= 0:
        # Unknown — assume a modest machine rather than promising the big one.
        return MODEL_TIERS[1]["model"]
    return tier_for_ram(ram_gb)["model"]


def get_hardware() -> dict:
    """Everything the setup screen needs to advise this machine."""
    total = total_ram_bytes()
    avail = available_ram_bytes()
    ram_gb = round(total / (1024 ** 3), 1) if total else 0.0
    avail_gb = round(avail / (1024 ** 3), 1) if avail else 0.0
    tier = tier_for_ram(ram_gb) if ram_gb else MODEL_TIERS[1]
    return {
        "platform": platform.system(),
        "arch": platform.machine(),
        "python": sys.version.split()[0],
        "total_ram_gb": ram_gb,
        "available_ram_gb": avail_gb,
        "gpu_hint": gpu_hint(),
        "recommended_model": tier["model"],
        "recommended_label": tier["label"],
        "recommended_size_gb": tier["size_gb"],
        "recommended_why": tier["why"],
        "tiers": MODEL_TIERS,
        "memory_model": MEMORY_MODEL,
        "inkling_model": "inkling-2-mini:latest",
        "inkling_ram_needed": "24GB+",
        "inkling_size_gb": 20.2,
    }
