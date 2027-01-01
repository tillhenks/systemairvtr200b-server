###################################################################
# A Python modbus script that will read specified registers from  #
# a serial modbus device connected at /dev/, see config below     #
#                                                                 #
# Values and so on are presented at port 8080 /dashboard          #
# Several nodes are available such as /read and /write            #
# Eg.                                                             #
#     Dashboard: http://<IP>:8080/dashboard                       #
#     Read  reg 103: http://<IP>:8080/read/103                    #
#     Write reg 103: http://<IP>:8080/write/103?value=25          #
#       or POST {"value": 25} to http://<IP>:8080/write/103,      #
#       which waits for the result                                #
#                                                                 #
# Written by                                                      #
#     Henrik Tillman                                              #
#                                                                 #
# Initial version created: 2026-01-12                             #
###################################################################

VERSION="0.1.0"

from datetime import datetime, timedelta, timezone
import hmac
import ipaddress
import logging
import os
import queue
import struct
import threading
import time
from urllib.parse import urlsplit

from flask import Flask, jsonify, request, render_template
from pymodbus.client import ModbusSerialClient
from pymodbus.exceptions import ConnectionException, ModbusException, ModbusIOException
from waitress import serve


# =========================================================
# CONFIG
# =========================================================
DO_WRITE    = os.environ.get("DO_WRITE", "yes").strip().casefold() == "yes"
DO_READ     = os.environ.get("DO_READ", "yes").strip().casefold() == "yes"
DEBUG       = os.environ.get("DEBUG", "no").strip().casefold() == "yes"
MEASURE     = os.environ.get("MEASURE", "no").strip().casefold() == "yes"   # Log how long the first reads take
API_TOKEN   = os.environ.get("API_TOKEN", "").strip()  # When set, writes need it in the X-API-Token header
ALLOWED_HOSTS = {h.strip().casefold() for h in os.environ.get("ALLOWED_HOSTS", "").split(",") if h.strip()}
SERIAL_PORT = os.environ.get("SERIAL_PORT", "/dev/ttyACM0").strip()
BAUDRATE    = int(os.environ.get("BAUDRATE", 19200))
DEVICE_ID      = 1
POLL_INTERVAL  = 10   # Seconds between reads
MAX_GAP        = 10   # Read over gaps of up to this many unused registers, faster than another request
MAX_READ       = 39   # Most registers in one read, tested on the real unit. The protocol allows 125
DASHBOARD_POLL = 10   # Seconds between updates of the web page
STALE_AFTER    = 180  # Seconds without a successful read before the readings count as stale
MAX_OPEN_FAILS = 12   # Exit after this many failed attempts in a row to open the serial port
WRITE_TIMEOUT  = 10   # Seconds a request waits for its write to be confirmed
SERVER         = { "host": "0.0.0.0", "port": 8080, "max_request_body_size": 10_000 }   # A write is about 15 bytes

log = logging.getLogger("systemairvtr200b")

