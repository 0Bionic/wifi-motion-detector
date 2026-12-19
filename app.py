"""Wi-Fi motion detector: live web dashboard.

    py app.py                     # Wi-Fi, else Bluetooth beacon, else simulator
    py app.py --source wifi       # require a real Wi-Fi adapter
    py app.py --source ble        # require a Bluetooth beacon (e.g. your phone)
    py app.py --source ble --ble-address AA:BB:CC:DD:EE:FF
    py app.py --source sim        # always use the simulator

Then open http://localhost:8765
"""

from __future__ import annotations

import argparse
import json
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from detector import BleSource, MotionDetector, SimulatedSource, WindowsWlanSource

HERE = Path(__file__).resolve().parent


class Engine:
    def __init__(self, source, rate_hz: float, signal_rate: float | None = None) -> None:
        self.source = source
        self.rate_hz = rate_hz  # how often we poll the source
        self.signal_rate = signal_rate or rate_hz  # how often new readings arrive
        self.detector = MotionDetector(rate_hz=self.signal_rate)
        self.samples: deque = deque(maxlen=3000)
        self.events: deque = deque(maxlen=50)
        self.seq = 0
        self.lock = threading.Lock()
        self.t0 = time.monotonic()
        self._in_motion = False

    def run(self) -> None:
        period = 1.0 / self.rate_hz
        last = time.monotonic()
        while True:
            now = time.monotonic()
            dt, last = now - last, now
            rssi, truth = self.source.read(dt)
            if rssi is not None:
                t = now - self.t0
                with self.lock:
                    score, motion = self.detector.update(rssi, t)
                    self.seq += 1
                    self.samples.append({"seq": self.seq, "t": round(t, 2), "rssi": rssi,
                                         "score": round(score, 3), "motion": motion, "truth": truth})
                    if motion and not self._in_motion:
                        self.events.appendleft({"start": round(t, 1), "end": None,
                                                "clock": time.strftime("%H:%M:%S")})
                    elif not motion and self._in_motion and self.events:
                        self.events[0]["end"] = round(t, 1)
                    self._in_motion = motion
            time.sleep(max(0.0, period - (time.monotonic() - now)))

    def state(self, since: int) -> dict:
        with self.lock:
            d = self.detector
            return {
                "source": self.source.name, "label": self.source.label,
                "rate": round(self.signal_rate, 1), "calibrating": d.calibrating,
                "calibProgress": round(d.calib_progress, 3),
                "baseline": d.baseline, "threshold": d.threshold,
                "motion": self._in_motion,
                "samples": [s for s in self.samples if s["seq"] > since],
                "events": list(self.events)[:12],
            }


def make_handler(engine: Engine):
    page = (HERE / "dashboard.html").read_bytes()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the console quiet
            pass

        def _send(self, code, body: bytes, ctype="application/json"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                return self._send(200, page, "text/html; charset=utf-8")
            if self.path.startswith("/api/state"):
                since = 0
                if "since=" in self.path:
                    try:
                        since = int(self.path.split("since=")[1].split("&")[0])
                    except ValueError:
                        pass
                return self._send(200, json.dumps(engine.state(since)).encode())
            self._send(404, b'{"error":"not found"}')

        def do_POST(self):
            if self.path == "/api/walk":
                if isinstance(engine.source, SimulatedSource):
                    engine.source.trigger(5.0)
                    return self._send(200, b'{"ok":true}')
                return self._send(400, b'{"error":"only in simulator mode"}')
            if self.path == "/api/recalibrate":
                with engine.lock:
                    engine.detector.reset()
                return self._send(200, b'{"ok":true}')
            self._send(404, b'{"error":"not found"}')

    return Handler


def pick_source(kind: str, ble_address: str | None):
    """Returns (source, poll_rate_hz, signal_rate_hz)."""
    if kind in ("auto", "wifi"):
        try:
            src = WindowsWlanSource()
            print("Using LIVE Wi-Fi signal from your adapter.")
            return src, 5.0, 5.0
        except RuntimeError as e:
            if kind == "wifi":
                raise SystemExit(f"Error: {e}. Connect a Wi-Fi adapter to a network, or use --source sim.")
            print(f"No usable Wi-Fi adapter ({e}).")
    if kind in ("auto", "ble"):
        try:
            src = BleSource(address=ble_address)
            rate = min(10.0, max(2.0, src.packet_rate))
            print(f"Using LIVE {src.label} ({src.address}, ~{src.packet_rate:.1f} packets/s).")
            return src, 20.0, rate
        except RuntimeError as e:
            if kind == "ble":
                raise SystemExit(f"Error: {e}. Turn on a beacon (see README), or use --source sim.")
            print(f"No usable Bluetooth beacon ({e}).")
    print("Using the SIMULATOR (fake data, it will NOT react to real movement).")
    return SimulatedSource(), 10.0, 10.0

def main():
    ap = argparse.ArgumentParser(description="Wi-Fi motion detector")
    ap.add_argument("--source", choices=["auto", "wifi", "ble", "sim"], default="auto")
    ap.add_argument("--ble-address", help="Bluetooth address of the beacon to track")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()

    source, poll_rate, signal_rate = pick_source(args.source, args.ble_address)
    engine = Engine(source, poll_rate, signal_rate)
    threading.Thread(target=engine.run, daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(engine))
    print(f"Dashboard: http://localhost:{args.port}  (Ctrl+C to stop)")
    print("Keep the room still for the first ~8 seconds while it calibrates.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
