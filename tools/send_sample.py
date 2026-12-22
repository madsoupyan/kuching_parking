#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Send a Milesight-style LPR payload to the IRIV controller (bench test).

Uses only the Python standard library - no packages to install.

Examples:
    python3 send_sample.py
    python3 send_sample.py --url http://192.168.1.50:8080/lpr --plate S1994
    python3 send_sample.py --plate ABC123 --repeat 3 --interval 2
    python3 send_sample.py --pad-kb 64     # add dummy base64 data (big payload test)
"""

import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request

DEFAULT_URL = "http://192.168.1.50:8080/lpr"


def build_payload(args):
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    payload = {
        "device": "Network Camera",
        "time": now + ".000",
        "time_msec": now + ".000",
        "plate": args.plate,
        "type": args.type,
        "speed": "-",
        "direction": "Away",
        "detection_region": "1",
        "region": "",
        "resolution_width": "1920",
        "resolution_height": "1080",
        "coordinate_x1": "206",
        "coordinate_y1": "803",
        "coordinate_x2": "269",
        "coordinate_y2": "853",
        "confidence": "-",
        "plate_color": "Black",
        "vehicle_type": "SUV",
        "vehicle_color": "Black",
        "Vehicle Brand": "Bugatti",
        "plate_image": "",
        "full_image": "",
    }
    if args.pad_kb > 0:
        # Simulate the base64 image the camera can attach (to test big payloads).
        payload["full_image"] = base64.b64encode(os.urandom(args.pad_kb * 1024)).decode("ascii")
    return payload


def post(url, payload, timeout_s):
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json", "User-Agent": "send_sample.py"},
    )
    with urllib.request.urlopen(request, timeout=timeout_s) as response:
        return response.status, response.read().decode("utf-8", "replace")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default=DEFAULT_URL, help="target URL (default: %s)" % DEFAULT_URL)
    parser.add_argument("--plate", default="S1994", help="plate text to send (default: S1994)")
    parser.add_argument("--type", default="Visitor", choices=["Visitor", "Black", "White"], help="plate list type")
    parser.add_argument("--repeat", type=int, default=1, help="how many times to post (default: 1)")
    parser.add_argument("--interval", type=float, default=3.0, help="seconds between posts (default: 3)")
    parser.add_argument("--pad-kb", type=int, default=0, help="append N KB of dummy base64 image data (default: 0)")
    parser.add_argument("--timeout", type=float, default=10.0, help="HTTP timeout in seconds (default: 10)")
    args = parser.parse_args()

    payload = build_payload(args)
    print("POST %s" % args.url)
    print("payload: %d bytes, plate=%r" % (len(json.dumps(payload)), args.plate))

    exit_code = 0
    for index in range(args.repeat):
        if index:
            time.sleep(args.interval)
        started = time.monotonic()
        try:
            status, body = post(args.url, payload, args.timeout)
            elapsed_ms = (time.monotonic() - started) * 1000
            print(
                "[%d/%d] %s  %.0f ms  body=%r"
                % (index + 1, args.repeat, status, elapsed_ms, body.strip())
            )
        except urllib.error.HTTPError as error:
            exit_code = 1
            print("[%d/%d] HTTP error: %s" % (index + 1, args.repeat, error))
        except Exception as error:
            exit_code = 1
            print("[%d/%d] failed: %s" % (index + 1, args.repeat, error))

    sys.exit(exit_code)


if __name__ == "__main__":
    main()
