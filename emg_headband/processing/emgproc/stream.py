"""Raw stream from the Rev A bring-up firmware (`bin` mode) over USB serial.

Frames are 18 bytes: A5 5A | index u32 LE | loffP | loffN | CH1..CH3 int24 LE | xor(2..16),
after a header line "#BIN fs=... gain=... nch=... uv_per_lsb=... frame=18".
A background thread reads and parses; read() returns whatever arrived since the last call.
"""
from __future__ import annotations

import glob
import threading
import time

import numpy as np
import serial

FRAME = 18


def find_port() -> str:
    ports = sorted(glob.glob("/dev/cu.usbmodem*")) + sorted(glob.glob("/dev/ttyACM*"))
    if len(ports) != 1:
        raise SystemExit(f"pass --port (found: {', '.join(ports) or 'none'})")
    return ports[0]


def parse(buf: bytes):
    """-> (index[], loff[n,2], counts[n,3], rest_bytes, bad)"""
    idx, loff, cnt, bad, i = [], [], [], 0, 0
    while i + FRAME <= len(buf):
        if buf[i] != 0xA5 or buf[i + 1] != 0x5A:
            i += 1
            continue
        f = buf[i:i + FRAME]
        x = 0
        for b in f[2:17]:
            x ^= b
        if x != f[17]:
            bad += 1
            i += 1
            continue
        idx.append(int.from_bytes(f[2:6], "little"))
        loff.append((f[6], f[7]))
        cnt.append([int.from_bytes(f[8 + 3 * k:11 + 3 * k], "little", signed=True) for k in range(3)])
        i += FRAME
    return idx, loff, cnt, buf[i:], bad


class Stream:
    def __init__(self, port: str | None = None, setup: list[str] | None = None):
        self.ser = serial.Serial()
        self.ser.port = port or find_port()
        self.ser.baudrate = 115200
        self.ser.timeout = 0.05
        self.ser.dtr = False
        self.ser.rts = False      # opening must not reset the board
        self.ser.open()
        self.cmd("stop")
        for c in setup or []:
            self.cmd(c)
        self.ser.reset_input_buffer()
        self.ser.write(b"bin\r\n")
        self.header = self._header()
        self.fs = float(self.header["fs"])
        self.uv_per_lsb = float(self.header["uv_per_lsb"])
        self.nch = int(self.header["nch"])
        self._lock = threading.Lock()
        self._chunks: list[tuple] = []
        self.samples = 0          # total samples received
        self.missing = 0          # gaps in the frame index
        self.bad = 0
        self._last_idx = None
        self._run = True
        self._t = threading.Thread(target=self._loop, daemon=True)
        self._t.start()

    def cmd(self, c: str, wait: float = 0.3) -> str:
        self.ser.write((c + "\r\n").encode())
        time.sleep(wait)
        return self.ser.read(65536).decode(errors="replace")

    def _header(self):
        # Right after a previous program closed the port, the board sometimes misses the
        # first command, so ask again a couple of times before giving up.
        for attempt in range(3):
            if attempt:
                self.cmd("stop")
                self.ser.reset_input_buffer()
                self.ser.write(b"bin\r\n")
            pending, t0 = b"", time.time()
            while time.time() - t0 < 1.5:
                pending += self.ser.read(512)
                s = pending.find(b"#BIN")
                e = pending.find(b"\n", s) if s >= 0 else -1
                if e > 0:
                    self._pending = pending[e + 1:]
                    return dict(kv.split("=") for kv in pending[s:e].decode().split()[1:])
        raise SystemExit("no #BIN header: is the bring-up firmware running, and the port free?")

    def _loop(self):
        buf = bytearray(self._pending)
        while self._run:
            buf += self.ser.read(16384)
            idx, loff, cnt, rest, bad = parse(bytes(buf))
            buf = bytearray(rest)
            if not idx:
                continue
            idx = np.array(idx, dtype=np.int64)
            if self._last_idx is not None:
                self.missing += int(max(idx[0] - self._last_idx - 1, 0))
            self.missing += int(np.sum(np.maximum(np.diff(idx) - 1, 0)))
            self._last_idx = int(idx[-1])
            uv = np.array(cnt, dtype=np.float64)[:, :self.nch] * self.uv_per_lsb
            with self._lock:
                self._chunks.append((uv, np.array(loff, dtype=np.uint8)))
                self.samples += len(idx)
                self.bad += bad

    def read(self):
        """-> (uv[n, nch], loff[n, 2]) received since the last call."""
        with self._lock:
            chunks, self._chunks = self._chunks, []
        if not chunks:
            return np.zeros((0, self.nch)), np.zeros((0, 2), np.uint8)
        return np.vstack([c[0] for c in chunks]), np.vstack([c[1] for c in chunks])

    def close(self):
        self._run = False
        self._t.join(timeout=1)
        try:
            self.ser.write(b"stop\r\n")
        finally:
            self.ser.close()
