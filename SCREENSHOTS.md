# Screenshots

The README screenshots are made headless from generated demo data:

```bash
python take_screenshots.py            # writes screenshots/*.png
python take_screenshots.py /some/dir  # elsewhere
```

The script writes a year of demo tests (18650 cells: capacity tests and current sweeps) to a
temporary data directory and points the app at it, so your own data and settings are not read
or changed. It uses Qt's offscreen platform (no window appears) and an English locale.

Captured:
- `test_bench_battery_capacity.png` - a capacity test loaded from History
- `test_bench_battery_load.png` - a current sweep loaded from History
- `battery_history.png` - Battery History of one cell
- `battery_history_curves.png` - its discharge curves over a year
- `cell_matching.png` - Cell Matching with packs of 2
- `test_viewer_main.png` - Test Viewer comparing five capacity tests

To add one, extend `main()` in `take_screenshots.py` and reference the image in README.md.
