"""The registers of the unit. Everything that needs to know a register gets it from here: the
server, the web page and tools/read_registers.py.

Addresses are one lower than in the Systemair manual D24810 A007, which counts from 1.
All of them are holding registers with one signed 16-bit number (-32768 to 32767), so that isn't
repeated for each one.
"""


def reg(name, unit="-", scale=1, write=None, once=False):
    """write: allowed raw values (before scaling), without it the register can't be written.
    once: never changes while the server runs, so it is only read until it has a value."""
    return {"name": name, "unit": unit, "scale": float(scale), "R/W": "RW" if write else "R", "write": write, "once": once}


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
        100: reg("Fan mode,0:off,1:low,2:nom,3:hgh,4:aut", "val", write=range(0, 5)),
        101: reg("Supply fan speed at low speed ", "%", write=range(0, 101)),
        102: reg("Extract fan speed at low speed", "%", write=range(0, 101)),
        103: reg("Supply fan speed at norm speed", "%", write=range(0, 101)),
        104: reg("Extract fan speed at norm speed", "%", write=range(0, 101)),
        105: reg("Supply fan speed at high speed", "%", write=range(0, 101)),
        106: reg("Extract fan speed at high speed", "%", write=range(0, 101)),
        107: reg("Fan flow unit, 0=l/s, 1=m3/h"),
        110: reg("Supply  fan RPM", "rpm"),
        111: reg("Extract fan RPM", "rpm"),
        135: reg("Supply fan system curve (1-20)", write=range(1, 21)),
        136: reg("Extract fan system curve (1-10)", write=range(1, 11)),
        137: reg("Fan control type 0=airflow/curve, 1=%", write=range(0, 2)),
        138: reg("REG_FAN_INTERLOCK 0=Relay off 1=on"),
    },
    "Heating and temperature": {
        200: reg("Heater type, 0=No, 1=Wtr, 2=El, 3=Oth"),
        204: reg("REG_HC_WH_SIGNAL, analog heater out", "%"),
        205: reg("REG_HC_FPS_LEVEL Frost prot=70-120", "°C", 10, write=range(70, 121, 10)),
        206: reg("Set temp, 0=Manual Summer mode", write=range(0, 30)),
        207: reg("Temp set point", "°C", 10),
        213: reg("Supply air temperature (SS)", "°C", 10),
        214: reg("Extract air temperature (ETS)", "°C", 10),
        216: reg("Overheating/Frost temperature", "°C", 10),
        217: reg("Outdoor air temperature (OS)", "°C", 10),
        218: reg("HC_TEMP_STATE, 0=no err, 1=snsr fault"),
        219: reg("Pre heater type, 0=None, 1=Electric"),
        221: reg("REG_HC_TEMP_SP_DEG", "°C", 10, write=range(100, 301)),
        228: reg("Regulator P-band", "°C", 10),
        229: reg("Regulator I-time, 0=None"),
        230: reg("Preheater set point. -300-0", "°C", 10, write=range(-300, 1)),
        231: reg("REG_PREHEATER_P_BAND 10-600", "°C", 10, write=range(10, 601)),
        232: reg("REG_PREHEATER_I_TIME, 1-240, 0=None", write=range(0, 241)),
        233: reg("REG_HC_OUT", "%"),
        234: reg("REG_PREHEATER_OUT", "%"),
        235: reg("REG_HC_TEMP_SP_DEG_STEP", "°C", 10),
    },
    "Damper and rotor": {
        300: reg("REG_DAMPER_PWM", "V", 10),
        350: reg("REG_ROTOR_STATE,0=Norm,4=Sumr,6=M.Sumr"),
        351: reg("REG_ROTOR_RELAY_ACTIVE,0=No,1=Rotating"),
        352: reg("REG_SYSTEM_ROTOR_TYPE,0=On/Off,1=Vari", write=range(0, 2)),
        353: reg("REG_SYSTEM_PASSIVE_HOUSE, 0=No, 1=Yes", write=range(0, 2)),
    },
    "Humidity": {
        380: reg("RH (humidity) sensor value (in %)", "%"),
        382: reg("REG_RH_SENSOR_DATA_VALID"),
    },
    "Week program": {
        400: reg("Week program, 0=Off, 1=On"),
        401: reg("Week program, fan mode when active"),
        402: reg("Week program, fan mode when not active"),
        # 7 days with 2 periods each
        **{403 + i: reg(f"Week program day {i // 8 + 1}, period {i // 4 % 2 + 1} "
                        f"{('start', 'end')[i // 2 % 2]}, {('hour', 'minute')[i % 2]}") for i in range(56)},
    },
    "Unit": {
        500: reg("Unit model, 13=VTR200B", once=True),
        501: reg("Software version, first number", once=True),
        502: reg("Software version, middle number", once=True),
        503: reg("Software version, last number", once=True),
        551: reg("Clock, minute"),
        552: reg("Clock, hour"),
        553: reg("Clock, day of month"),
        554: reg("Clock, month"),
        555: reg("Clock, year, 0=2000"),
        556: reg("Clock, day of week, 0=Monday"),
    },
    "Filter": {
        600: reg("Filter, months between changes", "months"),
        601: reg("Filter, days since last change", "days", write=range(0, 1)),
    },
    "Defrosting": {
        650: reg("Defrosting, 0=No,2=Bypass,3=Stop,4=Err"),
        670: reg("REG_DEFR_STATE_VR,0=No,1=Low,2=Defrost"),
        671: reg("REG_DEFR_MODE_VR, Mode: 0-5", write=range(0, 6)),
    },
    "Alarms": {
        800: reg("REG_ALARMS_ALL, 0=No Alarm, 1=Alarms"),
        801: reg("REG_ALARMS_RELAY_ACTIVE"),
        802: reg("REG_ALARMS_ALL_DETAILED"),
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
WRITE_LIMITS = {address: r["write"] for address, r in REGISTER_MAP.items() if r["write"]}
