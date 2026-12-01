"""Cable Test panel: cable resistance from a reference sweep and a sweep through the cable."""

import datetime
import html
import json
import time
from typing import List, Optional, Tuple

from PySide6.QtCore import QTimer, Qt, Signal, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMessageBox, QProgressBar, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from ..automation.cable_test import (
    BAD, CABLE_TYPES, DEFAULT_CABLE_TYPE, OK, WARNING, SweepResult, awg_equivalent, evaluate_cable,
    fit_sweep, settled_step, sweep_currents, voltage_drop,
)
from .ble_mode import block_start_if_ble, insert_notice_in_group, SWEEP_NOTICE

REFERENCE = "reference"
CABLE = "cable"
# The DL24P may take several seconds after load-on before it draws current
LOAD_START_TIMEOUT_S = 15.0
# Settled samples: the second half of each step
SETTLE_FRACTION = 0.5
DROP_CURRENTS_A = (1.0, 2.0, 3.0)

HELP_TEXT = (
    "1. Reference: screw the USB adapter onto the DL24P and connect the source (USB charger or "
    "power bank that can supply Max Current) with the shortest good cable you have (10-20 cm), "
    "then press Reference.\n"
    "2. Cable: replace it with the tested cable (same source, same port), then press Cable. "
    "Further cables: repeat step 2.\n"
    "The result is relative to the short cable (typically 30-60 mΩ lower than the real value)."
)


def _wrapped_tooltip(text: str, width: int = 360) -> str:
    body = html.escape(text).replace("\n", "<br>")
    return f"<table width='{width}'><tr><td>{body}</td></tr></table>"


# A start needs a reading at most this old (the poll runs about once per second)
STATUS_MAX_AGE_S = 3.0

