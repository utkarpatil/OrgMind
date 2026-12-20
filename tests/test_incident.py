"""The incident detector finds faults at the right time and rarely cries wolf."""
from __future__ import annotations

from eval.incident import detect_incident
from sim.engine import run
from sim.faults import FAULTS

FAULT_DAY = 40


def test_detects_every_fault_type_near_its_start():
    caught = total = 0
    for seed in range(1, 6):
        for cls in FAULTS.values():
            for split in ("train", "test"):
                for variant in cls.variants(split):
                    total += 1
                    inc = detect_incident(run(seed, 60, cls(start_day=FAULT_DAY, **variant)).kpis)
                    caught += inc is not None and 38 <= inc.current[0] <= 50
    assert caught / total >= 0.95, f"caught {caught} of {total}"


def test_rarely_alerts_on_a_healthy_company():
    alarms = sum(detect_incident(run(seed, 60).kpis) is not None for seed in range(1, 51))
    assert alarms <= 5


def test_incident_windows_and_text():
    inc = detect_incident(run(3, 60, FAULTS["pricing_bug"](start_day=FAULT_DAY, product="A")).kpis)
    assert inc.current == (inc.baseline[1] + 1, 59) and inc.baseline[1] - inc.baseline[0] == 13
    assert "down" in inc.text and "pricing" not in inc.text     # the alert never names the cause
