import http.client
import re
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from waitress import create_server


def test_read_and_registers_scale_the_same(mod, client):
    mod.cache[213] = 215
    assert client.get("/read/213").json["value"] == 21.5
    assert client.get("/registers").json["213"]["value"] == 21.5


def test_unknown_register(client):
    assert client.get("/read/9999").status_code == 404


def test_heating_coefficient(mod):
    assert mod.heating_coefficient(180, 220, 20) == 80.0
    assert mod.heating_coefficient(180, 20, 20) is None
    assert mod.heating_coefficient(None, 220, 20) is None


def test_no_heating_coefficient_when_it_is_as_warm_outside(mod):
    assert mod.heating_coefficient(200, 220, 191) is None
    assert mod.heating_coefficient(200, 220, 249) is None
    assert mod.heating_coefficient(214, 220, 190) == 80.0


def test_dashboard_renders(client):
    assert client.get("/dashboard").status_code == 200


def test_page_may_only_talk_to_this_server(client):
    rules = client.get("/dashboard").headers["Content-Security-Policy"].split("; ")
    assert {"default-src 'none'", "connect-src 'self'", "frame-ancestors 'none'"} <= set(rules)
    assert not any("unsafe" in rule for rule in rules)


def test_dashboard_works_with_those_rules(client):
    page = client.get("/dashboard").text
    files = re.findall(r'<(?:script|link)[^>]* (?:src|href)="(/[^"]+)"', page)
    assert len(files) == 3
    assert all(client.get(file).status_code == 200 for file in files)
    assert not re.search(r"<style|<script>|\sstyle=|\son\w+=", page)


def test_health_follows_last_read(mod, client, monkeypatch):
    monkeypatch.setattr(mod, "last_read", None)
    assert client.get("/ready").status_code == 503
    monkeypatch.setattr(mod, "last_read", time.monotonic())
    assert client.get("/ready").status_code == 200
    monkeypatch.setattr(mod, "last_read", time.monotonic() - mod.STALE_AFTER - 5)
    assert client.get("/ready").status_code == 503


def test_health_keeps_its_old_contract(mod, client, monkeypatch):
    monkeypatch.setattr(mod, "last_read", None)
    r = client.get("/health")
    assert r.status_code == 200
    assert {"queue_depth", "cached_registers", "mode"} <= r.json.keys()


@pytest.mark.parametrize("old", [213, 214, 217])
def test_heat_coeff_is_null_when_a_temperature_is_old(mod, client, old):
    now = datetime.now(timezone.utc)
    mod.cache.update({213: 180, 214: 220, 217: 20})
    mod.timestamps.update(dict.fromkeys((213, 214, 217), now - timedelta(seconds=mod.STALE_AFTER - 5)))
    assert client.get("/heat_coeff").json["heat_coeff_in_p"] == 80.0
    mod.timestamps[old] = now - timedelta(seconds=mod.STALE_AFTER + 5)
    assert client.get("/heat_coeff").json["heat_coeff_in_p"] is None


def test_registers_keep_their_fields(client):
    r = client.get("/registers").json["221"]
    assert {"name", "raw", "value", "unit", "rw", "timestamp"} <= r.keys()
    assert (r["scale"], r["min"], r["max"]) == (10, 100, 300)


def test_bad_writes_give_an_error_message(client):
    assert client.get("/write/110?value=1").status_code == 406
    for value in ("abc", "21.5", ""):
        r = client.get(f"/write/100?value={value}")
        assert r.status_code == 400
        assert r.json["error"]


def test_exits_when_the_serial_port_stays_away(mod, monkeypatch):
    class NoPort:
        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def is_socket_open(self): return False

    def stop(code):
        raise SystemExit(code)

    waits = []
    monkeypatch.setattr(mod, "ModbusSerialClient", NoPort)
    monkeypatch.setattr(mod.time, "sleep", waits.append)
    monkeypatch.setattr(mod.os, "_exit", stop)
    with pytest.raises(SystemExit) as e:
        mod.modbus_worker()
    assert e.value.code == 1
    assert len(waits) == mod.MAX_OPEN_FAILS - 1


def test_week_program_times_are_listed(client):
    r = client.get("/registers").json
    assert r["403"]["name"] == "Week program day 1, period 1 start, hour"
    assert r["458"]["name"] == "Week program day 7, period 2 end, minute"


def test_added_registers_are_read_only(mod, client):
    for address in (107, 228, 229, *range(401, 459), *range(551, 557), 600, 750, 1100, 1103):
        assert client.get(f"/write/{address}?value=1").status_code == 406
    assert mod.write_queue.empty()


def test_health_has_the_time_zone_of_the_server(client, monkeypatch):
    for zone, minutes in (("UTC0", 0), ("CET-1", 60), ("EST5", -300)):
        monkeypatch.setenv("TZ", zone)
        time.tzset()
        assert client.get("/health").json["utc_offset_min"] == minutes
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize("chunked", [False, True])
def test_large_requests_are_refused(mod, chunked):
    server = create_server(mod.app, **{**mod.SERVER, "host": "127.0.0.1", "port": 0})
    threading.Thread(target=server.run, daemon=True).start()

    def post(size):
        connection = http.client.HTTPConnection("127.0.0.1", server.effective_port, timeout=5)
        try:
            connection.request("POST", "/write/9999", iter([b"x" * size]) if chunked else b"x" * size)
            return connection.getresponse().status
        except ConnectionError:   # The server may hang up before everything is sent
            return 413
        finally:
            connection.close()

    assert post(20_000) == 413
    assert post(100) == 404   # Gets through, but there is no such register
