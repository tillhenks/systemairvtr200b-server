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
        "humidity_set_point": 1100, "humidity_output": 1103,
    }
    assert registers.ADDRESS == right


def test_every_register_is_in_one_group():
    for groups in (registers.GROUPS, registers.ALL_GROUPS):
        addresses = [a for group in groups.values() for a in group]
        assert len(addresses) == len(set(addresses))


def test_the_server_leaves_these_alone(client):
    """Written out here as well. Using one of them adds it to the API, where clients look for names."""
    marked = {a: r for group in registers.ALL_GROUPS.values() for a, r in group.items() if not r["server"]}
    assert set(marked) == {
        108, 109, 113, 201, 203, *range(208, 213), 215, 220, 504, 505, 506, 654, 700, 701, 702, 709, 715,
        850, 853, 856, 861, 862, 863, 900, 901, 902, 1101, 1102,
    }
    assert not any(r["write"] or r["key"] for r in marked.values())
    assert not marked.keys() & registers.REGISTER_MAP.keys()
    assert not {str(a) for a in marked} & client.get("/registers").json.keys()
    assert all(client.get(f"/read/{a}").status_code == 404 for a in marked)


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
    rows = [r for group in registers.ALL_GROUPS.values() for r in group.values()]
    assert all(r["title"] and r["info"] and r["manual"].startswith("REG_") for r in rows)
    assert len({r["title"] for r in rows}) == len({r["manual"] for r in rows}) == len(rows)


def test_what_values_mean_is_in_the_explanation():
    r = registers.REGISTER_MAP
    assert r[351]["info"] == "Turns the rotor. 0 = off, 1 = on"
    assert r[750]["info"] == "0 = all off. Otherwise the sum of: 1 = preheater, 2 = heater, 4 = common relay"
    for row in (row for group in registers.ALL_GROUPS.values() for row in group.values()):
        assert all(bit.bit_count() == 1 for bit in row["bits"] or {})
        assert all(text in row["info"] for texts in (row["values"], row["bits"]) for text in (texts or {}).values())


def test_values_and_alarms_have_the_right_meaning():
    """Written out here as well, as a wrong one would only give a wrong text, e.g. on the Off button."""
    assert registers.FAN_MODES == {0: "off", 1: "low", 2: "normal", 3: "high", 4: "auto"}
    assert registers.REGISTER_MAP[800]["bits"] == {
        1: "filter", 2: "fan", 8: "rotor", 16: "frost", 32: "PCU-PB", 64: "temperature sensor",
        128: "emergency thermostat", 256: "damper", 512: "cold supply air", 1024: "defrost fault",
        2048: "humidity sensor",
    }
    assert registers.REGISTER_MAP[802]["bits"] == {
        1: "filter", 2: "fan", 4: "rotor", 8: "frost", 16: "PCU-PB", 32: "emergency thermostat", 64: "damper",
        128: "cold supply air", 256: "defrost fault", 512: "humidity sensor", 1024: "supply air sensor",
        2048: "extract air sensor", 4096: "exhaust air sensor", 8192: "overheat/frost sensor",
        16384: "outdoor air sensor",
    }
