"""The registers of the unit. Everything that needs to know a register gets it from here: the
server, the web page and tools/read_registers.py.

Addresses are one lower than in the Systemair manual D24810 A007, which counts from 1.
All of them are holding registers with one signed 16-bit number (-32768 to 32767), so that isn't
repeated for each one.
"""


def reg(name, unit="-", scale=1, write=None, once=False, key=None, *, title, manual, info):
    """name: what clients of the API look for, so it stays as it is.
    title, manual, info: for people, on the web page. manual is the name in the manual.
    write: allowed raw values (before scaling), without it the register can't be written.
    once: never changes while the server runs, so it is only read until it has a value.
    key: name for the register in the code, see ADDRESS."""
    return {"name": name, "unit": unit, "scale": float(scale), "R/W": "RW" if write else "R", "write": write, "once": once,
            "key": key, "title": title, "manual": manual, "info": info}


# The write limits are from the manual, which gives no range for:
#   101-106: limited to 0-100 %. Raise it if 137 is set to air flow (l/s or m3/h)
#   221:     limited to 10.0-30.0 °C
#   601:     limited to 0, which starts a new count after a filter change
# 200 and 219 (heater and preheater type) can't be written on purpose, a mistake could turn
# on a heater.
# 207 is in tenths of a degree, tested on the real unit. The manual says whole degrees.
# Clients look up registers by name, see tests/test_clients.py before renaming any.
# Registers that the unit has but the server doesn't read are in tools/read_registers.py.
GROUPS = {
    "Fans": {
        100: reg("Fan mode,0:off,1:low,2:nom,3:hgh,4:aut", "val", write=range(0, 5), key="fan_mode",
            title="Fan mode", manual="REG_FAN_SPEED_LEVEL",
            info="0 = off, 1 = low, 2 = normal, 3 = high, 4 = automatic"),
        101: reg("Supply fan speed at low speed ", "%", write=range(0, 101), key="supply_speed_low",
            title="Supply fan at low speed", manual="REG_FAN_SF_FLOW_LOW",
            info="How fast the supply fan runs when the fan mode is low"),
        102: reg("Extract fan speed at low speed", "%", write=range(0, 101), key="extract_speed_low",
            title="Extract fan at low speed", manual="REG_FAN_EF_FLOW_LOW",
            info="How fast the extract fan runs when the fan mode is low"),
        103: reg("Supply fan speed at norm speed", "%", write=range(0, 101), key="supply_speed_normal",
            title="Supply fan at normal speed", manual="REG_FAN_SF_FLOW_NOM",
            info="How fast the supply fan runs when the fan mode is normal"),
        104: reg("Extract fan speed at norm speed", "%", write=range(0, 101), key="extract_speed_normal",
            title="Extract fan at normal speed", manual="REG_FAN_EF_FLOW_NOM",
            info="How fast the extract fan runs when the fan mode is normal"),
        105: reg("Supply fan speed at high speed", "%", write=range(0, 101), key="supply_speed_high",
            title="Supply fan at high speed", manual="REG_FAN_SF_FLOW_HIGH",
            info="How fast the supply fan runs when the fan mode is high"),
        106: reg("Extract fan speed at high speed", "%", write=range(0, 101), key="extract_speed_high",
            title="Extract fan at high speed", manual="REG_FAN_EF_FLOW_HIGH",
            info="How fast the extract fan runs when the fan mode is high"),
        107: reg("Fan flow unit, 0=l/s, 1=m3/h",
            title="Air flow unit", manual="REG_FAN_FLOW_UNITS",
            info="0 = l/s, 1 = m³/h"),
        110: reg("Supply  fan RPM", "rpm", key="supply_rpm",
            title="Supply fan speed", manual="REG_FAN_SF_RPM",
            info="Measured speed of the supply fan"),
        111: reg("Extract fan RPM", "rpm", key="extract_rpm",
            title="Extract fan speed", manual="REG_FAN_EF_RPM",
            info="Measured speed of the extract fan"),
        135: reg("Supply fan system curve (1-20)", write=range(1, 21),
            title="Supply fan system curve", manual="REG_FAN_SYSTEM_CURVE_SF",
            info="Installer setting, 1 to 20"),
        136: reg("Extract fan system curve (1-10)", write=range(1, 11),
            title="Extract fan system curve", manual="REG_FAN_SYSTEM_CURVE_EF",
            info="Installer setting, 1 to 10"),
        137: reg("Fan control type 0=airflow/curve, 1=%", write=range(0, 2), key="fan_control",
            title="Fan control", manual="REG_FAN_CONTROL_TYPE",
            info="Installer setting. What the fan speeds are set in: 0 = air flow, 1 = %"),
        138: reg("REG_FAN_INTERLOCK 0=Relay off 1=on",
            title="Fan interlock relay", manual="REG_FAN_INTERLOCK",
            info="0 = off, 1 = on"),
    },
    "Heating and temperature": {
        200: reg("Heater type, 0=No, 1=Wtr, 2=El, 3=Oth",
            title="Heater type", manual="REG_HC_HEATER_TYPE",
            info="0 = none, 1 = water, 2 = electric, 3 = other"),
        204: reg("REG_HC_WH_SIGNAL, analog heater out", "%", key="heater_output",
            title="Heater output", manual="REG_HC_WH_SIGNAL",
            info="Signal to the analog heater output"),
        205: reg("REG_HC_FPS_LEVEL Frost prot=70-120", "°C", 10, write=range(70, 121, 10),
            title="Frost protection level", manual="REG_HC_FPS_LEVEL",
            info="Installer setting: 7, 8, 9, 10, 11 or 12 °C"),
        206: reg("Set temp, 0=Manual Summer mode", write=range(0, 30),
            title="Temperature level", manual="REG_HC_TEMP_LVL",
            info="0 = manual summer mode, 1 to 29 = temperature levels"),
        207: reg("Temp set point", "°C", 10,
            title="Temperature set point, read only", manual="REG_HC_TEMP_SP",
            info="What the unit reports as its set point"),
        213: reg("Supply air temperature (SS)", "°C", 10, key="supply_air",
            title="Supply air", manual="REG_HC_TEMP_IN1",
            info="Temperature of the air blown into the rooms, sensor 1"),
        214: reg("Extract air temperature (ETS)", "°C", 10, key="extract_air",
            title="Extract air", manual="REG_HC_TEMP_IN2",
            info="Temperature of the air taken from the rooms, sensor 2"),
        216: reg("Overheating/Frost temperature", "°C", 10,
            title="Overheating and frost sensor", manual="REG_HC_TEMP_IN4",
            info="Temperature at the protection sensor, sensor 4"),
        217: reg("Outdoor air temperature (OS)", "°C", 10, key="outdoor_air",
            title="Outdoor air", manual="REG_HC_TEMP_IN5",
            info="Temperature of the outdoor air, sensor 5"),
        218: reg("HC_TEMP_STATE, 0=no err, 1=snsr fault", key="sensor_fault",
            title="Faulty temperature sensors", manual="REG_HC_TEMP_STATE",
            info="0 = none. Otherwise the sum of: 1 = supply air, 2 = extract air, 4 = exhaust air or "
                 "preheater, 8 = overheating and frost, 16 = outdoor air"),
        219: reg("Pre heater type, 0=None, 1=Electric",
            title="Preheater type", manual="REG_HC_PREHEATER_TYPE",
            info="0 = none, 1 = electric"),
        221: reg("REG_HC_TEMP_SP_DEG", "°C", 10, write=range(100, 301), key="set_point",
            title="Temperature set point", manual="REG_HC_TEMP_SP_DEG",
            info="What the + and − buttons for the temperature change"),
        228: reg("Regulator P-band", "°C", 10,
            title="Temperature regulator P-band", manual="REG_HC_P_BAND",
            info="1 to 60 °C"),
        229: reg("Regulator I-time, 0=None",
            title="Temperature regulator I-time", manual="REG_HC_I_TIME",
            info="1 to 240, 0 = not used"),
        230: reg("Preheater set point. -300-0", "°C", 10, write=range(-300, 1),
            title="Preheater set point", manual="REG_PREHEATER_SETPOINT",
            info="Installer setting, -30 to 0 °C"),
        231: reg("REG_PREHEATER_P_BAND 10-600", "°C", 10, write=range(10, 601),
            title="Preheater P-band", manual="REG_PREHEATER_P_BAND",
            info="Installer setting, 1 to 60 °C"),
        232: reg("REG_PREHEATER_I_TIME, 1-240, 0=None", write=range(0, 241),
            title="Preheater I-time", manual="REG_PREHEATER_I_TIME",
            info="Installer setting, 1 to 240, 0 = not used"),
        233: reg("REG_HC_OUT", "%",
            title="Temperature regulator output", manual="REG_HC_OUT",
            info="0 to 100 %"),
        234: reg("REG_PREHEATER_OUT", "%",
            title="Preheater regulator output", manual="REG_PREHEATER_OUT",
            info="0 to 100 %, only for an electric preheater"),
        235: reg("REG_HC_TEMP_SP_DEG_STEP", "°C", 10, key="set_point_step",
            title="Temperature set point step", manual="REG_HC_TEMP_SP_DEG_STEP",
            info="How much the set point changes at a time"),
    },
    "Damper and rotor": {
        300: reg("REG_DAMPER_PWM", "V", 10,
            title="Heat exchanger output", manual="REG_DAMPER_PWM",
            info="Output signal to the exchanger, 0 to 10 V"),
        350: reg("REG_ROTOR_STATE,0=Norm,4=Sumr,6=M.Sumr", key="rotor_state",
            title="Rotor state", manual="REG_ROTOR_STATE",
            info="0 = normal, 1 = fault assumed, 2 = fault, 3 = summer mode soon, 4 = summer mode, 5 = leaving"
                 " manual summer mode, 6 = manual summer mode, 7 = cleaning in summer mode, 8 = cleaning in "
                 "manual summer mode, 9 = fans off, 10 = cleaning with fans off, 11 = fault that may be over"),
        351: reg("REG_ROTOR_RELAY_ACTIVE,0=No,1=Rotating", key="rotor_turning",
            title="Rotor relay", manual="REG_ROTOR_RELAY_ACTIVE",
            info="0 = off, 1 = on, the rotor is switched on"),
        352: reg("REG_SYSTEM_ROTOR_TYPE,0=On/Off,1=Vari", write=range(0, 2),
            title="Rotor control", manual="REG_SYSTEM_ROTOR_TYPE",
            info="Installer setting: 0 = on/off, 1 = variable speed"),
        353: reg("REG_SYSTEM_PASSIVE_HOUSE, 0=No, 1=Yes", write=range(0, 2),
            title="Passive house mode", manual="REG_SYSTEM_PASSIVE_HOUSE",
            info="Installer setting: 0 = no, 1 = yes"),
    },
    "Humidity": {
        380: reg("RH (humidity) sensor value (in %)", "%", key="humidity",
            title="Humidity", manual="REG_RH_SENSOR_VALUE",
            info="Relative humidity from the sensor in the unit"),
        382: reg("REG_RH_SENSOR_DATA_VALID", key="humidity_valid",
            title="Humidity is valid", manual="REG_RH_SENSOR_DATA_VALID",
            info="0 = the sensor gives no valid data, 1 = it does"),
    },
    "Week program": {
        400: reg("Week program, 0=Off, 1=On", key="week_active",
            title="Week program", manual="REG_WP_ACTIVE",
            info="0 = off, 1 = on"),
        401: reg("Week program, fan mode when active", key="week_mode_on",
            title="Fan mode during the periods", manual="REG_WP_ON_LVL",
            info="Same numbers as the fan mode"),
        402: reg("Week program, fan mode when not active", key="week_mode_off",
            title="Fan mode outside the periods", manual="REG_WP_OFF_LVL",
            info="Same numbers as the fan mode"),
        # 7 days with 2 periods each
        **{403 + i: reg(f"Week program day {i // 8 + 1}, period {i // 4 % 2 + 1} "
                        f"{('start', 'end')[i // 2 % 2]}, {('hour', 'minute')[i % 2]}", key="week_times" if i == 0 else None,
                        title=f"Day {i // 8 + 1}, period {i // 4 % 2 + 1}, {('start', 'end')[i // 2 % 2]} {('hour', 'minute')[i % 2]}",
                        manual=f"REG_WP_WD{i // 8 + 1}_PRD{i // 4 % 2 + 1}_{('START', 'END')[i // 2 % 2]}_{'HM'[i % 2]}",
                        info="Time in the week program") for i in range(56)},
    },
    "Unit": {
        500: reg("Unit model, 13=VTR200B", once=True, key="model",
            title="Model", manual="REG_SYSTEM_TYPE",
            info="13 = VTR 200/B"),
        501: reg("Software version, first number", once=True, key="version_high",
            title="Software version, first number", manual="REG_SYSTEM_PROG_V_HIGH",
            info="Main program of the unit"),
        502: reg("Software version, middle number", once=True, key="version_middle",
            title="Software version, middle number", manual="REG_SYSTEM_PROG_V_MID",
            info="Main program of the unit"),
        503: reg("Software version, last number", once=True, key="version_low",
            title="Software version, last number", manual="REG_SYSTEM_PROG_V_LOW",
            info="Main program of the unit"),
        551: reg("Clock, minute", key="clock_minute",
            title="Minute", manual="REG_CLK_M",
            info="The clock in the unit"),
        552: reg("Clock, hour", key="clock_hour",
            title="Hour", manual="REG_CLK_H",
            info="The clock in the unit"),
        553: reg("Clock, day of month", key="clock_day",
            title="Day of month", manual="REG_CLK_D",
            info="The clock in the unit"),
        554: reg("Clock, month", key="clock_month",
            title="Month", manual="REG_CLK_MNTH",
            info="The clock in the unit"),
        555: reg("Clock, year, 0=2000", key="clock_year",
            title="Year", manual="REG_CLK_Y",
            info="The clock in the unit, 0 = 2000"),
        556: reg("Clock, day of week, 0=Monday", key="clock_weekday",
            title="Day of week", manual="REG_CLK_WD",
            info="The clock in the unit, 0 = Monday"),
    },
    "Filter": {
        600: reg("Filter, months between changes", "months", key="filter_months",
            title="Months between filter changes", manual="REG_FILTER_PER",
            info="How long a filter is used"),
        601: reg("Filter, days since last change", "days", write=range(0, 1), key="filter_days",
            title="Days since the last filter change", manual="REG_FILTER_DAYS",
            info="Write 0 after a filter change"),
    },
    "Defrosting": {
        650: reg("Defrosting, 0=No,2=Bypass,3=Stop,4=Err",
            title="Defrosting of VTC units", manual="REG_DEFR_STATE_VTC",
            info="Made for another type of unit. 0 = no, 2 = bypass, 3 = stop, 4 = error"),
        670: reg("REG_DEFR_STATE_VR,0=No,1=Low,2=Defrost", key="defrosting",
            title="Defrosting", manual="REG_DEFR_STATE_VR",
            info="0 = no, 1 = low temperature, 2 = defrosting"),
        671: reg("REG_DEFR_MODE_VR, Mode: 0-5", write=range(0, 6),
            title="Defrosting mode", manual="REG_DEFR_MODE_VR",
            info="Installer setting, 0 to 5"),
    },
    "Alarms": {
        800: reg("REG_ALARMS_ALL, 0=No Alarm, 1=Alarms", key="alarms",
            title="Alarms", manual="REG_ALARMS_ALL",
            info="0 = none. Otherwise the sum of: 1 = filter, 2 = fan, 8 = rotor, 16 = frost, 32 = PCU-PB, 64 "
                 "= temperature sensor, 128 = emergency thermostat, 256 = damper, 512 = low supply air "
                 "temperature, 1024 = defrosting, 2048 = humidity sensor"),
        801: reg("REG_ALARMS_RELAY_ACTIVE", key="alarm_relay",
            title="Alarm relay", manual="REG_ALARMS_RELAY_ACTIVE",
            info="0 = off, 1 = on"),
        802: reg("REG_ALARMS_ALL_DETAILED", key="alarms_detailed",
            title="Alarms in detail", manual="REG_ALARMS_ALL_DETAILED",
            info="0 = none. Otherwise the sum of: 1 = filter, 2 = fan, 4 = rotor, 8 = frost, 16 = PCU-PB, 32 ="
                 " emergency thermostat, 64 = damper, 128 = low supply air temperature, 256 = defrosting, 512 "
                 "= humidity sensor, and the sensors for 1024 = supply air, 2048 = extract air, 4096 = exhaust"
                 " air or preheater, 8192 = overheating and frost, 16384 = outdoor air"),
    },
    "Heater relays": {
        750: reg("Heater relays, 1=Pre, 2=Re, 4=Common",
            title="Heater relays", manual="REG_PCU_PB_RELAYS",
            info="0 = all off. Otherwise the sum of: 1 = preheater, 2 = heater, 4 = common relay"),
    },
    "Moisture transfer": {
        1100: reg("Moisture transfer set point",
            title="Moisture transfer set point", manual="REG_RH_TC_SP",
            info="Set point of the moisture transfer control"),
        1103: reg("Moisture transfer output",
            title="Moisture transfer output", manual="REG_RH_TC_OUT",
            info="Output of the moisture transfer control"),
    },
}

REGISTER_MAP = {address: r for group in GROUPS.values() for address, r in group.items()}
ADDRESS = {r["key"]: address for address, r in REGISTER_MAP.items() if r["key"]}
WRITE_LIMITS = {address: r["write"] for address, r in REGISTER_MAP.items() if r["write"]}
