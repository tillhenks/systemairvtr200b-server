import pytest


def test_every_writable_register_has_limits(mod):
    writable = {a for a, m in mod.REGISTER_MAP.items() if m["R/W"] == "RW"}
    assert writable == set(mod.WRITE_LIMITS)


@pytest.mark.parametrize("value", ["-1", "5", "999999"])
def test_out_of_range_is_rejected(mod, client, value):
    assert client.get(f"/write/100?value={value}").status_code == 400
    assert mod.write_queue.empty()


@pytest.mark.parametrize("value", ["abc", "21.5", ""])
def test_non_integer_is_rejected(client, value):
    assert client.get(f"/write/100?value={value}").status_code == 400


def test_read_only_register_is_rejected(client):
    assert client.get("/write/110?value=1").status_code == 406


@pytest.mark.parametrize("value", [-300, -1, 0, 25])
def test_encode_round_trip(mod, value):
    raw = mod.encode_value(value, "int16")
    assert 0 <= raw <= 0xFFFF
    assert mod.decode_reg_vals(raw, "int16") == value


@pytest.mark.parametrize("address, good, bad", [
    (205, [70, 80, 120], [60, 75, 130]),
    (230, [-300, 0], [-301, 1]),
    (100, [0, 4], [-1, 5]),
])
def test_limits_from_manual(mod, address, good, bad):
    assert all(v in mod.WRITE_LIMITS[address] for v in good)
    assert not any(v in mod.WRITE_LIMITS[address] for v in bad)
