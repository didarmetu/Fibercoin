#!/usr/bin/env python3
"""Bounded Bitcoin-style framing for a localhost-only private-regtest test peer."""
import hashlib
import ipaddress
import secrets
import socket
import struct
import time

MAGIC = bytes.fromhex("20ee32bc")
PROTOCOL = 70970
MAX_PAYLOAD = 4 * 1024 * 1024


def checksum(data):
    return hashlib.sha256(hashlib.sha256(data).digest()).digest()[:4]


def frame(command, payload):
    command = command.encode("ascii")
    if not command or len(command) > 12 or any(x < 0x20 or x > 0x7e for x in command):
        raise ValueError("Invalid P2P command")
    if len(payload) > MAX_PAYLOAD:
        raise ValueError("P2P payload too large")
    return MAGIC + command.ljust(12, b"\x00") + struct.pack("<I", len(payload)) + checksum(payload) + payload


def receive(sock, deadline):
    def exact(count):
        data = bytearray()
        while len(data) < count:
            if time.monotonic() >= deadline:
                raise TimeoutError("P2P receive timed out")
            try: chunk = sock.recv(count - len(data))
            except socket.timeout: continue
            if not chunk: raise ConnectionError("P2P peer disconnected")
            data.extend(chunk)
        return bytes(data)
    header = exact(24)
    if header[:4] != MAGIC: raise ValueError("Wrong regtest message magic")
    raw_command = header[4:16]
    command = raw_command.split(b"\x00", 1)[0]
    if not command or raw_command != command.ljust(12, b"\x00") or any(x < 0x20 or x > 0x7e for x in command):
        raise ValueError("Noncanonical P2P command")
    length = struct.unpack("<I", header[16:20])[0]
    if length > MAX_PAYLOAD: raise ValueError("P2P payload too large")
    payload = exact(length)
    if checksum(payload) != header[20:24]: raise ValueError("Wrong P2P checksum")
    return command.decode("ascii"), payload


def version_payload(port, height, clock):
    # No NODE_NETWORK service: this test peer must not become a block source.
    address = struct.pack("<Q", 0) + b"\x00" * 10 + b"\xff\xff\x7f\x00\x00\x01" + struct.pack(">H", port)
    agent = b"/FibercoinPQStage4:0.1/"
    return (struct.pack("<iQq", PROTOCOL, 0, clock) + address + address + secrets.token_bytes(8) +
            bytes([len(agent)]) + agent + struct.pack("<i?", height, False))


class Peer:
    def __init__(self, port, height, clock, host="127.0.0.1"):
        if not ipaddress.ip_address(host).is_loopback:
            raise ValueError("This test peer only connects to loopback addresses")
        self.sock = socket.create_connection((host, port), timeout=10)
        self.sock.settimeout(0.25)
        try:
            self.send("version", version_payload(port, height, clock))
            got_version = got_ack = False
            deadline = time.monotonic() + 30
            while not (got_version and got_ack):
                command, payload = receive(self.sock, deadline)
                if command == "version":
                    if len(payload) < 4 or struct.unpack("<i", payload[:4])[0] < PROTOCOL:
                        raise ValueError("Unexpected daemon protocol version")
                    got_version = True; self.send("verack", b"")
                elif command == "verack": got_ack = True
                elif command == "ping": self.send("pong", payload)
            self.barrier()
        except Exception:
            self.close(); raise

    def send(self, command, payload):
        self.sock.sendall(frame(command, payload))

    def barrier(self):
        # A matching pong proves all earlier messages on this TCP stream were
        # processed. No fixed sleep is used as evidence of message rejection.
        nonce = secrets.token_bytes(8)
        self.send("ping", nonce)
        deadline = time.monotonic() + 30
        while True:
            command, payload = receive(self.sock, deadline)
            if command == "pong" and payload == nonce: return
            if command == "ping": self.send("pong", payload)

    def close(self):
        self.sock.close()

    def __enter__(self): return self
    def __exit__(self, *args): self.close()