class CableTestPanel(QWidget):
    """Measure a cable's resistance with two current sweeps."""

    test_started = Signal()  # Emitted when a sweep starts (MainWindow locks controls)
    test_stopped = Signal()  # Emitted when a sweep ends

    _RATING_COLORS = {OK: "#2e7d32", WARNING: "#f9a825", BAD: "#c62828"}

    def __init__(self):
        super().__init__()
        from ..config import get_data_dir
        self._data_dir = get_data_dir()
        self._session_file = self._data_dir / "sessions" / "cable_test_session.json"
        self._loading_settings = False

        self._device = None
        self._ble_mode = False
        self._test_running = False
        self._run_kind = None
        self._currents: List[float] = []
        self._step = -1  # -1: waiting for the load to start drawing current
        self._step_started = 0.0
        self._run_started = 0.0
        self._samples: List[Tuple[float, float, float]] = []  # (time, current, voltage) of this step
        self._steps: List[Tuple[float, float]] = []
        self._readings: List[dict] = []
        self._ocv_v: Optional[float] = None
        self._last_status = None
        self._last_status_time = 0.0

        self.reference: Optional[SweepResult] = None
        self.cable: Optional[SweepResult] = None
        self.result = None

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._on_tick)

        self._create_ui()
        self._load_session()
        self._connect_save_signals()
        self._show_results()

    # ----------------------------------------------------------------- UI

    def _create_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        # Left: test conditions
        conditions = QGroupBox("Test Conditions")
        conditions.setFixedWidth(350)
        form = QFormLayout(conditions)

        self.max_current_spin = QDoubleSpinBox()
        self.max_current_spin.setRange(0.1, 10.0)
        self.max_current_spin.setDecimals(2)
        self.max_current_spin.setSingleStep(0.5)
        self.max_current_spin.setSuffix(" A")
        self.max_current_spin.setValue(3.0)
        self.max_current_spin.setToolTip("Highest test current. Use the same value for the reference and the "
                                         "cable. Higher currents measure small resistances more precisely.")
        form.addRow("Max Current", self.max_current_spin)

        steps_row = QHBoxLayout()
        self.steps_spin = QSpinBox()
        self.steps_spin.setRange(3, 10)
        self.steps_spin.setValue(4)
        steps_row.addWidget(self.steps_spin)
        steps_row.addWidget(QLabel("Dwell"))
        self.dwell_spin = QSpinBox()
        self.dwell_spin.setRange(3, 60)
        self.dwell_spin.setValue(6)
        self.dwell_spin.setSuffix(" s")
        steps_row.addWidget(self.dwell_spin)
        form.addRow("Steps", steps_row)

        self.cutoff_spin = QDoubleSpinBox()
        self.cutoff_spin.setRange(0.0, 60.0)
        self.cutoff_spin.setDecimals(2)
        self.cutoff_spin.setSuffix(" V")
        self.cutoff_spin.setValue(4.0)
        self.cutoff_spin.setToolTip("The load switches off below this voltage, e.g. when a charger "
                                    "cannot supply the current (4.0 V for 5 V USB).")
        form.addRow("V Cutoff", self.cutoff_spin)

        help_label = QLabel(HELP_TEXT)
        help_label.setWordWrap(True)
        help_label.setStyleSheet("color: gray;")
        form.addRow(help_label)
        layout.addWidget(conditions)

        # Middle: cable info
        info = QGroupBox("Cable Info")
        info.setFixedWidth(330)
        info_form = QFormLayout(info)
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("e.g. Anker USB-C 1 m")
        info_form.addRow("Name", self.name_edit)
        self.type_combo = QComboBox()
        self.type_combo.addItems(list(CABLE_TYPES))
        self.type_combo.setCurrentText(DEFAULT_CABLE_TYPE)
        self.type_combo.currentTextChanged.connect(self._on_type_changed)
        # The default type's current limit applies before any change (and without a session)
        self.max_current_spin.setMaximum(CABLE_TYPES[DEFAULT_CABLE_TYPE].max_a)
        info_form.addRow("Type", self.type_combo)
        self.length_spin = QDoubleSpinBox()
        self.length_spin.setRange(0.0, 50.0)
        self.length_spin.setDecimals(2)
        self.length_spin.setSingleStep(0.25)
        self.length_spin.setSuffix(" m")
        self.length_spin.setSpecialValueText("–")
        self.length_spin.setValue(1.0)
        self.length_spin.setToolTip("Cable length, used to estimate the wire gauge (AWG)")
        info_form.addRow("Length", self.length_spin)
        self.notes_edit = QLineEdit()
        info_form.addRow("Notes", self.notes_edit)
        layout.addWidget(info)

        # Right: control and results
        control = QGroupBox("Test Control")
        control_layout = QVBoxLayout(control)
        buttons = QHBoxLayout()
        self.reference_btn = QPushButton("1. Reference")
        self.reference_btn.setToolTip("Sweep with the shortest possible leads (source and adapters only)")
        self.reference_btn.clicked.connect(lambda: self._on_run_clicked(REFERENCE))
        buttons.addWidget(self.reference_btn)
        self.cable_btn = QPushButton("2. Cable")
        self.cable_btn.setToolTip("Sweep with the cable between the same source and adapter")
        self.cable_btn.clicked.connect(lambda: self._on_run_clicked(CABLE))
        buttons.addWidget(self.cable_btn)
        control_layout.addLayout(buttons)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        control_layout.addWidget(self.progress_bar)
        self.status_label = QLabel("Not Connected")
        self.status_label.setAlignment(Qt.AlignCenter)
        self.status_label.setStyleSheet("color: red;")
        control_layout.addWidget(self.status_label)

        self.reference_label = QLabel()
        self.reference_label.setWordWrap(True)
        control_layout.addWidget(self.reference_label)

        self.summary_table = QTableWidget(1, 5)
        self.summary_table.setHorizontalHeaderLabels(["Cable R", "Drop @ max", "Loss @ max", "AWG", "Rating"])
        for col, tip in enumerate(["Cable resistance, both conductors and contacts (cable run - reference)",
                                   "Voltage drop on the cable at the max current",
                                   "Power lost in the cable at the max current",
                                   "Equivalent copper wire gauge for the entered length",
                                   "Cable rating (USB cables, by the voltage drop at the rated current)"]):
            self.summary_table.horizontalHeaderItem(col).setToolTip(tip)
        self.summary_table.verticalHeader().setVisible(False)
        self.summary_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.summary_table.setSelectionMode(QTableWidget.NoSelection)
        self.summary_table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.summary_table.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        for col in range(5):
            self.summary_table.horizontalHeader().setSectionResizeMode(col, QHeaderView.Stretch)
        self.summary_table.setRowHeight(0, 35)
        self.summary_items = []
        for col in range(5):
            item = QTableWidgetItem("--")
            item.setTextAlignment(Qt.AlignCenter)
            self.summary_table.setItem(0, col, item)
            self.summary_items.append(item)
        self.summary_table.setFixedHeight(self.summary_table.horizontalHeader().height() + 37)
        control_layout.addWidget(self.summary_table)

        self.drops_label = QLabel()
        self.drops_label.setWordWrap(True)
        control_layout.addWidget(self.drops_label)
        self.notes_label = QLabel()
        self.notes_label.setWordWrap(True)
        self.notes_label.setStyleSheet("color: #E0A030;")
        control_layout.addWidget(self.notes_label)
        control_layout.addStretch()

        save_row = QHBoxLayout()
        self.autosave_checkbox = QCheckBox("Auto Save")
        self.autosave_checkbox.setChecked(True)
        self.autosave_checkbox.setToolTip("Save each cable result to the test data folder")
        save_row.addWidget(self.autosave_checkbox)
        save_row.addStretch()
        control_layout.addLayout(save_row)

        layout.addWidget(control, 1)

    def _on_type_changed(self, cable_type: str):
        spec = CABLE_TYPES.get(cable_type)
        if spec is None:
            return
        self.max_current_spin.setMaximum(spec.max_a)
        if not self._loading_settings:
            self.max_current_spin.setValue(spec.rated_a or min(3.0, spec.max_a))
        if self.cable is not None:
            self._show_results()

    # ------------------------------------------------------ device / main window

    def set_device_and_plot(self, device, plot_panel=None):
        if device is None and self._test_running:
            self._stop("Device disconnected during the test.", error=True)
        if device is not self._device:
            self._last_status = None  # A reading of another connection says nothing about this one
        self._device = device
        self.set_connected(device is not None and getattr(device, "is_connected", False))

    def set_connected(self, connected: bool):
        if self._test_running:
            return
        if connected:
            self.status_label.setText("Ready")
            self.status_label.setStyleSheet("color: green; font-weight: bold;")
        else:
            self.status_label.setText("Not Connected")
            self.status_label.setStyleSheet("color: red;")

    def set_ble_mode(self, enabled: bool) -> None:
        self._ble_mode = enabled
        insert_notice_in_group(self, "Test Conditions", SWEEP_NOTICE).setVisible(enabled)

    def set_inputs_enabled(self, enabled: bool) -> None:
        if enabled and self._test_running:
            return
        for widget in (self.max_current_spin, self.steps_spin, self.dwell_spin, self.cutoff_spin,
                       self.name_edit, self.type_combo, self.length_spin, self.notes_edit,
                       self.autosave_checkbox):
            widget.setEnabled(enabled)
        if enabled:
            self.reference_btn.setEnabled(True)
            self.cable_btn.setEnabled(True)
            self.reference_btn.setText("1. Reference")
            self.cable_btn.setText("2. Cable")

    @Slot(object)
    def update_status(self, status) -> None:
        """Device status from MainWindow (main thread)."""
        if status is not None and getattr(status, "measurement_valid", True) is False:
            # No COUNTERS reply: placeholder values (load_on False), not a measurement. A running
            # sweep ignores it; between runs the load state is unknown now, so no start on old data
            if not self._test_running:
                self._last_status = None
            return
        self._last_status = status
        received_at = getattr(status, "received_at", None)
        # A delayed status keeps the age it had when the device answered
        self._last_status_time = received_at if isinstance(received_at, (int, float)) else time.monotonic()
        if not self._test_running or status is None:
            return
        now = time.time()
        if self._step >= 0:
            self._readings.append({
                "timestamp": datetime.datetime.now().isoformat(), "run": self._run_kind,
                "set_current_a": self._currents[self._step],
                "voltage_v": status.voltage_v, "current_a": status.current_a,
            })
            if now - self._step_started >= SETTLE_FRACTION * self.dwell_spin.value():
                self._samples.append((now, status.current_a, status.voltage_v))
        # Load-off check only once current flows: the DL24P may take seconds to start
        if self._step >= 0 and not status.load_on:
            self._stop("Load switched off: cutoff reached or the source cannot supply the current?",
                       error=True)

    # ------------------------------------------------------------------ runs

    def _status_age_s(self) -> float:
        """Age of the last reading: from the device's own stamp (USB HID: when the reply arrived,
        time.monotonic()), else from when the panel received it."""
        return time.monotonic() - self._last_status_time

    def _ready_status(self):
        """The current reading if a run may start now (connected, fresh, load off, source voltage),
        else None after telling the user why. Called again after any question to the user."""
        if self._device is None or not self._device.is_connected:
            QMessageBox.warning(self, "Not Connected", "Connect the DL24P first.")
            return None
        # Only a current, complete reading of this connection tells whether the load is off
        status = self._last_status
        if status is None or self._status_age_s() > STATUS_MAX_AGE_S:
            QMessageBox.warning(self, "No Current Reading",
                                "No current reading from the DL24P: wait a moment and try again.")
            return None
        if status.load_on:
            QMessageBox.warning(self, "Load Is On", "Switch the load off (or stop the running test) first.")
            return None
        if not status.voltage_v or status.voltage_v <= self.cutoff_spin.value():
            QMessageBox.warning(self, "No Source Voltage",
                                "No voltage above the cutoff at the DL24P input: connect the source first.")
            return None
        return status

    def _on_run_clicked(self, kind: str):
        if self._test_running:
            self._stop("Aborted", error=True)
            return
        if block_start_if_ble(self):
            return
        if self._ready_status() is None:
            return
        if kind == CABLE and self.reference is not None and \
                abs(self.reference.max_current_a - self.max_current_spin.value()) > 0.2 * self.max_current_spin.value():
            if QMessageBox.question(
                    self, "Different Current",
                    f"The reference ran up to {self.reference.max_current_a:.2f} A, this run would go to "
                    f"{self.max_current_spin.value():.2f} A. The results are only comparable at the same "
                    "current. Continue anyway?") != QMessageBox.Yes:
                return
        if kind == CABLE and self.reference is None:
            if QMessageBox.question(
                    self, "No Reference",
                    "No reference measured yet: the result will include the source and adapters. "
                    "Continue anyway?") != QMessageBox.Yes:
                return
        # Readings kept arriving while a question was open: check the state again right before
        # the device is configured
        status = self._ready_status()
        if status is None:
            return

        self._ocv_v = status.voltage_v
        self._currents = sweep_currents(self.max_current_spin.value(), self.steps_spin.value())
        self._run_kind = kind
        self._step = -1
        self._steps = []
        self._samples = []
        self._readings = []
        # Every setting must be accepted before the load is switched on (a refused one could leave
        # the previous test's current or cutoff on the device)
        try:
            for name, apply in (("mode", lambda: self._device.set_mode(0)),  # CC
                                ("voltage cutoff", lambda: self._device.set_voltage_cutoff(self.cutoff_spin.value())),
                                ("current", lambda: self._device.set_current(self._currents[0]))):
                if apply() is False:
                    QMessageBox.critical(self, "Device Error",
                                         f"The DL24P did not accept the {name}: the test was not started.")
                    return
            if self._device.turn_on() is False:
                self._report_failed_start("The load could not be switched on.")
                return
        except Exception as e:
            self._report_failed_start(f"Failed to configure device: {e}")
            return

        self._test_running = True
        self._run_started = time.time()
        self.test_started.emit()
        self.set_inputs_enabled(False)
        active, other = (self.reference_btn, self.cable_btn) if kind == REFERENCE else (self.cable_btn, self.reference_btn)
        active.setText("Abort")
        active.setEnabled(True)
        other.setEnabled(False)
        self.progress_bar.setValue(0)
        self._set_status("Waiting for the load to draw current...", "orange")
        self._timer.start(250)

    def _on_tick(self):
        if not self._test_running:
            return
        now = time.time()
        status = self._last_status
        if self._step < 0:
            if status is not None and status.load_on and status.current_a >= 0.5 * self._currents[0]:
                self._begin_step(0, now)
            elif now - self._run_started > LOAD_START_TIMEOUT_S:
                self._stop("The load did not start drawing current.", error=True)
            return
        if now - self._step_started < self.dwell_spin.value():
            return

        setpoint = self._currents[self._step]
        step = settled_step([(c, v) for _, c, v in self._samples], setpoint)
        if step is None:
            got = status.current_a if status else 0
            self._stop(f"The current did not reach {setpoint:.2f} A (got {got:.2f} A): the source may "
                       "limit its current. Lower Max Current.", error=True)
            return
        self._steps.append(step)
        if self._step + 1 >= len(self._currents):
            self._finish_run()
            return
        try:
            accepted = self._device.set_current(self._currents[self._step + 1]) is not False
        except Exception as e:
            self._stop(f"Failed to set the current: {e}", error=True)
            return
        if not accepted:
            self._stop(f"The DL24P did not accept {self._currents[self._step + 1]:.2f} A: the test was stopped.",
                       error=True)
            return
        self._begin_step(self._step + 1, now)

    def _begin_step(self, index: int, now: float):
        self._step = index
        self._step_started = now
        self._samples = []
        self.progress_bar.setValue(int(100 * index / len(self._currents)))
        self._set_status(f"{self._run_kind.title()}: step {index + 1}/{len(self._currents)} "
                         f"({self._currents[index]:.2f} A)", "orange")

    def _report_failed_start(self, message: str) -> None:
        """A start that failed after commands were sent: the load may be on, switch it off and say so."""
        if self._turn_off():
            QMessageBox.critical(self, "Device Error", message)
            return
        self._set_status("Load could NOT be switched off!", "red")
        QMessageBox.critical(self, "Device Error",
                             f"{message}\n\nThe load may be on and could NOT be switched off. "
                             "Switch it off on the DL24P now.")

    def _turn_off(self) -> bool:
        """True if the load is switched off (or there is no device)."""
        if self._device is None:
            return True
        try:
            return self._device.turn_off() is not False
        except Exception as e:
            print(f"Cable Test: failed to turn off load: {e}")
            return False

    def _stop(self, message: str, error: bool = False, quiet: bool = False) -> bool:
        """End the run; True if the load is off. quiet: the caller informs the user (e.g. the
        temperature cutoff), also about a failed switch-off."""
        self._timer.stop()
        off = self._turn_off()
        self._test_running = False
        self.set_inputs_enabled(True)
        self.test_stopped.emit()
        if not off:
            current = self._currents[self._step] if 0 <= self._step < len(self._currents) else None
            self._set_status("Load could NOT be switched off!", "red")
            if not quiet:
                QMessageBox.warning(self, "Cable Test",
                                    f"{message}\n\nThe load could NOT be switched off"
                                    + (f" and may still draw {current:.2f} A" if current else "")
                                    + ". Switch it off on the DL24P now.")
            return False
        self._set_status(message if len(message) < 60 else "Stopped", "red" if error else "green")
        if error and message != "Aborted" and not quiet:
            QMessageBox.warning(self, "Cable Test Stopped", message)
        return True

    def _finish_run(self):
        timestamp = datetime.datetime.now().isoformat(timespec="seconds")
        result = fit_sweep(self._steps, self._ocv_v, timestamp)
        kind = self._run_kind
        self.progress_bar.setValue(100)
        if result is None:
            self._stop("Not enough steps for a fit.", error=True)
            return
        self._stop(f"{kind.title()} done: {result.resistance_ohm * 1000:.0f} mΩ")
        if kind == REFERENCE:
            self.reference = result
            self.cable = None
        else:
            self.cable = result
        self._show_results()
        self._save_session()
        if kind == CABLE and self.autosave_checkbox.isChecked():
            self._save_result()

    def _set_status(self, text: str, color: str):
        self.status_label.setText(text)
        self.status_label.setStyleSheet(f"color: {color}; font-weight: bold;")

    # --------------------------------------------------------------- results

    def _show_results(self):
        if self.reference is not None:
            ref = self.reference
            self.reference_label.setText(
                f"Reference: {ref.resistance_ohm * 1000:.0f} mΩ (R² {ref.r_squared:.3f}, "
                f"up to {ref.max_current_a:.2f} A, {ref.timestamp.replace('T', ' ')})")
        else:
            self.reference_label.setText("Reference: not measured yet")

        for item in self.summary_items:
            item.setText("--")
            item.setToolTip("")
            item.setForeground(self.palette().text())
        self.drops_label.setText("")
        self.notes_label.setText("")
        self.result = None
        if self.cable is None:
            return

        result = evaluate_cable(self.cable, self.reference, self.type_combo.currentText(),
                                self.length_spin.value())
        self.result = result
        resistance = result.resistance_ohm if result.resistance_ohm is not None else result.total_ohm
        max_a = self.cable.max_current_a
        drop, loss = voltage_drop(resistance, max_a)
        prefix = "" if result.resistance_ohm is not None else "total "
        self.summary_items[0].setText(f"{prefix}{resistance * 1000:.0f} mΩ")
        self.summary_items[1].setText(f"{drop:.2f} V")
        self.summary_items[2].setText(f"{loss:.2f} W")
        awg = awg_equivalent(result.resistance_ohm, self.length_spin.value()) if result.resistance_ohm else None
        self.summary_items[3].setText(f"~{awg:.0f}" if awg is not None else "--")
        rating = self.summary_items[4]
        rating.setText(result.label)
        if result.level in self._RATING_COLORS:
            rating.setForeground(QColor(self._RATING_COLORS[result.level]))
        tooltip = _wrapped_tooltip(result.details + ("\n\n" + "\n".join(result.notes) if result.notes else ""))
        for item in self.summary_items:
            item.setToolTip(tooltip)
        drops = ", ".join(f"{a:g} A: {voltage_drop(resistance, a)[0]:.2f} V / {voltage_drop(resistance, a)[1]:.2f} W"
                          for a in DROP_CURRENTS_A)
        self.drops_label.setText(f"Drop / loss at {drops}")
        self.notes_label.setText("\n".join(result.notes))

    def _save_result(self):
        """Save the cable result as JSON in test_data (test_panel_type "cable")."""
        result = self.result
        if result is None or self.cable is None:
            return
        name = self.name_edit.text().strip() or self.type_combo.currentText()
        safe = "".join(c if c.isalnum() or c == "-" else "-" for c in name).strip("-") or "Cable"
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        path = self._data_dir / "test_data" / f"Cable_{safe}_{self.max_current_spin.value():g}A_{stamp}.json"
        start = self._readings[0]["timestamp"] if self._readings else self.cable.timestamp
        end = self._readings[-1]["timestamp"] if self._readings else self.cable.timestamp
        data = {
            "test_panel_type": "cable",
            "cable_info": self.get_cable_info(),
            "test_config": {"max_current_a": self.max_current_spin.value(), "steps": self.steps_spin.value(),
                            "dwell_time": self.dwell_spin.value(), "voltage_cutoff": self.cutoff_spin.value()},
            "summary": {
                "start_time": start, "end_time": end,
                "cable_resistance_ohm": result.resistance_ohm, "total_resistance_ohm": result.total_ohm,
                "reference_resistance_ohm": result.reference_ohm, "rating": result.label,
                "rating_details": result.details, "notes": list(result.notes),
            },
            "reference": self.reference.to_dict() if self.reference else None,
            "cable_run": self.cable.to_dict(),
            "readings": self._readings,
        }
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "w") as f:
                json.dump(data, f, indent=2)
            print(f"Cable Test: saved {path}")
        except OSError as e:
            QMessageBox.warning(self, "Save Error", f"Could not save the result: {e}")

    def get_cable_info(self) -> dict:
        return {"name": self.name_edit.text().strip(), "type": self.type_combo.currentText(),
                "length_m": self.length_spin.value() or None, "notes": self.notes_edit.text().strip()}

    # --------------------------------------------------------------- session

    def _connect_save_signals(self):
        for spin in (self.max_current_spin, self.steps_spin, self.dwell_spin, self.cutoff_spin, self.length_spin):
            spin.valueChanged.connect(self._on_settings_changed)
        for edit in (self.name_edit, self.notes_edit):
            edit.textChanged.connect(self._on_settings_changed)
        self.type_combo.currentTextChanged.connect(self._on_settings_changed)
        self.autosave_checkbox.toggled.connect(self._on_settings_changed)
        self.length_spin.valueChanged.connect(lambda: self.cable is not None and self._show_results())

    def _on_settings_changed(self, *args):
        if not self._loading_settings:
            self._save_session()

    def _save_session(self):
        data = {
            "cable_info": self.get_cable_info(),
            "max_current_a": self.max_current_spin.value(), "steps": self.steps_spin.value(),
            "dwell_time": self.dwell_spin.value(), "voltage_cutoff": self.cutoff_spin.value(),
            "autosave": self.autosave_checkbox.isChecked(),
            "reference": self.reference.to_dict() if self.reference else None,
            "cable_run": self.cable.to_dict() if self.cable else None,
        }
        try:
            self._session_file.parent.mkdir(parents=True, exist_ok=True)
            with open(self._session_file, "w") as f:
                json.dump(data, f, indent=2)
        except OSError as e:
            print(f"Cable Test: could not save session: {e}")

    def _load_session(self):
        if not self._session_file.exists():
            return
        try:
            with open(self._session_file) as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            print(f"Cable Test: could not load session: {e}")
            return
        self._loading_settings = True
        try:
            info = data.get("cable_info", {})
            self.name_edit.setText(info.get("name", ""))
            if info.get("type") in CABLE_TYPES:
                self.type_combo.setCurrentText(info["type"])
                self._on_type_changed(info["type"])
            self.length_spin.setValue(info.get("length_m") or 0)
            self.notes_edit.setText(info.get("notes", ""))
            self.max_current_spin.setValue(data.get("max_current_a", self.max_current_spin.value()))
            self.steps_spin.setValue(data.get("steps", self.steps_spin.value()))
            self.dwell_spin.setValue(data.get("dwell_time", self.dwell_spin.value()))
            self.cutoff_spin.setValue(data.get("voltage_cutoff", self.cutoff_spin.value()))
            self.autosave_checkbox.setChecked(data.get("autosave", True))
            self.reference = SweepResult.from_dict(data.get("reference"))
            self.cable = SweepResult.from_dict(data.get("cable_run"))
        finally:
            self._loading_settings = False
