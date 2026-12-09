#!/usr/bin/env python3
"""Screenshots for the README, made headless from generated demo data.

    python take_screenshots.py [output_dir]   # default: screenshots/

The demo tests (a few 18650 cells tested over a year) are written to a temporary data
directory, so the user's own data and settings are not read or changed.
"""

import json
import math
import os
import random
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

NO_PROBE_C = 47.48  # What the DL24P reports without the external probe
OCV = [(0.0, 3.0), (0.05, 3.32), (0.1, 3.45), (0.2, 3.55), (0.4, 3.66), (0.6, 3.80), (0.8, 3.96),
       (0.95, 4.10), (1.0, 4.18)]
CELL = {"name": "INR18650-25R", "manufacturer": "Samsung", "oem_equivalent": "25R", "manufactured": None,
        "rated_voltage": 3.6, "technology": "Li-Ion", "nominal_capacity_mah": 2500, "nominal_energy_wh": 9.0,
        "color": "Green", "protected": False, "max_discharge_a": 20.0,
        "dimensions_mm": {"length": 65.0, "width": 18.0, "thickness": 18.0}, "notes": ""}


def ocv(soc: float) -> float:
    soc = min(max(soc, 0.0), 1.0)
    for (s0, v0), (s1, v1) in zip(OCV, OCV[1:]):
        if soc <= s1:
            return v0 + (v1 - v0) * (soc - s0) / (s1 - s0)
    return OCV[-1][1]


def reading(t: datetime, v: float, i: float, mah: float, wh: float, runtime: int, set_a: float, cutoff: float):
    return {"timestamp": t.isoformat(), "voltage_v": round(v, 3), "current_a": round(i, 3),
            "power_w": round(v * i, 4), "energy_wh": round(wh, 3), "capacity_mah": round(mah, 3),
            "mosfet_temp_c": round(28 + 4 * i, 2), "ext_temp_c": NO_PROBE_C,
            "fan_speed_rpm": 0 if i < 1 else int(900 * i), "load_r_ohm": round(v / i, 3) if i else None,
            "battery_r_ohm": None, "runtime_s": runtime, "load_mode": "CC", "set_current_a": set_a,
            "set_voltage_v": None, "set_power_w": None, "set_resistance_ohm": None, "cutoff_voltage_v": cutoff}


def capacity_test(serial: str, start: datetime, capacity_mah: float, r_ohm: float, current: float = 1.0,
                  cutoff: float = 3.0, interval: int = 10):
    readings, mah, wh, t = [], 0.0, 0.0, 0
    v = ocv(1.0) - r_ohm * current
    while True:
        soc = 1 - mah / capacity_mah
        v = ocv(soc) - r_ohm * current + random.gauss(0, 0.002)
        if v <= cutoff:
            break
        if t % interval == 0:
            readings.append(reading(start + timedelta(seconds=t), v, current, mah, wh, t, current, cutoff))
        mah += current / 3.6
        wh += v * current / 3600
        t += 1
    # The last loaded reading right at the cutoff, then the load is off and the voltage recovers
    readings.append(reading(start + timedelta(seconds=t), cutoff + 0.004, current, mah, wh, t, current, cutoff))
    readings.append(reading(start + timedelta(seconds=t + interval), cutoff + 0.21, 0.0, mah, wh, t, current, cutoff))
    return {
        "test_panel_type": "battery_capacity",
        "test_config": {"discharge_type": "Current", "discharge_type_index": 0, "value": current,
                        "value_unit": "A", "voltage_cutoff": cutoff, "timed": False, "duration_seconds": 0,
                        "start_delay": 5},
        "battery_info": dict(CELL, serial_number=serial),
        "summary": {"total_readings": len(readings), "start_time": start.isoformat(),
                    "end_time": (start + timedelta(seconds=t + interval)).isoformat(),
                    "total_runtime_seconds": t, "final_voltage": round(cutoff + 0.21, 3),
                    "final_capacity_mah": round(mah, 3), "final_energy_wh": round(wh, 3)},
        "readings": readings,
    }


def sweep_test(serial: str, start: datetime, r_ohm: float, low: float = 1.0, high: float = 5.0, steps: int = 5,
               dwell: int = 10, cutoff: float = 3.0):
    import numpy as np
    readings, mah, wh, t = [], 0.0, 0.0, 0
    v0 = ocv(0.7)
    for k in range(steps):
        current = low + (high - low) * k / (steps - 1)
        for s in range(dwell):
            i = current if (k or s >= 2) else 0.3 * current  # The DL24P takes a moment to draw the current
            v = v0 - r_ohm * i - 0.002 * k + random.gauss(0, 0.008)
            readings.append(reading(start + timedelta(seconds=t), v, i, mah, wh, t, current, cutoff))
            mah += i / 3.6
            wh += v * i / 3600
            t += 1
    loaded = [(r["current_a"], r["voltage_v"]) for r in readings]
    xs, ys = np.array(loaded).T
    slope, offset = np.polyfit(xs, ys, 1)
    r_squared = 1 - ((ys - (slope * xs + offset)) ** 2).sum() / ((ys - ys.mean()) ** 2).sum()
    return {
        "test_panel_type": "battery_load",
        "test_config": {"load_type": "Current", "min": low, "max": high, "num_steps": steps,
                        "dwell_time": dwell, "voltage_cutoff": cutoff},
        "battery_info": dict(CELL, serial_number=serial),
        "summary": {"total_readings": len(readings), "start_time": start.isoformat(),
                    "end_time": (start + timedelta(seconds=t)).isoformat(), "total_runtime_seconds": t,
                    "final_voltage": readings[-1]["voltage_v"], "final_capacity_mah": round(mah, 3),
                    "final_energy_wh": round(wh, 3), "battery_resistance_ohm": float(-slope),
                    "resistance_r_squared": float(r_squared), "completed": True},
        "readings": readings,
    }


