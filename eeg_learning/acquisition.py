"""Signal acquisition (§4): sample sources and the circular buffer.

Three interchangeable sources share one interface, ``read_chunk()``:

* ``ThinkGearSerialSource`` - reads the MindWave directly over its Bluetooth COM
  port and parses the documented ThinkGear packet protocol. This is the same
  path OpenViBE's acquisition server uses (it loads thinkgear64.dll on COM3),
  and it is what produced the recordings in data/recordings, so raw 512 Hz is
  confirmed available on this headset.
* ``ThinkGearSocketSource`` - the ThinkGear Connector JSON socket (port 13854),
  kept for machines that run NeuroSky's connector instead.
* ``ReplaySource`` - replays OpenViBE CSV exports (Time:512Hz, Epoch, Electrode, ...)
  in real time or faster. Used for demos, development and tests with no headset.

Each ``read_chunk()`` returns ``(samples_in_raw_counts: np.ndarray, poor_signal: int|None)``.
Headset sources also keep ``esense``: the latest NeuroSky eSense Attention and Meditation
values (0-100, about once a second; 0 = the headset could not compute one), or {} if none
has arrived. The producer stores them with each epoch (config.ESENSE_CAPTURE).
An empty array means "nothing arrived yet"; the producer's heartbeat decides when
silence becomes a disconnection.
"""
from __future__ import annotations

import json
import os
import socket
import time
from pathlib import Path
from typing import Iterable, Optional

import numpy as np
import pandas as pd

from . import config


class RecordingFinished(Exception):
    """A replayed recording has reached its end (not an error, and never retried)."""


def reconnect_delay(attempt: int) -> float:
    """Seconds to wait after failed attempt number `attempt` (1, 2, ...): exponential backoff."""
    return min(config.RECONNECT_INTERVAL_S * 2 ** (attempt - 1), config.RECONNECT_BACKOFF_MAX_S)


class SourceError(RuntimeError):
    pass


# ------------------------------------------------------------- ThinkGear packets
SYNC = 0xAA
CODE_POOR_SIGNAL = 0x02
CODE_ATTENTION = 0x04            # eSense Attention 0-100 (NeuroSky's own proprietary index)
CODE_MEDITATION = 0x05           # eSense Meditation 0-100
CODE_RAW = 0x80
EXCODE = 0x55


class ThinkGearPacketParser:
    """Incremental parser for the ThinkGear serial stream.

    Packet: SYNC SYNC PLENGTH PAYLOAD[PLENGTH] CHECKSUM, where
    CHECKSUM = ~(sum(PAYLOAD) & 0xFF) & 0xFF. Inside the payload, codes >= 0x80
    carry a length byte; codes < 0x80 carry one value byte. 0x80 RAW is a signed
    16-bit big-endian sample; 0x02 is POOR_SIGNAL (0 good .. 200 off-head); 0x04 / 0x05
    are eSense Attention / Meditation (kept in ``esense``, latest value of each).
    """

    def __init__(self):
        self._buf = bytearray()
        self.bad_checksums = 0
        self.esense = {}

    def feed(self, data: bytes):
        """Returns (raw_samples list, last poor_signal or None)."""
        self._buf.extend(data)
        raws, poor = [], None
        buf = self._buf
        i = 0
        while True:
            # find SYNC SYNC
            while i + 1 < len(buf) and not (buf[i] == SYNC and buf[i + 1] == SYNC):
                i += 1
            if i + 3 > len(buf):
                break
            plen = buf[i + 2]
            if plen == SYNC:          # third sync byte: shift by one and retry
                i += 1
                continue
            if plen > 169:
                i += 2
                continue
            end = i + 3 + plen + 1
            if end > len(buf):
                break
            payload = buf[i + 3: i + 3 + plen]
            checksum = buf[i + 3 + plen]
            if (~sum(payload)) & 0xFF != checksum:
                self.bad_checksums += 1
                i += 2
                continue
            r, p, es = self._parse_payload(payload)
            self.esense.update(es)
            raws.extend(r)
            if p is not None:
                poor = p
            i = end
        del buf[:i]
        return raws, poor

    @staticmethod
    def _parse_payload(payload: bytes):
        raws, poor, esense = [], None, {}
        j = 0
        while j < len(payload):
            while j < len(payload) and payload[j] == EXCODE:
                j += 1
            if j >= len(payload):
                break
            code = payload[j]
            j += 1
            if code >= 0x80:
                if j >= len(payload):
                    break
                vlen = payload[j]
                j += 1
            else:
                vlen = 1
            value = payload[j: j + vlen]
            j += vlen
            if code == CODE_RAW and len(value) == 2:
                raw = (value[0] << 8) | value[1]
                if raw >= 32768:
                    raw -= 65536
                raws.append(raw)
            elif code == CODE_POOR_SIGNAL and len(value) == 1:
                poor = value[0]
            elif code in (CODE_ATTENTION, CODE_MEDITATION) and len(value) == 1:
                esense["attention" if code == CODE_ATTENTION else "meditation"] = value[0]
        return raws, poor, esense


