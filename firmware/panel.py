# SPDX-License-Identifier: MIT
"""
panel.py -- RS485 driver for the LED matrix panel.

PROTOCOL
--------
"LED Display screen RS485 communication protocol" (led_screen_docs/RS485.pdf).
Serial parameters: 9600, N, 8, 1.

Request frame:

    7E 08 | 00 | CMD | RESP | DATA ... | XOR
    head    scr   cmd   resp            checksum

    * head : fixed 7E 08
    * scr  : screen number, fixed 00 in this protocol
    * CMD  : 0x01 = message, 0x02 = brightness
    * RESP : 0x01 = panel replies, 0x00 = fire and forget
    * XOR  : XOR of every byte from 7E up to the last data byte

Message data (CMD 0x01):

    save(1) speed(1) len1(1) text1(len1) len2(1) text2(len2)

    * save  : 0x00 = do not save (plates must not survive a power cycle)
    * speed : 0x00 fastest .. 0x09 slowest (only matters when the text is
              longer than the screen)
    * text  : ASCII. The panel renders the two text fields as two LINES.
              Firmware mapping:
                  line 1 (text1) = header message (PANEL_HEADER_TEXT)
                  line 2 (text2) = plate / idle message
              Set PANEL_HEADER_ON_TOP = 0 to swap the two lines.
    * unused lines carry a single space, so every frame rewrites both lines.

Brightness data (CMD 0x02):

    info_len(1) level(1)     level 0x00 (darkest) .. 0x07 (brightest)

Reply frame (sent when RESP = 0x01):

    7E 08 01 CMD STATUS XOR      STATUS: 0x30 = ok, 0x31 = checksum error

LAYOUT NOTES
------------
* The protocol has no alignment command. If the panel left-aligns the text
  and you want it centred, set PANEL_CENTER_CHARS to the number of
  characters that fit per line; the driver pads with leading spaces
  (tune the value by eye, e.g. 16, 20, 24...).
* "Clear" is a message with a single space on every line.

WIRING (the IRIV has automatic RS485 direction control, no DE pin needed)
--------------------------------------------------------------------------
    IRIV "A"   <-> panel "A"  (some panels label it "D+")
    IRIV "B"   <-> panel "B"  (some panels label it "D-")
    IRIV "GND" <-> panel "GND" (recommended, improves noise immunity)
    Turn ON the IRIV 120R termination switch only when the IRIV sits at one
    end of the RS485 bus. Same for the panel's termination jumper.
"""

import time

import logger

# Most plates are <= 10 characters; this is a safety limit per line.
MAX_TEXT_CHARS = 16

# Placeholder for an unused display line.
_BLANK = " "

# Quiet time after the last received byte before a reply is considered done.
_INTER_BYTE_GAP_S = 0.05

# Protocol constants.
_HEAD = b"\x7e\x08"
_SCREEN_NUMBER = 0x00
_CMD_MESSAGE = 0x01
_CMD_BRIGHTNESS = 0x02
_REPLY_SIGN = 0x01
_STATUS_OK = 0x30
_STATUS_CHECK_ERROR = 0x31

_SPEED_FASTEST = 0x00
_SAVE_DISABLED = 0x00
_BRIGHTNESS_INFO_LEN = 0x01


def xor_checksum(data):
    """XOR of all bytes in `data` (the protocol's only checksum)."""
    checksum = 0
    for byte in data:
        checksum ^= byte
    return checksum


def describe_reply(reply):
    """Human readable interpretation of a panel reply frame."""
    if len(reply) < 5 or reply[0:2] != _HEAD or reply[2] != _REPLY_SIGN:
        return "unexpected reply (not a valid frame?)"
    status = reply[4]
    if status == _STATUS_OK:
        text = "ACK ok"
    elif status == _STATUS_CHECK_ERROR:
        text = "ACK checksum error"
    else:
        text = "ACK unknown status 0x%02X" % status
    checksum = 0
    for byte in reply[:-1]:
        checksum ^= byte
    if checksum != reply[-1]:
        text += " (reply XOR invalid)"
    return text


