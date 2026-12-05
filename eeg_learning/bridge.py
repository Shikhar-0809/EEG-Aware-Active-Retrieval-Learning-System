"""Headset bridge: connect to the MindWave ONCE and keep the connection for the whole visit.

    python -m eeg_learning.bridge            (leave this window open; Ctrl+C to stop)

Why: on this laptop the MindWave Mobile 2 connects fine the first time after it is
switched on, but often refuses a NEW connection once a program has let go of it
(Windows then reports "semaphore timeout") until the headset is switched off and on.
The app opens a fresh connection for every part of a visit, so it would hit this.

The bridge holds the one Bluetooth connection and re-publishes the samples on
127.0.0.1:13854 in the ThinkGear Connector JSON format, which the app already reads
("Headset via bridge" source). App parts can start and stop as often as they like;
the headset connection is never closed.
"""
from __future__ import annotations

import argparse
import json
import logging
import queue
import socket
import threading
import time

from . import config
from .acquisition import (ReplaySource, SourceError, ThinkGearDLLSource, ThinkGearSerialSource,
                          find_mindwave_port, reconnect_delay)

import functools

log = logging.getLogger("bridge")
print = functools.partial(print, flush=True)      # show status lines immediately


class HeadsetBridge:
    def __init__(self, source, host=config.SOCKET_HOST, port=config.SOCKET_PORT):
        self.source, self.host, self.port = source, host, port
        self.clients: list[queue.Queue] = []
        self.lock = threading.Lock()
        self.running = True
        self.connected = False
        self.rate = 0.0
        self.last_poor = None
        self._esense_sent = 0.0         # monotonic time eSense was last relayed (resent so late clients get it)

    # ------------------------------------------------------------ headset side
    def _connect_headset(self, sleep=time.sleep):
        attempt = 0
        while self.running:
            try:
                self.source.connect()
                self.connected = True
                print(f"Headset connected: {self.source.describe()}")
                return
            except SourceError as exc:
                attempt += 1
                wait = reconnect_delay(attempt)
                print(f"Waiting for headset ({exc}). Switch it OFF and ON; retrying in {wait:.0f} s...")
                sleep(wait)

    def read_loop(self):
        self._connect_headset()
        count, t0, last_data = 0, time.monotonic(), time.monotonic()
        while self.running:
            try:
                samples, poor = self.source.read_chunk()
            except SourceError as exc:
                print(f"Headset read error: {exc}")
                samples, poor = [], None
                last_data = 0
            now = time.monotonic()
            if poor is not None:
                self.last_poor = poor
            if len(samples) or poor is not None:
                lines = "".join(json.dumps({"rawEeg": int(v)}) + "\r" for v in samples)
                if poor is not None:
                    lines += json.dumps({"poorSignalLevel": int(poor)}) + "\r"
                esense = getattr(self.source, "esense", None)
                if esense and now - self._esense_sent >= 1.0:   # ThinkGear Connector's eSense object, ~1 Hz
                    lines += json.dumps({"eSense": dict(esense)}) + "\r"
                    self._esense_sent = now
                self._broadcast(lines.encode("ascii"))
            if len(samples):
                count += len(samples)
                last_data = now
            elif now - last_data > config.HEARTBEAT_TIMEOUT_S * 2:
                # data really stopped: only now reconnect (this is what the bridge avoids doing)
                print("No data from the headset for 6 s - reconnecting...")
                self.connected = False
                try:
                    self.source.close()
                finally:
                    self._connect_headset()
                last_data = time.monotonic()
            if now - t0 >= 5:
                self.rate = count / (now - t0)
                count, t0 = 0, now
                with self.lock:
                    n = len(self.clients)
                contact = "n/a" if self.last_poor is None else self.last_poor
                warn = "" if self.rate >= 450 else "   <- weak link"
                print(f"{time.strftime('%H:%M:%S')}  samples/s {self.rate:5.0f}  contact(poorSignal) {contact:>4}  app connections {n}{warn}")

    def _broadcast(self, data: bytes):
        with self.lock:
            for q in self.clients:
                if q.qsize() < 2000:          # a stuck client must not grow memory forever
                    q.put(data)

    # ------------------------------------------------------------ app side
    def serve(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((self.host, self.port))
        srv.listen(4)
        srv.settimeout(0.5)
        print(f"Bridge listening on {self.host}:{self.port} - in the app choose 'MindWave headset via bridge'.")
        while self.running:
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            threading.Thread(target=self._client, args=(conn,), daemon=True).start()
        srv.close()

    def _client(self, conn: socket.socket):
        q: queue.Queue = queue.Queue()
        with self.lock:
            self.clients.append(q)
        print("App connected to the bridge.")
        try:
            conn.settimeout(1.0)
            try:
                conn.recv(4096)               # ThinkGear-style handshake; content not needed
            except socket.timeout:
                pass
            while self.running:
                try:
                    conn.sendall(q.get(timeout=1.0))
                except queue.Empty:
                    continue
        except OSError:
            pass
        finally:
            with self.lock:
                self.clients.remove(q)
            conn.close()
            print("App disconnected from the bridge (the headset stays connected).")

    def run(self):
        threading.Thread(target=self.read_loop, daemon=True).start()
        try:
            self.serve()
        except KeyboardInterrupt:
            pass
        finally:
            self.running = False
            self.source.close()
            print("Bridge stopped; headset connection closed.")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Hold the headset connection for the whole visit")
    ap.add_argument("--source", choices=["serial", "dll", "replay"], default="dll",
                    help="how to read the headset (dll = NeuroSky driver, as diagnose recommended)")
    ap.add_argument("--port", default=None, help="COM port (auto-detected)")
    ap.add_argument("--files", nargs="*", help="replay only: OpenViBE CSV files (for testing without a headset)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)
    if args.source == "replay":
        source = ReplaySource(args.files or [str(config.RECORDINGS_DIR / "eyes_open2.csv")], loop_last=True)
    else:
        port = args.port or find_mindwave_port() or config.SERIAL_PORT
        source = ThinkGearDLLSource(port) if args.source == "dll" else ThinkGearSerialSource(port)
    print("Keep this window open for the whole visit. Press Ctrl+C to stop.")
    HeadsetBridge(source).run()


if __name__ == "__main__":
    main()
