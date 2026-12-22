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
| Termination resistor | IRIV 120R switch ON only if it is the last device on the bus |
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

### Command 0x01 - message data (two lines)

```
save(1) speed(1) len1(1) text1(len1) len2(1) text2(len2)
```

- `save`: `0x00` = not persisted, `0x01` = saved (plates must use `0x00`)
- `speed`: `0x00` fastest .. `0x09` slowest
- The two text fields render as two LINES on the display. Verified on the
  real panel: our first test put the plate in `text1` and it appeared on the
  **top line**; an empty `text2` was accepted.
- Firmware mapping (default): line 1 = `PANEL_HEADER_TEXT`,
  line 2 = plate / idle message. Invertible with `PANEL_HEADER_ON_TOP = 0`.
- Unused lines carry a single space so every frame rewrites both lines.

### Command 0x02 - brightness data

```
info_len(1) level(1)      info_len = 0x01, level = 0x00 (darkest) .. 0x07 (brightest)
```

### Reply frame (only when RESP = 0x01)

```
7E 08 01 CMD STATUS XOR      STATUS: 0x30 = ok, 0x31 = checksum error
```

### Verified frames (as produced by firmware/panel.py)

| Action | Frame |
| ------ | ----- |
| show "S1994" (line1 blank, line2 plate) | `7E 08 00 01 01 00 00 01 20 05 53 31 39 39 34 04` |
| show "S1994" + header "WELCOME" | `7E 08 00 01 01 00 00 07 57 45 4C 43 4F 4D 45 05 53 31 39 39 34 78` |
| show with `PANEL_HEADER_ON_TOP = 0` | `7E 08 00 01 01 00 00 05 53 31 39 39 34 07 57 45 4C 43 4F 4D 45 78` |
| show "S1994" with `PANEL_CENTER_CHARS = 16` | `7E 08 00 01 01 00 00 01 20 0A 20 20 20 20 20 53 31 39 39 34 2B` |
| idle `"(No Plate)"` | `7E 08 00 01 01 00 00 01 20 0A 28 4E 6F 20 50 6C 61 74 65 29 11` |
| clear (space on both lines) | `7E 08 00 01 01 00 00 01 20 01 20 76` |
| brightness 7 | `7E 08 00 02 01 01 07 73` |

## 4. Open questions / tuning

1. **Horizontal centring** - the protocol has no alignment command. Firmware
   pads with leading spaces (`PANEL_CENTER_CHARS`); tune the number of
   characters per line by eye. If the vendor `test.exe` turns out to have
   alignment options, sniffing it (`tools/sniff_rs485.py`) may reveal an
   extended command.
2. **Vertical position** - assumed two lines (text1 top, text2 bottom),
   matches the first on-panel observation. Confirm with:
   `tools/panel_test.py show "S1994" --second "TOP"` and the reverse.
3. **Replies** - if the panel never answers, set `PANEL_RESPONSE_REQUIRED = 0`.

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
- [x] On-controller test OK (plate displayed from the ANPR test payload)
- [ ] Open questions in section 4 answered
- [ ] End-to-end test with the camera OK
