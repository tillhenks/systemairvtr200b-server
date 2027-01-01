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


def test_dashboard_renders(client):
    assert client.get("/dashboard").status_code == 200


def test_health_keeps_its_old_contract(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert {"queue_depth", "cached_registers", "mode"} <= r.json.keys()


def test_heat_coeff_is_always_a_number(client):
    assert isinstance(client.get("/heat_coeff").json["heat_coeff_in_p"], float)


def test_bad_writes_give_an_error_message(client):
    assert client.get("/write/110?value=1").status_code == 406
    for value in ("abc", "21.5", ""):
        r = client.get(f"/write/100?value={value}")
        assert r.status_code == 400
        assert r.json["error"]
