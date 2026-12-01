"""Cable resistance from a reference sweep and a sweep through the cable."""

import math

from load_test_bench.automation.cable_test import (
    BAD, OK, UNKNOWN, WARNING, SweepResult, awg_equivalent, evaluate_cable, fit_sweep, settled_step,
    sweep_currents,
)


def sweep(resistance, ocv=5.1, max_a=3.0, steps=4):
    return fit_sweep([(i, ocv - resistance * i) for i in sweep_currents(max_a, steps)], ocv)


def test_sweep_currents_and_fit():
    assert sweep_currents(3.0, 4) == [0.75, 1.5, 2.25, 3.0]
    result = sweep(0.25)
    assert math.isclose(result.resistance_ohm, 0.25) and result.r_squared > 0.999
    assert result.max_current_a == 3.0
    assert fit_sweep([(1.0, 5.0)]) is None
    assert fit_sweep([(1.0, 5.0), (1.0, 4.9)]) is None  # one current level only


def test_settled_step_uses_samples_at_the_setpoint():
    samples = [(0.4, 5.0), (1.48, 4.8), (1.5, 4.79), (1.51, 4.78)]
    current, voltage = settled_step(samples, 1.5)
    assert current == 1.5 and voltage == 4.79
    assert settled_step([(0.9, 4.0)], 1.5) is None  # source could not supply the current


def test_cable_resistance_is_cable_run_minus_reference():
    result = evaluate_cable(sweep(0.30), sweep(0.10), "USB-C to USB-C", 1.0)
    assert math.isclose(result.resistance_ohm, 0.20)
    # 0.2 Ohm at the rated 3 A drops 0.6 V: between 0.5 and 0.75 V
    assert result.level == WARNING
    assert "AWG" in result.details


def test_usb_ratings():
    reference = sweep(0.10)
    assert evaluate_cable(sweep(0.20), reference, "USB-C to USB-C").level == OK  # 0.3 V at 3 A
    assert evaluate_cable(sweep(0.40), reference, "USB-C to USB-C").level == BAD  # 0.9 V at 3 A
    micro = evaluate_cable(sweep(0.50, max_a=2.0), sweep(0.10, max_a=2.0), "USB-A to Micro-USB")
    assert micro.level == BAD and micro.label == "Poor"  # 0.8 V at 2 A
    # Non-USB: resistance only
    other = evaluate_cable(sweep(0.20), reference, "DC barrel")
    assert other.level == UNKNOWN and math.isclose(other.resistance_ohm, 0.10)


def test_without_reference_only_total():
    result = evaluate_cable(sweep(0.30), None, "USB-C to USB-C")
    assert result.resistance_ohm is None and result.label == "No reference"
    assert math.isclose(result.total_ohm, 0.30)


def test_below_resolution():
    result = evaluate_cable(sweep(0.102), sweep(0.10), "USB-C to USB-C")
    assert result.label == "< 5 mΩ"


def test_mismatched_runs_are_inconclusive():
    # Different max current
    result = evaluate_cable(sweep(0.30, max_a=3.0), sweep(0.10, max_a=1.0), "USB-C to USB-C")
    assert result.label == "Inconclusive" and "different currents" in result.notes[0]
    # Source voltage changed
    result = evaluate_cable(sweep(0.30, ocv=4.9), sweep(0.10, ocv=5.1), "USB-C to USB-C")
    assert result.label == "Inconclusive" and "source voltage changed" in result.notes[0]
    # Unclean fit
    noisy = fit_sweep([(0.75, 5.0), (1.5, 4.6), (2.25, 4.9), (3.0, 4.4)], 5.1)
    assert not noisy.reliable
    assert evaluate_cable(noisy, sweep(0.10), "USB-C to USB-C").label == "Inconclusive"


def test_awg_equivalent():
    # 1 m pair of AWG 20 (0.519 mm²): 2 * 1 * 0.0172 / 0.519 = 66 mOhm
    assert round(awg_equivalent(0.0663, 1.0)) == 20
    assert awg_equivalent(0.1, 0) is None


def test_sweep_result_round_trip():
    result = sweep(0.2)
    assert SweepResult.from_dict(result.to_dict()).resistance_ohm == result.resistance_ohm
    assert SweepResult.from_dict(None) is None
    assert SweepResult.from_dict({"steps": []}) is None


def test_large_negative_resistance_difference_is_inconclusive():
    result = evaluate_cable(sweep(0.10), sweep(0.20), "USB-C to USB-C")
    assert result.level == UNKNOWN
    assert result.label != "< 5 mΩ"
