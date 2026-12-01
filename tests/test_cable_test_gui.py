"""Cable Test panel: reference and cable sweeps against a simulated source."""

import json
import os
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtCore = pytest.importorskip("PySide6.QtCore")
QtCore.QStandardPaths.setTestModeEnabled(True)
from PySide6.QtWidgets import QApplication  # noqa: E402


@pytest.fixture(autouse=True)
def no_modal_dialogs(monkeypatch):
    """Record message boxes instead of blocking (Yes to questions)."""
    from load_test_bench.gui import cable_test_panel as ctp
    shown = []
    for name in ("warning", "critical", "information"):
        monkeypatch.setattr(ctp.QMessageBox, name, staticmethod(lambda *a, _n=name: shown.append(a[2])))
    monkeypatch.setattr(ctp.QMessageBox, "question",
                        staticmethod(lambda *a: shown.append(a[2]) or ctp.QMessageBox.Yes))
    return shown


class Source:
    """5.1 V source with 100 mOhm, plus the resistance of whatever is in between."""

    is_connected = True

    def __init__(self, extra_ohm=0.0, limit_a=10.0, start_delay_s=2.0):
        self.extra_ohm = extra_ohm
        self.limit_a = limit_a
        self.start_delay_s = start_delay_s
        self.current = 0.0
        self.on_since = None

    def set_mode(self, mode):
        return True

    def set_voltage_cutoff(self, v):
        return True

    def set_current(self, a):
        self.current = a
        return True

    def turn_on(self): self.on_since = Clock.now; return True
    def turn_off(self): self.on_since = None; return True

    @property
    def last_status(self):
        on = self.on_since is not None
        i = min(self.current, self.limit_a) if on and Clock.now - self.on_since >= self.start_delay_s else 0.0
        return SimpleNamespace(voltage_v=5.1 - (0.1 + self.extra_ohm) * i, current_a=i, load_on=on)


class Clock:
    now = 1000.0


@pytest.fixture
def panel(monkeypatch, tmp_path):
    QApplication.instance() or QApplication([])
    from load_test_bench.gui import cable_test_panel as ctp
    monkeypatch.setattr(ctp.time, "time", lambda: Clock.now)
    monkeypatch.setattr(ctp.time, "monotonic", lambda: Clock.now)  # Age of readings
    monkeypatch.setattr(Clock, "now", 1000.0)
    monkeypatch.setattr("load_test_bench.config.get_data_dir", lambda: tmp_path)
    p = ctp.CableTestPanel()
    p.reference = p.cable = None
    p.type_combo.setCurrentText("USB-C to USB-C")
    p.max_current_spin.setValue(3.0)
    p.steps_spin.setValue(4)
    p.dwell_spin.setValue(6)
    p.cutoff_spin.setValue(4.0)
    p.length_spin.setValue(1.0)
    yield p
    p._timer.stop()


def run(panel, device, kind, seconds=60):
    """Drive the panel like MainWindow does: status every second, timer ticks in between."""
    panel.set_device_and_plot(device)
    panel.update_status(device.last_status)
    panel._on_run_clicked(kind)
    for _ in range(seconds * 4):
        if not panel._test_running:
            break
        Clock.now += 0.25
        if Clock.now % 1.0 == 0:
            panel.update_status(device.last_status)
        panel._on_tick()


def test_reference_then_cable(panel, no_modal_dialogs):
    run(panel, Source(), "reference")
    assert panel.reference is not None and abs(panel.reference.resistance_ohm - 0.1) < 0.002
    assert not panel._test_running
    run(panel, Source(extra_ohm=0.2), "cable")
    assert abs(panel.result.resistance_ohm - 0.2) < 0.003
    assert panel.result.label == "Warning"  # 0.6 V at 3 A
    assert panel.summary_items[0].text() == "200 mΩ"
    assert no_modal_dialogs == []
    saved = list((panel._data_dir / "test_data").glob("Cable_*.json"))
    assert len(saved) == 1
    data = json.loads(saved[0].read_text())
    assert data["test_panel_type"] == "cable" and data["summary"]["rating"] == "Warning"
    # Session keeps the reference for the next cable
    session = json.loads(panel._session_file.read_text())
    assert session["reference"]["resistance_ohm"] == panel.reference.resistance_ohm


def test_source_that_cannot_supply_the_current_stops(panel, no_modal_dialogs):
    device = Source(limit_a=1.0)
    run(panel, device, "reference")
    assert not panel._test_running and panel.reference is None
    assert device.on_since is None  # load switched off
    assert "did not reach" in no_modal_dialogs[-1]


def test_load_that_never_starts_times_out(panel, no_modal_dialogs):
    run(panel, Source(start_delay_s=100), "reference")
    assert not panel._test_running and "did not start" in no_modal_dialogs[-1]


def test_abort(panel, no_modal_dialogs):
    device = Source()
    panel.set_device_and_plot(device)
    panel.update_status(device.last_status)
    panel._on_run_clicked("reference")
    assert panel._test_running and panel.reference_btn.text() == "Abort"
    panel._on_run_clicked("reference")
    assert not panel._test_running and device.on_since is None
    assert panel.reference_btn.text() == "1. Reference" and no_modal_dialogs == []


def test_default_usb_c_type_limits_current_before_first_run(panel):
    assert panel.type_combo.currentText() == "USB-C to USB-C"
    panel.max_current_spin.setValue(10.0)
    assert panel.max_current_spin.value() == 5.0


