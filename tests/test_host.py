import pytest


@pytest.mark.parametrize("host, status", [
    ("localhost:8080", 200),
    ("192.168.1.20:8080", 200),
    ("[::1]:8080", 200),
    ("vent.home", 200),
    ("evil.example", 403),
    ("192.168.1.20.evil.example", 403),
    ("[bad", 403),
])
def test_host_check(mod, client, monkeypatch, host, status):
    monkeypatch.setattr(mod, "ALLOWED_HOSTS", {"vent.home"})
    assert client.get("/registers", headers={"Host": host}).status_code == status


def test_any_host_when_not_configured(client):
    assert client.get("/registers", headers={"Host": "dietpi.local:8080"}).status_code == 200
