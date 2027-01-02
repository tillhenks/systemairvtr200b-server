import threading
from unittest.mock import Mock

import pytest

TOKEN = "test-token"


@pytest.fixture(autouse=True)
def api_token(mod, monkeypatch):
    monkeypatch.setattr(mod, "API_TOKEN", TOKEN)


def write(client, address, value, token=TOKEN):
    return client.post(f"/write/{address}", json={"value": value}, headers={"X-API-Token": token})


@pytest.mark.parametrize("token", ["", "wrong", "åäö"])
def test_wrong_token_is_rejected(mod, client, token):
    assert write(client, 100, 3, token).status_code == 401
    assert mod.write_queue.empty()


def test_no_token_needed_when_not_configured(mod, client, monkeypatch):
    monkeypatch.setattr(mod, "API_TOKEN", "")
    assert client.get("/write/100?value=3").status_code == 200


def test_get_write_answers_like_before(mod, client, monkeypatch):
    monkeypatch.setattr(mod, "API_TOKEN", "")
    r = client.get("/write/103?value=25")
    assert r.status_code == 200
    assert r.json == {"status": "queued", "address": 103, "requested_value": "25"}
    assert mod.write_queue.get_nowait().value == 25


@pytest.mark.parametrize("headers, status", [
    ({}, 200),
    ({"Referer": "http://localhost/dashboard"}, 200),
    ({"Sec-Fetch-Site": "none"}, 200),
    ({"Referer": "http://evil.example/"}, 403),
    ({"Origin": "null"}, 403),
    ({"Sec-Fetch-Site": "cross-site"}, 403),
])
def test_writes_from_other_sites_are_blocked(mod, client, monkeypatch, headers, status):
    monkeypatch.setattr(mod, "API_TOKEN", "")
    assert client.get("/write/100?value=3", headers=headers).status_code == status


def test_every_writable_register_has_limits(mod):
    writable = {a for a, m in mod.REGISTER_MAP.items() if m["R/W"] == "RW"}
    assert writable == set(mod.WRITE_LIMITS)


@pytest.mark.parametrize("value", [-1, 5, 999999])
def test_out_of_range_is_rejected(mod, client, value):
    assert write(client, 100, value).status_code == 400
    assert mod.write_queue.empty()


@pytest.mark.parametrize("value", ["abc", "3", 2.5, None, True])
def test_non_integer_is_rejected(client, value):
    assert write(client, 100, value).status_code == 400


def test_deeply_nested_json_is_rejected(client):
    r = client.post("/write/100", data="[" * 100_000, content_type="application/json", headers={"X-API-Token": TOKEN})
    assert r.status_code == 400


def test_read_only_register_is_rejected(client):
    assert write(client, 110, 1).status_code == 406


@pytest.mark.parametrize("address", [200, 219])
@pytest.mark.parametrize("value", [0, 1])
def test_heater_types_cannot_be_written(mod, client, address, value):
    assert write(client, address, value).status_code == 406
    assert client.get(f"/write/{address}?value={value}", headers={"X-API-Token": TOKEN}).status_code == 406
    assert mod.write_queue.empty()
    assert client.get("/registers").json[str(address)]["rw"] == "R"


@pytest.mark.parametrize("value", [-300, -1, 0, 25])
def test_encode_round_trip(mod, value):
    raw = mod.encode(value)
    assert 0 <= raw <= 0xFFFF
    assert mod.decode(raw) == value


class Reply:
    def __init__(self, function_code, registers, error=False):
        self.function_code = function_code
        self.registers = registers
        self._error = error

    def isError(self):
        return self._error


class FakeModbus:
    """Remembers written registers; 'stuck' ignores writes."""

    def __init__(self, stuck=False, error=False):
        self.regs, self.stuck, self.error = {}, stuck, error
        self.socket = self.connect = Mock()

    def write_register(self, address, value, device_id):
        if not self.stuck:
            self.regs[address] = value
        return Reply(6, [value], self.error)

    def read_holding_registers(self, address, count, device_id):
        return Reply(3, [self.regs.get(address, 0)])


