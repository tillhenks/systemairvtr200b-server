from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
import threading
import time
from unittest.mock import Mock

import pytest
from pymodbus.exceptions import ConnectionException, ModbusIOException


class Reply:
    function_code = 3

    def __init__(self, registers=None):
        self.registers = registers

    def isError(self):
        return self.registers is None


class FakeUnit:
    """Every register holds its own address. Reads of more than max_count fail,
    and without gaps also those of registers that aren't in the map."""

    def __init__(self, mod=None, max_count=125, silent=False):
        self.known = mod and set(mod.REGISTER_MAP)
        self.max_count, self.silent, self.reads = max_count, silent, []
        self.socket = self.connect = Mock()

    def read_holding_registers(self, address, count, device_id):
        self.reads.append((address, count))
        if count > self.max_count or (self.known and not set(range(address, address + count)) <= self.known):
            if self.silent:
                raise TimeoutError
            return Reply()
        return Reply(list(range(address, address + count)))


@pytest.mark.parametrize("gap", [0, 10, 1000])
def test_every_register_is_read_once(mod, gap):
    reads = mod.plan_reads(gap)
    covered = [a for start, count in reads for a in range(start, start + count)]
    assert len(covered) == len(set(covered))
    assert set(mod.REGISTER_MAP) <= set(covered)
    assert all(count <= 39 for _, count in reads)   # Longer reads are not tested on the real unit


def test_without_gaps_only_listed_registers_are_read(mod):
    assert sum(count for _, count in mod.plan_reads(0)) == len(mod.REGISTER_MAP)


def test_gaps_mean_fewer_requests(mod):
    assert len(mod.plan_reads(mod.MAX_GAP)) < len(mod.plan_reads(0))


def test_values_end_up_at_the_right_address(mod):
    mod.Poller().poll(FakeUnit())
    assert mod.cache == {a: a for a in mod.REGISTER_MAP}


@pytest.mark.parametrize("silent", [False, True])
def test_falls_back_when_reads_over_gaps_fail(mod, silent):
    unit, poller = FakeUnit(mod, silent=silent), mod.Poller()
    try:
        poller.poll(unit)
    except TimeoutError:
        pass
    unit.reads.clear()
    mod.cache.clear()
    poller.poll(unit)
    assert unit.reads == mod.plan_reads(0)
    assert set(mod.cache) == set(mod.REGISTER_MAP)


def test_one_failure_later_does_not_disable_gaps(mod):
    poller = mod.Poller()
    poller.poll(FakeUnit())
    poller.poll(FakeUnit(max_count=0))
    assert poller.max_gap == mod.MAX_GAP


def test_settles_without_gaps_after_a_second_try(mod):
    unit, poller = FakeUnit(mod), mod.Poller()
    for _ in range(4):
        poller.poll(unit)
    assert (poller.max_gap, poller.proven) == (0, True)


def test_gaps_are_used_again_when_the_unit_was_just_off(mod):
    poller = mod.Poller()
    poller.poll(FakeUnit(max_count=0))
    poller.poll(FakeUnit())
    poller.poll(FakeUnit())
    assert (poller.max_gap, poller.proven) == (mod.MAX_GAP, True)


def test_incomplete_read_does_not_count_as_fresh(mod, monkeypatch):
    monkeypatch.setattr(mod, "last_read", None)
    mod.Poller().poll(FakeUnit(max_count=5))
    assert mod.last_read is None
    mod.Poller().poll(FakeUnit())
    assert mod.last_read is not None


class LateUnit:
    """Like a serial line: replies wait in a buffer until they are read or dropped.
    The first reply comes too late for its request."""

    def __init__(self):
        self.socket, self.buffer, self.late = self, [], True

    def connect(self):
        return True

    def reset_input_buffer(self):
        self.buffer.clear()

    def read_holding_registers(self, address, count, device_id):
        self.buffer.append(Reply(list(range(address, address + count))))
        if self.late:
            self.late = False
            raise ModbusIOException("No response")
        return self.buffer.pop(0)


def test_late_reply_is_not_used_for_the_next_request(mod, monkeypatch):
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)
    mod.Poller().poll(LateUnit())
    assert mod.cache == {a: a for a in mod.REGISTER_MAP}


