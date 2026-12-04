#!/usr/bin/env python3
"""Minimal QMP client: qmp.py <socket> '<json command>' [...]
Each argument is a JSON object {"execute": ..., "arguments": ...}.
Prints the reply of each command. Skips async events."""
import json
import socket
import sys


def main():
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(30)
    sock.connect(sys.argv[1])
    stream = sock.makefile("rwb")

    def reply():
        while True:
            line = stream.readline()
            if not line:
                return None
            msg = json.loads(line)
            if "event" in msg:
                continue
            return msg

    def send(obj):
        stream.write(json.dumps(obj).encode() + b"\n")
        stream.flush()
        return reply()

    print(json.dumps(reply()))  # greeting
    print(json.dumps(send({"execute": "qmp_capabilities"})))
    for raw in sys.argv[2:]:
        print(json.dumps(send(json.loads(raw))))


main()
