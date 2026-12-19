"""Wi-Fi motion detection core: signal sources + detector.

How it works
------------
A Wi-Fi signal bounces around the room before it reaches your adapter.
When a person moves, their body changes those reflections, so the received
signal strength (RSSI, in dBm) starts to jump around. When the room is
still, RSSI stays nearly flat.

The detector measures how "jumpy" the signal is (standard deviation over a
short sliding window), learns what "still" looks like during a calibration
period, and flags motion when the jumpiness clearly exceeds that baseline.

No third-party packages are needed: Python standard library only.
"""

from __future__ import annotations

import asyncio
import math
import random
import re
import statistics
import subprocess
import threading
import time
from collections import Counter, deque


# --------------------------------------------------------------------------
# Signal sources
# --------------------------------------------------------------------------

class BleSource:
    """Reads live RSSI of a nearby Bluetooth LE device (e.g. a phone set up
    as a beacon). Bluetooth uses the same 2.4 GHz band as Wi-Fi, so a body
    moving between the device and the PC disturbs it the same way.

    Needs the `bleak` package and Windows Python (not MSYS2/Cygwin).
    """

    name = "bluetooth"

    def __init__(self, address: str | None = None, warmup_s: float = 6.0,
                 min_rate: float = 2.0) -> None:
        try:
            from bleak import BleakScanner  # noqa: F401
        except ImportError as e:
            raise RuntimeError("the 'bleak' package is not installed (py -m pip install bleak)") from e
        self._lock = threading.Lock()
        self.counts: Counter = Counter()
        self.names: dict[str, str] = {}
        self.address = address.upper() if address else None
        self.latest: float | None = None
        self._new = False
        self._ready = threading.Event()
        self._error: Exception | None = None
        threading.Thread(target=lambda: asyncio.run(self._scan()), daemon=True).start()
        if not self._ready.wait(10):
            raise RuntimeError("Bluetooth scanner did not start")
        if self._error:
            raise RuntimeError(f"Bluetooth unavailable: {self._error}")

        if self.address is None:
            print(f"Looking for a Bluetooth device that broadcasts often ({warmup_s:.0f} s)...")
            time.sleep(warmup_s)
            with self._lock:
                cands = [(n, a) for a, n in self.counts.items() if n / warmup_s >= min_rate]
            if not cands:
                raise RuntimeError(
                    f"no nearby Bluetooth device broadcasts {min_rate:.0f}+ times per second")
            n, self.address = max(cands)
            self.packet_rate = n / warmup_s
        else:
            self.packet_rate = 5.0
        self.label = f"Bluetooth signal from {self.names.get(self.address, self.address)}"

    async def _scan(self) -> None:
        from bleak import BleakScanner
        try:
            async with BleakScanner(self._on_packet, scanning_mode="active"):
                self._ready.set()
                while True:
                    await asyncio.sleep(3600)
        except Exception as e:  # no radio, radio off, etc.
            self._error = e
            self._ready.set()

    def _on_packet(self, dev, adv) -> None:
        with self._lock:
            self.counts[dev.address] += 1
            name = adv.local_name or dev.name
            if name:
                self.names[dev.address] = name
            if dev.address == self.address:
                self.latest = float(adv.rssi)
                self._new = True

    def read(self, dt: float):
        with self._lock:
            if not self._new:
                return None, None
            self._new = False
            return self.latest, None