class Panel:
    """High level RS485 driver for the LED matrix panel."""

    def __init__(
        self,
        uart,
        log,
        dry_run=True,
        response_required=True,
        header_on_top=True,
        center_chars=0,
        reply_timeout=0.3,
    ):
        """
        :param uart: an open busio.UART (IRIV: board.TX = GP24, board.RX = GP25)
        :param log: logger.Logger instance
        :param dry_run: True = log frames only, do not transmit
        :param response_required: True = ask the panel to reply (RESP = 0x01)
        :param header_on_top: True = header line above the plate line
        :param center_chars: >0 = pad lines with spaces to centre them
        :param reply_timeout: seconds to wait for a reply after transmitting
        """
        self._uart = uart
        self._log = log
        self._dry_run = dry_run
        self._response_required = response_required
        self._header_on_top = header_on_top
        self._center_chars = max(0, int(center_chars or 0))
        self._reply_timeout = reply_timeout

    # ------------------------------------------------------------------ #
    # Public API used by main.py
    # ------------------------------------------------------------------ #
    def show(self, text, header=""):
        """Display `text` (the plate) and optionally a `header` message."""
        text = self._sanitize(text)
        header = self._sanitize(header)
        if not text and not header:
            return self.clear()
        if self._header_on_top:
            first, second = self._render(header), self._render(text)
        else:
            first, second = self._render(text), self._render(header)
        what = "SHOW %r" % text if not header else "SHOW %r (header %r)" % (text, header)
        return self._transmit(self._encode_message(first, second), what)

    def clear(self):
        """Blank every line of the display."""
        return self._transmit(self._encode_message(_BLANK, _BLANK), "CLEAR")

    def set_brightness(self, level):
        """Set panel brightness, 0 (darkest) .. 7 (brightest)."""
        if not 0 <= level <= 7:
            self._log.warning("PANEL", "brightness %s out of range 0..7 - ignored" % level)
            return False
        return self._transmit(self._encode_brightness(level), "BRIGHTNESS %d" % level)

    def read_reply(self, timeout=None):
        """Return bytes the panel sent back (ACK etc.), b'' if none."""
        if self._uart is None:
            return b""
        timeout = self._reply_timeout if timeout is None else timeout
        deadline = time.monotonic() + timeout
        data = bytearray()
        while time.monotonic() < deadline:
            chunk = self._uart.read(64)
            if chunk:
                data.extend(chunk)
                deadline = time.monotonic() + _INTER_BYTE_GAP_S
            else:
                time.sleep(0.005)
        return bytes(data)

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    def _sanitize(self, value):
        value = (value or "").strip()
        if len(value) > MAX_TEXT_CHARS:
            self._log.warning(
                "PANEL", "text %r is %d chars - truncating to %d" % (value, len(value), MAX_TEXT_CHARS)
            )
            value = value[:MAX_TEXT_CHARS]
        return value

    def _render(self, text):
        """Centre (optionally) and use a space placeholder for empty lines."""
        if not text:
            return _BLANK
        if self._center_chars and len(text) < self._center_chars:
            pad = (self._center_chars - len(text)) // 2
            if pad > 0:
                return (" " * pad) + text
        return text

    # ------------------------------------------------------------------ #
    # Frame encoding
    # ------------------------------------------------------------------ #
    def _encode_message(self, first, second):
        first_bytes = first.encode("ascii", "replace")
        second_bytes = second.encode("ascii", "replace")
        data = bytearray([_SAVE_DISABLED, _SPEED_FASTEST, len(first_bytes)])
        data += first_bytes
        data.append(len(second_bytes))
        data += second_bytes
        return self._frame(_CMD_MESSAGE, data)

    def _encode_brightness(self, level):
        return self._frame(_CMD_BRIGHTNESS, bytearray([_BRIGHTNESS_INFO_LEN, level]))

    def _frame(self, command, data):
        frame = bytearray(_HEAD)
        frame.append(_SCREEN_NUMBER)
        frame.append(command)
        frame.append(0x01 if self._response_required else 0x00)
        frame += data
        frame.append(xor_checksum(frame))
        return bytes(frame)

    # ------------------------------------------------------------------ #
    # Transport
    # ------------------------------------------------------------------ #
    def _transmit(self, frame, what):
        try:
            if self._dry_run:
                self._log.info(
                    "PANEL",
                    "DRY-RUN %s: would send %d bytes | %s" % (what, len(frame), logger.hexdump(frame)),
                )
                return True
            written = self._uart.write(frame)
            self._log.info("PANEL", "TX %s: %s bytes | %s" % (what, written, logger.hexdump(frame)))
            self._log_reply(self.read_reply())
            return True
        except Exception as exc:  # keep the controller alive no matter what
            self._log.error("PANEL", "TX failed for %s: %s" % (what, exc))
            return False

    def _log_reply(self, reply):
        if not reply:
            if self._response_required:
                self._log.debug(
                    "PANEL", "no reply from panel (check wiring, or set PANEL_RESPONSE_REQUIRED = 0)"
                )
            return
        description = describe_reply(reply)
        if description == "ACK ok":
            self._log.debug("PANEL", "RX %d bytes: %s | %s" % (len(reply), description, logger.hexdump(reply)))
        else:
            self._log.warning("PANEL", "RX %d bytes: %s | %s" % (len(reply), description, logger.hexdump(reply)))
