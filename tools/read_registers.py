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
        print("* = not used by the server")
        for title, group in registers.ALL_GROUPS.items():
            print(f"\n{title}")
            for address, r in group.items():
                scale, unit = r["scale"], "" if r["unit"] in ("-", "val") else r["unit"]
                try:
                    raw, silent = read(fd, address)[0], 0
                    value = f"{raw / scale:g} {unit}".strip()
                    extra = f"  (raw {raw})" if scale != 1 else f"  (bits {raw & 0xFFFF:b})" if r["bits"] else ""
                except (NoAnswer, Refused) as e:
                    silent = silent + 1 if isinstance(e, NoAnswer) else 0
                    value, extra = str(e), ""
                print(f"{address:>6}{' ' if r['server'] else '*'} {r['name'].strip():<62} {value}{extra}", flush=True)
                if silent == 3:
                    sys.exit("Lost contact with the unit, stopping.")
    except (OSError, termios.error):
        sys.exit("The serial port was lost. Is the adapter still connected?")
    finally:
        os.close(fd)
    print("\nDone. A 0 can also mean that the unit doesn't have or use that register.")


if __name__ == "__main__":
    main()
