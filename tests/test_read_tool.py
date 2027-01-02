import importlib.util
import os
import pathlib
import pty
import re
import struct
import threading
import tty

import pytest

path = pathlib.Path(__file__).resolve().parent.parent / "tools" / "read_registers.py"
spec = importlib.util.spec_from_file_location("read_registers", path)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


@pytest.fixture
def unit(monkeypatch):
    """A unit on a pseudo terminal. Registers hold their own address, those above 1000 don't exist."""
    master, slave = pty.openpty()
    tty.setraw(master)
    requests = []

    def run():
        while True:
            try:
                request = os.read(master, 8)
            except OSError:
                return
            requests.append(request)
            _, function, address, count = struct.unpack(">BBHH", request[:6])
            if address > 1000:
                answer = bytes([1, function | 0x80, 2])
            else:
                values = [-20 if a == 217 else a for a in range(address, address + count)]
                answer = bytes([1, function, 2 * count]) + struct.pack(f">{count}h", *values)
            os.write(master, answer + tool.crc(answer))

    threading.Thread(target=run, daemon=True).start()
    monkeypatch.setattr(tool, "server_is_running", lambda: False)
    monkeypatch.setattr(tool.sys, "argv", ["read_registers.py", os.ttyname(slave)])
    yield requests
    os.close(slave)


def test_crc():
    assert tool.crc(bytes([1, 3, 0, 0, 0, 10])) == bytes([0xC5, 0xCD])


def test_shows_values_and_only_ever_reads(unit, capsys):
    tool.main()
    out = capsys.readouterr().out
    assert "Reading over unused registers: works" in out
    assert "-2 °C  (raw -20)" in out
    assert "10.8 V  (raw 108)" in out
    assert "22 °C  (raw 220)" in out
    assert "refused by the unit, code 2" in out
    assert {request[1] for request in unit} == {3}


def test_stops_when_the_server_is_running(unit, monkeypatch):
    monkeypatch.setattr(tool, "server_is_running", lambda: True)
    with pytest.raises(SystemExit, match="Stop it first"):
        tool.main()
    assert unit == []


def test_stops_when_the_port_is_lost(monkeypatch):
    monkeypatch.setattr(tool.termios, "tcflush", lambda *args: None)
    monkeypatch.setattr(tool.os, "write", lambda *args: None)
    monkeypatch.setattr(tool.os, "read", lambda *args: b"")
    monkeypatch.setattr(tool.select, "select", lambda *args: ([0], [], []))
    with pytest.raises(OSError, match="port lost"):
        tool.read(0, 100)


def test_lost_port_between_reads_gives_a_clear_message(unit, monkeypatch):
    def lost(*args):
        raise tool.termios.error(5, "Input/output error")

    monkeypatch.setattr(tool.termios, "tcflush", lost)
    with pytest.raises(SystemExit, match="serial port was lost"):
        tool.main()


def test_reads_every_register_and_marks_those_the_server_does_not_use(unit, capsys):
    tool.main()
    rows = re.findall(r"^ +(\d+)([ *]) ", capsys.readouterr().out, re.M)
    everything = {a: r for group in tool.registers.ALL_GROUPS.values() for a, r in group.items()}
    assert {int(a): mark == " " for a, mark in rows} == {a: r["server"] for a, r in everything.items()}
