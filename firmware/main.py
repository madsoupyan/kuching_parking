# SPDX-License-Identifier: MIT
"""
main.py -- Milesight ANPR camera -> Cytron IRIV IO Controller -> RS485 LED panel.

    camera  --HTTP POST /lpr (JSON)-->  IRIV  --RS485-->  LED matrix panel

The controller extracts the "plate" field from the camera payload, sends it
to the panel and clears the panel again when no new plate has arrived for
PANEL_CLEAR_TIMEOUT_S seconds.

Hardware : Cytron IRIV IO Controller (RP2350A, W5500 Ethernet, isolated RS485)
Firmware : CircuitPython 10.x
Config   : settings.toml in the root of the CIRCUITPY drive
Logs     : serial console over USB-C at 115200 baud (Thonny, screen, picocom)

Deploy: copy main.py, panel.py, logger.py and settings.toml to the CIRCUITPY
drive (tools/deploy.sh does this), plus adafruit_httpserver into CIRCUITPY/lib.
"""

import gc
import json
import os
import time

import board
import busio
import digitalio

import adafruit_connection_manager
from adafruit_wiznet5k.adafruit_wiznet5k import WIZNET5K
from adafruit_httpserver import GET, NO_REQUEST, POST, Request, Response, Server

import logger
from panel import Panel

FW_VERSION = "0.1.0"


# --------------------------------------------------------------------------- #
# settings.toml helpers
# --------------------------------------------------------------------------- #
def env_str(name, default):
    value = os.getenv(name)
    return default if value is None else str(value)


def env_int(name, default):
    try:
        return int(float(os.getenv(name, default)))
    except (TypeError, ValueError):
        return default


