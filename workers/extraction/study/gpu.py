"""GPU readings, cooling between reports and a watchdog that stops an overheating request.

The limits follow the card: ``nvidia-smi`` says how many degrees are left to its slowdown
temperature (87 °C on the RTX 4050 Laptop), and the margins below count down from it.
"""

import csv
import ctypes
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

import psutil

from .plan import StudyError

QUERY = (
    "temperature.gpu,temperature.gpu.tlimit,power.draw,power.limit,clocks.gr,utilization.gpu,"
    "memory.used,memory.free,clocks_event_reasons.active"
)
DEFAULT_LIMIT = 87
COOL_AT, COOL_TO, ABORT_AT = 12, 19, 1  # degrees below the limit
MAX_COOLING = 15 * 60
PLATEAU = 2 * 60  # s without a fall: an idle laptop may never get cooler than 70 °C
PAUSE_EVERY, PAUSE = 5, 20
HW_THERMAL = 0x40  # clocks_event_reasons: hardware thermal slowdown
THERMAL = HW_THERMAL | 0x20  # or the driver's own


@dataclass
class Reading:
    temperature: int | None
    left: int | None
    power: float | None
    clock: int | None
    load: int | None
    used_mb: int | None
    free_mb: int | None
    reasons: int


def read(index: int = 0) -> Reading | None:
    """None when nvidia-smi is missing or hangs: the caller decides whether that is fatal."""
    try:
        out = subprocess.run(
            [
                "nvidia-smi",
                f"--id={index}",
                f"--query-gpu={QUERY}",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=20,
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    return parse(out)


def parse(line: str) -> Reading | None:
    cells = [c.strip() for c in line.strip().split(",")]
    if len(cells) != QUERY.count(",") + 1:
        return None
    temperature, left, power, power_limit, clock, load, used, free = map(_number, cells[:8])
    # The RTX 4050 sometimes reports 588 W with a 45 W limit.
    if power is not None and power > 2 * (power_limit or 600):
        power = None
    try:
        reasons = int(cells[8], 16)
    except ValueError:
        reasons = 0
    whole = [None if v is None else int(v) for v in (temperature, left, clock, load, used, free)]
    return Reading(whole[0], whole[1], power, *whole[2:], reasons)


def _number(cell: str) -> float | None:
    try:
        return float(cell)
    except ValueError:
        return None


@dataclass
class Limits:
    cool_at: int
    cool_to: int
    abort_at: int

    @classmethod
    def of(
        cls,
        reading: Reading,
        cool_at: int | None = None,
        cool_to: int | None = None,
        abort_at: int | None = None,
    ) -> "Limits":
        limit = DEFAULT_LIMIT
        if reading.temperature is not None and reading.left is not None:
            limit = reading.temperature + reading.left
        limits = cls(
            cool_at or limit - COOL_AT, cool_to or limit - COOL_TO, abort_at or limit - ABORT_AT
        )
        if not limits.cool_to < limits.cool_at < limits.abort_at:
            raise StudyError(f"Temperatures must grow: --cool-to, --cool-at, --abort-at ({limits})")
        return limits


class Guard:
    """Reads the card every 2 s in its own thread. When it is too hot, it calls ``stop`` (which
    unloads the model, so the running request fails) and sets ``aborted``."""

    def __init__(
        self,
        limits: Limits,
        log: Path,
        stop: Callable[[], None],
        *,
        reader: Callable[[], Reading | None] = read,
        sleep: Callable[[float], None] = time.sleep,
        say: Callable[[str], None] = print,
    ):
        self.limits, self.log, self._stop = limits, log, stop
        self._reader, self._sleep, self._say = reader, sleep, say
        self.document = ""  # busy with this report; empty: idle, nothing to stop
        self.aborted = threading.Event()
        self.throttled = False
        self.max_temperature = 0
        self.max_used_mb = 0
        self._missed = 0
        self._end = threading.Event()
        self._thread = threading.Thread(target=self._watch, daemon=True)

    def __enter__(self) -> "Guard":
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._end.set()
        self._thread.join(timeout=30)

    def begin(self, document: str) -> None:
        self.aborted.clear()
        self.throttled = False
        self.document = document

    def end(self) -> None:
        self.document = ""

    def check(self, reading: Reading | None) -> None:
        """One look at the card."""
        if reading is None or reading.temperature is None:
            self._missed += 1
            if self._missed >= 5 and self.document and not self.aborted.is_set():
                self._abort("nvidia-smi nie odpowiada")
            return
        self._missed = 0
        self.max_temperature = max(self.max_temperature, reading.temperature)
        self.max_used_mb = max(self.max_used_mb, reading.used_mb or 0)
        if not self.document:
            return
        if reading.reasons & THERMAL:
            self.throttled = True
        too_hot = reading.temperature >= self.limits.abort_at or reading.reasons & HW_THERMAL
        if too_hot and not self.aborted.is_set():
            self._abort(f"GPU {reading.temperature} °C")

    def _abort(self, why: str) -> None:
        self._say(f"  ! {why}: przerywam {self.document}, powtórzę po schłodzeniu")
        self.aborted.set()
        self._stop()

    def cool_down(self, *, pause: bool = False, force: bool = False) -> None:
        """Wait until the card is cool; stop the study when it does not cool down."""
        if pause:
            self._sleep(PAUSE)
        waited = 0
        reading = self._reader()
        if reading is None or reading.temperature is None:
            raise StudyError("nvidia-smi nie podaje temperatury karty; sprawdź sterownik")
        if reading.temperature < self.limits.cool_at and not force:
            return
        self._say(f"  GPU {reading.temperature} °C, czekam do {self.limits.cool_to} °C")
        lowest, since = reading.temperature, 0
        while waited < MAX_COOLING:
            now = reading.temperature if reading and reading.temperature is not None else 999
            if now <= self.limits.cool_to:
                return
            if now < lowest:
                lowest, since = now, 0
            if now < self.limits.cool_at and since >= PLATEAU:
                self._say(f"  karta dalej nie stygnie, liczę od {now} °C")
                return
            self._sleep(5)
            waited, since = waited + 5, since + 5
            reading = self._reader()
        raise StudyError(
            f"Karta nie ostygła poniżej {self.limits.cool_at} °C w {MAX_COOLING // 60} min. "
            "Popraw chłodzenie i uruchom tę samą komendę; gotowe opisy są zapisane."
        )

    def _watch(self) -> None:
        self.log.parent.mkdir(parents=True, exist_ok=True)
        with self.log.open("a", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            if not f.tell():
                writer.writerow(["time", "document", *Reading.__annotations__])
            written = 0.0
            while not self._end.wait(2):
                reading = self._reader()
                self.check(reading)
                if reading and time.monotonic() - written >= 5:
                    written = time.monotonic()
                    now = datetime.now().isoformat(timespec="seconds")
                    writer.writerow([now, self.document, *asdict(reading).values()])
                    f.flush()
                    os.fsync(f.fileno())  # the last readings must survive a crash


def require_mains() -> None:
    battery = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    if battery is not None and battery.power_plugged is False:
        raise StudyError("Laptop pracuje na baterii; podłącz zasilacz")


class KeepAwake:
    """No sleep during a run (Windows; elsewhere the person has to see to it)."""

    def __enter__(self) -> None:
        self._set(0x80000000 | 0x00000001)  # ES_CONTINUOUS | ES_SYSTEM_REQUIRED

    def __exit__(self, *exc: object) -> None:
        self._set(0x80000000)

    @staticmethod
    def _set(flags: int) -> None:
        if sys.platform == "win32":
            ctypes.windll.kernel32.SetThreadExecutionState(flags)