def write_demo_data(test_data: Path) -> None:
    random.seed(7)
    test_data.mkdir(parents=True, exist_ok=True)

    def save(data):
        start = datetime.fromisoformat(data["summary"]["start_time"])
        kind = "BatteryCapacity" if data["test_panel_type"] == "battery_capacity" else "BatteryLoad"
        name = f"{kind}_{data['battery_info']['serial_number']}_{start:%Y%m%d_%H%M%S}.json"
        (test_data / name).write_text(json.dumps(data, indent=1))

    # One cell followed over a year: capacity fades, resistance rises
    for month, cap, r in ((1, 2470, 0.068), (4, 2440, 0.072), (7, 2395, 0.077), (11, 2330, 0.085)):
        day = datetime(2026, month, 12, 9, 30)
        save(sweep_test("C01", day, r))
        save(capacity_test("C01", day + timedelta(hours=1), cap, r))
    # A batch of cells to match into packs: one worn out, one with a high resistance
    for n, (cap, r) in enumerate(((2405, 0.070), (2350, 0.072), (2398, 0.069), (2290, 0.074), (2410, 0.071),
                                  (1880, 0.090), (2380, 0.130), (2342, 0.073)), start=2):
        day = datetime(2026, 11, 20, 8, 0) + timedelta(hours=4 * n)
        save(sweep_test(f"C{n:02d}", day, r))
        save(capacity_test(f"C{n:02d}", day + timedelta(minutes=30), cap, r))


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "screenshots").resolve()
    out.mkdir(parents=True, exist_ok=True)
    data_dir = Path(tempfile.mkdtemp(prefix="ltb-screenshots-")) / "Load Test Bench"
    write_demo_data(data_dir / "test_data")

    from PySide6.QtCore import QLocale, QStandardPaths
    from PySide6.QtWidgets import QApplication, QMessageBox
    QStandardPaths.setTestModeEnabled(True)
    QLocale.setDefault(QLocale(QLocale.English, QLocale.UnitedStates))  # Decimal points, as in the README
    app = QApplication.instance() or QApplication([])
    from load_test_bench import config
    config._data_dir = data_dir
    for name in ("warning", "critical", "information"):  # Never block on a dialog
        setattr(QMessageBox, name, staticmethod(lambda *a, **k: QMessageBox.Ok))

    def settle(seconds: float = 0.5, until=None):
        end = time.monotonic() + seconds
        while time.monotonic() < end or (until is not None and not until() and time.monotonic() < end + 20):
            app.processEvents()
            time.sleep(0.02)

    def grab(widget, name: str):
        settle()
        widget.grab().save(str(out / name))
        print(f"  {out / name}")

    from load_test_bench.gui.main_window import MainWindow
    window = MainWindow()
    window.resize(1400, 1080)
    window.show()
    settle(1.5)
    files = sorted((data_dir / "test_data").glob("*.json"))
    capacity = [f for f in files if f.name.startswith("BatteryCapacity_C01")][-1]
    sweep = [f for f in files if f.name.startswith("BatteryLoad_C01")][-1]

    window._on_history_json_selected(str(capacity), "battery_capacity")
    grab(window, "test_bench_battery_capacity.png")
    window._on_history_json_selected(str(sweep), "battery_load")
    grab(window, "test_bench_battery_load.png")

    window._show_battery_history("C01")
    dialog = window._battery_history_dialog
    dialog.resize(900, 720)
    settle(0.5, until=lambda: not dialog.loading)
    grab(dialog, "battery_history.png")
    dialog.plot_tabs.setCurrentIndex(1)
    settle(0.5, until=lambda: not dialog.loading_curves)
    grab(dialog, "battery_history_curves.png")
    dialog.close()

    window._show_cell_matching()
    matching = window._cell_matching_dialog
    matching.resize(880, 700)
    settle(0.5, until=lambda: not matching.loading)
    matching.run_match()
    grab(matching, "cell_matching.png")
    matching.close()

    from load_test_bench.viewer.main_window import ViewerMainWindow
    viewer = ViewerMainWindow()
    viewer.resize(1400, 950)
    viewer.show()
    settle(1.5)
    panel = viewer.test_panels["battery_capacity"]
    from PySide6.QtCore import Qt
    for row in range(panel.table.rowCount()):
        item = panel.table.item(row, 0)
        if item is not None and item.flags() & Qt.ItemIsUserCheckable and row < 5:
            item.setCheckState(Qt.Checked)
    settle(3)
    grab(viewer, "test_viewer_main.png")

    print(f"Demo data: {data_dir}")
    os._exit(0)  # Skip the close questions of the windows


if __name__ == "__main__":
    main()