def env_float(name, default):
    try:
        return float(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


def env_bool(name, default):
    value = os.getenv(name)
    if value is None:
        return default
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def env_ip(name, default):
    """'192.168.1.50' -> (192, 168, 1, 50)"""
    raw = env_str(name, default)
    parts = raw.split(".")
    if len(parts) == 4:
        try:
            address = tuple(int(p) for p in parts)
            if all(0 <= p <= 255 for p in address):
                return address
        except ValueError:
            pass
    raise ValueError("settings.toml: %s = '%s' is not a valid IPv4 address" % (name, raw))


# --------------------------------------------------------------------------- #
# Status LED (onboard user LED, GP29)
# --------------------------------------------------------------------------- #
class StatusLed:
    """Blinks at boot and pulses on every plate event (field debugging aid)."""

    def __init__(self, log, pulse_s=2.0):
        self._log = log
        self._pulse_s = pulse_s
        self._off_at = None
        try:
            self._led = digitalio.DigitalInOut(board.LED)
            self._led.switch_to_output(False)
        except Exception as exc:
            self._log.warning("SYS", "user LED unavailable: %s" % exc)
            self._led = None

    def blink(self, times=3, on_s=0.1, off_s=0.15):
        """Blocking blink, used only during boot."""
        if self._led is None:
            return
        for _ in range(times):
            self._led.value = True
            time.sleep(on_s)
            self._led.value = False
            time.sleep(off_s)

    def pulse(self):
        """Turn the LED on for a moment (called on every plate event)."""
        if self._led is None:
            return
        self._led.value = True
        self._off_at = time.monotonic() + self._pulse_s

    def update(self):
        """Non-blocking: switch the LED off when the pulse time has passed."""
        if self._led is not None and self._off_at is not None and time.monotonic() >= self._off_at:
            self._led.value = False
            self._off_at = None


# --------------------------------------------------------------------------- #
# Ethernet (W5500)
# --------------------------------------------------------------------------- #
def init_network(log, use_dhcp):
    """Initialize the W5500. Retries forever so a bad cable at boot is not fatal."""
    cs = digitalio.DigitalInOut(board.W5500_CS)
    reset = digitalio.DigitalInOut(board.W5500_RST)
    spi = busio.SPI(board.SCK, MOSI=board.MOSI, MISO=board.MISO)

    log.info("NET", "initializing W5500 (hardware reset takes ~5 s) ...")
    while True:
        try:
            eth = WIZNET5K(spi, cs, reset=reset, is_dhcp=use_dhcp, hostname="lpr-led")
            if not use_dhcp:
                eth.ifconfig = (
                    env_ip("NET_IP", "192.168.1.50"),
                    env_ip("NET_SUBNET", "255.255.255.0"),
                    env_ip("NET_GATEWAY", "192.168.1.1"),
                    env_ip("NET_DNS", "8.8.8.8"),
                )
            ip, subnet, gateway, dns = (eth.pretty_ip(x) for x in eth.ifconfig)
            log.info(
                "NET",
                "chip=%s mac=%s mode=%s"
                % (eth.chip, WIZNET5K.pretty_mac(eth.mac_address), "DHCP" if use_dhcp else "static"),
            )
            log.info(
                "NET",
                "ip=%s netmask=%s gateway=%s dns=%s link=%s"
                % (ip, subnet, gateway, dns, "UP" if eth.link_status else "DOWN"),
            )
            return eth
        except Exception as exc:
            log.error("NET", "ethernet init failed: %s - retrying in 5 s" % exc)
            time.sleep(5)


# --------------------------------------------------------------------------- #
# Hardware watchdog (optional, disabled by default)
# --------------------------------------------------------------------------- #
def setup_watchdog(log, timeout_s):
    if timeout_s <= 0:
        return None
    try:
        from microcontroller import watchdog

        watchdog.timeout = timeout_s
        log.info("SYS", "hardware watchdog enabled (%d s)" % timeout_s)
        return watchdog
    except Exception as exc:
        log.warning("SYS", "could not enable watchdog: %s" % exc)
        return None


# --------------------------------------------------------------------------- #
# What is currently shown on the panel
# --------------------------------------------------------------------------- #
class DisplayState:
    def __init__(self):
        self.plate = None
        self.shown_at = 0.0
        self.active = False
        self.idle_shown = False

    def mark_shown(self, plate, now):
        self.plate = plate
        self.shown_at = now
        self.active = True
        self.idle_shown = False

    def mark_idle(self):
        self.plate = None
        self.active = False
        self.idle_shown = True

    def mark_cleared(self):
        self.plate = None
        self.active = False
        self.idle_shown = False


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main():
    # ------------------------------------------------------------------ boot
    log = logger.Logger()
    log.set_level_by_name(env_str("LOG_LEVEL", "INFO"))
    try:
        cp_version = os.uname().version
    except Exception:
        cp_version = "unknown"
    log.info("BOOT", "kuching-lpr-led v%s starting (CircuitPython %s)" % (FW_VERSION, cp_version))
    log.info("SYS", "free memory: %d bytes" % gc.mem_free())

    led = StatusLed(log)
    led.blink(3)  # "I am alive"

    # --------------------------------------------------------------- network
    eth = init_network(log, env_bool("NET_USE_DHCP", False))
    socket_pool = adafruit_connection_manager.get_radio_socketpool(eth)

    # --------------------------------------------------------- RS485 / panel
    panel_baud = env_int("PANEL_BAUDRATE", 9600)
    panel_dry_run = env_bool("PANEL_DRY_RUN", True)
    panel_response = env_bool("PANEL_RESPONSE_REQUIRED", True)
    panel_header_text = env_str("PANEL_HEADER_TEXT", "")
    panel_idle_text = env_str("PANEL_IDLE_TEXT", "")
    uart = busio.UART(board.TX, board.RX, baudrate=panel_baud, timeout=0)
    panel = Panel(
        uart,
        log,
        dry_run=panel_dry_run,
        response_required=panel_response,
        header_on_top=env_bool("PANEL_HEADER_ON_TOP", True),
        center_chars=env_int("PANEL_CENTER_CHARS", 0),
        reply_timeout=env_float("PANEL_REPLY_TIMEOUT_S", 0.3),
    )
    log.info(
        "PANEL",
        "RS485 up: %d baud 8N1 dry_run=%s header=%r idle=%r (A/B/GND -> panel; 120R termination on for last device)"
        % (panel_baud, panel_dry_run, panel_header_text, panel_idle_text),
    )
    if panel_dry_run:
        log.warning(
            "PANEL",
            "dry run: frames are only logged - set PANEL_DRY_RUN = 0 after the bench test (tools/panel_test.py)",
        )
    panel_brightness = env_int("PANEL_BRIGHTNESS", -1)
    if 0 <= panel_brightness <= 7:
        panel.set_brightness(panel_brightness)
    elif panel_brightness != -1:
        log.warning("PANEL", "PANEL_BRIGHTNESS=%s out of range 0..7 - ignored" % panel_brightness)

    # ------------------------------------------------------------ HTTP server
    http_port = env_int("HTTP_PORT", 8080)
    http_path = env_str("HTTP_PATH", "/lpr")
    clear_timeout_s = env_int("PANEL_CLEAR_TIMEOUT_S", 10)

    display = DisplayState()
    stats = {"requests": 0, "plates": 0, "errors": 0}
    poll_anchor = [0.0]  # set just before server.poll(), used by the timing logs

    # Boot display: show the idle message when configured, otherwise blank.
    if panel_idle_text:
        panel.show(panel_idle_text)
        display.idle_shown = True
        log.info("PANEL", "boot: showing idle message %r" % panel_idle_text)
    else:
        panel.clear()

    server = Server(socket_pool, debug=False)
    server.request_buffer_size = 4096  # faster receive for larger payloads
    server.socket_timeout = 1  # cap per-read stalls (1 s is plenty on a LAN)

    @server.route(http_path, POST)
    def lpr_endpoint(request: Request):
        """Milesight LPR JSON lands here."""
        stats["requests"] += 1
        client = request.client_address[0] if request.client_address else "?"
        raw = request.body or b""
        log.debug(
            "HTTP",
            "POST %s from %s: %d bytes (body ready %.2f s after accept)"
            % (request.path, client, len(raw), time.monotonic() - poll_anchor[0]),
        )
        log.debug("HTTP", "body starts: %s" % repr(raw[:160]))

        try:
            data = json.loads(raw) if raw else None
        except Exception as exc:
            stats["errors"] += 1
            log.error(
                "HTTP",
                "invalid JSON from %s (%d bytes): %s | body starts: %s"
                % (client, len(raw), exc, repr(raw[:80])),
            )
            return Response(request, "bad-json", content_type="text/plain")

        if not isinstance(data, dict):
            stats["errors"] += 1
            log.error("HTTP", "payload from %s is not a JSON object: %s" % (client, repr(raw[:80])))
            return Response(request, "bad-json", content_type="text/plain")

        plate = data.get("plate")
        plate = str(plate).strip() if plate is not None else ""
        if not plate:
            stats["errors"] += 1
            keys = ", ".join(list(data.keys())[:20])
            log.warning("HTTP", "payload from %s has no 'plate' field (keys: %s)" % (client, keys))
            if panel_idle_text and not display.active and not display.idle_shown:
                panel.show(panel_idle_text)
                display.mark_idle()
                log.info("PANEL", "event without plate - showing idle message %r" % panel_idle_text)
            return Response(request, "no-plate", content_type="text/plain")

        camera_time = str(data.get("time") or data.get("time_msec") or "-")
        plate_type = str(data.get("type") or "-")
        direction = str(data.get("direction") or "-")
        stats["plates"] += 1
        log.info(
            "LPR",
            "plate=%r type=%s direction=%s camera_time=%s from %s"
            % (plate, plate_type, direction, camera_time, client),
        )

        now = time.monotonic()
        if display.active and plate == display.plate:
            # Same plate again while it is still shown: ignore duplicates and
            # just keep the plate up for longer.
            display.shown_at = now
            log.info("PANEL", "%r already displayed - extending timer (%d s)" % (plate, clear_timeout_s))
        elif panel.show(plate, header=panel_header_text):
            display.mark_shown(plate, now)
            led.pulse()
            log.info("PANEL", "displaying %r - will clear after %d s without a new plate" % (plate, clear_timeout_s))
        else:
            stats["errors"] += 1

        return Response(request, "OK", content_type="text/plain")

    @server.route("/health", GET)
    def health_endpoint(request: Request):
        body = "ok uptime=%s reqs=%d plates=%d errors=%d shown=%r free=%d" % (
            logger.format_duration(time.monotonic()),
            stats["requests"],
            stats["plates"],
            stats["errors"],
            display.plate,
            gc.mem_free(),
        )
        return Response(request, body, content_type="text/plain")

    ip_str = eth.pretty_ip(eth.ip_address)
    while True:
        try:
            server.start(ip_str, http_port)
            break
        except Exception as exc:
            log.error("HTTP", "cannot start server on %s:%d: %s - retrying in 5 s" % (ip_str, http_port, exc))
            time.sleep(5)

    log.info(
        "HTTP",
        "listening on http://%s:%d%s (health check: http://%s:%d/health)"
        % (ip_str, http_port, http_path, ip_str, http_port),
    )
    log.info(
        "BOOT", "ready - set the Milesight camera to POST LPR data to http://%s:%d%s" % (ip_str, http_port, http_path)
    )

    watchdog = setup_watchdog(log, env_int("WATCHDOG_TIMEOUT_S", 0))

    # -------------------------------------------------------------- main loop
    last_heartbeat = time.monotonic()
    while True:
        poll_anchor[0] = time.monotonic()
        result = NO_REQUEST
        try:
            result = server.poll()
        except Exception as exc:
            stats["errors"] += 1
            log.error("HTTP", "request error: %s (continuing)" % exc)
            gc.collect()
        if result != NO_REQUEST:
            poll_elapsed = time.monotonic() - poll_anchor[0]
            if poll_elapsed >= 1.0:
                log.info("HTTP", "request took %.2f s server-side (receive+handle+send)" % poll_elapsed)
            else:
                log.debug("HTTP", "request took %.2f s server-side" % poll_elapsed)

        now = time.monotonic()

        # After the idle time: show the idle message, or blank the panel.
        if display.active and (now - display.shown_at) >= clear_timeout_s:
            if panel_idle_text:
                panel.show(panel_idle_text)
                display.mark_idle()
                log.info("PANEL", "idle for %d s - showing idle message %r" % (clear_timeout_s, panel_idle_text))
            elif panel.clear():
                display.mark_cleared()
                log.info("PANEL", "idle for %d s - display cleared" % clear_timeout_s)
            else:
                display.mark_cleared()
                log.warning("PANEL", "idle for %d s - clear command failed (see above)" % clear_timeout_s)

        led.update()

        # Periodic heartbeat: uptime, counters, memory, link health.
        if now - last_heartbeat >= 60:
            last_heartbeat = now
            try:
                eth.maintain_dhcp_lease()
            except Exception as exc:
                log.warning("NET", "DHCP lease maintenance failed: %s" % exc)
            if not eth.link_status:
                log.warning("NET", "ethernet link is DOWN")
            gc.collect()
            log.info(
                "SYS",
                "heartbeat: uptime=%s http=%d plates=%d errors=%d free_mem=%d last_shown=%r"
                % (
                    logger.format_duration(now),
                    stats["requests"],
                    stats["plates"],
                    stats["errors"],
                    gc.mem_free(),
                    display.plate,
                )
            )

        if watchdog is not None:
            watchdog.feed()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        import traceback

        traceback.print_exception(exc)
        print("FATAL: main() crashed - fix the problem and save a file to reload.")
        while True:
            time.sleep(10)
