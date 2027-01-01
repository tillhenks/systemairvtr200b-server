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
#                                                                 #
# Written by                                                      #
#     Henrik Tillman                                              #
#                                                                 #
# Initial version created: 2026-01-12                             #
###################################################################

VERSION="0.0.27"

from datetime import datetime, timezone, timedelta
from logging.handlers import RotatingFileHandler
from zoneinfo import ZoneInfo
import logging
import os
import queue
import struct
import threading
import time

from flask import Flask, jsonify, request, render_template_string
from pymodbus.client import ModbusSerialClient
from waitress import serve

# Below is for Simulator
#from pymodbus.datastore import (ModbusDeviceContext,
#                                ModbusServerContext,
#                                ModbusSequentialDataBlock)
#from pymodbus.server import ServerIdentity
#from pymodbus.datastore import ModbusSlaveContext, ModbusServerContext # Older version using word slave in API
#from pymodbus.server import StartSerialServer


# =========================================================
# CONFIG
# =========================================================
DO_WRITE    = os.environ.get("DO_WRITE", "yes").strip().casefold() == "yes"
DO_READ     = os.environ.get("DO_READ", "yes").strip().casefold() == "yes"
DEBUG       = os.environ.get("DEBUG", "yes").strip().casefold() == "yes"
DEBUG_FLASK = os.environ.get("DEBUG_FLASK", "no").strip().casefold() == "yes"
MODE        = os.environ.get("MODE", "HW").strip().casefold()  # HW = real RS485, SIM = simulator
SERIAL_PORT = os.environ.get("SERIAL_PORT", "/dev/ttyACM0").strip()
BAUDRATE    = int(os.environ.get("BAUDRATE", 19200))
OS_ENV      = os.environ.get("OS_ENV", "docker").strip().casefold()
DEVICE_ID      = 1
POLL_INTERVAL  = 30
DASHBOARD_POLL = 60
LOG_HANDLER    = RotatingFileHandler = RotatingFileHandler("/app/logs/app.log"
                                                          if OS_ENV == "docker"
                                                          else "/home/dietpi/gits/systemair-modbus-rs485-usb/logs/app.log",
                                                          maxBytes=5*1024*1024,
                                                          backupCount=3)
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

cache       = {}
timestamps  = {}
write_queue = queue.Queue()
heat_c      = 0.0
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

#if MODE == "sim":
#    # Setup in-memory Modbus simulator
#    store = ModbusDeviceContext(
#        hr={ModbusSequentialDataBlock(0, [0]*100)},
#        di={ModbusSequentialDataBlock(0, [0]*100)},
#        co={ModbusSequentialDataBlock(0, [0]*100)},
#        ir={ModbusSequentialDataBlock(0, [0]*100)},
#    )
#    context = ModbusServerContext(devices={0x01: store}, single=True)
#
#    identity = ServerIdentity(
#        vendor_name="SimCorp",
#        product_code="SIM",
#        vendor_url="https://example.com",
#        product_name="Modbus Simulator",
#        model_name="RTU-Device",
#        revision="1.0",
#    )
#
#    def run_simulator():
#        print("Starting Modbus simulator on virtual port", SERIAL_PORT)
#        StartSerialServer(
#            context,
#            identity=identity,
#            port=SERIAL_PORT,
#            baudrate=BAUDRATE,
#            stopbits=1,
#            parity="N",
#            bytesize=8,
#            timeout=1
#        )
#
#    sim_thread = threading.Thread(target=run_simulator, daemon=True)
#    sim_thread.start()
#    time.sleep(1)  # wait simulator ready


# =========================================================
# Transform from raw registers to signed or not signed etc
# =========================================================
def decode_reg_vals(reg_vals, datatype, byteorder="big"):
    if DEBUG: print(f"decode_reg_vals()")
    if datatype == "int16":
        value = reg_vals
        bytes_val = struct.pack('>H', value)
        signed = struct.unpack('>h', bytes_val)[0]

        return signed

