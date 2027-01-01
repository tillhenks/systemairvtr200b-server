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

from registers import ADDRESS, GROUPS, REGISTER_MAP, WRITE_LIMITS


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
# Registers are sent as 0 to 65535, but mean -32768 to 32767
# =========================================================
def decode(raw):
    return struct.unpack('>h', struct.pack('>H', raw))[0]

def encode(value):
    return struct.unpack('>H', struct.pack('>h', value))[0]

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
        raw = encode(job.value)

        res = ask(client, client.write_register, 6, 1, address=job.address, value=raw)
        if res.isError():
            raise RuntimeError(f"write failed: {res}")

        res = ask(client, client.read_holding_registers, 3, 1, address=job.address, count=1)
        if res.isError():
            raise RuntimeError(f"read back failed: {res}")

        read_back = decode(res.registers[0])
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
    for addr in sorted(a for a in REGISTER_MAP if a not in skip):
        end = addr + 1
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
        for addr, raw in enumerate(res.registers, start):
            if addr in REGISTER_MAP:   # Not an unused register in a gap
                cache[addr] = decode(raw)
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
            done = [a for a, m in REGISTER_MAP.items() if m["once"] and a in cache]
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
                    coeff = heating_coefficient(*(cache.get(ADDRESS[air]) for air in ("supply_air", "extract_air", "outdoor_air")))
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
    # The page may only use files from this server and talk to it. Code inside the page itself is not run
    response.headers["Content-Security-Policy"] = (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src data:; "
        "connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
    response.headers["Referrer-Policy"] = "same-origin"
    return response

@app.route("/registers", methods=["GET"])
def all_registers():
    output = {}
    with cache_lock:
        for addr, meta in REGISTER_MAP.items():
            raw = cache.get(addr)
            output[addr] = {
                "name": meta["name"],
                "raw": raw,
                "value": raw / meta["scale"] if raw is not None else None,
                "unit": meta["unit"],
                "rw": meta["R/W"],
                "timestamp": timestamps.get(addr),
                "scale": meta["scale"]
            }
            allowed = WRITE_LIMITS.get(addr)
            if allowed is not None:
                output[addr].update({"min": allowed[0], "max": allowed[-1], "step": allowed.step})   # Raw values
            log.debug(f"addr: {addr}, raw: {raw}")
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

# The reason why a write failed, sent to the client as {"error": "..."}
class WriteFailed(Exception):
    def __init__(self, status, reason):
        super().__init__(reason)
        self.status = status

@app.errorhandler(WriteFailed)
def write_failed(e):
    return jsonify({"error": str(e)}), e.status

# The value that the client sent, None when it is missing
def sent_value():
    if request.method == "GET":
        return request.args.get("value")
    # Only accepts application/json, which other web sites can't send (CSRF)
    try:
        data = request.get_json(silent=True)
    except RecursionError:   # Thousands of brackets inside each other
        return None
    return data.get("value") if isinstance(data, dict) else None

# Gives the raw value to write, or fails when the request isn't allowed
def check_write(address):
    if from_other_site():
        raise WriteFailed(403, "Writes from other web sites are not allowed")
    if API_TOKEN and not token_ok(request.headers.get("X-API-Token", "")):
        raise WriteFailed(401, "Missing or wrong API token")
    if address not in REGISTER_MAP:
        raise WriteFailed(404, "Unknown register")
    value = sent_value()
    if value is None:
        raise WriteFailed(400, "Missing value")
    allowed = WRITE_LIMITS.get(address)
    if allowed is None:
        raise WriteFailed(406, "Register is not writeable")
    try:
        if request.method == "POST" and type(value) is not int:
            raise ValueError
        value = int(value)
    except ValueError:
        raise WriteFailed(400, "Value must be a whole number (raw register value)")
    if not DO_WRITE:
        raise WriteFailed(403, "Writing is disabled (DO_WRITE)")
    if value not in allowed:
        step = f" in steps of {allowed.step}" if allowed.step != 1 else ""
        raise WriteFailed(400, f"Value must be between {allowed[0]} and {allowed[-1]}{step}")
    return value

def queue_write(job):
    try:
        write_queue.put_nowait(job)
    except queue.Full:
        raise WriteFailed(503, "Too many pending writes")
    write_pending.set()

# Queue a write and wait until the unit has confirmed it
def write_and_wait(job):
    if not write_slots.acquire(blocking=False):
        raise WriteFailed(503, "Too many pending writes")
    try:
        queue_write(job)
        if not job.done.wait(WRITE_TIMEOUT):
            if job.take():
                raise WriteFailed(504, "Modbus device not available, nothing was written")
            raise WriteFailed(504, "Write started but not confirmed yet")
    finally:
        write_slots.release()
    if job.error:
        raise WriteFailed(502, job.error)

# GET answers at once, like it always has. POST waits for the result
@app.route("/write/<int:address>", methods=["GET", "POST"])
def write_register(address):
    job = WriteJob(address, check_write(address))
    if request.method == "GET":
        queue_write(job)
        return jsonify({"status": "queued", "address": address, "requested_value": request.args["value"]})
    write_and_wait(job)
    return jsonify({"status": "written", "address": address, "value": job.value})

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
    return render_template("dashboard.html", VERSION=VERSION, config={
        "POLL_MS":   DASHBOARD_POLL * 1000,
        "STALE_S":   STALE_AFTER,
        "A":         ADDRESS,
        "GROUPS":    [[title, list(group)] for title, group in GROUPS.items()],
        "INFO":      {a: [m["title"], m["manual"], m["info"]] for a, m in REGISTER_MAP.items()},
        "READ_ONCE": [a for a, m in REGISTER_MAP.items() if m["once"]]
    })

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

