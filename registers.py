"""The registers of the unit. Everything that needs to know a register gets it from here: the
server, the web page and tools/read_registers.py.

Addresses are one lower than in the Systemair manual D24810 A007, which counts from 1.
All of them are holding registers with one signed 16-bit number (-32768 to 32767), so that isn't
repeated for each one.
"""


def reg(name, unit="-", scale=1, write=None, once=False, key=None):
    """write: allowed raw values (before scaling), without it the register can't be written.
    once: never changes while the server runs, so it is only read until it has a value.
    key: name for the register in the code, see ADDRESS."""
    return {"name": name, "unit": unit, "scale": float(scale), "R/W": "RW" if write else "R", "write": write, "once": once,
            "key": key}


# The write limits are from the manual, which gives no range for:
#   101-106: limited to 0-100 %. Raise it if 137 is set to air flow (l/s or m3/h)
#   221:     limited to 10.0-30.0 °C
#   601:     limited to 0, which starts a new count after a filter change
# 200 and 219 (heater and preheater type) can't be written on purpose, a mistake could turn
# on a heater.
# Clients look up registers by name, see tests/test_clients.py before renaming any.
# Registers that the unit has but the server doesn't read are in tools/read_registers.py.
GROUPS = {
    "Fans": {
        100: reg("Fan mode,0:off,1:low,2:nom,3:hgh,4:aut", "val", write=range(0, 5), key="fan_mode"),
        101: reg("Supply fan speed at low speed ", "%", write=range(0, 101), key="supply_speed_low"),
        102: reg("Extract fan speed at low speed", "%", write=range(0, 101), key="extract_speed_low"),
        103: reg("Supply fan speed at norm speed", "%", write=range(0, 101), key="supply_speed_normal"),
        104: reg("Extract fan speed at norm speed", "%", write=range(0, 101), key="extract_speed_normal"),
        105: reg("Supply fan speed at high speed", "%", write=range(0, 101), key="supply_speed_high"),
        106: reg("Extract fan speed at high speed", "%", write=range(0, 101), key="extract_speed_high"),
        107: reg("Fan flow unit, 0=l/s, 1=m3/h"),
        110: reg("Supply  fan RPM", "rpm", key="supply_rpm"),
        111: reg("Extract fan RPM", "rpm", key="extract_rpm"),
        135: reg("Supply fan system curve (1-20)", write=range(1, 21)),
        136: reg("Extract fan system curve (1-10)", write=range(1, 11)),
        137: reg("Fan control type 0=airflow/curve, 1=%", write=range(0, 2), key="fan_control"),
        138: reg("REG_FAN_INTERLOCK 0=Relay off 1=on"),
    },
    "Heating and temperature": {
        200: reg("Heater type, 0=No, 1=Wtr, 2=El, 3=Oth"),
        204: reg("REG_HC_WH_SIGNAL, analog heater out", "%", key="heater_output"),
        205: reg("REG_HC_FPS_LEVEL Frost prot=70-120", "°C", 10, write=range(70, 121, 10)),
        206: reg("Set temp, 0=Manual Summer mode", write=range(0, 30)),
        207: reg("Temp set point", "°C", 10),
        213: reg("Supply air temperature (SS)", "°C", 10, key="supply_air"),
        214: reg("Extract air temperature (ETS)", "°C", 10, key="extract_air"),
        216: reg("Overheating/Frost temperature", "°C", 10),
        217: reg("Outdoor air temperature (OS)", "°C", 10, key="outdoor_air"),
        218: reg("HC_TEMP_STATE, 0=no err, 1=snsr fault", key="sensor_fault"),
        219: reg("Pre heater type, 0=None, 1=Electric"),
        221: reg("REG_HC_TEMP_SP_DEG", "°C", 10, write=range(100, 301), key="set_point"),
        228: reg("Regulator P-band", "°C", 10),
        229: reg("Regulator I-time, 0=None"),
        230: reg("Preheater set point. -300-0", "°C", 10, write=range(-300, 1)),
        231: reg("REG_PREHEATER_P_BAND 10-600", "°C", 10, write=range(10, 601)),
        232: reg("REG_PREHEATER_I_TIME, 1-240, 0=None", write=range(0, 241)),
        233: reg("REG_HC_OUT", "%"),
        234: reg("REG_PREHEATER_OUT", "%"),
        235: reg("REG_HC_TEMP_SP_DEG_STEP", "°C", 10, key="set_point_step"),
    },
    "Damper and rotor": {
        300: reg("REG_DAMPER_PWM", "V", 10),
        350: reg("REG_ROTOR_STATE,0=Norm,4=Sumr,6=M.Sumr", key="rotor_state"),
        351: reg("REG_ROTOR_RELAY_ACTIVE,0=No,1=Rotating", key="rotor_turning"),
        352: reg("REG_SYSTEM_ROTOR_TYPE,0=On/Off,1=Vari", write=range(0, 2)),
        353: reg("REG_SYSTEM_PASSIVE_HOUSE, 0=No, 1=Yes", write=range(0, 2)),
    },
    "Humidity": {
        380: reg("RH (humidity) sensor value (in %)", "%", key="humidity"),
        382: reg("REG_RH_SENSOR_DATA_VALID", key="humidity_valid"),
    },
    "Week program": {
        400: reg("Week program, 0=Off, 1=On", key="week_active"),
        401: reg("Week program, fan mode when active", key="week_mode_on"),
        402: reg("Week program, fan mode when not active", key="week_mode_off"),
        # 7 days with 2 periods each
        **{403 + i: reg(f"Week program day {i // 8 + 1}, period {i // 4 % 2 + 1} "
                        f"{('start', 'end')[i // 2 % 2]}, {('hour', 'minute')[i % 2]}",
                        key="week_times" if i == 0 else None) for i in range(56)},
    },
    "Unit": {
        500: reg("Unit model, 13=VTR200B", once=True, key="model"),
        501: reg("Software version, first number", once=True, key="version_high"),
        502: reg("Software version, middle number", once=True, key="version_middle"),
        503: reg("Software version, last number", once=True, key="version_low"),
        551: reg("Clock, minute", key="clock_minute"),
        552: reg("Clock, hour", key="clock_hour"),
        553: reg("Clock, day of month", key="clock_day"),
        554: reg("Clock, month", key="clock_month"),
        555: reg("Clock, year, 0=2000", key="clock_year"),
        556: reg("Clock, day of week, 0=Monday", key="clock_weekday"),
    },
    "Filter": {
        600: reg("Filter, months between changes", "months", key="filter_months"),
        601: reg("Filter, days since last change", "days", write=range(0, 1), key="filter_days"),
    },
    "Defrosting": {
        650: reg("Defrosting, 0=No,2=Bypass,3=Stop,4=Err"),
        670: reg("REG_DEFR_STATE_VR,0=No,1=Low,2=Defrost", key="defrosting"),
        671: reg("REG_DEFR_MODE_VR, Mode: 0-5", write=range(0, 6)),
    },
    "Alarms": {
        800: reg("REG_ALARMS_ALL, 0=No Alarm, 1=Alarms", key="alarms"),
        801: reg("REG_ALARMS_RELAY_ACTIVE", key="alarm_relay"),
        802: reg("REG_ALARMS_ALL_DETAILED", key="alarms_detailed"),
    },
    "Heater relays": {
        750: reg("Heater relays, 1=Pre, 2=Re, 4=Common"),
    },
    "Moisture transfer": {
        1100: reg("Moisture transfer set point"),
        1103: reg("Moisture transfer output"),
    },
}

REGISTER_MAP = {address: r for group in GROUPS.values() for address, r in group.items()}
ADDRESS = {r["key"]: address for address, r in REGISTER_MAP.items() if r["key"]}
WRITE_LIMITS = {address: r["write"] for address, r in REGISTER_MAP.items() if r["write"]}
