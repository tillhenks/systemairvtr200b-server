#!/usr/bin/env python3
"""Read all registers, also those the server doesn't use, to see which ones the unit has.

Only reads, never writes. Needs nothing but Python and registers.py. The server must be stopped
while this runs, because only one program can talk on the RS485 line at a time.

    python3 tools/read_registers.py [serial port]

Addresses are the ones used in the server, one lower than in the manual (D24810).
"""
import fcntl
import glob
import os
import pathlib
import select
import struct
import sys
import termios
import time
import tty

sys.dont_write_bytecode = True   # Leaves no files behind, also when run with sudo
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import registers

DEVICE_ID = 1
TIMEOUT   = 1.0   # Seconds to wait for an answer
TRIES     = 3

# Not read by the server. Address: (what, scale, unit)
OTHERS = {
    "Fans, not used by the server": {
        108: ("Supply fan control signal, 0 to 10 V", 10, "V"),
        109: ("Extract fan control signal, 0 to 10 V", 10, "V"),
        113: ("Turning the fans off from the panel: 0 not allowed, 1 allowed", 1, ""),
    },
    "Heating and cooling, not used by the server": {
        201: ("Cooler: 0 none, 1 water", 1, ""),
        203: ("Cooler output", 1, "%"),
        208: ("Temperature level 1, not supported from software 5.01.00", 10, "°C"),
        209: ("Temperature level 2, not supported from software 5.01.00", 10, "°C"),
        210: ("Temperature level 3, not supported from software 5.01.00", 10, "°C"),
        211: ("Temperature level 4, not supported from software 5.01.00", 10, "°C"),
        212: ("Temperature level 5, not supported from software 5.01.00", 10, "°C"),
        215: ("Exhaust air or preheater sensor", 10, "°C"),
        # The manual gives no scale for 220, but tenths fits the value on the real unit
        220: ("Set point for heating during Home/Leave", 10, "°C"),
    },
    "Boost and inputs, not used by the server": {
        700: ("Inputs, as bits", 1, ""),
        701: ("Boost time", 1, "min"),
        702: ("Boost fan speed: 0 off, 1 low, 2 normal, 3 high", 1, ""),
        709: ("Active functions, as bits", 1, ""),
        715: ("Boost time left", 1, "s"),
    },
    "Boot software, not used by the server": {
        504: ("Version, first number", 1, ""),
        505: ("Version, middle number", 1, ""),
        506: ("Version, last number", 1, ""),
    },
    "Humidity and automatic mode, not used by the server": {
        654: ("Humidity sensor: 0 not used, 1 used", 1, ""),
        850: ("CO2 set point, 0 = off", 1, "ppm"),
        853: ("Humidity set point in summer, 0 = off", 1, "%"),
        862: ("Humidity set point in winter", 1, "%"),
        856: ("Demand control: 0 starting, 1-2 waiting, 3 auto, 4 normal", 1, ""),
        861: ("Automatic mode: 0 not available, 1 available", 1, ""),
        863: ("Season: 0 summer, 1 winter", 1, ""),
    },
    "Wireless sensor 1, not used by the server": {
        900: ("Type: 0 none, 1 CO2, 2 humidity, 3 inputs, 4 panel", 1, ""),
        901: ("Value: CO2 or humidity, depending on the type", 1, ""),
        902: ("0 unbound, 1 OK, faults: 2 battery, 3 contact, 4 net, 5 sensor", 1, ""),
    },
    "Moisture transfer, not used by the server": {
        1101: ("P-band", 1, ""),
        1102: ("I-time", 1, ""),
    },
}
BITS = {218, 700, 709, 750, 800, 802}   # Every bit has its own meaning

# What the server reads, and then the others
GROUPS = {title: {a: (r["name"].strip(), r["scale"], "" if r["unit"] in ("-", "val") else r["unit"]) for a, r in group.items()}
          for title, group in registers.GROUPS.items()} | OTHERS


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
                    extra = f"  (raw {raw})" if scale != 1 else f"  (bits {raw & 0xFFFF:b})" if address in BITS else ""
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
