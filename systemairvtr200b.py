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

VERSION="0.0.25"

import threading
import time
import queue
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
import os
import struct

from flask import Flask, jsonify, request
from pymodbus.client import ModbusSerialClient
from pymodbus.server import StartSerialServer
from pymodbus.datastore import ModbusSlaveContext, ModbusServerContext
from pymodbus.device import ModbusDeviceIdentification

# =========================================================
# CONFIG
# =========================================================
MODE = os.environ.get("MODE", "HW")  # HW = real RS485, SIM = simulator
SERIAL_PORT = os.environ.get("SERIAL_PORT", "/dev/ttyACM0")
BAUDRATE = int(os.environ.get("BAUDRATE", 19200))
SLAVE_ID = 1
POLL_INTERVAL = 10
DEBUG = True

REGISTER_MAP = {
    100: { "name": "Fan mode,0=off,1=low,2=nom,3=hgh,4=aut", "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "val"  , "count": 1, "R/W": "RW", },
    101: { "name": "Supply fan speed at low speed "        , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "%"    , "count": 1, "R/W": "RW", },
    102: { "name": "Extract fan speed at low speed"        , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "%"    , "count": 1, "R/W": "RW", },
    103: { "name": "Supply fan speed at norm speed"        , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "%"    , "count": 1, "R/W": "RW", },
    104: { "name": "Extract fan speed at norm speed"       , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "%"    , "count": 1, "R/W": "RW", },
    105: { "name": "Supply fan speed at high speed"        , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "%"    , "count": 1, "R/W": "RW", },
    106: { "name": "Extract fan speed at high speed"       , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "%"    , "count": 1, "R/W": "RW", },
    110: { "name": "Supply  fan RPM"                       , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "rpm"  , "count": 1, "R/W": "R" , },
    111: { "name": "Extract fan RPM"                       , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "rpm"  , "count": 1, "R/W": "R" , },
    135: { "name": "Suply fan system curve (1-20)"         , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
    136: { "name": "Extractp fan system curve (1-10)"      , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
    137: { "name": "FAN_CONTROL_TYPE, 0=airflow, 1=speed"  , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
    200: { "name": "Heater type,0=No,1=Wtr,2=El,3=Oth"     , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
    201: { "name": "Cooler type,0=No,1=Wtr"                , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "RW", },
    206: { "name": "Set temp, 0=Summer"                    , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "°C"   , "count": 1, "R/W": "RW", },
    207: { "name": "Set temp point"                        , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "°C"   , "count": 1, "R/W": "R" , },
    213: { "name": "Supply air temperature (SS)"           , "type": "holding", "datatype": "int16", "scale": 10.0, "unit": "°C"   , "count": 1, "R/W": "R" , },
    214: { "name": "Extract air temperature (ETS)"         , "type": "holding", "datatype": "int16", "scale": 10.0, "unit": "°C"   , "count": 1, "R/W": "R" , },
    215: { "name": "Exhaust air/Preheater temperature"     , "type": "holding", "datatype": "int16", "scale": 10.0, "unit": "°C"   , "count": 1, "R/W": "R" , },
    216: { "name": "Overheating/Frost temperature"         , "type": "holding", "datatype": "int16", "scale": 10.0, "unit": "°C"   , "count": 1, "R/W": "R" , },
    217: { "name": "Outdoor air temperature (OS)"          , "type": "holding", "datatype": "int16", "scale": 10.0, "unit": "°C"   , "count": 1, "R/W": "R" , },
    218: { "name": "HC_TEMP_STATE, 0=no err, 1=snsr fault" , "type": "holding", "datatype": "int16", "scale": 1.0 , "unit": "-"    , "count": 1, "R/W": "R" , },
    #3:  { "name": "FlowRate", "type": "holding", "datatype": "float32", "scale": 1.0, "unit": "m³/h", "count": 2, "byteorder": "big", },
    #10: { "name": "Setpoint", "type": "holding", "datatype": "float32", "scale": 1.0, "unit": "°C", "count": 2, "byteorder": "big", },
}

cache = {}
timestamps = {}
write_queue = queue.Queue()
heat_c = 0.0

# =========================================================
# Modbus Setup
# =========================================================
if MODE == "SIM":
    # Setup in-memory Modbus simulator
    store = ModbusSlaveContext(
        hr={i: 0 for i in range(100)},
        di={i: 0 for i in range(100)},
        co={i: 0 for i in range(100)},
        ir={i: 0 for i in range(100)},
    )
    context = ModbusServerContext(slaves=store, single=True)

    identity = ModbusDeviceIdentification()
    identity.VendorName = "SimCorp"
    identity.ProductCode = "SIM"
    identity.ProductName = "Modbus Simulator"
    identity.ModelName = "RTU Slave"
    identity.MajorMinorRevision = "1.0"

    def run_simulator():
        print("Starting Modbus simulator on virtual port", SERIAL_PORT)
        StartSerialServer(
            context,
            identity=identity,
            port=SERIAL_PORT,
            baudrate=BAUDRATE,
            stopbits=1,
            parity="N",
            bytesize=8,
            timeout=1
        )

    sim_thread = threading.Thread(target=run_simulator, daemon=True)
    sim_thread.start()
    time.sleep(1)  # wait simulator ready

# Real RS485 client
client = ModbusSerialClient(
    framer="rtu",
    port=SERIAL_PORT,
    baudrate=BAUDRATE,
    bytesize=8,
    parity="N",
    stopbits=1,
    timeout=1
)

modbus_lock = threading.Lock()

# =========================================================
# Transform from raw registers to signed or not signed etc
# =========================================================
def decode_registers(registers, datatype, byteorder="big"):
    if datatype == "int16":
        value = registers
        bytes_val = struct.pack('>H', value)
        signed = struct.unpack('>h', bytes_val)[0]

        return signed

#    if datatype == "uint32":
#        if byteorder == "big":
#            raw = (registers[0] << 16) | registers[1]
#        else:
#            raw = (registers[1] << 16) | registers[0]
#        return raw
#
#    if datatype == "float32":
#        if byteorder == "big":
#            packed = struct.pack(">HH", registers[0], registers[1])
#            return struct.unpack(">f", packed)[0]
#        else:
#            packed = struct.pack("<HH", registers[0], registers[1])
#            return struct.unpack("<f", packed)[0]

    raise ValueError(f"Unknown datatype: {datatype}")

# =========================================================
# Transform from signed etc to raw register form to be
# written
# =========================================================
def encode_value(value, datatype, byteorder="big"):
    if datatype == "int16":
        return [int(value)]

    if datatype == "uint32":
        v = int(value)
        if byteorder == "big":
            return [(v >> 16) & 0xFFFF, v & 0xFFFF]
        else:
            return [v & 0xFFFF, (v >> 16) & 0xFFFF]

    if datatype == "float32":
        if byteorder == "big":
            packed = struct.pack(">f", float(value))
            return list(struct.unpack(">HH", packed))
        else:
            packed = struct.pack("<f", float(value))
            return list(struct.unpack("<HH", packed))

    raise ValueError("Unsupported datatype")

# =========================================================
# Modbus Worker
# =========================================================
def modbus_worker():
    while True:
        try:
            with modbus_lock:
                if not client.connect():
                    print("Modbus connect failed")
                    time.sleep(2)
                    continue

                # Process queued writes
                while not write_queue.empty():
                    job = write_queue.get()
                    
                    addr = job["address"]
                    confirm = job["confirm"]
                    value = job["value"]
                    #values = encode_value(job["value"],
                    #                      meta["datatype"],
                    #                      meta.get("byteorder", "big"))
                    if DEBUG: print(f"Writing reg: {addr}, with value: {value}")

                    result = client.write_register(address=addr, value=value) #, device_id=SLAVE_ID)
                    #result = Error()
                    if not result.isError() and confirm:
                        readback = client.read_holding_registers(address=addr, count=1) #, device_id=SLAVE_ID)
                        if not readback.isError():
                            read_back_raw = readback.registers[0]
                            if DEBUG: print(f"Read back value is: {read_back_raw}")
                            if read_back_raw != value:
                                print(f"Read back value after write is wrong: {read_back_raw}, it should have been: {value}!")
                            timestamps[addr] = datetime.now(timezone.utc)
                            cache[addr] = decode_registers(read_back_raw, "int16")
                    write_queue.task_done()

                # Poll all configured registers
                for addr, meta in REGISTER_MAP.items():
                    if meta["type"] != "holding":
                        continue

                    count = meta.get("count", 1)
                    res = client.read_holding_registers(address=addr, count=count) #, device_id=SLAVE_ID)
                    if not res.isError():
                        reg_count = 0
                        for reg in res.registers:
                            reg_value = decode_registers(reg,
                                                         meta["datatype"],
                                                         meta.get("byteorder", "big"))
                            if DEBUG: print(f"Read reg: {reg} with value: {reg_value} and added to cache")
                            cache[addr + reg_count] = reg_value
                            timestamps[addr + reg_count] = datetime.now(timezone.utc)
                            reg_count += 1

                # Compute the heating coefficient u=(t_after - t_out)/(t_indoor - t_out)
                global heat_c
                heat_c = round((cache[213] - cache[217]) / (cache[214] - cache[217]) * 100, 1)
                if DEBUG: print(f"Actual heating coefficient: {heat_c}")

            time.sleep(POLL_INTERVAL)
        except Exception as e:
            print("Modbus worker exception:", e)
            time.sleep(2)

# =========================================================
# Flask API
# =========================================================
app = Flask(__name__)

@app.route("/registers", methods=["GET"])
def all_registers():
    output = {}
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
    if address not in REGISTER_MAP:
        return jsonify({"error": "Unknown register"}), 404

    if DEBUG: print(f"Will read register: {address}")

    raw = cache.get(address)
    meta = REGISTER_MAP[address]
    return jsonify({
        "address": address,
        "name": meta["name"],
        "raw": raw,
        "value": raw * meta["scale"] if raw is not None else None,
        "unit": meta["unit"],
        "rw": meta["R/W"],
        "timestamp": timestamps.get(address)
    })

@app.route("/write/<int:address>", methods=["GET"])
def write_register(address):
    if address not in REGISTER_MAP:
        return jsonify({"error": "Unknown register"}), 404

    value = request.args.get("value")
    if value is None:
        return jsonify({"error": "Missing value"}), 400
    val_int = int(value)

    if DEBUG: print(f"Write parsed addr: {address}, value: {value}")

    #data = request.get_json(silent=True)
    #if not data or "value" not in data:
    #    return jsonify({"error": "Missing value"}), 400

    meta = REGISTER_MAP[address]
    if meta.get("R/W", "R") != "RW":
        return jsonify({"error", "Register is not writeable"}), 406

    scaled_value = val_int
    # No scaling as it seems that Python's floats are unpredictable at this...
    #scaled_value = int(float(data["value"]) * meta["scale"])
    write_queue.put({"address": address, "value": scaled_value, "confirm": True})

    return jsonify({"status": "queued", "address": address, "requested_value": value})

@app.route("/health", methods=["GET"])
def health():
    return jsonify({"queue_depth": write_queue.qsize(), "cached_registers": len(cache), "mode": MODE})

@app.route("/heat_coeff")
def get_heat_coeff():
    if DEBUG: print(f"Get heating coefficient: {heat_c}")
    return jsonify({"heat_coeff_in_p": heat_c})

@app.route("/dashboard")
def dashboard():
    return """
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
            padding: 8px;
            text-align: center;
        }
        th {
            background: #222;
        }
        tr:nth-child(even) {
            background: #1a1a1a;
        }
        .ok {
            color: #4CAF50;
        }
    </style>
</head>
<body>
    <h2>Modbus Live Dashboard</h2>
    <p>Status: <span id="status">loading…</span></p>
    <p>Heating coefficient: <span id="heat_coeff">loading…</span></p>

    <table>
        <thead>
            <tr>
                <th>Address</th>
                <th>Name</th>
                <th>Value</th>
                <th>Unit</th>
                <th>Raw</th>
                <th>R/W</th>
                <th>Timestamp</th>
            </tr>
        </thead>
        <tbody id="table"></tbody>
    </table>

<script>
async function loadData() {
    try {
        const res = await fetch('/registers');
        const data = await res.json();

        fetch("/heat_coeff")
            .then(response => response.json())
            .then(coeff_data => {
                document.getElementById("heat_coeff").innerText = coeff_data.heat_coeff_in_p;
        });

        document.getElementById('status').innerHTML = "ONLINE";
        document.getElementById('status').className = "ok";

        const tbody = document.getElementById('table');
        tbody.innerHTML = '';

        for (const addr in data) {
            const r = data[addr];

            const date = new Date(r.timestamp);
            const stockholmTime = new Intl.DateTimeFormat("sv-SE", {
                    timeZone: "Europe/Stockholm", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit"
                }).format(date);

            const row = document.createElement('tr');
            row.innerHTML = `
                <td>${addr}</td>
                <td>${r.name}</td>
                <td>${r.value ?? '-'}</td>
                <td>${r.unit}</td>
                <td>${r.raw ?? '-'}</td>
                <td>${r.rw}</td>
                <td>${stockholmTime ?? '-'}</td>
            `;
            tbody.appendChild(row);
        }
    } catch (e) {
        document.getElementById('status').innerHTML = "OFFLINE";
    }
}

loadData();
setInterval(loadData, 5000);
</script>
</body>
</html>
"""

@app.route("/")
def index():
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
    t = threading.Thread(target=modbus_worker, daemon=True)
    t.start()
    app.run(host="0.0.0.0", port=8080)