#    if datatype == "uint32":
#        if byteorder == "big":
#            raw = (reg_vals[0] << 16) | reg_vals[1]
#        else:
#            raw = (reg_vals[1] << 16) | reg_vals[0]
#        return raw
#
#    if datatype == "float32":
#        if byteorder == "big":
#            packed = struct.pack(">HH", reg_vals[0], reg_vals[1])
#            return struct.unpack(">f", packed)[0]
#        else:
#            packed = struct.pack("<HH", reg_vals[0], reg_vals[1])
#            return struct.unpack("<f", packed)[0]

    raise ValueError(f"Unknown datatype: {datatype}")

# =========================================================
# Transform from signed etc to raw register form to be
# written
# =========================================================
def encode_value(value, datatype, byteorder="big"):
    if DEBUG: print(f"encode_value()")
    if datatype == "int16":
        return [int(value)]

    #if datatype == "uint32":
    #    v = int(value)
    #    if byteorder == "big":
    #        return [(v >> 16) & 0xFFFF, v & 0xFFFF]
    #    else:
    #        return [v & 0xFFFF, (v >> 16) & 0xFFFF]

    #if datatype == "float32":
    #    if byteorder == "big":
    #        packed = struct.pack(">f", float(value))
    #        return list(struct.unpack(">HH", packed))
    #    else:
    #        packed = struct.pack("<f", float(value))
    #        return list(struct.unpack("<HH", packed))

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
# Modbus Worker
# =========================================================
def modbus_worker():
    if DEBUG: print(f"modbus_worker()")

    while True:
        try:
            with ModbusSerialClient(**RS485_cfg) as client:
                with modbus_lock:
                    if not client.is_socket_open():
                        retry_s = 5

                        print(f"Modbus device is not connected, retrying in {retry_s} s")
                        logging.warning("Modbus device is not connected, retrying in {retry_s} s")

                        time.sleep(retry_s)
                        continue

                    ####################
                    # The writing part #
                    ####################

                    # Process queued writes
                    while not write_queue.empty():
                        job = write_queue.get()

                        addr    = job["address"]
                        confirm = job["confirm"]
                        value   = job["value"]
                        #values = encode_value(job["value"],
                        #                      meta["datatype"],
                        #                      meta.get("byteorder", "big"))

                        if DEBUG: print(f"Writing reg: {addr}, with value: {value}, actually write to HW: {DO_WRITE}")

                        if DO_WRITE:
                            res = client.write_register(address=addr, value=value, device_id=DEVICE_ID)
                            if res is None:
                                print(f"Error when writing register to HW: No response (timeout / transport error)")
                            if res.isError():
                                print(f"Error when writing register to HW: {res}")
                            else:
                                if confirm:
                                    res_back = client.read_holding_registers(address=addr, count=1, device_id=DEVICE_ID)
                                    if res_back is None:
                                        print(f"Error when reading back register from HW: No response (timeout / transport error)")
                                    if res_back.isError():
                                        print(f"Error when reading back register from HW: {res_back}")
                                    else:
                                        with cache_lock:
                                            read_back_raw = res_back.registers[0]
                                            if DEBUG: print(f"Read back value is: {read_back_raw}")

                                            if read_back_raw != value:
                                                print(f"Read back value after write is wrong: {read_back_raw}, it should have been: {value}!")
                                            timestamps[addr] = datetime.now(timezone.utc)
                                            cache[addr] = decode_reg_vals(read_back_raw, "int16")
                        write_queue.task_done()

                    ####################
                    # The reading part #
                    ####################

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
                            if DEBUG: print(f"Batch reading from {start_addr}, total registers: {total_count}")

                            res = client.read_holding_registers(address=start_addr, count=total_count, device_id=DEVICE_ID)

                            if res is None:
                                print(f"Error when reading register(s) from HW: No response (timeout / transport error), starting at: {start_addr}, count: {total_count}")
                            if res.isError():
                                print(f"Error when reading register from HW: {res}, starting at: {start_addr}, count: {total_count}")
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

                    # Compute the heating coefficient
                    if DO_READ:
                        global heat_c
                        coeff = heating_coefficient(cache.get(213), cache.get(214), cache.get(217))
                        if coeff is not None:
                            heat_c = coeff
                        if DEBUG: print(f"Actual heating coefficient: {heat_c}")

            if DEBUG: print(f"Sleeping for {POLL_INTERVAL} s ...")
            time.sleep(POLL_INTERVAL)
            if DEBUG: print(f"... Slept")
        except Exception as e:
            print("Modbus worker exception:", e)
            time.sleep(10)

