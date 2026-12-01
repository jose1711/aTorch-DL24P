"""Cable resistance from two current sweeps: reference (short leads) and through the cable.

The DL24P measures voltage at its own terminals, so a sweep gives the resistance
of everything between the source's open-circuit voltage and the load: source,
adapters, leads. Running the same sweep once with the shortest possible leads
(reference) and once with the cable in between gives the cable's resistance as
the difference. It includes both conductors (there and back) and the contacts
of its connectors.
"""

import math
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

OK = "ok"
WARNING = "warning"
BAD = "bad"
UNKNOWN = "unknown"

# Resistivity of copper (Ω·mm²/m)
COPPER_RESISTIVITY = 0.0172
# Minimum R² of a sweep's fit
MIN_R_SQUARED = 0.98
# Differences below this are within the measurement resolution
RESOLUTION_OHM = 0.005
# Voltage drop at the rated current, as a fraction of 5 V USB, for the rating
USB_VOLTAGE_V = 5.0
USB_OK_DROP_FRACTION = 0.10  # Below 0.5 V: OK
USB_BAD_DROP_FRACTION = 0.15  # From 0.75 V (the USB-C budget for a 3 A cable): poor
# Reference and cable runs should be comparable
MAX_CURRENT_MISMATCH = 0.2  # Relative difference of the highest current
MAX_OCV_MISMATCH_V = 0.1  # Source voltage change between the runs
# Settled samples: within this of the setpoint
SETPOINT_TOLERANCE_A = 0.02
SETPOINT_TOLERANCE_FRACTION = 0.1


@dataclass(frozen=True)
class CableType:
    rated_a: Optional[float]  # Current the cable is made for (rating reference); None = no rating
    max_a: float  # Highest test current allowed
    usb: bool = False


CABLE_TYPES = {
    "USB-C to USB-C": CableType(3.0, 5.0, usb=True),
    "USB-A to USB-C": CableType(3.0, 3.0, usb=True),
    "USB-A to Micro-USB": CableType(2.0, 2.0, usb=True),
    "USB-A to Lightning": CableType(2.4, 2.4, usb=True),
    "USB-A to Mini-USB": CableType(1.0, 1.0, usb=True),
    "DC barrel": CableType(None, 5.0),
    "Test leads / banana": CableType(None, 10.0),
    "Other": CableType(None, 5.0),
}
DEFAULT_CABLE_TYPE = "USB-C to USB-C"


@dataclass
class SweepResult:
    """Fit of one sweep over its settled steps."""
    resistance_ohm: float
    r_squared: float
    ocv_v: Optional[float]  # Source voltage with the load off, before the sweep
    steps: List[Tuple[float, float]] = field(default_factory=list)  # (current, voltage) per step
    timestamp: str = ""

    @property
    def max_current_a(self) -> float:
        return max((c for c, _ in self.steps), default=0.0)

    @property
    def reliable(self) -> bool:
        return math.isfinite(self.r_squared) and self.r_squared >= MIN_R_SQUARED

    def to_dict(self) -> dict:
        return {"resistance_ohm": self.resistance_ohm, "r_squared": self.r_squared, "ocv_v": self.ocv_v,
                "steps": [list(s) for s in self.steps], "timestamp": self.timestamp}

    @classmethod
    def from_dict(cls, data: Optional[dict]) -> Optional["SweepResult"]:
        try:
            return cls(float(data["resistance_ohm"]), float(data["r_squared"]), data.get("ocv_v"),
                       [tuple(s) for s in data.get("steps", [])], data.get("timestamp", ""))
        except (TypeError, KeyError, ValueError):
            return None


def sweep_currents(max_a: float, steps: int) -> List[float]:
    """Evenly spaced currents up to max_a, starting at max_a / steps."""
    steps = max(2, int(steps))
    return [round(max_a * (i + 1) / steps, 3) for i in range(steps)]


def settled_step(samples: Sequence[Tuple[float, float]], setpoint_a: float) -> Optional[Tuple[float, float]]:
    """Median (current, voltage) of the samples that reached the setpoint, or None."""
    tolerance = max(SETPOINT_TOLERANCE_A, SETPOINT_TOLERANCE_FRACTION * setpoint_a)
    points = [(c, v) for c, v in samples
              if c is not None and v is not None and math.isfinite(c) and math.isfinite(v)
              and abs(c - setpoint_a) <= tolerance]
    if not points:
        return None
    return _median([c for c, _ in points]), _median([v for _, v in points])


def fit_sweep(steps: Sequence[Tuple[float, float]], ocv_v: Optional[float] = None,
              timestamp: str = "") -> Optional[SweepResult]:
    """Linear fit V = V0 - R * I over the settled steps (at least 2)."""
    steps = [(c, v) for c, v in steps if c > 0]
    if len(steps) < 2 or len({round(c, 3) for c, _ in steps}) < 2:
        return None
    n = len(steps)
    mean_i = sum(c for c, _ in steps) / n
    mean_v = sum(v for _, v in steps) / n
    sxx = sum((c - mean_i) ** 2 for c, _ in steps)
    sxy = sum((c - mean_i) * (v - mean_v) for c, v in steps)
    slope = sxy / sxx
    intercept = mean_v - slope * mean_i
    ss_res = sum((v - (intercept + slope * c)) ** 2 for c, v in steps)
    ss_tot = sum((v - mean_v) ** 2 for _, v in steps)
    r_squared = 1 - ss_res / ss_tot if ss_tot > 0 else 0.0
    return SweepResult(-slope, r_squared, ocv_v, list(steps), timestamp)