def find_mindwave_port():
    """The Bluetooth serial port that carries the headset's data, or None.

    Windows creates two "Standard Serial over Bluetooth link" ports per paired
    device. The incoming one has an all-zero device address and never carries
    data; the outgoing one carries the headset's address (e.g. E07DEAE6746B).
    """
    import re
    try:
        from serial.tools import list_ports
    except ImportError:
        return None
    for p in list_ports.comports():
        m = re.search(r"&([0-9A-F]{12})_", (p.hwid or "").upper())
        if "BTHENUM" in (p.hwid or "").upper() and m and m.group(1) != "0" * 12:
            return p.device
    return None


class ThinkGearSerialSource:
    """MindWave over its Bluetooth serial (COM) port. Close OpenViBE first."""

    def __init__(self, port: str = config.SERIAL_PORT, baud: int = config.SERIAL_BAUD):
        self.port, self.baud = port, baud
        self._serial = None
        self._parser = ThinkGearPacketParser()
        self._bad_before = 0               # bad checksums counted by parsers of earlier connections

    @property
    def esense(self) -> dict:
        return self._parser.esense

    @property
    def bad_checksums(self) -> int:
        """Packets dropped for a wrong checksum this session (M8: a sign of a weak Bluetooth link)."""
        return self._bad_before + self._parser.bad_checksums

    def connect(self) -> None:
        try:
            import serial  # pyserial
        except ImportError as exc:
            raise SourceError("pyserial is not installed: pip install pyserial") from exc
        try:
            self._serial = serial.Serial(self.port, self.baud, timeout=0.1)
        except Exception as exc:
            raise SourceError(f"Could not open {self.port}: {exc}") from exc
        self._bad_before += self._parser.bad_checksums
        esense = self._parser.esense
        self._parser = ThinkGearPacketParser()
        self._parser.esense = esense            # the last values stay known across a reconnect

    def read_chunk(self):
        if self._serial is None:
            raise SourceError("not connected")
        try:
            data = self._serial.read(max(1, self._serial.in_waiting or 512))
        except Exception as exc:
            raise SourceError(f"Serial read failed: {exc}") from exc
        raws, poor = self._parser.feed(data)
        return np.asarray(raws, dtype=float), poor

    def close(self) -> None:
        if self._serial is not None:
            try:
                self._serial.close()
            finally:
                self._serial = None

    def describe(self) -> str:
        return f"ThinkGear serial {self.port} @ {self.baud}"


def find_thinkgear_dll():
    """NeuroSky's thinkgear64.dll as shipped with OpenViBE, or None."""
    import glob
    hits = sorted(glob.glob(os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "openvibe*", "bin", "thinkgear64.dll")))
    return hits[-1] if hits else None


