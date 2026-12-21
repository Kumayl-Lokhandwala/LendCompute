"""The machine owner's sharing policy: when, and how much, this machine lends out."""
import os
import platform
import re
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import psutil

from .languages import BASE_IMAGE, LANGUAGES, LanguageError, normalize
from .legacy import home_dir

DEFAULT_IMAGE = BASE_IMAGE
# User input within this many seconds counts as "the owner is back" and preempts a running job.
ACTIVITY_PREEMPT_SECONDS = 10


def state_dir() -> Path:
    return Path(os.getenv("LEND_AGENT_HOME") or home_dir()).expanduser()


def pause_path() -> Path:
    return state_dir() / "paused"


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    return default if value is None else value.strip().lower() in ("1", "true", "yes", "on")


def _env_list(name: str) -> list[str]:
    return [item.strip() for item in os.getenv(name, "").split(",") if item.strip()]


def _env_languages() -> list[str]:
    """LEND_LANGUAGES: 'all' (default), 'none', or a list such as 'python,node'."""
    value = os.getenv("LEND_LANGUAGES", "all").strip().lower()
    if value in ("", "all", "*"):
        return list(LANGUAGES)
    if value == "none":
        return []
    try:
        return normalize(value)
    except LanguageError as exc:
        print(f"LEND_LANGUAGES: {exc}; offering no languages until it is fixed", flush=True)
        return []


@dataclass
class Policy:
    idle_seconds: float = 300            # required keyboard/mouse inactivity; 0 = do not check
    max_cpu_percent: float = 30          # host CPU must be below this before taking a job
    require_ac_power: bool = True
    min_battery_percent: float = 50      # used only when AC power is not required
    share_hours: tuple[int, int] | None = None  # e.g. (22, 8): share only from 22:00 to 08:00
    share_cpu_cores: int | None = None
    share_memory_bytes: int | None = None
    preempt_on_activity: bool = True
    # Setup step: lets jobs install packages (pip) and download data, with network access, before
    # the job itself runs offline. Off unless the owner turns it on.
    allow_setup: bool = False
    runner_image: str = DEFAULT_IMAGE
    extra_images: list[str] = field(default_factory=list)
    # Languages this machine builds job images for, on first use (see languages.py).
    languages: list[str] = field(default_factory=lambda: list(LANGUAGES))
    max_job_seconds: int = 12 * 3600
    max_job_disk_bytes: int = 20 * 1024**3
    max_env_cache_bytes: int = 30 * 1024**3

    @property
    def allowed_images(self) -> list[str]:
        return [self.runner_image, *[image for image in self.extra_images if image != self.runner_image]]

    @classmethod
    def from_env(cls) -> "Policy":
        hours = None
        if match := re.fullmatch(r"\s*(\d{1,2})\s*-\s*(\d{1,2})\s*", os.getenv("LEND_SHARE_HOURS", "")):
            start, end = int(match[1]), int(match[2])
            if 0 <= start <= 23 and 0 <= end <= 24:
                hours = (start, end % 24)
        cores = os.getenv("LEND_SHARE_CPU_CORES", "")
        memory_gib = os.getenv("LEND_SHARE_MEMORY_GB", "")
        return cls(
            idle_seconds=_env_float("LEND_IDLE_SECONDS", 300),
            max_cpu_percent=_env_float("LEND_MAX_CPU_PERCENT", 30),
            require_ac_power=_env_bool("LEND_REQUIRE_AC_POWER", True),
            min_battery_percent=_env_float("LEND_MIN_BATTERY_PERCENT", 50),
            share_hours=hours,
            share_cpu_cores=max(1, int(cores)) if cores.isdigit() else None,
            share_memory_bytes=int(float(memory_gib) * 1024**3) if memory_gib else None,
            preempt_on_activity=_env_bool("LEND_PREEMPT_ON_ACTIVITY", True),
            allow_setup=_env_bool("LEND_ALLOW_SETUP", False),
            runner_image=os.getenv("LEND_RUNNER_IMAGE", DEFAULT_IMAGE),
            extra_images=_env_list("LEND_ALLOWED_IMAGES"),
            languages=_env_languages(),
            max_job_seconds=int(_env_float("LEND_MAX_JOB_HOURS", 12) * 3600),
            max_job_disk_bytes=int(_env_float("LEND_MAX_JOB_DISK_GB", 20) * 1024**3),
            max_env_cache_bytes=int(_env_float("LEND_MAX_ENV_CACHE_GB", 30) * 1024**3),
        )


def user_idle_seconds() -> float | None:
    """Seconds since the last keyboard or mouse input, or None if this platform can't tell us."""
    system = platform.system()
    try:
        if system == "Darwin":
            output = subprocess.run(["ioreg", "-c", "IOHIDSystem", "-d", "4"], capture_output=True,
                                    text=True, timeout=5, check=False).stdout
            if match := re.search(r'"HIDIdleTime"\s*=\s*(\d+)', output):
                return int(match[1]) / 1e9
        elif system == "Windows":
            import ctypes

            class LASTINPUTINFO(ctypes.Structure):
                _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

            info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
            if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):  # type: ignore[attr-defined]
                tick = ctypes.windll.kernel32.GetTickCount() & 0xFFFFFFFF  # type: ignore[attr-defined]
                return ((tick - info.dwTime) & 0xFFFFFFFF) / 1000
        elif system == "Linux":
            output = subprocess.run(["xprintidle"], capture_output=True, text=True, timeout=5, check=False)
            if output.returncode == 0 and output.stdout.strip().isdigit():
                return int(output.stdout.strip()) / 1000
    except (OSError, subprocess.SubprocessError, AttributeError, ValueError):
        pass
    return None


def in_share_window(hours: tuple[int, int] | None, hour: int) -> bool:
    if hours is None:
        return True
    start, end = hours
    return start <= hour < end if start < end else hour >= start or hour < end


def availability(policy: Policy, *, busy: bool, cpu_percent: float) -> tuple[bool, str]:
    """Decide whether the owner is currently willing to lend this machine. Returns (ok, reason).

    While a job is running the CPU check is skipped (the job itself is using the CPU); input
    activity, power and the pause switch are still enforced so the owner can take the machine back.
    """
    if pause_path().exists():
        return False, "paused by owner"
    if not in_share_window(policy.share_hours, datetime.now().hour):
        return False, "outside sharing hours"
    battery = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    if battery is not None and not battery.power_plugged:
        if policy.require_ac_power:
            return False, "on battery power"
        if battery.percent < policy.min_battery_percent:
            return False, f"battery below {policy.min_battery_percent:.0f}%"
    if policy.idle_seconds > 0:
        idle = user_idle_seconds()
        if idle is None:
            return False, "cannot measure user idle time (set LEND_IDLE_SECONDS=0 to share anyway)"
        if busy and policy.preempt_on_activity and idle < ACTIVITY_PREEMPT_SECONDS:
            return False, "owner is using the machine"
        if not busy and idle < policy.idle_seconds:
            return False, f"owner active {idle:.0f}s ago"
    if not busy and cpu_percent > policy.max_cpu_percent:
        return False, f"CPU busy ({cpu_percent:.0f}%)"
    return True, "running job" if busy else "idle"
