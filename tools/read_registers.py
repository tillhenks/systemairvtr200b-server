#!/usr/bin/env python3
"""Read registers the server doesn't use yet, to see which ones the unit has.

Only reads, never writes. Needs nothing but Python. The server must be stopped
while this runs, because only one program can talk on the RS485 line at a time.

    python3 tools/read_registers.py [serial port]

Addresses are the ones used in the server, one lower than in the manual (D24810).
"""
import fcntl
import glob
import os
import select
import struct
import sys
import termios
import time
import tty

DEVICE_ID = 1
TIMEOUT   = 1.0   # Seconds to wait for an answer
TRIES     = 3

# Title, then address: (what, scale, unit)
GROUPS = {
    "Already read by the server, to compare with": {
        100: ("Fan mode: 0 off, 1 low, 2 normal, 3 high, 4 auto", 1, ""),
        101: ("Supply fan, SETTING for low", 1, ""),
        102: ("Extract fan, SETTING for low", 1, ""),
        103: ("Supply fan, SETTING for normal", 1, ""),
        104: ("Extract fan, SETTING for normal", 1, ""),
        105: ("Supply fan, SETTING for high", 1, ""),
        106: ("Extract fan, SETTING for high", 1, ""),
        110: ("Supply fan speed", 1, "rpm"),
        111: ("Extract fan speed", 1, "rpm"),
        137: ("Fan control: 0 air flow, 1 speed", 1, ""),
        206: ("Temperature level", 1, ""),
        207: ("Temperature set point, scale unclear", 1, ""),
        213: ("Supply air", 10, "°C"),
        214: ("Extract air", 10, "°C"),
        217: ("Outdoor air", 10, "°C"),
        218: ("Sensor faults, as bits", 1, ""),
        221: ("Temperature set point", 10, "°C"),
        380: ("Humidity", 1, "%"),
    },
    "Fans": {
        107: ("Flow unit: 0 l/s, 1 m3/h", 1, ""),
        108: ("Supply fan OUTPUT now", 1, "%"),
        109: ("Extract fan OUTPUT now", 1, "%"),
        113: ("Turning the fans off from the panel: 0 not allowed, 1 allowed", 1, ""),
    },
    "Heating and cooling": {
        201: ("Cooler: 0 none, 1 water", 1, ""),
        203: ("Cooler output", 1, "%"),
        215: ("Exhaust air or preheater sensor", 10, "°C"),
        216: ("Overheating or frost sensor", 10, "°C"),
        220: ("Set point during home/leave", 1, ""),
        228: ("Regulator P-band", 10, "°C"),
        229: ("Regulator I-time", 1, ""),
        750: ("Heater relays, as bits", 1, ""),
    },
    "Filter": {
        600: ("Months between filter changes", 1, "months"),
        601: ("Days since the last filter change", 1, "days"),
    },
    "Boost and inputs": {
        700: ("Inputs, as bits", 1, ""),
        701: ("Boost time", 1, "min"),
        702: ("Boost fan speed: 0 off, 1 low, 2 normal, 3 high", 1, ""),
        709: ("Active functions, as bits", 1, ""),
        715: ("Boost time left", 1, "s"),
    },
    "Week program and clock": {
        400: ("Week program: 0 off, 1 on", 1, ""),
        401: ("Fan speed when active", 1, ""),
        402: ("Fan speed when not active", 1, ""),
        552: ("Clock, hour", 1, ""),
        551: ("Clock, minute", 1, ""),
        555: ("Clock, year (0 = 2000)", 1, ""),
        554: ("Clock, month", 1, ""),
        553: ("Clock, day", 1, ""),
    },
    "Unit": {
        500: ("Model, 13 = VTR200B", 1, ""),
        501: ("Software version, first number", 1, ""),
        502: ("Software version, middle number", 1, ""),
        503: ("Software version, last number", 1, ""),
    },
    "Humidity and automatic mode": {
        382: ("Humidity sensor gives valid data", 1, ""),
        654: ("Humidity sensor: 0 not used, 1 used", 1, ""),
        850: ("CO2 set point, 0 = off", 1, "ppm"),
        853: ("Humidity set point in summer, 0 = off", 1, "%"),
        862: ("Humidity set point in winter, 0 = off", 1, "%"),
        856: ("Demand control: 0 starting, 1-2 waiting, 3 auto, 4 normal", 1, ""),
        861: ("Automatic mode: 0 not available, 1 available", 1, ""),
        863: ("Season: 0 summer, 1 winter", 1, ""),
    },
    "Wireless sensor 1": {
        900: ("Type: 0 none, 1 CO2, 2 humidity, 3 inputs, 4 panel", 1, ""),
        901: ("Value", 1, ""),
        902: ("Status: 0 not bound, 1 OK", 1, ""),
    },
    "Moisture transfer": {
        1100: ("Set point", 1, ""),
        1101: ("P-band", 1, ""),
        1102: ("I-time", 1, ""),
        1103: ("Output", 1, ""),
    },
}


