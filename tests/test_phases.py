"""Phases of a dishwasher cycle (pre-wash, wash, rinse, drying)."""
from __future__ import annotations

import pytest
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.appliance_cycle.const import DOMAIN
from custom_components.appliance_cycle.engine import (
    PHASES,
    CycleDetector,
    cycle_phase,
    detect_cycles,
)

from .conftest import load_trace
from .test_init import STATUS, _advance, _replay, _setup

PHASE = "sensor.dishwasher_phase"

# Display durations of the programs in the logs (minutes)
DISPLAY = {"eco": 279, "intensive": 196, "glasses": 144, "quick_shine": 80, "eco_quick": 101}


def _timeline(name: str) -> dict[str, float]:
    """Minute at which each phase starts (phases only move forward)."""
    trace = load_trace(name)
    detector = CycleDetector(idle_power=1, start_power=150, end_delay=300)
    cycles = detect_cycles(trace, detector)
    if not cycles:  # log cut while running
        detector = CycleDetector(idle_power=1, start_power=150, end_delay=300)
        for t, p in trace:
            detector.update(t, p)
        cycles = [detector.cycle]
    cycle = cycles[0]
    end = cycle.end or cycle.samples[-1][0]
    seen: dict[str, float] = {}
    best = -1
    t = cycle.start
    while t <= end:
        phase = cycle_phase(cycle.samples, cycle.start, t, DISPLAY[name] * 60)
        if PHASES.index(phase) > best:
            best = PHASES.index(phase)
            seen[phase] = (t - cycle.start) / 60
        t += 30
    return seen


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        # heatings: 23-34 / 126-150 min, then drying at 0-2 W
        ("eco", {"prewash": 0, "wash": 24, "rinse": 126, "drying": 154}),
        # heatings: 17-43 / 99-121 min
        ("intensive", {"prewash": 0, "wash": 18, "rinse": 100, "drying": 130}),
        ("glasses", {"prewash": 0, "wash": 3, "rinse": 42, "drying": 82}),
        ("eco_quick", {"prewash": 0, "wash": 3, "rinse": 42, "drying": 71}),
        ("quick_shine", {"prewash": 0, "wash": 3, "rinse": 40, "drying": 56}),
    ],
)
def test_phases_on_real_logs(name, expected) -> None:
    seen = _timeline(name)
    assert list(seen) == list(expected), seen
    for phase, minute in expected.items():
        assert seen[phase] == pytest.approx(minute, abs=1.5), (phase, seen)


def test_short_drains_during_the_wash_are_not_drying() -> None:
    """The pump stops for a minute while draining: still the wash."""
    samples = [(0, 45), (600, 1900), (1200, 50), (1800, 9), (1860, 50), (2400, 50)]
    assert cycle_phase(samples, 0, 1870, None) == "wash"
    assert cycle_phase(samples, 0, 2500, None) == "wash"


async def test_phase_sensor(hass, freezer) -> None:
    async_mock_service(hass, "notify", "phone")
    await _setup(hass, {"idle_power": 1, "end_delay": 5})
    await hass.services.async_call(
        DOMAIN, "set_program_durations", {"entity_id": STATUS, "programs": "Intenso 3:16"},
        blocking=True,
    )
    assert hass.states.get(PHASE).state == "unknown"
    trace = load_trace("intensive")
    start = next(t for t, p in trace if p > 1)
    seen: list[tuple[str, float]] = []

    def check(seconds):
        state = hass.states.get(PHASE).state
        if not seen or seen[-1][0] != state:
            seen.append((state, (seconds - start) / 60))

    await _replay(hass, freezer, trace, check=check)
    phases = [state for state, _ in seen if state != "unknown"]
    assert phases == ["prewash", "wash", "rinse", "drying"], seen
    minutes = {state: minute for state, minute in seen}
    assert minutes["wash"] == pytest.approx(18, abs=1.5)
    assert minutes["rinse"] == pytest.approx(100, abs=1.5)
    assert minutes["drying"] == pytest.approx(130, abs=2)
    await _advance(hass, freezer, 1800)
    assert hass.states.get(STATUS).state == "finished"
    assert hass.states.get(PHASE).state == "unknown"
