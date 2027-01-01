"""What existing clients, such as the Homey app, rely on. Don't change these to
make a change pass, the clients have to be updated first."""
from datetime import datetime, timezone

import pytest


@pytest.mark.parametrize("text, address", [
    ("Supply air temperature", "213"),
    ("Extract air temperature", "214"),
    ("Outdoor air temperature", "217"),
    ("RH (humidity) sensor value", "380"),
    ("REG_ALARMS_ALL,", "800"),
    ("REG_ALARMS_ALL_DETAILED", "802"),
])
def test_register_is_found_by_part_of_its_name(client, text, address):
    found = [a for a, r in client.get("/registers").json.items() if text.lower() in r["name"].lower()]
    assert found == [address]


def test_registers_give_scaled_values(mod, client):
    mod.cache.update({213: 185, 217: -20, 380: 41, 802: 5})
    r = client.get("/registers").json
    assert [r[a]["value"] for a in ("213", "217", "380", "802")] == [18.5, -2.0, 41, 5]


def test_heat_coeff_has_one_number_or_null(mod, client):
    # Clients take the first value, whatever it is called. null means that there is no value now
    assert client.get("/heat_coeff").json == {"heat_coeff_in_p": None}
    mod.cache.update({213: 180, 214: 220, 217: 20})
    mod.timestamps.update(dict.fromkeys((213, 214, 217), datetime.now(timezone.utc)))
    assert client.get("/heat_coeff").json == {"heat_coeff_in_p": 80.0}


def test_reading_needs_no_token(mod, client, monkeypatch):
    monkeypatch.setattr(mod, "API_TOKEN", "three easy words")
    assert client.get("/registers").status_code == 200
    assert client.get("/heat_coeff").status_code == 200