class NoAnswer(Exception):
    pass


class Refused(Exception):
    pass


def crc(data):
    value = 0xFFFF
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = (value >> 1) ^ 0xA001 if value & 1 else value >> 1
    return struct.pack("<H", value)


def open_port(path):
    """19200 baud, 8 data bits, no parity, 1 stop bit."""
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    try:
        fcntl.ioctl(fd, termios.TIOCEXCL)   # Nobody else can open it meanwhile
        tty.setraw(fd)
        attr = termios.tcgetattr(fd)
        attr[2] &= ~(termios.PARENB | termios.CSTOPB | termios.CSIZE)
        attr[2] |= termios.CS8 | termios.CLOCAL | termios.CREAD
        attr[4] = attr[5] = termios.B19200
        termios.tcsetattr(fd, termios.TCSANOW, attr)
    except BaseException:
        os.close(fd)
        raise
    return fd


def read(fd, address, count=1):
    """Read holding registers (function 3), as signed numbers."""
    request = struct.pack(">BBHH", DEVICE_ID, 3, address, count)
    for attempt in range(TRIES):
        if attempt:
            time.sleep(0.5)
        termios.tcflush(fd, termios.TCIFLUSH)   # Drop late answers
        os.write(fd, request + crc(request))
        answer, size, end = b"", 5 + 2 * count, time.monotonic() + TIMEOUT
        while len(answer) < size:
            if not select.select([fd], [], [], max(0, end - time.monotonic()))[0]:
                break
            received = os.read(fd, 256)
            if not received:
                raise OSError("Serial port lost")
            answer += received
            if answer[:2] == bytes([DEVICE_ID, 0x83]) and len(answer) >= 5:
                size = 5
        answer = answer[:size]
        if len(answer) < 5 or crc(answer[:-2]) != answer[-2:]:
            continue
        if answer[:2] == bytes([DEVICE_ID, 0x83]):
            raise Refused(f"refused by the unit, code {answer[2]}")
        if answer[:3] == bytes([DEVICE_ID, 3, 2 * count]):
            return list(struct.unpack(f">{count}h", answer[3:-2]))
    raise NoAnswer("no answer")


def find_port():
    ports = glob.glob("/dev/serial/by-id/*")
    if len(ports) != 1:
        sys.exit(f"Found {len(ports)} serial adapters in /dev/serial/by-id/. Give the port as an argument.")
    return ports[0]


def server_is_running():
    """True when something listens on port 8080, whatever address it uses."""
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(table) as f:
                rows = [line.split() for line in f.readlines()[1:]]
        except OSError:
            continue
        if any(row[1].endswith(":1F90") and row[3] == "0A" for row in rows):
            return True
    return False


def main():
    if len(sys.argv) > 2 or sys.argv[1:] in (["-h"], ["--help"]):
        sys.exit(__doc__)
    if server_is_running():
        sys.exit("The server is still running. Stop it first:\n  sudo systemctl stop hktn.docker.systemvtr200b")
    path = sys.argv[1] if len(sys.argv) == 2 else find_port()
    try:
        fd = open_port(path)
    except (OSError, termios.error) as e:
        sys.exit(f"Can't open the serial port: {e.args[-1]}. Try with sudo.")

    try:
        try:
            read(fd, 100)
        except (NoAnswer, Refused) as e:
            sys.exit(f"Can't read from the unit: {e}")

        # The server relies on this to read faster
        try:
            together, apart = read(fd, 100, 39), read(fd, 135)
            print("Reading over unused registers:", "works" if together[35] == apart[0] else "gives WRONG values")
        except (NoAnswer, Refused) as e:
            print("Reading over unused registers:", e)

        silent = 0
        for title, registers in GROUPS.items():
            print(f"\n{title}")
            for address, (what, scale, unit) in registers.items():
                try:
                    raw, silent = read(fd, address)[0], 0
                    value = f"{raw / scale:g} {unit}".strip()
                    extra = f"  (raw {raw})" if scale != 1 else f"  (bits {raw & 0xFFFF:b})" if "as bits" in what else ""
                except (NoAnswer, Refused) as e:
                    silent = silent + 1 if isinstance(e, NoAnswer) else 0
                    value, extra = str(e), ""
                print(f"{address:>6}  {what:<62} {value}{extra}", flush=True)
                if silent == 3:
                    sys.exit("Lost contact with the unit, stopping.")
    except (OSError, termios.error):
        sys.exit("The serial port was lost. Is the adapter still connected?")
    finally:
        os.close(fd)
    print("\nDone. A 0 can also mean that the unit doesn't have or use that register.")


if __name__ == "__main__":
    main()
