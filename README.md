# Systemair VTR 200/B server

Reads and writes registers of a Systemair VTR 200/B ventilation unit over Modbus RTU
(USB RS485 adapter) and shows them on a small web dashboard. Made for a Raspberry Pi 3
with DietPi, 64-bit or 32-bit.

## Install

Needs Docker with the compose plugin. Run everything in the repo folder on the Pi.

1. Get the code:

   ```bash
   git clone https://github.com/tillhenks/systemairvtr200b-server.git && cd systemairvtr200b-server
   ```

2. Create the settings file. It holds the token and is ignored by git, so never commit it:

   ```bash
   cp .env.example .env && chmod 600 .env
   ```

3. Edit `.env`. Set `SERIAL_ID` to the name shown by `ls /dev/serial/by-id/`, and preferably
   an `API_TOKEN`, see [Token](#token).

4. Set `WorkingDirectory` in `hktn.docker.systemvtr200b.service` to the repo folder, then build
   and start:

   ```bash
   docker compose build
   sudo cp hktn.docker.systemvtr200b.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now hktn.docker.systemvtr200b
   ```

5. Open `http://<IP>:8080`. It should say "Online" within a minute. If not, look in the log:

   ```bash
   journalctl -u hktn.docker.systemvtr200b -f
   ```

## Update

```bash
git pull
docker compose build
sudo cp hktn.docker.systemvtr200b.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl restart hktn.docker.systemvtr200b
```

Check `.env.example` for new settings. If you changed `WorkingDirectory`, git may ask you to
commit or stash that before it can pull.

### From version 0.0.x

Run `sudo systemctl stop hktn.docker.systemvtr200b` before `git pull`, then follow Install from
step 2. What is different for existing clients:

- `/read` gives the real value, 21.5 instead of 2150. `raw` and `/registers` are unchanged.
- Writes outside the limits are refused.
- Other web pages can't embed the dashboard or trigger writes.
- When the USB adapter is missing for a minute, the server stops answering until it is back,
  instead of showing old values.
- The log is in `journalctl`, `docker logs` doesn't work. The old `logs` folder isn't used any
  more and can be deleted.

### Go back to an earlier version

Stop the service, `git switch --detach <commit>`, then build and start as in step 4. Versions
before 0.1.0 don't use `.env` and always accept writes without a token. They also need a log
folder that you own: `mkdir -p logs`.

## Settings

All settings are in `.env`. Run `sudo systemctl restart hktn.docker.systemvtr200b` after a change.

| Name | Default | Description |
| --- | --- | --- |
| `SERIAL_ID` | (required) | Name of the RS485 adapter, see `ls /dev/serial/by-id/` |
| `API_TOKEN` | empty | Password for writes, see below |
| `BIND_IP` | `0.0.0.0` | Address to listen on. `127.0.0.1` = only the Pi itself |
| `ALLOWED_HOSTS` | empty | Only answer to these host names, comma separated. IP addresses always work |
| `DO_WRITE` | `yes` | `no` = read-only |
| `DEBUG` | `no` | `yes` = detailed log |
| `MEASURE` | `no` | `yes` = log how long the first 10 reads take, see below |

### How often the unit is read

The server reads all registers, waits 10 seconds and reads again. Measured on a Raspberry Pi 3
with a VTR 200/B, one read of all 121 registers takes **1.5 seconds** (1.49 to 1.56 s in 10
reads). Only about 0.3 s of that is sending data, the rest is waiting for the unit, the adapter
and the Pi.

| Wait between reads | New values every | Time spent reading |
| --- | --- | --- |
| **10 s (used)** | 11.5 s | 13 % of the time |
| 5 s | 6.5 s | 23 % |
| 2 s | 3.5 s | 43 % |

10 seconds is enough, because the values change slowly, and a write doesn't wait for the next
read. To change it, set `POLL_INTERVAL` in `systemairvtr200b.py`, then build and restart as under
[Update](#update). The web page has its own interval, `DASHBOARD_POLL`.

To measure it on your own unit:

1. Set `MEASURE=yes` in `.env` and restart the service.
2. Wait three minutes, then look in the log:

   ```bash
   journalctl -u hktn.docker.systemvtr200b --since "-5min" | grep "took\|takes"
   ```

   The first 10 complete reads are logged, and then the average:

   ```
   Read 10 of 10 took 1.50 s
   Reading all registers takes 1.50 s on average, 1.49 to 1.56 s. Done measuring
   ```

3. Set `MEASURE=no` and restart. The measuring stops by itself after 10 reads, and when it is
   off, none of its code runs.

## Token

Optional. Without it, anyone on the network can write. Reading never needs it.

1. Choose something you can remember, at least 12 characters, and put it in `.env`:

   ```bash
   API_TOKEN='three easy words'
   ```

2. Restart the service.
3. The dashboard asks for it at the first change. "Remember on this device" saves it in the browser.
4. Other clients must send it with every write, as the header `X-API-Token`. A client that can
   only open a URL can't do that, so its writes stop working when a token is set.

To turn it off, empty `API_TOKEN` and restart.

## API

| Request | Description |
| --- | --- |
| `GET /dashboard` | Web page, `/` leads here too |
| `GET /registers` | All registers |
| `GET /read/<address>` | One register |
| `GET /heat_coeff` | Heating coefficient in %. `null` when it can't be calculated: with less than 3 °C between extract and outdoor air, before the first reading, or when the readings are over 3 minutes old |
| `GET /health` | Status, always 200 |
| `GET /ready` | Same, but 503 when the unit has not been read in the last 3 minutes |
| `GET /write/<address>?value=<n>` | Write a raw value. Answers "queued" at once |
| `POST /write/<address>` | Same, but answers when the value has been read back from the unit |

Replace `<IP>` with the address of the Pi. Leave out the token header if no token is set.

```bash
curl http://<IP>:8080/read/213
```

```bash
curl -H "X-API-Token: three easy words" "http://<IP>:8080/write/100?value=3"
```

```bash
curl -H "X-API-Token: three easy words" -H "Content-Type: application/json" \
     -d '{"value": 3}' http://<IP>:8080/write/100
```

Errors are returned as `{"error": "..."}`:

| Code | Meaning |
| --- | --- |
| 400 | Value is missing, not a whole number or outside the limits |
| 401 | Token is missing or wrong |
| 403 | Writing is turned off, the request came from another web site, or the host name isn't allowed |
| 404 | Unknown register |
| 406 | Register is read-only |
| 413 | The request is larger than 10 kB. Answered as plain text, not JSON |
| 502, 504 | POST only: the unit refused the value, or didn't confirm it in time |
| 503 | Too many writes waiting. From `/ready`: readings are too old |

### Registers that can be written

`/write` takes the raw value, e.g. 215 for 21.5 °C. The dashboard takes the real value.
`/registers` lists all registers, including the read-only ones.

| Address | Description | Raw value | Real value |
| --- | --- | --- | --- |
| 100 | Fan mode: 0 off, 1 low, 2 normal, 3 high, 4 auto | 0 to 4 |  |
| 101 | Supply fan, low speed | 0 to 100 | % |
| 102 | Extract fan, low speed | 0 to 100 | % |
| 103 | Supply fan, normal speed | 0 to 100 | % |
| 104 | Extract fan, normal speed | 0 to 100 | % |
| 105 | Supply fan, high speed | 0 to 100 | % |
| 106 | Extract fan, high speed | 0 to 100 | % |
| 135 | Supply fan system curve | 1 to 20 |  |
| 136 | Extract fan system curve | 1 to 10 |  |
| 137 | Fan control: 0 air flow, 1 speed in % | 0 to 1 |  |
| 205 | Frost protection level | 70 to 120, steps of 10 | 7 to 12 °C |
| 206 | Temperature level, 0 = manual summer mode | 0 to 29 |  |
| 221 | Temperature set point | 100 to 300 | 10 to 30 °C |
| 230 | Preheater set point | -300 to 0 | -30 to 0 °C |
| 231 | Preheater P-band | 10 to 600 | 1 to 60 °C |
| 232 | Preheater I-time, 0 = off | 0 to 240 |  |
| 352 | Rotor control: 0 on/off, 1 variable | 0 to 1 |  |
| 353 | Passive house mode: 0 off, 1 on | 0 to 1 |  |
| 601 | Days since the last filter change. Write 0 after a change | 0 |  |
| 671 | Defrosting mode | 0 to 5 |  |
| 1100 | Moisture transfer set point | 0 to 100 | most likely % |

The fan speeds (101-106) are in % when 137 is 1. When it is 0 they are air flow, in the unit that
107 tells.

The manual gives no limits for 101-106, 221, 601 and 1100, those are our own. They can be changed in
`registers.py`.

The manual doesn't explain 1100. It is most likely the humidity that the unit aims for by changing the
speed of the rotor, which carries some of the moisture back into the home. The output of
that control is in 1103. The manual doesn't say if 1100 is kept after a power cut.

The heater type (200: 0 none, 1 water, 2 electric, 3 other) and the preheater type (219: 0 none,
1 electric) can only be read, because a mistake could turn on a heater. Change them on the panel
of the unit. Writing them answers 406.

Addresses are one lower than in the Systemair manual (D24810), so fan mode is 100 here
and 101 there. The manual counts registers from 1, the Modbus protocol counts from 0.

Fan mode, fan speeds (100-106) and the temperature level (206) are only kept after a power
cut if 165 is written to REG_STORE_NVM (549 in the manual), which this server doesn't do.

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
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```