# =========================================================
# Flask API
    print("")
# =========================================================
app = Flask(__name__)

@app.route("/registers", methods=["GET"])
def all_registers():
    if DEBUG: print(f"flask - all_registers()")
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
                if DEBUG: print(f"reg_addr: {reg_addr}, raw: {raw}")
    if DEBUG: print(f"heat_coeff: {heat_c}")
    return jsonify(output)

@app.route("/read/<int:address>", methods=["GET"])
def read_register(address):
    if DEBUG: print(f"flask - read_register()")

    if address not in REGISTER_MAP:
        return jsonify({"error": "Unknown register"}), 404

    if DEBUG: print(f"Fetching cached value for register: {address}")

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

@app.route("/write/<int:address>", methods=["GET"])
def write_register(address):
    if DEBUG: print(f"flask - write_register()")
    if address not in REGISTER_MAP:
        return jsonify({"error": "Unknown register"}), 404

    value = request.args.get("value")
    if value is None:
        return jsonify({"error": "Missing value"}), 400

    meta = REGISTER_MAP[address]
    if meta.get("R/W", "R") != "RW":
        if DEBUG: print(f"Cant't write to register: {address} as it is read only!")
        return jsonify({"error": "Register is not writeable"}), 406

    try:
        val_int = int(value)
    except ValueError:
        return jsonify({"error": "Value must be a whole number (raw register value)"}), 400
    if DEBUG: print(f"Adding write queue element for register: {address} with value: {value} (as int:{val_int})")

    # If POST was used
    #data = request.get_json(silent=True)
    #if not data or "value" not in data:
    #    return jsonify({"error": "Missing value"}), 400

    # No scaling as it seems that Python's floats are unpredictable at this...
    scaled_value = val_int
    #scaled_value = int(float(data["value"]) * meta["scale"])
    write_queue.put({"address": address, "value": scaled_value, "confirm": True})

    return jsonify({"status": "queued", "address": address, "requested_value": value})

@app.route("/health", methods=["GET"])
def health():
    if DEBUG: print(f"flask - health()")

    with cache_lock:
        cache_len = len(cache)
    return jsonify({"queue_depth": write_queue.qsize(), "cached_registers": cache_len, "mode": MODE})

@app.route("/heat_coeff")
def get_heat_coeff():
    if DEBUG: print(f"flask - get_heat_coeff(): {heat_c}")
    return jsonify({"heat_coeff_in_p": heat_c})

@app.route("/dashboard")
def dashboard():
    if DEBUG: print(f"flask - dashboard()")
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
const API_KEY = "__API_KEY__";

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
    if DEBUG: print(f"flask - index()")
    return '<meta http-equiv="refresh" content="0; url=/dashboard" />'

#@app.route("/")
#def index():
#    return """
#    <h2>All-in-One Modbus Web Service</h2>
#    <ul>
#      <li>GET /registers</li>
#      <li>GET /read/&lt;address&gt;</li>
#      <li>POST /write/&lt;address&gt;</li>
#      <li>GET /health</li>
#    </ul>
#    """

# =========================================================
# Main
# =========================================================
if __name__ == "__main__":
    print("")
    print(f"Systemair VTR 200 B - main(), DEBUG:{DEBUG}, DEBUG_FLASK:{DEBUG_FLASK}, DO_WRITE:{DO_WRITE}, DO_READ:{DO_READ}, MODE:{MODE}, OS_ENV:{OS_ENV}")
    print("")
    # Init the logger
    logging.basicConfig(level=logging.INFO, handlers=[LOG_HANDLER])

    # Start the work loop
    t = threading.Thread(target=modbus_worker, daemon=True)
    #t = threading.Thread(target=modbus_worker, args=(cfg_data,), daemon=True) # If with args
    t.start()
    # Start flask app through waitress instead of directly by flask
    serve(app, host='0.0.0.0', port=8080)

