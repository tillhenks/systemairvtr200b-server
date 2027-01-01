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

VERSION="0.0.27"

from datetime import datetime, timezone
import hmac
import ipaddress
import logging
import os
import queue
import struct
import threading
import time
from urllib.parse import urlsplit

from flask import Flask, jsonify, request, render_template_string
from pymodbus.client import ModbusSerialClient
from pymodbus.exceptions import ModbusException
from waitress import serve


# =========================================================
# CONFIG
# =========================================================
DO_WRITE    = os.environ.get("DO_WRITE", "yes").strip().casefold() == "yes"
DO_READ     = os.environ.get("DO_READ", "yes").strip().casefold() == "yes"
DEBUG       = os.environ.get("DEBUG", "no").strip().casefold() == "yes"
API_TOKEN   = os.environ.get("API_TOKEN", "").strip()  # When set, writes need it in the X-API-Token header
ALLOWED_HOSTS = {h.strip().casefold() for h in os.environ.get("ALLOWED_HOSTS", "").split(",") if h.strip()}
SERIAL_PORT = os.environ.get("SERIAL_PORT", "/dev/ttyACM0").strip()
BAUDRATE    = int(os.environ.get("BAUDRATE", 19200))
DEVICE_ID      = 1
POLL_INTERVAL  = 30
DASHBOARD_POLL = 60
STALE_AFTER    = 180  # Seconds without a successful read before the readings count as stale
MAX_OPEN_FAILS = 12   # Exit after this many failed attempts in a row to open the serial port
WRITE_TIMEOUT  = 10   # Seconds a request waits for its write to be confirmed

log = logging.getLogger("systemairvtr200b")