class ThinkGearDLLSource:
    """The headset via NeuroSky's own thinkgear64.dll (the path OpenViBE uses).

    Same Bluetooth COM port as ThinkGearSerialSource, but the vendor driver does
    the packet handling. Use it if the direct serial source delivers far fewer
    than 512 samples/s while OpenViBE records the same headset normally.
    """
    STREAM_PACKETS, DATA_POOR_SIGNAL, DATA_ATTENTION, DATA_MEDITATION, DATA_RAW = 0, 1, 2, 3, 4

    def __init__(self, port: str, baud: int = config.SERIAL_BAUD, dll_path: Optional[str] = None):
        self.port, self.baud = port, baud
        self.dll_path = dll_path or find_thinkgear_dll()
        self._dll, self._conn = None, None
        self.esense = {}

    def connect(self) -> None:
        import ctypes
        if not self.dll_path:
            raise SourceError("thinkgear64.dll not found (install OpenViBE, or use the serial source)")
        if self._dll is None:
            d = ctypes.CDLL(self.dll_path)
            d.TG_GetNewConnectionId.restype = ctypes.c_int
            d.TG_Connect.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_int]
            d.TG_ReadPackets.argtypes = [ctypes.c_int, ctypes.c_int]
            d.TG_GetValueStatus.argtypes = [ctypes.c_int, ctypes.c_int]
            d.TG_GetValue.argtypes = [ctypes.c_int, ctypes.c_int]
            d.TG_GetValue.restype = ctypes.c_float
            d.TG_FreeConnection.argtypes = [ctypes.c_int]
            self._dll = d
        self.close()
        conn = self._dll.TG_GetNewConnectionId()
        if conn < 0:
            raise SourceError(f"ThinkGear DLL could not allocate a connection ({conn})")
        port = (r"\\.\{}".format(self.port)).encode("ascii")     # Windows device path \\.\COM4
        rc = self._dll.TG_Connect(conn, port, self.baud, self.STREAM_PACKETS)
        if rc != 0:
            self._dll.TG_FreeConnection(conn)
            raise SourceError(f"ThinkGear DLL could not open {self.port} (code {rc})")
        self._conn = conn

    def read_chunk(self):
        if self._conn is None:
            raise SourceError("not connected")
        raws, poor = [], None
        for _ in range(4096):                       # drain what has arrived, one packet at a time
            rc = self._dll.TG_ReadPackets(self._conn, 1)
            if rc == 0 or rc == -2:                 # -2: no complete packet yet
                break
            if rc < 0:
                raise SourceError(f"ThinkGear DLL read error {rc}")
            if self._dll.TG_GetValueStatus(self._conn, self.DATA_RAW):
                raws.append(self._dll.TG_GetValue(self._conn, self.DATA_RAW))
            if self._dll.TG_GetValueStatus(self._conn, self.DATA_POOR_SIGNAL):
                poor = int(self._dll.TG_GetValue(self._conn, self.DATA_POOR_SIGNAL))
            for key, code in (("attention", self.DATA_ATTENTION), ("meditation", self.DATA_MEDITATION)):
                if self._dll.TG_GetValueStatus(self._conn, code):
                    self.esense[key] = int(self._dll.TG_GetValue(self._conn, code))
        if not raws:
            time.sleep(0.005)
        return np.asarray(raws, dtype=float), poor

    def close(self) -> None:
        if self._dll is not None and self._conn is not None:
            try:
                self._dll.TG_FreeConnection(self._conn)
            finally:
                self._conn = None

    def describe(self) -> str:
        return f"ThinkGear DLL {self.port}"