@dataclass(frozen=True)
class CableResult:
    resistance_ohm: Optional[float]  # None without a usable reference
    total_ohm: float  # Cable run: source + adapters + cable
    reference_ohm: Optional[float]
    level: str  # OK, WARNING, BAD or UNKNOWN
    label: str
    details: str  # Explanation (tooltip)
    notes: Tuple[str, ...] = ()  # Measurement warnings


def awg_equivalent(resistance_ohm: float, length_m: float) -> Optional[float]:
    """AWG of a copper wire pair (there and back) of this length and resistance."""
    if not resistance_ohm or resistance_ohm <= 0 or not length_m or length_m <= 0:
        return None
    area_mm2 = COPPER_RESISTIVITY * 2 * length_m / resistance_ohm
    diameter_mm = math.sqrt(4 * area_mm2 / math.pi)
    return 36 - 39 * math.log(diameter_mm / 0.127) / math.log(92)


def evaluate_cable(cable: SweepResult, reference: Optional[SweepResult], cable_type: str,
                   length_m: float = 0.0) -> CableResult:
    """Cable resistance (cable run minus reference) with a rating for USB cables."""
    notes = []
    if not cable.reliable:
        notes.append(f"Cable run fit R² {cable.r_squared:.3f} is below {MIN_R_SQUARED}: "
                     "the voltage did not follow the current cleanly (loose contact, or the source "
                     "limits its current).")
    if reference is None:
        return CableResult(None, cable.resistance_ohm, None, UNKNOWN, "No reference",
                           f"Total {cable.resistance_ohm * 1000:.0f} mΩ includes the source and adapters. "
                           "Run the reference with the shortest possible leads first.", tuple(notes))
    if not reference.reliable:
        notes.append(f"Reference fit R² {reference.r_squared:.3f} is below {MIN_R_SQUARED}.")
    if reference.max_current_a and abs(cable.max_current_a - reference.max_current_a) \
            > MAX_CURRENT_MISMATCH * reference.max_current_a:
        notes.append(f"The runs reached different currents ({reference.max_current_a:.2f} A reference, "
                     f"{cable.max_current_a:.2f} A cable): run the reference at the same max current.")
    if reference.ocv_v and cable.ocv_v and abs(reference.ocv_v - cable.ocv_v) > MAX_OCV_MISMATCH_V:
        notes.append(f"The source voltage changed between the runs ({reference.ocv_v:.2f} V → "
                     f"{cable.ocv_v:.2f} V): use the same source in the same state for both.")

    resistance = cable.resistance_ohm - reference.resistance_ohm
    common = (f"Cable {resistance * 1000:.0f} mΩ = cable run {cable.resistance_ohm * 1000:.0f} mΩ "
              f"- reference {reference.resistance_ohm * 1000:.0f} mΩ (both conductors and connector contacts).")
    if resistance < -RESOLUTION_OHM:
        # The cable run measured clearly less than the reference: the reference is not valid
        return CableResult(None, cable.resistance_ohm, reference.resistance_ohm, UNKNOWN, "Check reference",
                           common + f" The cable run is {-resistance * 1000:.0f} mΩ below the reference, far more "
                                    "than the measurement resolution: the reference was not made with shorter "
                                    "leads (or a contact was poor). Run a new reference.", tuple(notes))
    if resistance < RESOLUTION_OHM:
        return CableResult(max(resistance, 0.0), cable.resistance_ohm, reference.resistance_ohm,
                           UNKNOWN if notes else OK, "< 5 mΩ",
                           common + " Below the measurement resolution: a very good cable, or the reference "
                                    "was not made with shorter leads.", tuple(notes))

    awg = awg_equivalent(resistance, length_m)
    if awg is not None:
        common += (f" For {length_m:g} m this equals copper of about AWG {awg:.0f} "
                   "(contacts included, so the wire itself may be thicker).")

    spec = CABLE_TYPES.get(cable_type)
    if spec is None or not spec.usb or not spec.rated_a:
        return CableResult(resistance, cable.resistance_ohm, reference.resistance_ohm, UNKNOWN, "n/a",
                           common + " No rating for this cable type: check the voltage drop at your current.",
                           tuple(notes))

    drop = resistance * spec.rated_a
    ok_v, bad_v = USB_OK_DROP_FRACTION * USB_VOLTAGE_V, USB_BAD_DROP_FRACTION * USB_VOLTAGE_V
    limits = (f" At the rated {spec.rated_a:g} A it drops {drop:.2f} V of 5 V "
              f"(OK < {ok_v:.2f} V, poor ≥ {bad_v:.2f} V).")
    if notes:
        return CableResult(resistance, cable.resistance_ohm, reference.resistance_ohm, UNKNOWN,
                           "Inconclusive", common + limits, tuple(notes))
    if drop >= bad_v:
        level, label = BAD, "Poor"
        limits += " Devices will charge slowly or fall back to a lower current."
    elif drop >= ok_v:
        level, label = WARNING, "Warning"
    else:
        level, label = OK, "OK"
    return CableResult(resistance, cable.resistance_ohm, reference.resistance_ohm, level, label,
                       common + limits, tuple(notes))


def voltage_drop(resistance_ohm: float, current_a: float) -> Tuple[float, float]:
    """Voltage drop (V) and power loss (W) at a current."""
    return resistance_ohm * current_a, resistance_ohm * current_a ** 2


def _median(values):
    values = sorted(values)
    mid = len(values) // 2
    return values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2
