# Load Test Bench & Viewer

A cross-platform suite of applications for controlling the aTorch DL24P electronic load and analyzing battery test data with professional visualization.

## Overview

This project includes **two applications**:

1. **Test Bench** - Real-time device control and data acquisition
2. **Test Viewer** - Offline analysis and comparison of saved test data

Both applications are designed for battery testing, characterization, and quality control with publication-quality plots and comprehensive data export.

## Features

### Test Bench (`python -m load_test_bench.main`)

**Device Control:**
- USB HID connection (no serial adapter needed)
- Bluetooth LE (DL24_BLE) for monitoring and load on/off, with software cutoff and time limit (limited by the firmware, see Known Issues)
- Real-time plotting with auto-scaling
- Live monitoring of voltage, current, power, temperature, capacity, and energy
- Four load modes: Constant Current (CC), Constant Power (CP), Constant Voltage (CV), Constant Resistance (CR)

**Test Panels:**
- **Battery Capacity** - Discharge tests with voltage cutoff and time limits, test presets per chemistry; optional **Resistance Check** (a short pulse every few % of capacity: resistance by state of charge), **Rate Steps** (capacity at several currents in one test) and a **Profile** discharge type (a device's consumption from a CSV file, repeated until the cutoff: runtime with that device)
- **Battery Load** - Load curve characterization (current/power/resistance sweep) with a rated internal resistance (OK / Warning / Bad), "Quick Health" presets from 0.06 A to 5 A, and a **Pulse** test (short current pulses from a base current, e.g. an RC car starting off; presets per model class)
- **Battery Charger Output** - Charger output characterization
- **Charger Load** - AC adapter load testing
- **Power Bank Capacity** - Power bank capacity and efficiency testing
- **Cable Test** - Cable resistance: a reference sweep with the shortest good leads, then the same sweep through the cable (USB cables rated by the voltage drop at their rated current)
- **Monitor** - Logs voltage and the external probe temperature with the load off (e.g. a battery on an external charger), with events at a temperature or voltage limit

**Battery Analysis:**
- **Battery History** (Tools menu): all tests of one battery by its Serial Number, with state of health (capacity / nominal) and resistance over time
- Capacity and resistance converted to 25 °C from the external temperature probe, so tests at different room temperatures are comparable
- **Cell Matching** (Tools menu): grades tested cells (A/B/C by state of health, high resistance flagged) and groups them into series packs with the least capacity and resistance spread
- **Battery report**: a one-page PDF or HTML report per battery (info, verdict, charts, list of tests)

**Safety:**
- Checks at start against the battery info: maximum current (datasheet value or C rating), per-cell minimum cutoff, predicted voltage drop of a sweep
- Software temperature cutoff from the external probe (Settings → Testing → Safety); the DL24P itself only protects its own heatsink
- Event command: runs a script of your own on the temperature cutoff and on Monitor events, e.g. to switch off a smart plug with the charger

**Data Management:**
- SQLite database for permanent storage
- Auto-save to JSON with test metadata
- Export to CSV, JSON, or Excel
- Database management tools (statistics, purge)
- Session state persistence across restarts

**Battery Presets:**
- Categories: camera (Canon, Nikon, Lumix, Leica, etc.), cylindrical (18650, 21700, 14500, LiFePO4, etc.), AA/AAA/9V (Eneloop, 1.5 V Li-Ion), LiPo pouch, RC LiPo packs, coin cells and lead acid
- Maximum discharge current in A or as a C rating (e.g. "15C"), protection board flag, dimensions and connector
- Capacity estimate of a LiPo pouch cell from its dimensions (for unreadable labels)
- User-defined custom presets
- Manufactured date tracking

**Automation:**
- Configurable test profiles
- Voltage cutoff detection
- Time-based tests
- Progress tracking with capacity estimation
- Alert notifications

### Test Viewer (`python -m load_test_bench.viewer`)

**Analysis Features:**
- Multi-file comparison with checkbox selection
- Publication-quality matplotlib + seaborn plots
- Independent rendering per test type
- Color-coded datasets with legend
- X-axis selection (Time, Current, Power, Load R, Capacity, Energy)
- Y-axis auto-scaling with nice multiples (1, 2, 5, 10)

**Data Organization:**
- Automatic file discovery and categorization
- Filter by test type (Battery Capacity, Battery Load, etc.)
- Sort by date, manufacturer, name, capacity
- Display manufactured date and test conditions
- JSON and raw data viewers

**File Management:**
- Auto-reload when files change
- Preserve checkbox states across refreshes
- Date timestamps for test grouping
- Delete tests directly from viewer

## Screenshots

Made from generated demo data by `python take_screenshots.py` (headless, does not touch your data).

**Battery Capacity test** - a discharge curve loaded from History, with its summary

![Battery Capacity test](screenshots/test_bench_battery_capacity.png)

**Battery Load test** - voltage vs. current sweep with the rated resistance

![Battery Load test](screenshots/test_bench_battery_load.png)

**Battery History** - state of health and resistance (with the 95 % interval of each fit) of one cell over a year

![Battery History](screenshots/battery_history.png)

**Discharge curves** - the capacity tests of the same cell overlaid: the capacity fades and the voltage sags

![Discharge curves](screenshots/battery_history_curves.png)

**Cell Matching** - grades the tested cells and groups them into packs

![Cell Matching](screenshots/cell_matching.png)

**Test Viewer** - several capacity tests compared

![Test Viewer](screenshots/test_viewer_main.png)

## Requirements

- **Python 3.10+**
- **Operating System:** Windows, macOS, or Linux
- **Hardware:** aTorch DL24P electronic load (VID=0x0483, PID=0x5750)
  - Power connector: Forspzde SV5.5-5, #10 M5, 12-10 AWG (fork pitch ~7mm, terminal width ~2mm per tab)
    - Each blade is equivalent to a 2.8mm spade terminal
    - Note: SV5.5-5 is a cable cross-section rating, not a lug dimension — verify actual lug dimensions before ordering

## Installation

1. **Clone the repository:**
   ```bash
   git clone https://github.com/nevetssf/aTorch-DL24P.git
   cd aTorch-DL24P
   ```

2. **Create a virtual environment:**
   ```bash
   python -m venv .venv
   source .venv/bin/activate  # On Windows: .venv\Scripts\activate
   ```

3. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

## Usage

### Test Bench Application

Run the main application:
```bash
python -m load_test_bench.main
```

**macOS: First-Time Setup After Power Cycle**

After power-cycling the DL24P, macOS requires a one-time initialization step before the app can communicate with the device. This is because macOS's HID driver uses SET_REPORT control transfers, while the DL24P firmware needs interrupt OUT transfers for its initialization sequence.

```bash
# Install libusb (one-time)
brew install libusb
pip install pyusb

# Run after each device power cycle (requires sudo for USB endpoint access)
sudo DYLD_LIBRARY_PATH=/opt/homebrew/lib .venv/bin/python usb_prepare.py
```

This sends the SET_IDLE HID class request and initialization sequence that Windows sends automatically during USB enumeration. You only need to run this once after power-cycling the device — the device retains its initialized state across USB disconnects.

**USB Connection Note (Apple Silicon Macs):**
The DL24P may not be detected when plugged directly into a Thunderbolt port. Connect it through a **USB hub** or dock's USB-A port instead — the hub handles the USB 2.0 speed negotiation the device requires.

**Quick Start:**
1. Connect your DL24P via USB (through a hub on Apple Silicon Macs — see note above)
2. On macOS, run `usb_prepare.py` if the device was power-cycled (see above)
3. Select "USB HID" connection type and click "Connect"
4. Choose a test panel (Battery Capacity, Battery Load, etc.)
5. Configure test parameters
6. Click "Start"
7. Data is saved to the database and to JSON files in the data directory (see [User Data Locations](#user-data-locations))

**Battery Capacity Test:**
1. Select a battery preset or enter specs manually
2. Set discharge current (CC mode)
3. Set voltage cutoff (e.g., 3.0V for Li-Ion)
4. Optionally enable time limit
5. Click "Start"
6. Test stops automatically at cutoff voltage

**Battery Load Test:**
1. Select a test preset (e.g. "Quick Health") or configure the sweep: load type (current, power or resistance), Min, Max and Steps
2. Set the dwell time per step and the voltage cutoff
3. Click "Start"
4. Creates a load curve showing voltage vs. load; current sweeps rate the internal resistance in the summary

**Pulse Test (Battery Load, load type "Pulse"):**
1. Select a pulse preset (e.g. "RC car 1-4A x6") or set Base and Pulse current, Count, Interval and Pulse Width
2. Set the voltage cutoff to the voltage at which your device switches off
3. Click "Start"
4. After each pulse the battery must still supply the base current; the result is Passed, Low margin, Below cutoff or Tripped. The DL24P averages its readings over about a second, so the voltage during a short pulse is estimated from the battery's resistance

**Monitor:**
1. Tape the external temperature probe to the battery and connect the battery to the DL24P (and to its charger)
2. Set the temperature limit (default 45 °C) and optionally a voltage limit
3. Click "Start": the load stays off, voltage and temperature are logged, and each limit notifies you once and runs the event command (Settings → Testing → Safety)

### Test Viewer Application

Run the viewer:
```bash
python -m load_test_bench.viewer
```

**Quick Start:**
1. Application auto-loads test files from `test_data/` in the data directory (see [User Data Locations](#user-data-locations))
2. Switch between test type tabs (Battery Capacity, Battery Load, etc.)
3. Check boxes to select datasets for comparison
4. Choose X-axis parameter (Time, Current, Power, etc.)
5. Toggle Y-axis parameters (Voltage, Current, etc.)
6. Click color buttons to change dataset colors
7. View raw JSON or delete tests using buttons

## Building Executables

Create standalone executables for distribution:

### Windows:
```bash
python build.py
# Creates: dist/Load Test Bench.exe
```

### macOS:
```bash
python build.py
# Creates: dist/Load Test Bench.app
```

The build script automatically:
- Bundles all dependencies
- Includes battery presets and resources
- Creates platform-specific icons
- Generates single-file executables

## User Data Locations

All user data is stored in the platform data directory:

- **macOS:** `~/Library/Application Support/Load Test Bench/`
- **Windows:** `%APPDATA%\Load Test Bench\`
- **Linux:** `~/.local/share/Load Test Bench/`

Contents:
- `tests.db` - SQLite database (permanent storage)
- `test_data/` - Auto-saved JSON test results
- `sessions/` - Panel state files (restored on restart)
- `presets/` - User-saved presets (battery, test, etc.)

## Project Structure

```
load-test-bench/
├── load_test_bench/
│   ├── protocol/         # Device communication (USB HID, serial)
│   ├── gui/              # Test Bench GUI panels
│   ├── viewer/           # Test Viewer application
│   ├── data/             # Database and export
│   ├── automation/       # Test profiles and runner
│   └── alerts/           # Notifications
├── tests/                # Unit and GUI tests (374 tests)
├── resources/            # Presets, help, icons
│   ├── battery_capacity/ # Battery presets by category, capacity test presets
│   ├── battery_load/     # Load sweep, Quick Health and pulse test presets
│   ├── battery_charger/  # Charger output presets
│   ├── charger/          # Charger load presets
│   ├── power_bank/       # Power bank presets
│   ├── help/             # Built-in help (help.html)
│   ├── load_profiles/    # Example load profiles (CSV)
│   └── icons/            # Application icons
├── build.py              # PyInstaller build script
└── run_load_test_bench.py # Launcher for frozen builds
```

## Testing

Run the test suite:
```bash
pytest                    # Run all tests
pytest -v                 # Verbose output
pytest tests/test_protocol.py  # Specific test file
```

**Test Coverage:** 374 tests across 29 test files:
- Protocol encoding/decoding (USB HID, Bluetooth LE, PX100 legacy), finer energy from the capacity counter
- Database operations, CSV/JSON export, test profiles
- Alert conditions
- Safety checks (cutoff, C rate, resistance probe, plausibility)
- Resistance rating, pulse test, cable test, temperature cutoff, Monitor and event command
- Battery History, temperature compensation, resistance check, rate steps, load profiles, cell matching and the battery report
- GUI tests of the test panels (run headless with `QT_QPA_PLATFORM=offscreen`)

## Cross-Platform Compatibility

This application is fully cross-platform:

- **GUI:** PySide6 (Qt) - native look and feel on all platforms
- **Plots:** pyqtgraph, matplotlib, seaborn - cross-platform rendering
- **USB Communication:** hidapi - Windows/macOS/Linux support
- **Database:** SQLite - built into Python
- **File Paths:** pathlib - platform-independent

Tested on:
- macOS (Darwin 25.2.0)
- Windows 10/11
- Linux (Ubuntu 22.04+)

## Known Issues

See [TODO.md](TODO.md) for items being worked on.

**Current Limitations:**
- **macOS power-cycle initialization:** After power-cycling the DL24P, run `usb_prepare.py` once before using the app (see Quick Start above). This is not needed on Windows, where the OS sends the required HID class requests automatically during USB enumeration.
- Bluetooth LE is limited by the device firmware: low-resolution readings and load on/off only; current, cutoff and mode must be set on the device (use USB HID for tests)
- Device timing readout may need calibration
- Some device commands may not work over USB HID (e.g., Reset Counters)

## Documentation

- **CLAUDE.md** - Development guide and architecture documentation
- **TODO.md** - Roadmap and known issues
- **Protocol Documentation:** https://www.improwis.com/projects/sw_dl24/

## Contributing

Contributions are welcome! Please:
1. Fork the repository
2. Create a feature branch
3. Add tests for new functionality
4. Submit a pull request

## License

MIT License - see LICENSE file for details

## Acknowledgments

- **GUI Framework:** [PySide6](https://doc.qt.io/qtforpython/) (Qt for Python)
- **Real-time Plotting:** [pyqtgraph](https://www.pyqtgraph.org/)
- **Publication Plots:** [matplotlib](https://matplotlib.org/) + [seaborn](https://seaborn.pydata.org/)
- **USB HID Support:** [hidapi](https://github.com/trezor/cython-hidapi)
- **Serial Communication:** [pyserial](https://github.com/pyserial/pyserial)
- **Data Analysis:** [pandas](https://pandas.pydata.org/) + [numpy](https://numpy.org/)
- **Protocol Documentation:** [Improwis DL24 Project](https://www.improwis.com/projects/sw_dl24/)

## Support

For issues, questions, or feature requests, please open an issue on GitHub:
https://github.com/nevetssf/aTorch-DL24P/issues

---

**Built with ❤️ for battery enthusiasts, engineers, and makers**