REGISTER_MAP  = {
    100: { "name": "Fan mode,0:off,1:low,2:nom,3:hgh,4:aut", "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "val"  , "count": 1, "R/W": "RW", },
    101: { "name": "Supply fan speed at low speed "        , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "%"    , "count": 1, "R/W": "RW", },
    102: { "name": "Extract fan speed at low speed"        , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "%"    , "count": 1, "R/W": "RW", },
    103: { "name": "Supply fan speed at norm speed"        , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "%"    , "count": 1, "R/W": "RW", },
    104: { "name": "Extract fan speed at norm speed"       , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "%"    , "count": 1, "R/W": "RW", },
    105: { "name": "Supply fan speed at high speed"        , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "%"    , "count": 1, "R/W": "RW", },
    106: { "name": "Extract fan speed at high speed"       , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "%"    , "count": 1, "R/W": "RW", },
   #107: { "name": "REG_FAN_FLOW_UNITS 0=l/s 1=m3/h"       , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
   #108: { "name": "REG_FAN_SF_PWM 0..100: 0-10V"          , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
   #109: { "name": "REG_FAN_EF_PWM 0..100: 0-10V"          , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    110: { "name": "Supply  fan RPM"                       , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "rpm"  , "count": 1, "R/W": "R" , },
    111: { "name": "Extract fan RPM"                       , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "rpm"  , "count": 1, "R/W": "R" , },
    135: { "name": "Supply fan system curve (1-20)"        , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
    136: { "name": "Extract fan system curve (1-10)"       , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
    137: { "name": "Fan control type 0=airflow/curve, 1=%" , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
    138: { "name": "REG_FAN_INTERLOCK 0=Relay off 1=on"    , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    200: { "name": "Heater type, 0=No, 1=Wtr, 2=El, 3=Oth" , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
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
   #215: { "name": "Exhaust air/Preheater temperature"     , "type": "holding", "datatype": "int16", "scale": 10.0, "unit": "°C"   , "count": 1, "R/W": "R" , },
    216: { "name": "Overheating/Frost temperature"         , "type": "holding", "datatype": "int16", "scale": 10.0, "unit": "°C"   , "count": 1, "R/W": "R" , },
    217: { "name": "Outdoor air temperature (OS)"          , "type": "holding", "datatype": "int16", "scale": 10.0, "unit": "°C"   , "count": 1, "R/W": "R" , },
    218: { "name": "HC_TEMP_STATE, 0=no err, 1=snsr fault" , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    219: { "name": "Pre heater type, 0=None, 1=Electric"   , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
    221: { "name": "REG_HC_TEMP_SP_DEG"                    , "type": "holding", "datatype": "int16", "scale": 10.0, "unit": "°C"   , "count": 1, "R/W": "RW", },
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
   #500: { "name": "REG_SYSTEM_TYPE, VTR200B=13"           , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
   #501: { "name": "Main SW version high"                  , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
   #502: { "name": "Main SW version mid"                   , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
   #503: { "name": "Main SW version low"                   , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
   #504: { "name": "Boot SW version high"                  , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
   #505: { "name": "Boot SW version mid"                   , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
   #506: { "name": "Boot SW version low"                   , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    650: { "name": "Defrosting, 0=No,2=Bypass,3=Stop,4=Err", "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
   #654: { "name": "REG_RH_SENSOR_PRESENT,0=Not Use, 1=Use", "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
    670: { "name": "REG_DEFR_STATE_VR,0=No,1=Low,2=Defrost", "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    671: { "name": "REG_DEFR_MODE_VR, Mode: 0-5"           , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
   #700: { "name": "REG_DI_ALL, Bitwise: 0=No, 1=Active"   , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
    800: { "name": "REG_ALARMS_ALL, 0=No Alarm, 1=Alarms"  , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    801: { "name": "REG_ALARMS_RELAY_ACTIVE"               , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    802: { "name": "REG_ALARMS_ALL_DETAILED"               , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
   #1100:{ "name": "REG_RH_TC_SP"                          , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
   #1101:{ "name": "REG_RH_TC_PBAND"                       , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
   #1102:{ "name": "REG_RH_TC_ITIME"                       , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
   #1103:{ "name": "REG_RH_TC_OUT"                         , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
   #3:  { "name": "FlowRate", "type": "holding", "datatype": "float32", "scale": 1.0, "unit": "m³/h", "count": 2, "byteorder": "big", },
   #10: { "name": "Setpoint", "type": "holding", "datatype": "float32", "scale": 1.0, "unit": "°C", "count": 2, "byteorder": "big", },
}

# Allowed raw values (before scaling) for writes. A register without an entry here
# can't be written. From the Systemair manual D24810 A007, whose register addresses
# are one higher than the ones used here. The manual gives no range for:
#   101-106: limited to 0-100 %. Raise it if 137 is set to air flow (l/s or m3/h)
#   221:     limited to 10.0-30.0 °C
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
    200: range(0, 4),
    205: range(70, 121, 10),
    206: range(0, 30),
    219: range(0, 2),
    221: range(100, 301),
    230: range(-300, 1),
    231: range(10, 601),
    232: range(0, 241),
    352: range(0, 2),
    353: range(0, 2),
    671: range(0, 6),
}

cache       = {}
timestamps  = {}
write_queue = queue.Queue(maxsize=16)
write_slots = threading.BoundedSemaphore(2)   # POSTs that may wait at once, the other web threads stay free for reading
write_pending = threading.Event()   # Wakes the worker when a write is queued
heat_c      = 0.0
last_read   = None   # time.monotonic() of the last time all registers were read
modbus_lock = threading.Lock()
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
    "timeout"  : 5
}

# =========================================================
# Transform from raw registers to signed or not signed etc
# =========================================================
def decode_reg_vals(reg_vals, datatype, byteorder="big"):
    log.debug(f"decode_reg_vals()")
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
def encode_value(value, datatype, byteorder="big"):
    log.debug(f"encode_value()")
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

        res = client.write_register(address=job.address, value=raw, device_id=DEVICE_ID)
        if res.isError():
            raise RuntimeError(f"write failed: {res}")

        res = client.read_holding_registers(address=job.address, count=1, device_id=DEVICE_ID)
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
# Modbus Worker
# =========================================================
def modbus_worker():
    global heat_c, last_read
    log.debug(f"modbus_worker()")
    open_fails = 0

    while True:
        try:
            with ModbusSerialClient(**RS485_cfg) as client:
                with modbus_lock:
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

                    read_ok = DO_READ

                    # 1. Get a sorted list of addresses that match your type
                    addresses = sorted([addr for addr, m in REGISTER_MAP.items() if m["type"] == "holding"])

                    i = 0
                    while i < len(addresses):
                        start_addr = addresses[i]
                        # Look up how many registers the starting element occupies
                        total_count = REGISTER_MAP[start_addr].get("count", 1)

                        # 2. Look ahead: Peek at the NEXT address
                        while (i + 1 < len(addresses) and addresses[i + 1] == addresses[i] + REGISTER_MAP[addresses[i]].get("count", 1)):
                            i += 1
                            total_count += REGISTER_MAP[addresses[i]].get("count", 1)

                        # 3. Perform the read for the entire batch
                        if DO_READ:
                            log.debug(f"Batch reading from {start_addr}, total registers: {total_count}")

                            res = client.read_holding_registers(address=start_addr, count=total_count, device_id=DEVICE_ID)

                            if res is None:
                                log.error(f"Error when reading register(s) from HW: No response (timeout / transport error), starting at: {start_addr}, count: {total_count}")
                            if res.isError():
                                read_ok = False
                                log.error(f"Error when reading register from HW: {res}, starting at: {start_addr}, count: {total_count}")
                            else:
                                # 4. Process the returned registers and map them back to original addresses
                                reg_pointer = 0 # Track our position in the response list

                                with cache_lock:
                                    # We need to iterate from the original 'start_addr' to the 'current' i
                                    # To do this safely, we slice the address list for the current batch
                                    batch_addresses = addresses[addresses.index(start_addr) : i + 1]

                                    for addr in batch_addresses:
                                        meta = REGISTER_MAP[addr]
                                        count = meta.get("count", 1)

                                        # Extract the slice of registers belonging to this specific meta entry
                                        # e.g., if it's a float32, we take 2 registers
                                        raw_vals = res.registers[reg_pointer : reg_pointer + count]

                                        # If count is 1, just pass the value; if > 1, pass the list
                                        val_to_decode = raw_vals[0] if count == 1 else raw_vals

                                        decoded_val = decode_reg_vals(val_to_decode, meta["datatype"], meta.get("byteorder", "big"))

                                        cache[addr] = decoded_val
                                        timestamps[addr] = datetime.now(timezone.utc)

                                        reg_pointer += count # Move pointer forward by the size of the register

                        # 4. Move to the next fresh address
                        # Since 'i' is currently at the last element of the batch,
                        # we increment once to start the next iteration on a brand new address.
                        i += 1

                    if read_ok:
                        last_read = time.monotonic()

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
    response.headers["Referrer-Policy"] = "same-origin"
    return response

@app.route("/registers", methods=["GET"])
def all_registers():
    log.debug(f"flask - all_registers()")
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
                    "timestamp": timestamps.get(addr)
                }
                log.debug(f"reg_addr: {reg_addr}, raw: {raw}")
    log.debug(f"heat_coeff: {heat_c}")
    return jsonify(output)

@app.route("/read/<int:address>", methods=["GET"])
def read_register(address):
    log.debug(f"flask - read_register()")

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
    log.debug(f"flask - write_register()")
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
        data  = request.get_json(silent=True)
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
    log.debug(f"flask - health()")

    with cache_lock:
        cache_len = len(cache)
    age = None if last_read is None else round(time.monotonic() - last_read)
    healthy = not DO_READ or (age is not None and age <= STALE_AFTER)
    return jsonify({
        "status": "ok" if healthy else "stale",
        "last_read_age_s": age,
        "queue_depth": write_queue.qsize(),
        "cached_registers": cache_len,
        "mode": "hw"   # Kept for existing clients
    }), 503 if request.path == "/ready" and not healthy else 200

@app.route("/heat_coeff")
def get_heat_coeff():
    log.debug(f"flask - get_heat_coeff(): {heat_c}")
    return jsonify({"heat_coeff_in_p": heat_c})

@app.route("/dashboard")
def dashboard():
    log.debug(f"flask - dashboard()")
    html = """
<!DOCTYPE html>
<html>
<head>
    <title>Modbus Dashboard</title>
    <style>
        body {
            font-family: Arial, sans-serif;
            background: #111;
            color: #eee;
            padding: 20px;
        }
        h2 { color: #4CAF50; }
        table {
            border-collapse: collapse;
            width: 100%;
            margin-top: 20px;
        }
        th, td {
            border: 1px solid #333;
            padding: 6px;
            text-align: center;
        }
        th { background: #222; }
        tr:nth-child(even) { background: #1a1a1a; }

        .ok   { color: #4CAF50; }
        .fail { color: #FF0000; }

        tr.write-dirty { background: #3a2f1a !important; }
        tr.write-ok    { background: #1f3d1f !important; }
        tr.write-fail  { background: #3d1f1f !important; }

        input {
            width: 40px;
            background: #222;
            color: #eee;
            border: 1px solid #444;
        }
        button {
            background: #4CAF50;
            border: none;
            padding: 3px 6px;
            cursor: pointer;
        }
        button:disabled {
            background: #555;
            cursor: not-allowed;
        }
        table.offline {
            opacity: 0.3;
        }
        table.offline td,
        table.offline th {
            background: #2a2a2a !important;
            color: #888 !important;
        }
        table.offline input,
        table.offline button {
            pointer-events: none;   /* Disables user input */
        }
    </style>
</head>
<body>

<h2>Modbus Live Dashboard</h2>
<p>Status: <span id="status">loading…</span>, <span style="color: #a0a0a0;">Version: {{ VERSION }}</span></p>
<p>Heating coefficient: <span id="heat_coeff">loading…</span></p>

<table id="reg_table">
<thead>
<tr>
    <th>Address</th>
    <th>Name</th>
    <th>Value</th>
    <th>Unit</th>
    <th>Raw</th>
    <th>Write</th>
    <th>R/W</th>
    <th>Timestamp</th>
</tr>
</thead>
<tbody id="table"></tbody>
</table>

<script>
const writeCache = {};
const dirtySet  = new Set();
let wasOffline = false;

async function loadData() {
    try {
        const res = await fetch('/registers');
        const data = await res.json();

        const table = document.getElementById("reg_table");
        table.classList.remove("offline");
        document.getElementById('status').innerText = "ONLINE";
        document.getElementById('status').className = "ok";
        document.getElementById('heat_coeff').className = "ok";

        if (wasOffline) {
            // Fresh start after reconnect
            wasOffline = false;
            return; // skip focus restore for this cycle
        }

        fetch("/heat_coeff")
            .then(r => r.json())
            .then(d => {
                document.getElementById("heat_coeff").innerText = d.heat_coeff_in_p;
            });

        const tbody = document.getElementById('table');

        // Save focus/cursor before rebuilding
        const activeInput = document.activeElement;
        let focusedAddr = null;
        let cursorPos = null;
        if (activeInput && activeInput.id.startsWith("w_")) {
            focusedAddr = activeInput.id.slice(2); // remove w_ prefix
            cursorPos = activeInput.selectionStart;
        }

        tbody.innerHTML = ''; // rebuild table

        for (const addr in data) {
            const r = data[addr];
            const date = new Date(r.timestamp);
            const stockholmTime = new Intl.DateTimeFormat(
                "sv-SE",
                { timeZone: "Europe/Stockholm",
                  year: "numeric", month: "2-digit",
                  day: "2-digit", hour: "2-digit",
                  minute: "2-digit", second: "2-digit"
                }
            ).format(date);

            const row = document.createElement('tr');
            if (dirtySet.has(addr)) row.classList.add("write-dirty");

            row.innerHTML = `
                <td>${addr}</td>
                <td>${r.name}</td>
                <td>${r.value ?? '-'}</td>
                <td>${r.unit}</td>
                <td>${r.raw ?? '-'}</td>
                <td>
                    ${r.rw === "RW" ? `
                        <input type="text"
                            id="w_${addr}"
                            value="${writeCache[addr] ?? ''}"
                            oninput="onEdit('${addr}', this.value)"
                            onkeydown="if(event.key==='Enter') writeReg('${addr}')">
                        <button onclick="writeReg('${addr}')">Write</button>
                    ` : ''}
                </td>
                <td>${r.rw}</td>
                <td>${stockholmTime ?? '-'}</td>
            `;

            tbody.appendChild(row);
        }

        // Restore focus AFTER table is fully built
        if (focusedAddr) {
            const input = document.getElementById("w_" + focusedAddr);
            if (input) {
                input.focus();
                input.setSelectionRange(cursorPos, cursorPos);
            }
        }

    } catch (e) {
        document.getElementById('status').innerText = "OFFLINE";
        document.getElementById('status').className = "fail";
        document.getElementById('heat_coeff').className = "fail";
        const table = document.getElementById("reg_table");
        table.classList.add("offline");
        resetWriteState();
        wasOffline = true;
    }
}

function onEdit(addr, value) {
    const input = document.getElementById("w_" + addr);
    const row = input.closest("tr");

    if (value === "" || value === null) {
        // cleared → not dirty
        delete writeCache[addr];
        dirtySet.delete(addr);
        row.classList.remove("write-dirty");
        input.placeholder = "live: " + row.children[2].innerText;
        return;
    }

    // has value → dirty
    writeCache[addr] = value;
    dirtySet.add(addr);
    row.classList.add("write-dirty");
}

async function writeReg(addr) {
    const input = document.getElementById("w_" + addr);
    const btn   = input.nextElementSibling;
    const row   = input.closest("tr");
    const value = input.value.trim();

    if (value === "" || isNaN(Number(value))) return;

    btn.disabled = true;

    try {
        const res = await fetch(
            `/write/${addr}?value=${encodeURIComponent(value)}`
        );

        if (!res.ok) throw new Error();

        delete writeCache[addr];
        dirtySet.delete(addr);

        row.classList.remove("write-dirty");
        row.classList.add("write-ok");
        setTimeout(() => row.classList.remove("write-ok"), 1500);

        input.value = "";
        loadData();

    } catch {
        row.classList.add("write-fail");
        setTimeout(() => row.classList.remove("write-fail"), 2000);
        alert("Write failed");
    } finally {
        btn.disabled = false;
    }
}

function resetWriteState() {
    // Remove focus if any input is active and blur
    if (document.activeElement && document.activeElement.tagName === "INPUT") {
        document.activeElement.blur();
    }

    // Clear JS state the pending writes
    for (const k in writeCache) delete writeCache[k];
    dirtySet.clear();

    // Clear DOM inputs explicitly
    document.querySelectorAll("input[id^='w_']").forEach(input => {
        input.value = "";
    });

    // Remove dirty class from all rows
    document.querySelectorAll("tr.write-dirty").forEach(row => {
        row.classList.remove("write-dirty");
    });
}

loadData();
setInterval(loadData, {{ POLLINGINTERVAL }});
</script>
</body>
</html>
"""

    return render_template_string(html, POLLINGINTERVAL=DASHBOARD_POLL * 1000, VERSION=VERSION)

@app.route("/")
def index():
    log.debug(f"flask - index()")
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
    serve(app, host='0.0.0.0', port=8080)

