# LPR Camera to RS485 LED Matrix (Cytron IRIV IO Controller)

Display number plates detected by a **Milesight ANPR camera** on a
highway-style **RS485 LED matrix panel**, using a **Cytron IRIV IO Controller**
(IR4.0 Industrial I/O Controller: Raspberry Pi RP2350A, W5500 Ethernet,
isolated RS485) running **CircuitPython**.

```
Milesight ANPR camera --HTTP POST /lpr (JSON)--> IRIV IO Controller --RS485--> LED matrix panel
                                                        |
                                                        +-- serial log over USB-C (115200)
```

The controller extracts the `plate` field, shows it on the panel, and blanks
the panel again when no new plate has arrived for `PANEL_CLEAR_TIMEOUT_S`
seconds (default 10 s).

## Project status

| Part | Status |
| ---- | ------ |
| HTTP receiver, JSON parsing, plate extraction | Done |
| Auto-clear timer, duplicate handling, status LED, heartbeat logging | Done |
| `/health` endpoint, watchdog option, DHCP/static IP | Done |
| Bench tools (payload sender, RS485 sniffer, deploy script) | Done |
| RS485 frame encoding for the panel (protocol: `led_screen_docs/RS485.pdf`) | Implemented - bench-verify with `tools/panel_test.py` |
| Deployed and tested on the actual board | Pending |

The firmware ships with `PANEL_DRY_RUN = 1`: every RS485 frame is printed to
the log instead of being transmitted, so the whole camera path can be tested
immediately and safely. After the panel bench test in section 8 succeeds,
set it to `0`.

## Repository layout

```
firmware/               <- copy these to the CIRCUITPY drive
  main.py               <- boot, Ethernet, HTTP server, show/clear logic
  panel.py              <- RS485 driver (protocol TODO)
  logger.py             <- timestamped logger (CircuitPython has no `logging`)
  settings.toml         <- all configuration (network, port, baud, timeouts)
tools/
  deploy.sh             <- copies firmware/ to the CIRCUITPY drive
  send_sample.py        <- PC-side test: posts a Milesight-style payload
  sniff_rs485.py        <- PC-side RS485 capture/replay tool (pyserial)
docs/
  panel_protocol.md     <- panel findings + checklist (to be filled in)
```

## 1. One-time setup

### 1.1 CircuitPython on the board

The board usually ships with Cytron's Modbus IO-expander program.

1. Plug in USB-C. If a drive named `CIRCUITPY` appears, CircuitPython is
   already installed (check `boot_out.txt` for the version).
2. To install/update: download the UF2 for **IRIV IO Controller** from
   <https://circuitpython.org/board/cytron_iriv_io_controller/>, hold the
   **BOOT** button while plugging USB in (a drive named `RP2350` or
   `RPI-RP2` appears), and drag the UF2 file onto it. The board reboots with
   a fresh `CIRCUITPY` drive.

### 1.2 Library on the board

`adafruit_httpserver` is not frozen into the firmware, so copy it once:

1. Download the **Adafruit CircuitPython Library Bundle** matching your
   CircuitPython major version (e.g. 10.x) from
   <https://circuitpython.org/libraries>.
2. Copy the `adafruit_httpserver` folder from `lib/` into `CIRCUITPY/lib/`.

