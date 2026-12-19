"""List nearby Bluetooth LE devices and how often they broadcast.

A good motion "beacon" broadcasts often (several times per second) and has a
steady signal. Run:  py scan_ble.py
"""

import asyncio
import statistics
from collections import defaultdict

from bleak import BleakScanner

SECONDS = 10


async def main():
    seen = defaultdict(list)
    names = {}

    def cb(dev, adv):
        seen[dev.address].append(adv.rssi)
        if adv.local_name or dev.name:
            names[dev.address] = adv.local_name or dev.name

    print(f"Scanning for {SECONDS} s...")
    async with BleakScanner(cb, scanning_mode="active"):
        await asyncio.sleep(SECONDS)

    rows = sorted(seen.items(), key=lambda kv: -len(kv[1]))
    print(f"\n{'address':<19}{'name':<28}{'pkts/s':>7}{'avg dBm':>9}{'jitter':>8}")
    for addr, r in rows[:15]:
        jit = statistics.pstdev(r) if len(r) > 1 else 0
        print(f"{addr:<19}{names.get(addr, '?')[:26]:<28}{len(r)/SECONDS:>7.1f}"
              f"{statistics.mean(r):>9.1f}{jit:>8.2f}")


asyncio.run(main())
