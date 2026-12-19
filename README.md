# Wi-Fi Motion Detector

Detects people moving in a room from changes in radio signal strength (RSSI).
Signal sources, tried in order: Wi-Fi adapter, then a Bluetooth beacon, then a simulator.

Use Windows Python (`py`), not MSYS2 `python`. The Bluetooth source needs
`py -m pip install bleak`; everything else is standard library.

## Run

Double-click `run.bat`, or from this folder:

```
py app.py                   # Wi-Fi, else Bluetooth beacon, else simulator
py app.py --source ble      # require a Bluetooth beacon
py app.py --source sim      # force simulator
py scan_ble.py              # list nearby Bluetooth devices and how often they broadcast
```

## No Wi-Fi? Use your phone as a Bluetooth beacon

Bluetooth uses the same 2.4 GHz band as Wi-Fi, so it is disturbed by people the same way.

1. Install **nRF Connect** (free, Android or iPhone).
2. Open the **Advertiser** tab, add an advertising packet, set the interval to the fastest option
   (Android: "Low latency") and TX power to high, then switch it on.
3. Put the phone 2–4 m from the PC, so you walk between them.
4. Run `py scan_ble.py`. Your phone should top the list at 3+ packets/s.
5. Run `py app.py`. It picks the busiest device automatically, or pass `--ble-address`.
6. Stay still for 8 s while it calibrates, then walk between the phone and the PC.

Moving your whole body between the two works. Waving a hand off to the side
barely changes the signal.

Open http://localhost:8765 and keep the room still for the first ~8 s while it calibrates.

```
python evaluate.py          # accuracy test on 10 min of simulated data
```

## Files

- `detector.py`: signal sources (live `netsh` RSSI, simulator) and the detection algorithm
- `app.py`: background sampler and local web server
- `dashboard.html`: live charts and status
- `evaluate.py`: offline accuracy test

## Real-hardware notes

- Needs a Wi-Fi adapter connected to a network. A cheap USB Wi-Fi dongle works.
- Works best when the person walks between the PC and the router.
- Windows refreshes RSSI only a few times per second, so this catches walking, not small gestures.
- For fine-grained sensing (breathing, gestures, through-wall), the next step is CSI
  (Channel State Information) from an ESP32 board running ESP-IDF's CSI firmware.
  A new source class in `detector.py` can feed it into the same detector.