(The W5500, requests and connection-manager libraries are already frozen into
this board's build.)

### 1.3 Editing tools

- **Thonny** (recommended): select the "CircuitPython (RP2350)" interpreter,
  open the `CIRCUITPY` drive, and use the shell at the bottom to watch logs.
- Or just use any editor on the mounted drive plus a serial monitor:
  `screen /dev/ttyACM0 115200` (quit with Ctrl-A K).

## 2. Deploy the firmware

```bash
tools/deploy.sh                    # auto-detects /media/$USER/CIRCUITPY
tools/deploy.sh /path/to/CIRCUITPY # or pass the mount point explicitly
```

The script also removes any stale `code.py` (CircuitPython runs `code.py` in
preference to `main.py`, and Cytron's factory firmware may have installed
one). Manual copy works too: put `main.py`, `panel.py`, `logger.py` and
`settings.toml` in the root of `CIRCUITPY`.

Saving a file on the drive makes CircuitPython reload automatically - the
board briefly restarts each time.

## 3. Configure `settings.toml`

| Key | Meaning | Default |
| --- | ------- | ------- |
| `NET_USE_DHCP` | 1 = DHCP, 0 = use the static values below | `0` |
| `NET_IP` / `NET_SUBNET` / `NET_GATEWAY` / `NET_DNS` | static network config | `192.168.1.50/24` |
| `HTTP_PORT` | port the camera posts to (80 is used by CircuitPython's web workflow) | `8080` |
| `HTTP_PATH` | URL path of the endpoint | `/lpr` |
| `PANEL_BAUDRATE` | RS485 baud rate (protocol doc says 9600) | `9600` |
| `PANEL_CLEAR_TIMEOUT_S` | seconds to keep a plate before the idle screen returns | `10` |
| `PANEL_RESPONSE_REQUIRED` | 1 = ask the panel to ACK every frame | `1` |
| `PANEL_REPLY_TIMEOUT_S` | how long to wait for the panel's ACK | `0.3` |
| `PANEL_IDLE_TEXT` | message shown while no plate is displayed (empty = blank) | empty |
| `PANEL_HEADER_TEXT` | extra message on the other line while a plate is shown | empty |
| `PANEL_HEADER_ON_TOP` | 1 = header line above the plate line | `1` |
| `PANEL_CENTER_CHARS` | characters per line used for centred padding (0 = off) | `0` |
| `PANEL_BRIGHTNESS` | brightness at boot (`0`-`7`, `-1` = leave alone) | `-1` |
| `PANEL_DRY_RUN` | 1 = log frames instead of transmitting | `0` |
| `LOG_LEVEL` | `DEBUG` / `INFO` / `WARN` / `ERROR` | `INFO` |
| `WATCHDOG_TIMEOUT_S` | hardware watchdog, 0 = off | `0` |

At this stage keep `NET_USE_DHCP = 0` and set `NET_IP` to a free address on
your network - the camera needs a fixed target address.

## 4. Wiring

### 4.1 Power

- IRIV: DC **10-30 V** on terminal 1 (surge protected, ~0.7 W). No earth
  connection required.
- The panel has its own supply (commonly 12/24 V or mains) - separate PSU.

### 4.2 RS485 to the panel

| IRIV terminal | Panel terminal | Notes |
| ------------- | -------------- | ----- |
| A | A (or D+) | data pair |
| B | B (or D-) | data pair; if nothing works, try swapping A/B |
| GND | GND | recommended even though the link is isolated |

- The IRIV has **automatic RS485 direction control** - no DE/RE pin needed.
- Turn the IRIV's **120R termination switch ON only if it is the last device
  on the bus**; same rule for the panel's termination jumper.
- The RS485 port is isolated (5 kV) from the controller - a bad A/B swap or
  wiring fault cannot damage the RP2350.

## 5. Test without the camera

Power the board and watch the log. A healthy boot looks like:

```
[T+00:00:02.101] [INFO ] [BOOT ] kuching-lpr-led v0.1.0 starting (CircuitPython 10.3.2 ...)
[T+00:00:07.340] [INFO ] [NET  ] chip=w5500 mac=de:ad:be:ef:fe:ed mode=static
[T+00:00:07.341] [INFO ] [NET  ] ip=192.168.1.50 netmask=255.255.255.0 gateway=192.168.1.1 dns=8.8.8.8 link=UP
[T+00:00:07.345] [INFO ] [PANEL] RS485 up: 9600 baud 8N1 dry_run=False header='' idle='' (...)
[T+00:00:07.347] [INFO ] [HTTP ] listening on http://192.168.1.50:8080/lpr (health check: ...)
[T+00:00:07.347] [INFO ] [BOOT ] ready - set the Milesight camera to POST LPR data to http://192.168.1.50:8080/lpr
```

Then, from a PC on the same network:

```bash
# quick liveness check (browser works too)
curl http://192.168.1.50:8080/health

# send a realistic Milesight payload
python3 tools/send_sample.py --url http://192.168.1.50:8080/lpr --plate S1994

# or plain curl
curl -X POST http://192.168.1.50:8080/lpr \
  -H 'Content-Type: application/json' \
  -d '{"device":"Network Camera","time":"2026-11-01 18:14:16.590","plate":"S1994","type":"Visitor","direction":"Away"}'
```

Expected controller log for each post:

```
[T+00:01:12.420] [INFO ] [HTTP ] POST /lpr from 192.168.1.23: 486 bytes
[T+00:01:12.423] [INFO ] [LPR  ] plate='S1994' type=Visitor direction=Away camera_time=2026-11-01 18:14:16.590 from 192.168.1.23
[T+00:01:12.424] [INFO ] [PANEL] DRY-RUN SHOW 'S1994': would send 16 bytes | 7E 08 00 01 01 00 00 01 20 05 53 31 39 39 34 04
...
[T+00:01:22.424] [INFO ] [PANEL] DRY-RUN CLEAR: would send 12 bytes | 7E 08 00 01 01 00 00 01 20 01 20 76
```

With `PANEL_DRY_RUN = 0` these same lines report real RS485 transmissions
and the panel's replies (`ACK ok` / `ACK checksum error`).

## 6. Configure the Milesight camera

In the camera web UI (default user `admin`):

1. **Settings -> Data Transmission -> Post**
   - Select events: enable **LPR** (and/or the list events you want displayed).
   - Post Type: **HTTP**; HTTP Method: **Post**.
   - URL: `http://192.168.1.50:8080/lpr` (your controller's IP + port + path).
   - Enable: checked. User Name / Password: leave empty (the controller does
     not require authentication; it ignores whatever is sent).
   - Retransmission: optional; requires an SD card in the camera. The
     controller always answers `200 OK`, so retransmission should not trigger.
2. **Turn the images off** - this is important:
   - In **More**, disable **Enable Base64 Image Push**, and/or
   - choose a Snapshot Type that does not include images (not "All").
   - Reason: a base64 `full_image` is tens of KB and must fit in the
     microcontroller's RAM. With images off, a payload is a few hundred bytes.
3. **Optional: minimize the payload further** with a custom template in
   **Data Settings -> Import File / Data Editor**, e.g.:

   ```json
   {
       "device": "$device_name$",
       "plate": "$license_plate$",
       "time": "$time$",
       "type": "$type$"
   }
   ```

   (Field names vary between firmware versions - check with a test post and
   the controller log, or capture the packet as Milesight suggests.)

The controller firmware only reads `plate` (and logs `time`, `type`,
`direction`); any other fields are ignored.

## 7. Reading the logs

Log line format:

```
[T+HH:MM:SS.mmm] [LEVEL] [TAG  ] message
```

| Tag | What it tells you |
| --- | ----------------- |
| `BOOT` | firmware start, ready banner |
| `NET` | W5500 init, IP address, DHCP lease, link down warnings |
| `HTTP` | every request received, parse failures, server errors |
| `LPR` | extracted plate + metadata from each camera event |
| `PANEL` | show/clear/duplicate actions, RS485 TX/RX bytes in hex |
| `SYS` | memory, watchdog, 60-second heartbeat, LED state |

Levels: `DEBUG` (adds request bodies), `INFO`, `WARN`, `ERROR`. Useful moves:

- Camera not posting? Watch for `HTTP POST` lines while a car passes.
- Payload problems? Set `LOG_LEVEL = "DEBUG"` to log the first 160 bytes of
  every body.
- Panel issues? `PANEL` lines show the exact bytes (`TX ... | 10 02 0A ..|`).
- Is it still alive? A heartbeat line appears every 60 s:
  `heartbeat: uptime=2h03m reqs=57 plates=54 errors=0 free_mem=... last_shown='S1994'`
- Remote check: `curl http://192.168.1.50:8080/health`

## 8. LED panel protocol and bench test

The panel speaks the protocol documented in `led_screen_docs/RS485.pdf`:
9600 8N1, frame `7E 08 | 00 | CMD | RESP | DATA | XOR`, message command
`0x01` carries `save speed len1 text1 len2 text2`, brightness command `0x02`.
`firmware/panel.py` implements this; `docs/panel_protocol.md` has the byte-level
details and the still-open questions.

**Step 1 - prove it from the PC** (USB-RS485 adapter wired to the panel's
A/B/GND; swap A and B if the panel stays silent):

```bash
python3 tools/panel_test.py --list
python3 tools/panel_test.py --port /dev/ttyUSB0 show S1994    # expect the text, and "ACK ok" if it replies
python3 tools/panel_test.py --port /dev/ttyUSB0 clear         # text disappears
python3 tools/panel_test.py --port /dev/ttyUSB0 brightness 7  # panel brightens
```

If the panel never replies, that is fine too - set `PANEL_RESPONSE_REQUIRED = 0`
(the display still works, we just stop waiting for an ACK).

**Step 2 - let the controller transmit**: set `PANEL_DRY_RUN = 0` in
`settings.toml` and save (the board reloads), then post a test event:

```bash
python3 tools/send_sample.py --plate S1994
```

The plate appears on the bottom line and the panel returns to the idle screen
after `PANEL_CLEAR_TIMEOUT_S` seconds. The log shows the TX bytes and the
panel's reply per command.

**Layout tuning**: the panel renders the protocol's two text fields as two
lines. Default: line 1 = `PANEL_HEADER_TEXT`, line 2 = the plate (bottom). If
your panel shows them the other way round, set `PANEL_HEADER_ON_TOP = 0`.
There is no alignment command in the protocol, so horizontal centring is done
by padding with spaces: set `PANEL_CENTER_CHARS` to the number of characters
that fit per line and tune it by eye (try 16 / 20 / 24...).
`PANEL_IDLE_TEXT` replaces the blank screen between detections, e.g.
`"(No Plate)"`. Check any variant quickly, e.g.:
`python3 tools/panel_test.py --port /dev/ttyUSB0 show "S1994" --second "TOP"`.

Fallbacks if something is off: `tools/panel_test.py raw '<hex>'` replays any
frame by hand, and `tools/sniff_rs485.py` can capture what the vendor software
(`led_screen_docs/test.exe`) sends if we ever need to compare.

## 9. Troubleshooting

| Symptom | Check |
| ------- | ----- |
| No log output at all | USB-C cable is a data cable; correct serial port; 115200 baud; re-save `main.py` to reload |
| `ethernet init failed ... retrying` | RJ45 plugged in, switch/router port alive, link LED on the jack |
| Camera cannot connect | `curl http://<ip>:8080/health` from another PC; IP/subnet; port 8080 not firewalled |
| `invalid JSON` log lines | Camera template edited incorrectly; inspect with `LOG_LEVEL="DEBUG"` and post the body |
| Connection resets / `MemoryError` after a car passes | Images are still being pushed - disable Base64 image push / "All" snapshots in the camera |
| Panel shows nothing | `PANEL_DRY_RUN` is 1; A/B swapped; wrong baud; termination |
| Panel shows garbage | Wrong baud/parity; check wiring/termination; verify with `tools/panel_test.py` |
| Plate and header on the wrong lines | Swap with `PANEL_HEADER_ON_TOP = 0` |
| "no reply from panel" in DEBUG logs | Panel may not implement replies - set `PANEL_RESPONSE_REQUIRED = 0` (harmless) |
| A/B swap needed? | Try it - the RS485 port is isolated, nothing can be damaged |
| Want port 80 instead of 8080 | Disable CircuitPython's web workflow first (it reserves port 80), then set `HTTP_PORT = 80` |
| Restore Cytron factory firmware | Re-download from <https://www.cytron.io/p-iriv-io-controller> (resources section: "IRIV IOC Example Code") |

## 10. Field-hardening notes (later)

- Set `WATCHDOG_TIMEOUT_S = 15` once everything works (auto-reboots a hung
  controller).
- Optionally give the panel its own earthed enclosure and use shielded
  twisted pair for A/B in long cable runs.
- The heartbeat line is a cheap way to monitor health from the plant room.
