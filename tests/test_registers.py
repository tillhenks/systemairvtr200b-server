import pathlib
import re

import registers

ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_names_lead_to_the_right_registers():
    """Written out here as well, as a wrong address would show or write something else without any error."""
    right = {
        "fan_mode": 100, "supply_speed_low": 101, "extract_speed_low": 102, "supply_speed_normal": 103,
        "extract_speed_normal": 104, "supply_speed_high": 105, "extract_speed_high": 106, "supply_rpm": 110,
        "extract_rpm": 111, "fan_control": 137, "heater_output": 204, "supply_air": 213, "extract_air": 214,
        "outdoor_air": 217, "sensor_fault": 218, "set_point": 221, "set_point_step": 235, "rotor_state": 350,
        "rotor_turning": 351, "humidity": 380, "humidity_valid": 382, "week_active": 400, "week_mode_on": 401,
        "week_mode_off": 402, "week_times": 403, "model": 500, "version_high": 501, "version_middle": 502,
        "version_low": 503, "clock_minute": 551, "clock_hour": 552, "clock_day": 553, "clock_month": 554,
        "clock_year": 555, "clock_weekday": 556, "filter_months": 600, "filter_days": 601, "defrosting": 670,
        "alarms": 800, "alarm_relay": 801, "alarms_detailed": 802,
    }
    assert registers.ADDRESS == right


def test_every_register_is_in_one_group():
    assert sum(len(group) for group in registers.GROUPS.values()) == len(registers.REGISTER_MAP)


def test_dashboard_only_uses_names_that_exist():
    page = (ROOT / "static" / "dashboard.js").read_text()
    used = set(re.findall(r"\bA\.(\w+)", page))
    assert used and used <= set(registers.ADDRESS)
    # Put together by the page from the fan and the mode
    assert {f"{fan}_speed_{mode}" for fan in ("supply", "extract") for mode in ("low", "normal", "high")} <= set(registers.ADDRESS)


def test_readme_lists_the_registers_that_can_be_written():
    readme = (ROOT / "README.md").read_text()
    table = readme.split("### Registers that can be written")[1]
    rows = re.findall(r"^\| (\d+) \|[^|]*\| (-?\d+)(?: to (\d+))?(?:, steps of (\d+))? \|", table, re.M)
    listed = {int(a): (int(low), int(high or low), int(step or 1)) for a, low, high, step in rows}
    assert listed == {a: (w[0], w[-1], w.step) for a, w in registers.WRITE_LIMITS.items()}


def test_every_register_is_explained():
    rows = registers.REGISTER_MAP.values()
    assert all(r["title"] and r["info"] and r["manual"].startswith("REG_") for r in rows)
    assert len({r["title"] for r in rows}) == len({r["manual"] for r in rows}) == len(rows)
