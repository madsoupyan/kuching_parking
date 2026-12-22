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
    * text  : ASCII. The protocol has TWO text fields; the plate goes into
              field 1. Field 2 content is PANEL_SECOND_TEXT (default empty;
              see OPEN QUESTIONS below).

Brightness data (CMD 0x02):

    info_len(1) level(1)     level 0x00 (darkest) .. 0x07 (brightest)

Reply frame (sent when RESP = 0x01):

    7E 08 01 CMD STATUS XOR      STATUS: 0x30 = ok, 0x31 = checksum error

OPEN QUESTIONS (confirm on the bench with tools/panel_test.py)
--------------------------------------------------------------
1. Field 2: does the panel accept an empty second text field, and what does
   it do with it (second line? alternate message?). If it needs content,
   set PANEL_SECOND_TEXT in settings.toml (e.g. a space, or the plate again).
2. Clear: there is no dedicated clear command; a single space is displayed.
   If the panel rejects 1-char messages, send an empty message instead
   (test frame: 7E 08 00 01 01 00 00 00 00 76).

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

# Most plates are <= 10 characters; this is a safety limit for the display.
MAX_TEXT_CHARS = 16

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

    def __init__(self, uart, log, dry_run=True, response_required=True, second_text="", reply_timeout=0.5):
        """
        :param uart: an open busio.UART (IRIV: board.TX = GP24, board.RX = GP25)
        :param log: logger.Logger instance
        :param dry_run: True = log frames only, do not transmit
        :param response_required: True = ask the panel to reply (RESP = 0x01)
        :param second_text: content for the protocol's second text field
        :param reply_timeout: seconds to wait for a reply after transmitting
        """
        self._uart = uart
        self._log = log
        self._dry_run = dry_run
        self._response_required = response_required
        self._second_text = second_text or ""
        self._reply_timeout = reply_timeout

    # ------------------------------------------------------------------ #
    # Public API used by main.py
    # ------------------------------------------------------------------ #
    def show(self, text):
        """Display `text` (the plate). Returns True on success."""
        text = (text or "").strip()
        if not text:
            self._log.warning("PANEL", "show() called with empty text - ignored")
            return False
        if len(text) > MAX_TEXT_CHARS:
            self._log.warning(
                "PANEL", "text %r is %d chars - truncating to %d" % (text, len(text), MAX_TEXT_CHARS)
            )
            text = text[:MAX_TEXT_CHARS]
        return self._transmit(self._encode_message(text), "SHOW %r" % text)

    def clear(self):
        """Blank the display (single space; the protocol has no clear command)."""
        return self._transmit(self._encode_message(" "), "CLEAR")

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
    # Frame encoding
    # ------------------------------------------------------------------ #
    def _encode_message(self, text):
        first = text.encode("ascii", "replace")
        second = self._second_text.encode("ascii", "replace")
        data = bytearray([_SAVE_DISABLED, _SPEED_FASTEST, len(first)])
        data += first
        data.append(len(second))
        data += second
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