@pytest.fixture
def worker(mod):
    """Starts a thread that handles one queued write with the given client."""
    def start(modbus):
        t = threading.Thread(target=lambda: mod.process_write(modbus, mod.write_queue.get(timeout=2)))
        t.start()
        return t
    return start


def test_confirmed_write(mod, client, worker):
    modbus = FakeModbus()
    t = worker(modbus)
    assert write(client, 230, -100).status_code == 200
    t.join()
    assert modbus.regs[230] == 65436
    assert mod.cache[230] == -100


@pytest.mark.parametrize("modbus", [FakeModbus(stuck=True), FakeModbus(error=True)])
def test_failed_write_is_reported(client, worker, modbus):
    t = worker(modbus)
    assert write(client, 100, 3).status_code == 502
    t.join()


def test_timed_out_write_is_never_carried_out(mod, client, monkeypatch):
    monkeypatch.setattr(mod, "WRITE_TIMEOUT", 0.05)
    assert write(client, 100, 3).status_code == 504
    modbus = FakeModbus()
    mod.process_write(modbus, mod.write_queue.get_nowait())
    assert modbus.regs == {}


def test_queue_is_bounded(mod, client):
    while not mod.write_queue.full():
        mod.write_queue.put(None)
    assert write(client, 100, 3).status_code == 503


@pytest.mark.parametrize("address, good, bad", [
    (205, [70, 80, 120], [60, 75, 130]),
    (230, [-300, 0], [-301, 1]),
    (100, [0, 4], [-1, 5]),
    (1100, [0, 50, 100], [-1, 101]),   # Our own, the manual gives none
])
def test_limits(mod, address, good, bad):
    assert all(v in mod.WRITE_LIMITS[address] for v in good)
    assert not any(v in mod.WRITE_LIMITS[address] for v in bad)


@pytest.mark.parametrize("token", ["three easy words", "blåbärssylt123"])
def test_memorable_tokens_work(mod, client, monkeypatch, token):
    monkeypatch.setattr(mod, "API_TOKEN", token)
    # Browsers send header values as latin-1
    r = client.get("/write/100?value=3", headers={"X-API-Token": token})
    assert r.status_code == 200


def test_waiting_writes_leave_room_for_reading(mod, client):
    assert mod.write_slots.acquire(blocking=False) and mod.write_slots.acquire(blocking=False)
    try:
        assert write(client, 100, 3).status_code == 503
        assert mod.write_queue.empty()
    finally:
        mod.write_slots.release()
        mod.write_slots.release()


def test_token_sent_as_utf8_works(mod, client, monkeypatch):
    monkeypatch.setattr(mod, "API_TOKEN", "blåbärssylt123")
    sent = "blåbärssylt123".encode().decode("latin-1")   # What curl sends, as the server sees it
    assert client.get("/write/100?value=3", headers={"X-API-Token": sent}).status_code == 200


def test_other_characters_in_token_are_not_wildcards(mod, monkeypatch):
    monkeypatch.setattr(mod, "API_TOKEN", "€€€€€€€€€€€€")
    assert not mod.token_ok("????????????")
    assert mod.token_ok("€€€€€€€€€€€€".encode().decode("latin-1"))


def test_own_page_behind_a_proxy_can_write(mod, client, monkeypatch):
    monkeypatch.setattr(mod, "API_TOKEN", "")
    headers = {"Sec-Fetch-Site": "same-origin", "Origin": "https://vent.example"}
    assert client.get("/write/100?value=3", headers=headers).status_code == 200


def test_filter_days_can_only_be_set_to_0(mod, client, monkeypatch):
    monkeypatch.setattr(mod, "API_TOKEN", "")
    assert client.get("/write/601?value=1").status_code == 400
    assert client.get("/write/601?value=0").status_code == 200
    assert mod.write_queue.get_nowait().value == 0