@pytest.mark.parametrize("command", ["set_mode", "set_voltage_cutoff", "set_current"])
def test_failed_setup_never_energizes_load(panel, monkeypatch, command):
    device = Source()
    rejected = Mock(return_value=False)
    turn_on = Mock(wraps=device.turn_on)
    monkeypatch.setattr(device, command, rejected)
    monkeypatch.setattr(device, "turn_on", turn_on)
    run(panel, device, "reference", seconds=0)
    rejected.assert_called_once()
    turn_on.assert_not_called()
    assert not panel._test_running


def test_rejected_second_current_step_stops_load_immediately(panel, monkeypatch):
    device = Source(start_delay_s=0)
    set_current = device.set_current
    requested = []

    def reject_second_step(current):
        requested.append(current)
        return set_current(current) if len(requested) == 1 else False

    monkeypatch.setattr(device, "set_current", reject_second_step)
    run(panel, device, "reference", seconds=7)  # First dwell ended, second still pending
    assert requested == [0.75, 1.5]
    assert device.on_since is None and not panel._timer.isActive()


@pytest.mark.parametrize("finish", ["abort", "complete"])
def test_failed_turn_off_warns_operator(panel, monkeypatch, no_modal_dialogs, finish):
    device = Source()
    turn_off = Mock(return_value=False)
    monkeypatch.setattr(device, "turn_off", turn_off)
    if finish == "abort":
        run(panel, device, "reference", seconds=0)
        panel.reference_btn.click()
    else:
        run(panel, device, "reference")
    assert turn_off.called and device.on_since is not None
    assert any("off" in message.lower() for message in no_modal_dialogs)


def test_incomplete_counters_do_not_interrupt_or_pollute_sweep(panel, no_modal_dialogs):
    device = Source(start_delay_s=0)
    run(panel, device, "reference", seconds=4)  # Inside the settled half of step one
    readings_before = list(panel._readings)
    samples_before = list(panel._samples)
    panel.update_status(SimpleNamespace(measurement_valid=False, load_on=False,
                                        voltage_v=0.0, current_a=0.0))
    assert panel._test_running and device.on_since is not None
    assert panel._readings == readings_before and panel._samples == samples_before
    panel.update_status(device.last_status)
    assert len(panel._readings) == len(readings_before) + 1
    assert no_modal_dialogs == []


def test_close_during_cable_test_switches_load_off(monkeypatch, panel):
    from PySide6.QtGui import QCloseEvent
    from PySide6.QtWidgets import QMessageBox
    from load_test_bench.gui.main_window import MainWindow
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    window = MainWindow()
    device = Source(start_delay_s=0)
    cable = window.cable_test_panel
    cable.set_device_and_plot(device)
    cable.update_status(device.last_status)
    cable._on_run_clicked("reference")
    assert cable._test_running and device.on_since is not None
    window.device = None  # Nothing to disconnect in this test
    window.closeEvent(QCloseEvent())
    assert not cable._test_running and not cable._timer.isActive() and device.on_since is None


def test_uncertain_switch_on_that_cannot_be_undone_is_reported(panel, monkeypatch, no_modal_dialogs):
    device = Source()
    monkeypatch.setattr(device, "turn_on", lambda: False)  # May still have switched it on
    monkeypatch.setattr(device, "turn_off", lambda: False)
    run(panel, device, "reference", seconds=0)
    assert not panel._test_running and "could NOT be switched off" in no_modal_dialogs[-1]


def test_start_needs_a_current_valid_reading(panel, no_modal_dialogs):
    device = Source()
    turned_on = []
    device.turn_on = lambda: turned_on.append(True) or True
    panel.set_device_and_plot(device)
    panel.update_status(device.last_status)
    # The latest reading is incomplete: the load state is unknown now
    panel.update_status(SimpleNamespace(measurement_valid=False, load_on=False, voltage_v=0.0, current_a=0.0))
    panel._on_run_clicked("reference")
    assert turned_on == [] and "No current reading" in no_modal_dialogs[-1]
    # A valid reading, but too old
    panel.update_status(device.last_status)
    Clock.now += 10
    panel._on_run_clicked("reference")
    assert turned_on == [] and not panel._test_running
    panel.update_status(device.last_status)
    panel._on_run_clicked("reference")
    assert turned_on == [True]


def test_state_is_checked_again_after_a_question(panel, no_modal_dialogs, monkeypatch):
    from load_test_bench.gui import cable_test_panel as ctp
    device = Source()
    turned_on = []
    device.turn_on = lambda: turned_on.append(True) or True
    panel.set_device_and_plot(device)
    panel.update_status(device.last_status)
    panel.reference = None

    def answer_while_the_load_is_switched_on(*args):
        # While the "No Reference" question is open the user switches the load on at the DL24P
        panel.update_status(SimpleNamespace(voltage_v=5.0, current_a=0.5, load_on=True))
        return ctp.QMessageBox.Yes

    monkeypatch.setattr(ctp.QMessageBox, "question", staticmethod(answer_while_the_load_is_switched_on))
    panel._on_run_clicked("cable")
    assert turned_on == [] and not panel._test_running and "Load Is On" not in no_modal_dialogs
    assert "Switch the load off" in no_modal_dialogs[-1]


def test_delayed_reading_keeps_its_device_age(panel, no_modal_dialogs):
    device = Source()
    turned_on = []
    device.turn_on = lambda: turned_on.append(True) or True
    panel.set_device_and_plot(device)
    stale = device.last_status
    stale.received_at = Clock.now - 10  # Answered 10 s ago, processed by the GUI only now
    panel.update_status(stale)
    panel._on_run_clicked("reference")
    assert turned_on == [] and "No current reading" in no_modal_dialogs[-1]
