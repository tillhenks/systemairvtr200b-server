# Systemair VTR 200/B server

Reads and writes registers of a Systemair VTR 200/B ventilation unit over Modbus RTU
(USB RS485 adapter) and shows them on a small web dashboard. Made for a Raspberry Pi 3
with DietPi, 64-bit or 32-bit.

## Install

```bash
cp .env.example .env && chmod 600 .env
```

Fill in `.env`, then build and install the service. Check that `WorkingDirectory` in the
service file matches where you cloned the repo.

```bash
docker compose build
sudo cp hktn.docker.systemvtr200b.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now hktn.docker.systemvtr200b
```

Logs: `journalctl -u hktn.docker.systemvtr200b -f`

To update: `git pull && docker compose build && sudo systemctl restart hktn.docker.systemvtr200b`

## API

| Request | Description |
| --- | --- |
| `GET /dashboard` | Web page |
| `GET /registers` | All registers |
| `GET /read/<address>` | One register |
| `GET /heat_coeff` | Heating coefficient in % |
| `GET /health` | Status, always 200 |
| `GET /ready` | Same, but 503 when the unit has not been read in the last 3 minutes |
| `GET /write/<address>?value=<n>` | Queue a raw value, e.g. 215 for 21.5 °C. Answers at once |
| `POST /write/<address>` | Same, but answers when the value has been read back from the unit |

```bash
curl -X POST -H "X-API-Token: $API_TOKEN" -H "Content-Type: application/json" \
     -d '{"value": 3}' http://127.0.0.1:8080/write/100
```

`X-API-Token` is only needed when `API_TOKEN` is set, and then for both kinds of write.

Addresses are one lower than in the Systemair manual (D24810), so fan mode is 100 here
and 101 there. The manual counts registers from 1, the Modbus protocol counts from 0. Fan mode, fan speeds (100-106) and the temperature level (206) are only
kept after a power cut if 165 is written to REG_STORE_NVM (549 in the manual), which this
server doesn't do.

## Security

- Without `API_TOKEN`, anyone who can reach port 8080 can control the unit. Writes from other
  web sites are refused where the browser reveals them, but only the token stops them all.
- The traffic is plain HTTP, so the token can be read by someone listening on the network.
  Use a VPN or an HTTPS reverse proxy, and never forward port 8080 to the internet.
- Reading needs no token. Limit who can reach the server with `BIND_IP`.
- The memory limit only works if the kernel's memory cgroup is on. If `docker info` warns
  "No memory limit support", add `cgroup_enable=memory` to the kernel's `cmdline.txt` and reboot.

## Tests

```bash
pip install -r requirements-dev.txt && pytest
```
