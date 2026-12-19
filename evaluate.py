"""Offline accuracy test: runs the detector on 10 minutes of simulated signal
where we know exactly when someone was moving, and reports how well it did."""

import sys

from detector import MotionDetector, SimulatedSource

RATE = 10.0          # samples per second
DURATION = 600.0     # simulated seconds
SEED = int(sys.argv[1]) if len(sys.argv) > 1 else 7


def events(flags):
    """Turn a list of booleans into (start, end) index ranges."""
    out, start = [], None
    for i, f in enumerate(flags + [False]):
        if f and start is None:
            start = i
        elif not f and start is not None:
            out.append((start, i))
            start = None
    return out


def main():
    src = SimulatedSource(seed=SEED)
    det = MotionDetector(rate_hz=RATE)
    truth, pred = [], []
    calib_end = None
    for i in range(int(DURATION * RATE)):
        t = i / RATE
        rssi, moving = src.read(1 / RATE)
        _, motion = det.update(rssi, t)
        if calib_end is None and not det.calibrating:
            calib_end = i
        truth.append(bool(moving))
        pred.append(motion)

    truth, pred = truth[calib_end:], pred[calib_end:]
    t_ev, p_ev = events(truth), events(pred)

    detected, delays = 0, []
    for s, e in t_ev:
        hits = [ps for ps, pe in p_ev if ps < e + 15 and pe > s]
        if hits:
            detected += 1
            delays.append(max(0, hits[0] - s) / RATE)
    false_alarms = sum(1 for ps, pe in p_ev if not any(ps < e + 15 and pe > s for s, e in t_ev))
    still_secs = truth.count(False) / RATE
    agree = sum(a == b for a, b in zip(truth, pred)) / len(truth)

    print(f"Simulated {DURATION/60:.0f} min at {RATE:.0f} Hz (seed {SEED})")
    print(f"  baseline jitter {det.baseline:.2f} dB, threshold {det.threshold:.2f} dB")
    print(f"  walk-throughs detected : {detected}/{len(t_ev)}")
    print(f"  false alarms           : {false_alarms} in {still_secs/60:.1f} still minutes")
    if delays:
        print(f"  avg detection delay    : {sum(delays)/len(delays):.2f} s")
    print(f"  sample-level agreement : {agree:.1%}")

    # ASCII timeline of the first 2 minutes after calibration
    print("\nFirst 2 minutes (each char = 1 s)   T = truth, D = detected")
    n = min(len(truth), int(120 * RATE))
    step = int(RATE)
    print("  T " + "".join("#" if any(truth[i:i+step]) else "." for i in range(0, n, step)))
    print("  D " + "".join("#" if any(pred[i:i+step]) else "." for i in range(0, n, step)))


if __name__ == "__main__":
    main()
