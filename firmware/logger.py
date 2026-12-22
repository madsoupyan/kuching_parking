# SPDX-License-Identifier: MIT
"""
logger.py -- tiny timestamped logger for CircuitPython.

CircuitPython has no `logging` module, so this is a small, dependency-free
replacement. Log lines go to the serial console (USB-C), visible in Thonny
or with e.g. `screen /dev/ttyACM0 115200`.

Line format:
    [T+00:00:12.345] [INFO ] [HTTP ] listening on http://192.168.1.50:8080/lpr
     ^ time since boot ^ level ^ tag  ^ message
"""

import time

DEBUG = 10
INFO = 20
WARNING = 30
ERROR = 40

_LEVEL_NAMES = {DEBUG: "DEBUG", INFO: "INFO", WARNING: "WARN", ERROR: "ERROR"}
_NAME_TO_LEVEL = {
    "DEBUG": DEBUG,
    "INFO": INFO,
    "WARN": WARNING,
    "WARNING": WARNING,
    "ERROR": ERROR,
    "ERR": ERROR,
}


def format_duration(seconds):
    """1234.5 -> '20m34s' (compact format, used for uptime reporting)."""
    seconds = int(seconds)
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days:
        return "%dd%02dh%02dm" % (days, hours, minutes)
    if hours:
        return "%dh%02dm%02ds" % (hours, minutes, secs)
    if minutes:
        return "%dm%02ds" % (minutes, secs)
    return "%ds" % secs


def hexdump(data, max_bytes=64):
    """Bytes to '10 02 0A  |...|' text; truncates long buffers for logs."""
    if data is None:
        return "<none>"
    data = bytes(data)
    view = data[:max_bytes]
    text = "%s  |%s|" % (
        " ".join("%02X" % byte for byte in view),
        "".join(chr(byte) if 32 <= byte < 127 else "." for byte in view),
    )
    if len(data) > max_bytes:
        text += " ...(+%d bytes)" % (len(data) - max_bytes)
    return text


class Logger:
    """Level-filtered logger. Create one in main.py and share it around."""

    def __init__(self, level=INFO):
        self._level = level

    @property
    def level(self):
        return self._level

    def set_level_by_name(self, name):
        """Set level from a settings.toml string (DEBUG/INFO/WARN/ERROR)."""
        self._level = _NAME_TO_LEVEL.get(str(name).strip().upper(), INFO)

    def log(self, level, tag, message):
        if level < self._level:
            return
        print("[T+%s] [%-5s] [%-5s] %s" % (_timestamp(), _LEVEL_NAMES[level], tag, message))

    def debug(self, tag, message):
        self.log(DEBUG, tag, message)

    def info(self, tag, message):
        self.log(INFO, tag, message)

    def warning(self, tag, message):
        self.log(WARNING, tag, message)

    def error(self, tag, message):
        self.log(ERROR, tag, message)


def _timestamp():
    """Monotonic clock as T+HH:MM:SS.mmm (resets when the board reboots)."""
    total = time.monotonic()
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, seconds = divmod(rem, 60)
    stamp = "%02d:%02d:%06.3f" % (int(hours), int(minutes), seconds)
    if int(days) >= 1:
        stamp = "%dd+%s" % (int(days), stamp)
    return stamp