def test_lost_port_gives_a_clear_error(mod):
    unit = FakeUnit()
    unit.socket, unit.connect = None, lambda: False
    with pytest.raises(ConnectionException, match="Serial port lost"):
        mod.read_group(unit, 213, 2)


def test_reply_of_the_wrong_length_is_refused(mod, monkeypatch):
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)
    unit = FakeUnit()
    unit.read_holding_registers = lambda **request: Reply([1, 2, 3])
    with pytest.raises(ModbusIOException):
        mod.read_group(unit, 213, 2)
    assert mod.cache == {}


def test_model_and_version_are_read_until_they_are_known(mod):
    once = {500, 501, 502, 503}
    unit, poller = FakeUnit(max_count=0), mod.Poller()

    def asked():
        found = {a for start, count in unit.reads for a in range(start, start + count)} & once
        unit.reads.clear()
        return found

    poller.poll(unit)
    assert asked() == once   # No answer, so ask again
    unit.max_count = 125
    poller.poll(unit)
    assert asked() == once
    poller.poll(unit)
    assert asked() == set()
    assert once <= set(mod.cache)


def test_unit_gets_one_request_at_a_time(mod, client, monkeypatch):
    line, overlaps, written, stop = threading.Lock(), [], [], threading.Event()

    class SlowUnit(FakeUnit):
        def __init__(self, **settings):
            super().__init__()

        def __enter__(self):
            if stop.is_set():
                raise SystemExit   # Ends the worker
            return self

        def __exit__(self, *args):
            pass

        def is_socket_open(self):
            return True

        def answer(self, reply):
            if not line.acquire(blocking=False):
                overlaps.append(reply)
                return reply
            time.sleep(0.001)
            line.release()
            return reply

        def read_holding_registers(self, address, count, device_id):
            return self.answer(super().read_holding_registers(address, count, device_id))

        def write_register(self, address, value, device_id):
            written.append(value)
            reply = Reply([value])
            reply.function_code = 6
            return self.answer(reply)

    def write_and_read(value):
        status = mod.app.test_client().get(f"/write/101?value={value}").status_code
        assert mod.app.test_client().get("/registers").status_code == 200
        return status

    monkeypatch.setattr(mod, "API_TOKEN", "")
    monkeypatch.setattr(mod, "POLL_INTERVAL", 0.001)
    monkeypatch.setattr(mod, "ModbusSerialClient", SlowUnit)

    def work():
        with suppress(SystemExit):
            mod.modbus_worker()

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    with ThreadPoolExecutor(8) as web:
        answers = list(web.map(write_and_read, range(100)))
    while not mod.write_queue.empty():
        time.sleep(0.01)
    stop.set()
    worker.join(5)
    assert not worker.is_alive()
    assert overlaps == []
    assert len(written) == answers.count(200) > 0


def test_first_reads_can_be_measured(mod, caplog):
    unit, poll = FakeUnit(), mod.measure(mod.Poller().poll, reads=2)
    with caplog.at_level("INFO"):
        for _ in range(4):
            poll(unit)
    assert [m.split(" took")[0] for m in caplog.messages[:2]] == ["Read 1 of 2", "Read 2 of 2"]
    assert caplog.messages[2].startswith("Reading all registers takes")
    assert len(caplog.messages) == 3   # Nothing more after that
    assert mod.cache == {a: a for a in mod.REGISTER_MAP}


def test_failed_reads_are_not_measured(mod, caplog):
    def fail(client):
        raise ModbusIOException("No response")

    with caplog.at_level("INFO"), pytest.raises(ModbusIOException):
        mod.measure(fail)(None)
    assert caplog.messages == []


def test_reads_with_errors_are_not_measured(mod, caplog):
    unit, poll = FakeUnit(max_count=5), mod.measure(mod.Poller().poll, reads=1)
    with caplog.at_level("INFO"):
        poll(unit)
        assert not any("took" in m for m in caplog.messages)
        unit.max_count = 125
        poll(unit)
    assert sum("took" in m for m in caplog.messages) == 1
