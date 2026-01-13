import threading
import time

from pymodbus.client import ModbusSerialClient
from flask import Flask, jsonify, request

# -----------------i------------
# Modbus RTU configuration
# -----------------------------
SERIAL_PORT = "/dev/ttyACM0"
BAUDRATE = 19200
SLAVE_ID = 1

POLL_INTERVAL = 10        # seconds
POLL_START_ADDRESS = 200  # first register to poll
POLL_COUNT = 40            # number of registers to poll

client = ModbusSerialClient(
    framer="rtu",
    port=SERIAL_PORT,
    baudrate=BAUDRATE,
    bytesize=8,
    parity="N",
    stopbits=1,
    timeout=1
)

# -----------------------------
# Thread safety
# -----------------------------
modbus_lock = threading.Lock()
register_cache = {}   # { address: value }

# -----------------------------
# Background polling thread
# -----------------------------
def poll_modbus():
    while True:
        with modbus_lock:
            if not client.connect():
                print("Modbus connection failed")
            else:
                result = client.read_holding_registers(
                    address=POLL_START_ADDRESS,
                    count=POLL_COUNT,
                    #device_id=SLAVE_ID
                )

                if not result.isError():
                    for i, value in enumerate(result.registers):
                        if value > 32767:
                            signed_value = value - 65536
                        else:
                            signed_value = value

                        register_cache[POLL_START_ADDRESS + i] = signed_value
                else:
                    print("Polling error:", result)

        time.sleep(POLL_INTERVAL)

# -----------------------------
# Flask web server
# -----------------------------
app = Flask(__name__)

@app.route("/read/<int:address>", methods=["GET"])
def read_register(address):
    """
    Read from cached register value
    """
    value = register_cache.get(address)
    if value is None:
        return jsonify({"error": "Register not in cache"}), 404

    return jsonify({
        "address": address,
        "value": value,
        "source": "cache"
    })


@app.route("/write/<int:address>", methods=["POST"])
def write_register(address):
    """
    Write register and update cache
    """
    data = request.get_json(silent=True)
    if not data or "value" not in data:
        return jsonify({"error": "Missing 'value'"}), 400

    value = int(data["value"])

    with modbus_lock:
        if not client.connect():
            return jsonify({"error": "Modbus connection failed"}), 500

        result = client.write_register(
            address=address,
            value=value,
            unit=SLAVE_ID
        )

        if result.isError():
            return jsonify({"error": str(result)}), 500

        # Update cache immediately
        register_cache[address] = value

    return jsonify({
        "address": address,
        "written_value": value,
        "status": "ok"
    })


@app.route("/cache", methods=["GET"])
def get_cache():
    """
    View all cached registers
    """
    return jsonify(register_cache)


@app.route("/")
def index():
    return """
    <h2>Modbus RTU Web Interface (Thread-Safe)</h2>
    <ul>
      <li>GET /read/&lt;register&gt;</li>
      <li>POST /write/&lt;register&gt;  { "value": number }</li>
      <li>GET /cache</li>
    </ul>
    """

# -----------------------------
# Main
# -----------------------------
if __name__ == "__main__":
    polling_thread = threading.Thread(target=poll_modbus, daemon=True)
    polling_thread.start()

    app.run(host="0.0.0.0", port=8080)

