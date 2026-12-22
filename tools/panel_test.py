#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Bench tool for the highway LED matrix panel (RS485).

Speaks the panel's documented protocol (led_screen_docs/RS485.pdf) directly,
so the panel can be fully tested from a PC before the controller firmware
transmits to it.

Requires pyserial:  python3 -m pip install pyserial

Examples:
    python3 tools/panel_test.py --list
    python3 tools/panel_test.py --port /dev/ttyUSB0 show S1994
    python3 tools/panel_test.py --port /dev/ttyUSB0 show S1994 --second " "
    python3 tools/panel_test.py --port /dev/ttyUSB0 clear
    python3 tools/panel_test.py --port /dev/ttyUSB0 brightness 7
    python3 tools/panel_test.py --port /dev/ttyUSB0 raw "7E 08 00 01 00 00 00 05 53 31 39 39 34 00 24"

Wire the adapter to the panel's RS485 A/B/GND (swap A and B if the panel
stays silent). Only touch the low-voltage RS485 terminals.
"""

import argparse
import sys
import time

try:
    import serial
    from serial.tools import list_ports
except ImportError:
    sys.exit("pyserial is missing.  Install it with:  python3 -m pip install pyserial")

HEAD = b"\x7e\x08"
SCREEN = 0x00
CMD_MESSAGE = 0x01
CMD_BRIGHTNESS = 0x02
STATUS_OK = 0x30
STATUS_CHECK_ERROR = 0x31


def xor_checksum(data):
    checksum = 0
    for byte in data:
        checksum ^= byte
    return checksum


def frame(command, data, response_required=True):
    """Build a request frame: 7E 08 | 00 | CMD | RESP | DATA | XOR"""
    body = bytearray(HEAD)
    body.append(SCREEN)
    body.append(command)
    body.append(0x01 if response_required else 0x00)
    body += data
    body.append(xor_checksum(body))
    return bytes(body)


def message_data(text, second_text="", save=False, speed=0):
    """Data payload of command 0x01: save speed len1 text1 len2 text2"""
    first = text.encode("ascii", "replace")
    second = second_text.encode("ascii", "replace")
    data = bytearray([0x01 if save else 0x00, speed, len(first)])
    data += first
    data.append(len(second))
    data += second
    return bytes(data)


def hexdump(data):
    return " ".join("%02X" % byte for byte in data)


def parse_hex(text):
    cleaned = text.replace("0x", "").replace("0X", "")
    compact = "".join(cleaned.split())
    try:
        return bytes.fromhex(compact)
    except ValueError:
        sys.exit("invalid hex string: %r" % text)


def describe_reply(reply):
    """Human readable interpretation of a reply frame."""
    if len(reply) < 5 or reply[0:2] != HEAD or reply[2] != 0x01:
        return "unexpected reply (not a valid frame?)"
    status = reply[4]
    if status == STATUS_OK:
        text = "ACK ok"
    elif status == STATUS_CHECK_ERROR:
        text = "ACK checksum error"
    else:
        text = "ACK unknown status 0x%02X" % status
    checksum = 0
    for byte in reply[:-1]:
        checksum ^= byte
    if checksum != reply[-1]:
        text += " (reply XOR invalid)"
    return text


def open_port(args):
    parity = {"N": serial.PARITY_NONE, "E": serial.PARITY_EVEN, "O": serial.PARITY_ODD}[args.parity.upper()]
    port = serial.Serial(
        port=args.port,
        baudrate=args.baud,
        bytesize=args.bytesize,
        parity=parity,
        stopbits=args.stopbits,
        timeout=0.05,
    )
    port.reset_input_buffer()
    return port


def send_and_report(port, payload, wait_s):
    print("TX %3d bytes | %s" % (len(payload), hexdump(payload)))
    port.write(payload)
    port.flush()

    deadline = time.monotonic() + wait_s
    reply = bytearray()
    while time.monotonic() < deadline:
        chunk = port.read(4096)
        if chunk:
            reply.extend(chunk)
            deadline = time.monotonic() + 0.1  # keep reading while bytes flow
        else:
            time.sleep(0.005)

    if not reply:
        print("RX (no reply within %.1f s)" % wait_s)
        return False
    print("RX %3d bytes | %s" % (len(reply), hexdump(reply)))
    print("   -> %s" % describe_reply(bytes(reply)))
    return True


def build_parser():
    parser = argparse.ArgumentParser(description="RS485 bench tool for the LED matrix panel")
    parser.add_argument("--list", action="store_true", help="list serial ports and exit")
    parser.add_argument("--port", default="/dev/ttyUSB0", help="serial port (default: /dev/ttyUSB0)")
    parser.add_argument("--baud", type=int, default=9600, help="baud rate (default: 9600)")
    parser.add_argument("--parity", default="N", choices=["N", "E", "O"], help="parity (default: N)")
    parser.add_argument("--bytesize", type=int, default=8, choices=[7, 8], help="data bits (default: 8)")
    parser.add_argument("--stopbits", type=float, default=1, choices=[1, 1.5, 2], help="stop bits (default: 1)")
    parser.add_argument("--wait", type=float, default=1.0, metavar="SECONDS", help="reply wait after each frame (default: 1)")
    parser.add_argument("--no-response", action="store_true", help="send with response flag 00 (panel will not reply)")
    parser.add_argument("--save", action="store_true", help="set the save flag (survives power cycle - testing only)")
    parser.add_argument("--speed", type=int, default=0, choices=list(range(10)), help="scroll speed 0 (fast) .. 9 (slow)")
    parser.add_argument("--second", default="", metavar="TEXT", help="content for the protocol's second text field")

    sub = parser.add_subparsers(dest="command")

    p_show = sub.add_parser("show", help="display a message")
    p_show.add_argument("text", nargs="+", help="text to display (quote it if it contains spaces)")

    sub.add_parser("clear", help="blank the display (single space)")

    p_bright = sub.add_parser("brightness", help="set brightness 0..7")
    p_bright.add_argument("level", type=int, choices=list(range(8)))

    p_raw = sub.add_parser("raw", help="send arbitrary hex bytes")
    p_raw.add_argument("hex", help="e.g. '7E 08 00 01 00 00 00 05 53 31 39 39 34 00 24'")

    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()

    if args.list:
        ports = list(list_ports.comports())
        if not ports:
            print("No serial ports found.")
        for port in ports:
            print("%s  -  %s" % (port.device, port.description))
        return

    if not args.command:
        parser.print_help()
        sys.exit(2)

    response_required = not args.no_response

    with open_port(args) as port:
        if args.command == "show":
            text = " ".join(args.text)
            payload = frame(CMD_MESSAGE, message_data(text, args.second, save=args.save, speed=args.speed), response_required)
        elif args.command == "clear":
            payload = frame(CMD_MESSAGE, message_data(" ", args.second, save=False, speed=args.speed), response_required)
        elif args.command == "brightness":
            payload = frame(CMD_BRIGHTNESS, bytes([0x01, args.level]), response_required)
        else:  # raw
            payload = parse_hex(args.hex)

        got_reply = send_and_report(port, payload, args.wait)

    if response_required and not got_reply:
        sys.exit(1)


if __name__ == "__main__":
    main()