class ThinkGearSocketSource:
    """ThinkGear Connector JSON socket (§4.3).

    Raw output is OFF until the client sends the configuration handshake; seeing
    only eSense/eegPower objects at 1 Hz means the handshake was not sent, not
    that raw is unsupported.
    """

    HANDSHAKE = {"enableRawOutput": True, "format": "Json"}

    def __init__(self, host: str = config.SOCKET_HOST, port: int = config.SOCKET_PORT):
        self.host, self.port = host, port
        self._sock = None
        self._pending = b""
        self.esense = {}

    def connect(self) -> None:
        try:
            self._sock = socket.create_connection((self.host, self.port), timeout=5)
            self._sock.sendall(json.dumps(self.HANDSHAKE).encode("ascii"))
            self._sock.settimeout(0.1)
        except OSError as exc:
            raise SourceError(f"Headset bridge not running on {self.host}:{self.port} - open a terminal and run "
                              f"'python -m eeg_learning.bridge', then wait for 'Headset connected' ({exc})") from exc

    def read_chunk(self):
        if self._sock is None:
            raise SourceError("not connected")
        try:
            data = self._sock.recv(65536)
            if not data:
                raise SourceError("socket closed by ThinkGear Connector")
        except socket.timeout:
            data = b""
        except OSError as exc:
            raise SourceError(str(exc)) from exc
        self._pending += data
        *lines, self._pending = self._pending.split(b"\r")
        raws, poor = [], None
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if "rawEeg" in obj:
                raws.append(obj["rawEeg"])
            if "poorSignalLevel" in obj:
                poor = int(obj["poorSignalLevel"])
            if isinstance(obj.get("eSense"), dict):
                self.esense.update({k: int(v) for k, v in obj["eSense"].items() if k in ("attention", "meditation")})
        return np.asarray(raws, dtype=float), poor

    def close(self) -> None:
        if self._sock is not None:
            self._sock.close()
            self._sock = None

    def describe(self) -> str:
        return f"Headset bridge {self.host}:{self.port}"


# ------------------------------------------------------------------- replay
def load_openvibe_csv(path) -> np.ndarray:
    """Raw counts from an OpenViBE CSV Writer export (column 'Electrode')."""
    df = pd.read_csv(path)
    column = "Electrode" if "Electrode" in df.columns else df.columns[2]
    return pd.to_numeric(df[column], errors="coerce").dropna().to_numpy(dtype=float)


class ReplaySource:
    """Plays one or more OpenViBE CSV recordings back as if they were live.

    ``speed`` = 1.0 is real time; larger values replay faster (testing only - card
    timing is in real seconds). At the end of the last file ``read_chunk`` raises
    RecordingFinished; set ``loop_last`` to repeat the last file instead (bridge tests).
    """

    def __init__(self, files: Iterable, speed: float = 1.0, chunk: int = 32, loop_last: bool = False):
        self.files = [Path(f) for f in files]
        self.speed = float(speed)
        self.chunk = int(chunk)
        self.loop_last = loop_last
        self._signal = None
        self._pos = 0
        self._t0 = None

    def connect(self) -> None:
        missing = [str(f) for f in self.files if not f.exists()]
        if missing:
            raise SourceError(f"Replay files not found: {missing}")
        parts = [load_openvibe_csv(f) for f in self.files]
        self._signal = np.concatenate(parts)
        self._last_len = len(parts[-1])
        self._pos = 0
        self._t0 = time.perf_counter()

    def read_chunk(self):
        if self._signal is None:
            raise SourceError("not connected")
        due = int((time.perf_counter() - self._t0) * config.FS * self.speed)
        if due <= self._pos:
            time.sleep(self.chunk / (config.FS * self.speed))
            return np.empty(0), 0
        end = min(due, self._pos + 4096)
        if self._pos >= len(self._signal):
            raise RecordingFinished(f"Recording finished ({len(self._signal) / config.FS / 60:.1f} min replayed)")
        if end > len(self._signal):
            if self.loop_last:
                self._signal = np.concatenate([self._signal, self._signal[-self._last_len:]])
            else:
                end = len(self._signal)
        out = self._signal[self._pos:end]
        self._pos = end
        return out, 0

    def close(self) -> None:
        self._signal = None

    def describe(self) -> str:
        return "Replay of " + ", ".join(f.name for f in self.files) + f" at {self.speed}x"


def make_source(kind: str, **kw):
    if kind == "serial":
        return ThinkGearSerialSource(kw.get("port") or find_mindwave_port() or config.SERIAL_PORT)
    if kind == "dll":
        return ThinkGearDLLSource(kw.get("port") or find_mindwave_port() or config.SERIAL_PORT)
    if kind == "socket":
        return ThinkGearSocketSource()
    if kind == "replay":
        return ReplaySource(kw["files"], speed=kw.get("speed", 1.0))
    raise ValueError(f"unknown source kind {kind!r}")
