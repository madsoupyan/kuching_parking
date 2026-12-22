# LED Panel - RS485 Protocol Notes

Everything we know about the highway LED matrix panel and its protocol.
Source document: `led_screen_docs/RS485.pdf`, vendor test app: `led_screen_docs/test.exe`.

## 1. Identification

| Item | Value |
| ---- | ----- |
| Brand / vendor | (not stated in the protocol doc) |
| Model / part number | (to be confirmed from the panel nameplate) |
| Panel size (pixels, modules) | (to be confirmed) |
| Controller card inside the panel | (photo: `docs/photos/panel_controller.jpg`) |
| Supplier / installer contact | |

## 2. Electrical / serial settings

| Item | Value |
| ---- | ----- |
| Baud rate | **9600** |
| Data bits / parity / stop bits | **8 / N / 1** |
| Addressing | Screen number is **fixed at 0x00** (no multi-drop addressing) |
| Termination resistor fitted (120R)? | to be confirmed on the bench |
| Wiring | A/D+ -> IRIV "A", B/D- -> IRIV "B", GND -> IRIV GND |

## 3. Protocol

### Request frame

```
7E 08 | 00 | CMD | RESP | DATA ... | XOR
head    scr   cmd   resp            checksum
```

| Field | Size | Meaning |
| ----- | ---- | ------- |
| head | 2 | fixed `7E 08` |
| scr | 1 | screen number, fixed `00` |
| CMD | 1 | `0x01` message, `0x02` brightness |
| RESP | 1 | `0x01` = panel must reply, `0x00` = fire and forget |
| DATA | n | command specific (below) |
| XOR | 1 | XOR of every byte from `7E` to the last data byte |

### Command 0x01 - message data

```
save(1) speed(1) len1(1) text1(len1) len2(1) text2(len2)
```

- `save`: `0x00` = not persisted (plates must not survive power cycles), `0x01` = saved
- `speed`: `0x00` fastest .. `0x09` slowest (only matters when text is wider than the screen)
- `text1`/`text2`: ASCII, **two text fields exist** - see open questions

### Command 0x02 - brightness data

```
info_len(1) level(1)      info_len = 0x01, level = 0x00 (darkest) .. 0x07 (brightest)
```

### Reply frame (only when RESP = 0x01)

```
7E 08 01 CMD STATUS XOR      STATUS: 0x30 = ok, 0x31 = checksum error
```

### Annotated example - show "S1994"

```
offset  bytes                          meaning
------  -----------------------------  --------------------------------
0x00    7E 08                          start sign (fixed)
0x02    00                             screen number (fixed)
0x03    01                             command: message
0x04    01                             response required
0x05    00                             save = no
0x06    00                             speed = fastest
0x07    05                             text 1 length = 5
0x08    53 31 39 39 34                 "S1994" (ASCII)
0x0D    00                             text 2 length = 0
0x0E    25                             XOR checksum
```

Other verified frames:

| Action | Frame |
| ------ | ----- |
| clear (single space) | `7E 08 00 01 01 00 00 01 20 00 57` |
| brightness 7 | `7E 08 00 02 01 01 07 73` |
| show, no response required | `7E 08 00 01 00 00 00 05 53 31 39 39 34 00 24` |

## 4. Open questions (to confirm on the bench)

1. **Second text field** - what does the panel do with field 2 (second line?
   alternate message?) and does it accept an empty field 2? Fallbacks:
   `PANEL_SECOND_TEXT = " "` or the same plate in settings.toml.
2. **Clear** - display a single space is the assumed clear. If 1-char
   messages are rejected, try the empty message `7E 08 00 01 01 00 00 00 00 76`.
3. **Replies** - does the panel really answer with `7E 08 01 .. 30 ..`? If it
   never replies, set `PANEL_RESPONSE_REQUIRED = 0` (harmless either way).
4. **Brightness persistence** - does brightness survive a power cycle?

## 5. Captures

Capture files produced by `tools/sniff_rs485.py` live in `captures/`.
If we ever sniff the vendor software, list files here:

| File | Action performed | Notes |
| ---- | ---------------- | ----- |

## 6. Reference material

- `led_screen_docs/RS485.pdf` - protocol document (source of everything above)
- `led_screen_docs/test.exe` - vendor Windows test app (Delphi; labels: send/clear/save/bright/speed)

## 7. Status checklist

- [x] Protocol documented (this file)
- [x] `_encode_show()` / `_encode_clear()` implemented in `firmware/panel.py`
- [x] Bench tool ready: `tools/panel_test.py`
- [ ] Bench test from PC OK (panel shows text + ACK)
- [ ] Open questions in section 4 answered
- [ ] On-controller test OK (`PANEL_DRY_RUN = 0`)
- [ ] End-to-end test with the camera OK
