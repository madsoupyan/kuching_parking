#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""RS485 sniff / test tool for the LED matrix panel (host PC side).

Requires pyserial:  python3 -m pip install pyserial

Examples:
    # 1. list serial adapters
    python3 sniff_rs485.py --list

    # 2. capture the traffic the vendor software sends to the panel
    #    (wire the adapter in parallel to the panel's RS485 A/B/GND lines)
    python3 sniff_rs485.py --port /dev/ttyUSB0 --baud 9600 \
        --capture captures/vendor_send_S1994.txt

    # 3. replay / poke the panel yourself once a capture exists
    python3 sniff_rs485.py --port /dev/ttyUSB0 --baud 9600 --send-ascii '![000S1994!]'
    python3 sniff_rs485.py --port /dev/ttyUSB0 --baud 9600 --send-hex '10 02 00 0A ...'

Safety: only connect to the panel's low-voltage RS485 terminals (A/B/GND).
Never open or probe anything near the panel's mains supply.
"""

import argparse
import codecs
import datetime
import os
import sys
import time

try:
    import serial
    from serial.tools import list_ports
except ImportError:  # pragma: no cover
    sys.exit("pyserial is missing.  Install it with:  python3 -m pip install pyserial")


def timestamp():
    return datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]


def hexdump(data):
    return " ".join("%02X" % byte for byte in data)


def printable(data):
    return "".join(chr(byte) if 32 <= byte < 127 else "." for byte in data)


def parse_hex(text):
    cleaned = text.replace("0x", "").replace("0X", "")
    compact = "".join(cleaned.split())
    try:
        return bytes.fromhex(compact)
    except ValueError:
        sys.exit("invalid hex string: %r" % text)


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


def emit_frame(data, number, capture_file):
    number += 1
    line = "%s  frame #%03d  %3d bytes | %s | %s" % (
        timestamp(),
        number,
        len(data),
        hexdump(data),
        printable(data),
    )
    print(line)
    if capture_file:
        capture_file.write(line + "\n")
        capture_file.flush()
    return number


def do_list():
    ports = list(list_ports.comports())
    if not ports:
        print("No serial ports found.")
    for port in ports:
        print("%s  -  %s" % (port.device, port.description))


def do_send(port, args):
    if args.send_hex:
        payload = parse_hex(args.send_hex)
    else:
        payload = codecs.decode(args.send_ascii, "unicode_escape").encode("latin-1")
    print("%s TX %3d bytes | %s | %s" % (timestamp(), len(payload), hexdump(payload), printable(payload)))
    port.write(payload)
    port.flush()

    print("listening %g s for a reply ..." % args.listen)
    deadline = time.monotonic() + args.listen
    data = bytearray()
    while time.monotonic() < deadline:
        chunk = port.read(4096)
        if chunk:
            data.extend(chunk)
            deadline = time.monotonic() + 0.05
    if data:
        print("%s RX %3d bytes | %s | %s" % (timestamp(), len(data), hexdump(data), printable(data)))
    else:
        print("%s (no reply)" % timestamp())


def do_capture(port, args):
    print(
        "Listening on %s: %d baud %d%s%s  (Ctrl-C to stop)"
        % (args.port, args.baud, args.bytesize, args.parity, ("%.1f" % args.stopbits).rstrip("0").rstrip("."))
    )
    print("Wire the adapter in parallel to the panel's RS485 A/B/GND lines, then")
    print("operate the vendor software from the normal control PC as usual.\n")

    capture_file = None
    if args.capture:
        directory = os.path.dirname(args.capture)
        if directory:
            os.makedirs(directory, exist_ok=True)
        capture_file = open(args.capture, "a")
        capture_file.write(
            "# capture started %s  port=%s baud=%d %d%s%s\n"
            % (
                datetime.datetime.now().isoformat(timespec="seconds"),
                args.port,
                args.baud,
                args.bytesize,
                args.parity,
                args.stopbits,
            )
        )
        capture_file.flush()

    buffer = bytearray()
    last_received = 0.0
    frame_number = 0
    gap_s = args.gap / 1000.0
    try:
        while True:
            chunk = port.read(4096)
            now = time.monotonic()
            if chunk:
                if buffer and (now - last_received) > gap_s:
                    frame_number = emit_frame(buffer, frame_number, capture_file)
                    buffer = bytearray()
                buffer.extend(chunk)
                last_received = now
            elif buffer and (now - last_received) > gap_s:
                frame_number = emit_frame(buffer, frame_number, capture_file)
                buffer = bytearray()
    except KeyboardInterrupt:
        if buffer:
            emit_frame(buffer, frame_number, capture_file)
        print("\ncapture stopped (%d frames)" % frame_number)
    finally:
        if capture_file:
            capture_file.close()


def build_parser():
    parser = argparse.ArgumentParser(description="RS485 sniff/test tool for the LED matrix panel")
    parser.add_argument("--list", action="store_true", help="list serial ports and exit")
    parser.add_argument("--port", default="/dev/ttyUSB0", help="serial port (default: /dev/ttyUSB0)")
    parser.add_argument("--baud", type=int, default=9600, help="baud rate (default: 9600)")
    parser.add_argument("--parity", default="N", choices=["N", "E", "O"], help="parity (default: N)")
    parser.add_argument("--bytesize", type=int, default=8, choices=[7, 8], help="data bits (default: 8)")
    parser.add_argument("--stopbits", type=float, default=1, choices=[1, 1.5, 2], help="stop bits (default: 1)")
    parser.add_argument("--gap", type=int, default=50, help="idle gap in ms that separates two frames (default: 50)")
    parser.add_argument("--capture", metavar="FILE", help="additionally append readable frames to FILE")
    parser.add_argument("--send-hex", metavar="HEX", help="transmit raw bytes, e.g. 'AA 01 FF' or 'AA01FF'")
    parser.add_argument("--send-ascii", metavar="TEXT", help="transmit TEXT as ASCII/escapes, e.g. '![000S1994!]'")
    parser.add_argument(
        "--listen", type=float, default=3.0, metavar="SECONDS", help="after sending, listen this long (default: 3)"
    )
    return parser


def main():
    args = build_parser().parse_args()

    if args.list:
        do_list()
        return

    with open_port(args) as port:
        if args.send_hex or args.send_ascii:
            do_send(port, args)
        else:
            do_capture(port, args)


if __name__ == "__main__":
    main()