class WindowsWlanSource:
    """Reads live RSSI from the connected Wi-Fi network via `netsh`.

    Needs a Wi-Fi adapter that is connected to a network. Windows only
    refreshes the value a few times per second, so motion has to last at
    least about a second to be seen.
    """

    name = "wifi"
    label = "Live Wi-Fi signal"

    def __init__(self) -> None:
        if self._query() is None:
            raise RuntimeError("No connected Wi-Fi interface found")

    @staticmethod
    def _query() -> float | None:
        try:
            out = subprocess.run(
                ["netsh", "wlan", "show", "interfaces"],
                capture_output=True, text=True, timeout=3,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).stdout
        except Exception:
            return None
        m = re.search(r"^\s*Rssi\s*:\s*(-?\d+)", out, re.M)
        if m:
            return float(m.group(1))
        m = re.search(r"^\s*Signal\s*:\s*(\d+)\s*%", out, re.M)
        if m:  # convert quality % to approximate dBm
            return int(m.group(1)) / 2 - 100
        return None

    def read(self, dt: float):
        return self._query(), None  # (rssi, ground truth unknown)


class SimulatedSource:
    """Generates realistic RSSI, with people walking by now and then.

    Room still: integer dBm around -55 with +/-1 dB jitter and slow drift.
    Person moving: body reflections add several dB of swing.
    It also reports the ground truth so detection accuracy can be measured.
    """

    name = "simulated"
    label = "Simulated Wi-Fi signal"

    def __init__(self, seed: int | None = None, auto_events: bool = True) -> None:
        self.rng = random.Random(seed)
        self.t = 0.0
        self.base = -55.0
        self.drift = 0.0
        self.motion_until = -1.0
        self.phase = 0.0
        self.auto_events = auto_events
        self.next_auto = self.rng.uniform(10, 16) if auto_events else math.inf

    def trigger(self, duration: float = 5.0) -> None:
        """Start a simulated person walking through the room."""
        self.motion_until = max(self.motion_until, self.t + duration)
        self.phase = self.rng.uniform(0, 2 * math.pi)

    def read(self, dt: float):
        self.t += dt
        if self.t >= self.next_auto:
            self.trigger(self.rng.uniform(3, 7))
            self.next_auto = self.t + self.rng.uniform(14, 28)

        moving = self.t < self.motion_until
        self.drift = 0.995 * self.drift + self.rng.gauss(0, 0.03)
        value = self.base + self.drift + self.rng.gauss(0, 0.55)
        if moving:
            gait = 3.5 * math.sin(2 * math.pi * 0.8 * self.t + self.phase)
            value += gait + self.rng.gauss(0, 2.0)
        return float(round(value)), moving


# --------------------------------------------------------------------------
# Detector
# --------------------------------------------------------------------------

class MotionDetector:
    """Flags motion when RSSI variability rises above the learned baseline."""

    def __init__(self, rate_hz: float, window_s: float = 1.5,
                 calib_s: float = 8.0, k: float = 5.0,
                 min_margin_db: float = 0.9, hold_s: float = 0.3) -> None:
        self.rate_hz = rate_hz
        self.window = deque(maxlen=max(3, int(window_s * rate_hz)))
        self.calib_n = max(5, int(calib_s * rate_hz))
        self.k = k
        self.min_margin = min_margin_db
        self.hold_s = hold_s
        self.reset()

    def reset(self) -> None:
        self.window.clear()
        self.calib_scores: list[float] = []
        self.baseline: float | None = None
        self.threshold: float | None = None
        self.last_above = -math.inf

    @property
    def calibrating(self) -> bool:
        return self.threshold is None

    @property
    def calib_progress(self) -> float:
        return 1.0 if self.threshold is not None else len(self.calib_scores) / self.calib_n

    def update(self, rssi: float, t: float) -> tuple[float, bool]:
        """Add one sample at time t (seconds). Returns (score, motion)."""
        self.window.append(rssi)
        if len(self.window) < 3:
            return 0.0, False
        score = statistics.pstdev(self.window)

        if self.threshold is None:
            self.calib_scores.append(score)
            if len(self.calib_scores) >= self.calib_n:
                med = statistics.median(self.calib_scores)
                mad = statistics.median(abs(s - med) for s in self.calib_scores)
                self.baseline = med
                self.threshold = med + max(self.k * mad, self.min_margin)
            return score, False

        if score > self.threshold:
            self.last_above = t
        return score, (t - self.last_above) <= self.hold_s