# Clients look up registers by name, see tests/test_clients.py before renaming any
# "once": never changes while the server runs, so it is only read until it has a value
REGISTER_MAP  = {
    100: { "name": "Fan mode,0:off,1:low,2:nom,3:hgh,4:aut", "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "val"  , "count": 1, "R/W": "RW", },
    101: { "name": "Supply fan speed at low speed "        , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "%"    , "count": 1, "R/W": "RW", },
    102: { "name": "Extract fan speed at low speed"        , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "%"    , "count": 1, "R/W": "RW", },
    103: { "name": "Supply fan speed at norm speed"        , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "%"    , "count": 1, "R/W": "RW", },
    104: { "name": "Extract fan speed at norm speed"       , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "%"    , "count": 1, "R/W": "RW", },
    105: { "name": "Supply fan speed at high speed"        , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "%"    , "count": 1, "R/W": "RW", },
    106: { "name": "Extract fan speed at high speed"       , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "%"    , "count": 1, "R/W": "RW", },
    107: { "name": "Fan flow unit, 0=l/s, 1=m3/h"          , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
   #108: { "name": "REG_FAN_SF_PWM 0..100: 0-10V"          , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
   #109: { "name": "REG_FAN_EF_PWM 0..100: 0-10V"          , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    110: { "name": "Supply  fan RPM"                       , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "rpm"  , "count": 1, "R/W": "R" , },
    111: { "name": "Extract fan RPM"                       , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "rpm"  , "count": 1, "R/W": "R" , },
    135: { "name": "Supply fan system curve (1-20)"        , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
    136: { "name": "Extract fan system curve (1-10)"       , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
    137: { "name": "Fan control type 0=airflow/curve, 1=%" , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
    138: { "name": "REG_FAN_INTERLOCK 0=Relay off 1=on"    , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    200: { "name": "Heater type, 0=No, 1=Wtr, 2=El, 3=Oth" , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
   #201: { "name": "Cooler type, 0=No, 1=Wtr"              , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
   #203: { "name": "REG_HC_WC_SIGNAL, cooler output"       , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "%"    , "count": 1, "R/W": "R" , },
    204: { "name": "REG_HC_WH_SIGNAL, analog heater out"   , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "%"    , "count": 1, "R/W": "R" , },
    205: { "name": "REG_HC_FPS_LEVEL Frost prot=70-120"    , "type": "holding", "datatype": "int16", "scale": 10.0, "unit": "°C"   , "count": 1, "R/W": "RW" , },
    206: { "name": "Set temp, 0=Manual Summer mode"        , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
    207: { "name": "Temp set point"                        , "type": "holding", "datatype": "int16", "scale": 10.0, "unit": "°C"   , "count": 1, "R/W": "R" , },
   #208: { "name": "Temp level 1"                          , "type": "holding", "datatype": "int16", "scale": 10.0, "unit": "°C"   , "count": 1, "R/W": "R" , },
   #209: { "name": "Temp level 2"                          , "type": "holding", "datatype": "int16", "scale": 10.0, "unit": "°C"   , "count": 1, "R/W": "R" , },
   #210: { "name": "Temp level 3"                          , "type": "holding", "datatype": "int16", "scale": 10.0, "unit": "°C"   , "count": 1, "R/W": "R" , },
   #211: { "name": "Temp level 4"                          , "type": "holding", "datatype": "int16", "scale": 10.0, "unit": "°C"   , "count": 1, "R/W": "R" , },
   #212: { "name": "Temp level 5"                          , "type": "holding", "datatype": "int16", "scale": 10.0, "unit": "°C"   , "count": 1, "R/W": "R" , },
    213: { "name": "Supply air temperature (SS)"           , "type": "holding", "datatype": "int16", "scale": 10.0, "unit": "°C"   , "count": 1, "R/W": "R" , },
    214: { "name": "Extract air temperature (ETS)"         , "type": "holding", "datatype": "int16", "scale": 10.0, "unit": "°C"   , "count": 1, "R/W": "R" , },
    216: { "name": "Overheating/Frost temperature"         , "type": "holding", "datatype": "int16", "scale": 10.0, "unit": "°C"   , "count": 1, "R/W": "R" , },
    217: { "name": "Outdoor air temperature (OS)"          , "type": "holding", "datatype": "int16", "scale": 10.0, "unit": "°C"   , "count": 1, "R/W": "R" , },
    218: { "name": "HC_TEMP_STATE, 0=no err, 1=snsr fault" , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    219: { "name": "Pre heater type, 0=None, 1=Electric"   , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    221: { "name": "REG_HC_TEMP_SP_DEG"                    , "type": "holding", "datatype": "int16", "scale": 10.0, "unit": "°C"   , "count": 1, "R/W": "RW", },
    228: { "name": "Regulator P-band"                      , "type": "holding", "datatype": "int16", "scale": 10.0, "unit": "°C"   , "count": 1, "R/W": "R" , },
    229: { "name": "Regulator I-time, 0=None"              , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    230: { "name": "Preheater set point. -300-0"           , "type": "holding", "datatype": "int16", "scale": 10.0, "unit": "°C"   , "count": 1, "R/W": "RW", },
    231: { "name": "REG_PREHEATER_P_BAND 10-600"           , "type": "holding", "datatype": "int16", "scale": 10.0, "unit": "°C"   , "count": 1, "R/W": "RW", },
    232: { "name": "REG_PREHEATER_I_TIME, 1-240, 0=None"   , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
    233: { "name": "REG_HC_OUT"                            , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "%"    , "count": 1, "R/W": "R" , },
    234: { "name": "REG_PREHEATER_OUT"                     , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "%"    , "count": 1, "R/W": "R" , },
    235: { "name": "REG_HC_TEMP_SP_DEG_STEP"               , "type": "holding", "datatype": "int16", "scale": 10.0, "unit": "°C"   , "count": 1, "R/W": "R" , },
    300: { "name": "REG_DAMPER_PWM"                        , "type": "holding", "datatype": "int16", "scale": 10.0, "unit": "V"    , "count": 1, "R/W": "R" , },
    350: { "name": "REG_ROTOR_STATE,0=Norm,4=Sumr,6=M.Sumr", "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    351: { "name": "REG_ROTOR_RELAY_ACTIVE,0=No,1=Rotating", "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    352: { "name": "REG_SYSTEM_ROTOR_TYPE,0=On/Off,1=Vari" , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
    353: { "name": "REG_SYSTEM_PASSIVE_HOUSE, 0=No, 1=Yes" , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
    380: { "name": "RH (humidity) sensor value (in %)"     , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "%"    , "count": 1, "R/W": "R" , },
    382: { "name": "REG_RH_SENSOR_DATA_VALID"              , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    400: { "name": "Week program, 0=Off, 1=On"             , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    401: { "name": "Week program, fan mode when active"    , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    402: { "name": "Week program, fan mode when not active", "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    500: { "name": "Unit model, 13=VTR200B"                , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , "once": True, },
    501: { "name": "Software version, first number"        , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , "once": True, },
    502: { "name": "Software version, middle number"       , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , "once": True, },
    503: { "name": "Software version, last number"         , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , "once": True, },
   #504: { "name": "Boot SW version high"                  , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
   #505: { "name": "Boot SW version mid"                   , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
   #506: { "name": "Boot SW version low"                   , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    551: { "name": "Clock, minute"                         , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    552: { "name": "Clock, hour"                           , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    553: { "name": "Clock, day of month"                   , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    554: { "name": "Clock, month"                          , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    555: { "name": "Clock, year, 0=2000"                   , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    556: { "name": "Clock, day of week, 0=Monday"          , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    600: { "name": "Filter, months between changes"        , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "months", "count": 1, "R/W": "R" , },
    601: { "name": "Filter, days since last change"        , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "days" , "count": 1, "R/W": "RW", },
    650: { "name": "Defrosting, 0=No,2=Bypass,3=Stop,4=Err", "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
   #654: { "name": "REG_RH_SENSOR_PRESENT,0=Not Use, 1=Use", "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
    670: { "name": "REG_DEFR_STATE_VR,0=No,1=Low,2=Defrost", "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    671: { "name": "REG_DEFR_MODE_VR, Mode: 0-5"           , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
   #700: { "name": "REG_DI_ALL, Bitwise: 0=No, 1=Active"   , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
    750: { "name": "Heater relays, 1=Pre, 2=Re, 4=Common"  , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    800: { "name": "REG_ALARMS_ALL, 0=No Alarm, 1=Alarms"  , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    801: { "name": "REG_ALARMS_RELAY_ACTIVE"               , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    802: { "name": "REG_ALARMS_ALL_DETAILED"               , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    1100:{ "name": "Moisture transfer set point"           , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
   #1101:{ "name": "REG_RH_TC_PBAND"                       , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
   #1102:{ "name": "REG_RH_TC_ITIME"                       , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
    1103:{ "name": "Moisture transfer output"              , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
}

# The times of the week program: 7 days with 2 periods each
for i in range(56):
    REGISTER_MAP[403 + i] = {
        "name": f"Week program day {i // 8 + 1}, period {i // 4 % 2 + 1} {('start', 'end')[i // 2 % 2]}, {('hour', 'minute')[i % 2]}",
        "type": "holding", "datatype": "int16", "scale": 1.0, "unit": "-", "count": 1, "R/W": "R",
    }

# Allowed raw values (before scaling) for writes. A register without an entry here
# can't be written. From the Systemair manual D24810 A007, whose register addresses
# are one higher than the ones used here. The manual gives no range for:
#   101-106: limited to 0-100 %. Raise it if 137 is set to air flow (l/s or m3/h)
#   221:     limited to 10.0-30.0 °C
#   601:     limited to 0, which starts a new count after a filter change
# 200 and 219 (heater and preheater type) are left out on purpose, a mistake could turn on
# a heater
WRITE_LIMITS = {
    100: range(0, 5),
    101: range(0, 101),
    102: range(0, 101),
    103: range(0, 101),
    104: range(0, 101),
    105: range(0, 101),
    106: range(0, 101),
    135: range(1, 21),
    136: range(1, 11),
    137: range(0, 2),
    205: range(70, 121, 10),
    206: range(0, 30),
    221: range(100, 301),
    230: range(-300, 1),
    231: range(10, 601),
    232: range(0, 241),
    352: range(0, 2),
    353: range(0, 2),
    601: range(0, 1),
    671: range(0, 6),
}

cache       = {}
timestamps  = {}
write_queue = queue.Queue(maxsize=16)
write_slots = threading.BoundedSemaphore(2)   # POSTs that may wait at once, the other web threads stay free for reading
write_pending = threading.Event()   # Wakes the worker when a write is queued
heat_c      = 0.0
last_read   = None   # time.monotonic() of the last time all registers were read
cache_lock  = threading.Lock()

# =========================================================
# Modbus Setup
# =========================================================
# Real Serial RS485 client
RS485_cfg = {
    "framer"   : "rtu",
    "port"     : f"{SERIAL_PORT}",
    "baudrate" : BAUDRATE,
    "bytesize" : 8,
    "parity"   : "N",
    "stopbits" : 1,
    "timeout"  : 5,
    "retries"  : 0   # See ask()
}

# =========================================================
# Transform from raw registers to signed or not signed etc
# =========================================================
def decode_reg_vals(reg_vals, datatype):
    if datatype == "int16":
        value = reg_vals
        bytes_val = struct.pack('>H', value)
        signed = struct.unpack('>h', bytes_val)[0]

        return signed

    raise ValueError(f"Unknown datatype: {datatype}")

# =========================================================
# Transform from signed etc to raw register form to be
# written
# =========================================================
def encode_value(value, datatype):
    if datatype == "int16":
        return struct.unpack('>H', struct.pack('>h', value))[0]

    raise ValueError("Unsupported datatype")

# =========================================================
# Heating coefficient in %: (t_supply - t_out)/(t_extract - t_out)
# None when a reading is missing or extract and outdoor are equal
# =========================================================
def heating_coefficient(supply, extract, outdoor):
    if None in (supply, extract, outdoor) or extract == outdoor:
        return None
    return round((supply - outdoor) / (extract - outdoor) * 100, 1)

# =========================================================
# Send a request, up to three times. Modbus RTU replies don't say
# which request they belong to, so a late one would be taken for the
# answer to the next. Drop what is left before asking, and check that
# the reply fits.
# =========================================================
def ask(client, call, function_code, size, **request):
    for last_try in (False, False, True):
        if not client.connect():   # Does nothing when the port is open
            raise ConnectionException("Serial port lost")
        client.socket.reset_input_buffer()
        try:
            res = call(device_id=DEVICE_ID, **request)
            if res.isError() or (res.function_code == function_code and len(res.registers) == size):
                return res
            raise ModbusIOException(f"Reply doesn't fit the request {request}")
        except ModbusIOException:
            if last_try:
                raise
            time.sleep(0.5)   # Let a late reply arrive, so that it can be dropped

# =========================================================
# A queued write. Either the worker claims it or the waiting
# request cancels it, so a write reported as failed can't be
# carried out later on.
# =========================================================
class WriteJob:
    def __init__(self, address, value):
        self.address = address
        self.value   = value
        self.error   = None
        self.done    = threading.Event()
        self._taken  = threading.Lock()

    def take(self):
        return self._taken.acquire(blocking=False)

# =========================================================
# Write one register and read it back
# =========================================================
def process_write(client, job):
    if not job.take():
        return  # Cancelled by the request

    try:
        raw = encode_value(job.value, REGISTER_MAP[job.address]["datatype"])

        res = ask(client, client.write_register, 6, 1, address=job.address, value=raw)
        if res.isError():
            raise RuntimeError(f"write failed: {res}")

        res = ask(client, client.read_holding_registers, 3, 1, address=job.address, count=1)
        if res.isError():
            raise RuntimeError(f"read back failed: {res}")

        read_back = decode_reg_vals(res.registers[0], "int16")
        with cache_lock:
            timestamps[job.address] = datetime.now(timezone.utc)
            cache[job.address] = read_back
        if read_back != job.value:
            raise RuntimeError(f"read back {read_back}, expected {job.value}")
        log.info(f"Wrote {job.value} to register {job.address}")
    except Exception as e:
        job.error = str(e)
        log.error(f"Register {job.address}: {e}")
    finally:
        job.done.set()

# =========================================================
# Group registers into (start, count) reads. Registers next to each
# other are always read together, max_gap also joins groups that
# are that close. The unit answers 0 for registers it doesn't have.
# =========================================================
def plan_reads(max_gap, skip=()):
    reads = []
    for addr in sorted(a for a, m in REGISTER_MAP.items() if m["type"] == "holding" and a not in skip):
        end = addr + REGISTER_MAP[addr].get("count", 1)
        if reads and addr - reads[-1][1] <= max_gap and end - reads[-1][0] <= MAX_READ:
            reads[-1][1] = end
        else:
            reads.append([addr, end])
    return [(start, end - start) for start, end in reads]

# =========================================================
# Read one group of registers into the cache
# =========================================================
def read_group(client, start, count):
    log.debug(f"Batch reading from {start}, total registers: {count}")

    res = ask(client, client.read_holding_registers, 3, count, address=start, count=count)
    if res.isError():
        log.error(f"Error when reading register from HW: {res}, starting at: {start}, count: {count}")
        return False

    with cache_lock:
        for addr in range(start, start + count):
            meta = REGISTER_MAP.get(addr)
            if meta is None:
                continue  # Unused register in a gap
            size = meta.get("count", 1)
            vals = res.registers[addr - start : addr - start + size]
            cache[addr] = decode_reg_vals(vals[0] if size == 1 else vals, meta["datatype"])
            timestamps[addr] = datetime.now(timezone.utc)
    return True

# =========================================================
# Read all registers. Should the unit not accept reads over gaps,
# the next poll goes without them. What works first is kept.
# =========================================================
class Poller:
    def __init__(self):
        self.max_gap = MAX_GAP
        self.proven  = False
        self.retried = False   # Gaps get a second chance, the unit may just have been off

    def poll(self, client):
        global last_read
        ok = False
        try:
            done = [a for a, m in REGISTER_MAP.items() if m.get("once") and a in cache]
            results = [read_group(client, start, count) for start, count in plan_reads(self.max_gap, done)]
            ok = all(results) if self.max_gap else any(results)
            if all(results):
                last_read = time.monotonic()
        finally:
            if ok and not self.proven:
                if self.max_gap or self.retried:
                    self.proven = True
                else:
                    self.retried = True
                    self.max_gap = MAX_GAP
            elif not ok and not self.proven:
                self.max_gap = 0 if self.max_gap else MAX_GAP
                log.warning(f"Reading failed, next time with gaps of up to {self.max_gap} registers")

# =========================================================
# Wraps poll() and logs how long the first reads of all registers
# take, failed ones not counted. Only used when MEASURE is on
# =========================================================
def measure(poll, reads=10):
    times = []

    def measured(client):
        before, start = last_read, time.perf_counter()
        poll(client)
        if len(times) == reads or last_read == before:
            return
        times.append(time.perf_counter() - start)
        log.info(f"Read {len(times)} of {reads} took {times[-1]:.2f} s")
        if len(times) == reads:
            log.info(f"Reading all registers takes {sum(times) / reads:.2f} s on average, "
                     f"{min(times):.2f} to {max(times):.2f} s. Done measuring")

    return measured

# =========================================================
# Modbus Worker. The unit can only handle one request at a time, so
# this thread is the only one that may use the serial port. Others
# put their writes in write_queue and read from the cache.
# =========================================================
def modbus_worker():
    global heat_c
    open_fails = 0
    poll = measure(Poller().poll) if MEASURE else Poller().poll

    while True:
        try:
            with ModbusSerialClient(**RS485_cfg) as client:
                if not client.is_socket_open():
                    retry_s = 5
                    open_fails += 1
                    if open_fails >= MAX_OPEN_FAILS:
                        # A replugged USB adapter is only visible to a restarted container
                        log.error("Can't open the serial port, exiting to get restarted")
                        os._exit(1)

                    log.warning(f"Modbus device is not connected, retrying in {retry_s} s")

                    time.sleep(retry_s)
                    continue
                open_fails = 0

                ####################
                # The writing part #
                ####################

                write_pending.clear()
                while True:
                    try:
                        job = write_queue.get_nowait()
                    except queue.Empty:
                        break
                    process_write(client, job)

                ####################
                # The reading part #
                ####################

                if DO_READ:
                    poll(client)

                # Compute the heating coefficient
                if DO_READ:
                    coeff = heating_coefficient(cache.get(213), cache.get(214), cache.get(217))
                    if coeff is not None:
                        heat_c = coeff
                    log.debug(f"Actual heating coefficient: {heat_c}")

            log.debug(f"Sleeping for {POLL_INTERVAL} s ...")
            write_pending.wait(POLL_INTERVAL)
            log.debug(f"... Slept")
        except ModbusException as e:
            log.error(f"Modbus: {e}")
            time.sleep(10)
        except Exception:
            log.exception("Modbus worker exception")
            time.sleep(10)

# =========================================================
# Flask API
# =========================================================
app = Flask(__name__)

# When ALLOWED_HOSTS is set, only answer to those names, IP addresses and localhost. Stops a web
# site from reading the data by pointing its own name at this server (DNS rebinding)
def host_allowed(host):
    name = (urlsplit(f"//{host}").hostname or "").casefold()
    if name == "localhost" or name in ALLOWED_HOSTS:
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False

@app.before_request
def check_host():
    if not ALLOWED_HOSTS:
        return
    try:
        allowed = host_allowed(request.headers.get("Host", ""))
    except ValueError:
        allowed = False
    if not allowed:
        return jsonify({"error": "Unknown host name, add it to ALLOWED_HOSTS"}), 403

@app.after_request
def security_headers(response):
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-Content-Type-Options"] = "nosniff"
    # The page is one file, and may only talk to this server
    response.headers["Content-Security-Policy"] = (
        "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; "
        "connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
    response.headers["Referrer-Policy"] = "same-origin"
    return response

@app.route("/registers", methods=["GET"])
def all_registers():
    output = {}
    with cache_lock:
        for addr, meta in REGISTER_MAP.items():
            count = meta.get("count", 1)
            for reg in range(count):
                reg_addr = addr + reg
                raw = cache.get(reg_addr)
                scaled = raw / meta["scale"] if raw is not None else None
                output[reg_addr] = {
                    "name": meta["name"],
                    "raw": raw,
                    "value": scaled,
                    "unit": meta["unit"],
                    "rw": meta["R/W"],
                    "timestamp": timestamps.get(addr),
                    "scale": meta["scale"]
                }
                allowed = WRITE_LIMITS.get(reg_addr)
                if allowed is not None:
                    output[reg_addr].update({"min": allowed[0], "max": allowed[-1], "step": allowed.step})   # Raw values
                log.debug(f"reg_addr: {reg_addr}, raw: {raw}")
    log.debug(f"heat_coeff: {heat_c}")
    return jsonify(output)

@app.route("/read/<int:address>", methods=["GET"])
def read_register(address):
    if address not in REGISTER_MAP:
        return jsonify({"error": "Unknown register"}), 404

    log.debug(f"Fetching cached value for register: {address}")

    with cache_lock:
        raw = cache.get(address)

    meta = REGISTER_MAP[address]
    return jsonify({
        "address": address,
        "name": meta["name"],
        "raw": raw,
        "value": raw / meta["scale"] if raw is not None else None,
        "unit": meta["unit"],
        "rw": meta["R/W"],
        "timestamp": timestamps.get(address)
    })

# Headers arrive as latin-1. Browsers send å, ä and ö like that, curl sends UTF-8.
def token_ok(sent):
    sent  = sent.encode("latin-1", "replace")
    valid = [API_TOKEN.encode()]
    try:
        valid.append(API_TOKEN.encode("latin-1"))
    except UnicodeEncodeError:
        pass  # Has other characters, can only be sent as UTF-8
    return any([hmac.compare_digest(sent, token) for token in valid])

# A browser following a link or loading an image from another site. Programs
# don't send these headers. Not complete: https pages send no Referer to http.
def from_other_site():
    site = request.headers.get("Sec-Fetch-Site")
    if site:
        return site not in ("none", "same-origin")
    source = request.headers.get("Origin") or request.headers.get("Referer")
    if not source:
        return False
    try:
        return urlsplit(source).netloc.casefold() != request.headers.get("Host", "").casefold()
    except ValueError:
        return True

@app.route("/write/<int:address>", methods=["GET", "POST"])
def write_register(address):
    if from_other_site():
        return jsonify({"error": "Writes from other web sites are not allowed"}), 403
    if API_TOKEN and not token_ok(request.headers.get("X-API-Token", "")):
        return jsonify({"error": "Missing or wrong API token"}), 401

    if address not in REGISTER_MAP:
        return jsonify({"error": "Unknown register"}), 404

    if request.method == "GET":
        value = request.args.get("value")
    else:
        # Only accepts application/json, which other web sites can't send (CSRF)
        try:
            data = request.get_json(silent=True)
        except RecursionError:   # Thousands of brackets inside each other
            data = None
        value = data.get("value") if isinstance(data, dict) else None
    if value is None:
        return jsonify({"error": "Missing value"}), 400

    meta = REGISTER_MAP[address]
    if meta.get("R/W", "R") != "RW":
        log.debug(f"Cant't write to register: {address} as it is read only!")
        return jsonify({"error": "Register is not writeable"}), 406

    try:
        if request.method == "POST" and type(value) is not int:
            raise ValueError
        val_int = int(value)
    except ValueError:
        return jsonify({"error": "Value must be a whole number (raw register value)"}), 400

    if not DO_WRITE:
        return jsonify({"error": "Writing is disabled (DO_WRITE)"}), 403

    allowed = WRITE_LIMITS.get(address)
    if allowed is None:
        return jsonify({"error": "No write limits defined for this register"}), 403
    if val_int not in allowed:
        step = f" in steps of {allowed.step}" if allowed.step != 1 else ""
        return jsonify({"error": f"Value must be between {allowed[0]} and {allowed[-1]}{step}"}), 400

    job = WriteJob(address, val_int)
    wait = request.method == "POST"
    if wait and not write_slots.acquire(blocking=False):
        return jsonify({"error": "Too many pending writes"}), 503
    try:
        write_queue.put_nowait(job)
        write_pending.set()

        # GET answers at once, like it always has. POST waits for the result.
        if not wait:
            return jsonify({"status": "queued", "address": address, "requested_value": value})

        if not job.done.wait(WRITE_TIMEOUT):
            if job.take():
                return jsonify({"error": "Modbus device not available, nothing was written"}), 504
            return jsonify({"error": "Write started but not confirmed yet"}), 504
    except queue.Full:
        return jsonify({"error": "Too many pending writes"}), 503
    finally:
        if wait:
            write_slots.release()
    if job.error:
        return jsonify({"error": job.error}), 502

    return jsonify({"status": "written", "address": address, "value": val_int})

# /health always answers 200, /ready gives 503 when the readings are stale
@app.route("/health", methods=["GET"])
@app.route("/ready", methods=["GET"])
def health():
    with cache_lock:
        cache_len = len(cache)
    age = None if last_read is None else round(time.monotonic() - last_read)
    healthy = not DO_READ or (age is not None and age <= STALE_AFTER)
    return jsonify({
        "status": "ok" if healthy else "stale",
        "last_read_age_s": age,
        "queue_depth": write_queue.qsize(),
        "cached_registers": cache_len,
        "utc_offset_min": datetime.now().astimezone().utcoffset() // timedelta(minutes=1),
        "mode": "hw"   # Kept for existing clients
    }), 503 if request.path == "/ready" and not healthy else 200

@app.route("/heat_coeff")
def get_heat_coeff():
    log.debug(f"flask - get_heat_coeff(): {heat_c}")
    return jsonify({"heat_coeff_in_p": heat_c})

@app.route("/dashboard")
def dashboard():
    return render_template("dashboard.html", POLLINGINTERVAL=DASHBOARD_POLL * 1000, STALE_AFTER=STALE_AFTER, VERSION=VERSION)

@app.route("/")
def index():
    return '<meta http-equiv="refresh" content="0; url=/dashboard" />'

# =========================================================
# Main
# =========================================================
if __name__ == "__main__":
    # Log to stdout only, rotation is left to Docker/journald
    logging.basicConfig(level=logging.DEBUG if DEBUG else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    log.info(f"Systemair VTR 200 B {VERSION}, DEBUG:{DEBUG}, DO_WRITE:{DO_WRITE}, DO_READ:{DO_READ}")

    if DO_WRITE and not API_TOKEN:
        log.warning("API_TOKEN is not set, anyone who can reach this server can write")

    if 0 < len(API_TOKEN) < 12:
        log.warning("API_TOKEN is short, use at least 12 characters")

    # Start the work loop
    t = threading.Thread(target=modbus_worker, daemon=True)
    t.start()
    # Start flask app through waitress instead of directly by flask
    serve(app, **SERVER)

