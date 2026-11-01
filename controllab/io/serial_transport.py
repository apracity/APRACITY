"""Read-only COM / Bluetooth SPP acquisition and the CL1 telemetry protocol.

Importing this module and enumerating ports never opens a port.  SerialReceiver
opens only the port explicitly supplied by its caller, on a background thread.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
import re
import threading
import time
from typing import Callable

from controllab.core.channel_calibration import IMU_CHANNELS

UINT32_MAX = 0xFFFFFFFF
_HALF32 = 0x80000000
_UINT = re.compile(r"[0-9]+\Z")
_FLOAT = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z")


@dataclass(frozen=True)
class Frame:
    seq: int
    t_ms: int  # Unwrapped device milliseconds; never replaced by host time.
    u: float
    y: float
    r: float
    seq_from_device: bool = True
    crc_verified: bool = True
    channels: dict[str, float] | None = None

    @property
    def t_seconds(self) -> float:
        return self.t_ms / 1000.0


def crc16_ccitt_false(payload: bytes) -> int:
    """CRC-16/CCITT-FALSE: poly=1021, init=FFFF, refin/out=false, xorout=0."""
    crc = 0xFFFF
    for byte in payload:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ (0x1021 if crc & 0x8000 else 0)) & 0xFFFF
    return crc


def _uint32(value: str) -> int:
    if not _UINT.fullmatch(value) or len(value) > 10:
        raise ValueError("序号与设备时间必须为十进制 uint32")
    number = int(value)
    if number > UINT32_MAX:
        raise ValueError("序号或设备时间超过 uint32 范围")
    return number


def _finite(value: str) -> float:
    if not _FLOAT.fullmatch(value):
        raise ValueError("u、y、r 必须为有限十进制数，不能为空、NaN 或 Inf")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("u、y、r 必须为有限数")
    return number


def encode_frame(seq: int, t_ms: int, u: float, y: float, r: float) -> bytes:
    for value in (seq, t_ms):
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= UINT32_MAX:
            raise ValueError("seq、t_ms 必须为 uint32 整数")
    values = [float(value) for value in (u, y, r)]
    if not all(math.isfinite(value) for value in values):
        raise ValueError("u、y、r 必须为有限数")
    payload = (f"CL1,{seq},{t_ms}," + ",".join(format(value, ".17g") for value in values)).encode("ascii")
    return payload + f"*{crc16_ccitt_false(payload):04X}\n".encode("ascii")


def encode_imu_frame(seq: int, t_ms: int, ax: float, ay: float, az: float,
                     gx: float, gy: float, gz: float) -> bytes:
    """CL2: acceleration in m/s² and angular rate in rad/s, not ADC counts."""
    for value in (seq, t_ms):
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= UINT32_MAX:
            raise ValueError("seq、t_ms 必须为 uint32 整数")
    values = [float(value) for value in (ax, ay, az, gx, gy, gz)]
    if not all(math.isfinite(value) for value in values):
        raise ValueError("六轴数据必须为有限数")
    payload = (f"CL2,{seq},{t_ms},"+",".join(format(value, ".17g") for value in values)).encode("ascii")
    return payload+f"*{crc16_ccitt_false(payload):04X}\n".encode("ascii")


class ProtocolParser:
    """Incremental line parser. Reset by creating a new parser per acquisition.

    CSV deliberately requires its exact column header.  An unexpected device
    reset/backwards clock is rejected and reported instead of joining sessions.
    Sequence gaps count missing sequence values, not malformed lines.
    """
    def __init__(self, mode: str = "cl1", max_line: int = 4096):
        if mode not in ("cl1", "cl2", "csv"):
            raise ValueError("mode 必须为 cl1、cl2 或 csv")
        if not isinstance(max_line, int) or max_line < 32:
            raise ValueError("max_line 必须至少为 32")
        self.mode = mode
        self.max_line = max_line
        self.stats = dict.fromkeys(("accepted", "malformed", "crc_errors", "sequence_gaps",
                                   "duplicates", "out_of_order", "buffer_overflow"), 0)
        self.last_error = ""
        self._buffer = bytearray()
        self._discarding = False
        self._header: tuple[str, ...] | None = None
        self._last_seq: int | None = None
        self._last_raw_time: int | None = None
        self._unwrapped_time: int | None = None

    def _reject(self, counter: str, message: str) -> None:
        self.stats[counter] += 1
        self.last_error = message

    def feed(self, data: bytes) -> list[Frame]:
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise TypeError("feed 接收 bytes")
        frames: list[Frame] = []
        # Scan complete lines without ever retaining an unbounded partial line.
        for chunk in bytes(data).splitlines(keepends=True):
            # Only LF is a delimiter: CR within a line is not a second record.
            # splitlines also recognizes lone CR, so handle each resulting chunk
            # as a fragment unless it actually ends in LF.
            complete = chunk.endswith(b"\n")
            if self._discarding:
                if complete:
                    self._discarding = False
                continue
            if len(self._buffer) + len(chunk) > self.max_line + 2:
                self._buffer.clear()
                self._discarding = not complete
                self._reject("buffer_overflow", "单行超过长度限制，整行已丢弃")
                continue
            self._buffer.extend(chunk)
            if not complete:
                continue
            line = bytes(self._buffer[:-1])
            self._buffer.clear()
            if line.endswith(b"\r"):
                line = line[:-1]
            if len(line) > self.max_line:
                self._reject("buffer_overflow", "单行超过长度限制，整行已丢弃")
                continue
            if not line:
                continue
            frame = self._line(line)
            if frame is not None:
                frames.append(frame)
        return frames

    def _line(self, line: bytes) -> Frame | None:
        try:
            text = line.decode("ascii")
            channels = None
            if self.mode in ("cl1", "cl2"):
                parts = text.split("*")
                if len(parts) != 2 or not re.fullmatch(r"[0-9A-Fa-f]{4}", parts[1]):
                    raise ValueError("校验帧应为所选协议的字段后接 *XXXX")
                payload, checksum = parts
                if crc16_ccitt_false(payload.encode("ascii")) != int(checksum, 16):
                    self._reject("crc_errors", "CRC 校验失败，整帧已丢弃")
                    return None
                fields = payload.split(",")
                expected_count = 6 if self.mode == "cl1" else 9
                if len(fields) != expected_count or fields[0] != self.mode.upper():
                    raise ValueError(f"{self.mode.upper()} 帧字段或协议标记不符；请核对接收模式")
                seq, raw_time = _uint32(fields[1]), _uint32(fields[2])
                if self.mode == "cl2":
                    channels = dict(zip(IMU_CHANNELS, map(_finite, fields[3:])))
                    u, y, r = 0., channels["gz"], 0.
                else:
                    u, y, r = map(_finite, fields[3:])
            else:
                fields = text.split(",")
                header = tuple(fields)
                imu_header = ("seq", "t_ms", *IMU_CHANNELS)
                valid_headers = (("seq", "t_ms", "u", "y", "r"), ("t_ms", "u", "y", "r"), imu_header)
                if self._header is None:
                    if header not in valid_headers:
                        raise ValueError("CSV 首行须为 seq,t_ms,u,y,r、t_ms,u,y,r 或 seq,t_ms,ax,ay,az,gx,gy,gz")
                    self._header = header
                    return None
                if header in valid_headers:
                    raise ValueError("采集中出现重复表头；设备重启后请重新开始采集")
                if len(fields) != len(self._header):
                    raise ValueError("CSV 列数与表头不符")
                if self._header[0] == "seq":
                    seq, raw_time = _uint32(fields[0]), _uint32(fields[1])
                    if self._header == imu_header:
                        channels = dict(zip(IMU_CHANNELS, map(_finite, fields[2:])))
                        u, y, r = 0., channels["gz"], 0.
                    else:
                        u, y, r = map(_finite, fields[2:])
                else:
                    seq = 0 if self._last_seq is None else (self._last_seq + 1) & UINT32_MAX
                    raw_time = _uint32(fields[0])
                    u, y, r = map(_finite, fields[1:])
            sequence_from_device = self.mode in ("cl1", "cl2") or (self._header is not None and self._header[0] == "seq")
            return self._accept(seq, raw_time, u, y, r, sequence_from_device, self.mode in ("cl1", "cl2"), channels)
        except (ValueError, UnicodeError) as exc:
            self._reject("malformed", str(exc))
            return None

    def _accept(self, seq: int, raw_time: int, u: float, y: float, r: float, seq_from_device: bool = True,
                crc_verified: bool = True, channels: dict[str, float] | None = None) -> Frame | None:
        seq_step = 1
        if self._last_seq is not None:
            seq_step = (seq - self._last_seq) & UINT32_MAX
            if seq_step == 0:
                self._reject("duplicates", "重复序号，已丢弃")
                return None
            if seq_step >= _HALF32:
                self._reject("out_of_order", "序号倒退或设备重启，请重新开始采集")
                return None
        unwrapped = raw_time
        if self._last_raw_time is not None:
            time_step = (raw_time - self._last_raw_time) & UINT32_MAX
            if time_step >= _HALF32:
                self._reject("out_of_order", "设备时间倒退或设备重启，请重新开始采集")
                return None
            unwrapped = self._unwrapped_time + time_step
        self.stats["sequence_gaps"] += seq_step - 1
        self.stats["accepted"] += 1
        self._last_seq, self._last_raw_time, self._unwrapped_time = seq, raw_time, unwrapped
        return Frame(seq, unwrapped, u, y, r, seq_from_device=seq_from_device, crc_verified=crc_verified, channels=channels)


def list_ports() -> list[dict]:
    """Enumerate port metadata, without connecting to any device."""
    from serial.tools import list_ports as serial_ports
    result = []
    for port in serial_ports.comports():
        description = port.description or "串行端口"
        hint = " ".join(str(getattr(port, name, "") or "") for name in
                        ("description", "hwid", "manufacturer" )).lower()
        result.append({"device": port.device, "description": description,
                       "is_bluetooth": any(word in hint for word in ("bluetooth", "bthenum", "蓝牙"))})
    return sorted(result, key=lambda port: [int(part) if part.isdigit() else part.lower()
                                           for part in re.split(r"(\d+)", port["device"])])


class SerialReceiver:
    """Bounded read-only receiver; all native open/read/close run off the UI.

    serial_factory follows serial.serial_for_url(..., do_not_open=True).
    stop() signals cancellation immediately; read timeout is 0.1 seconds.
    No automatic reconnect, transmit, input flush, or device reset is performed.
    """
    def __init__(self, port: str, baudrate: int = 115200, mode: str = "cl1",
                 queue_limit: int = 10000, serial_factory: Callable | None = None):
        if not isinstance(port, str) or not port.strip():
            raise ValueError("请选择一个端口")
        if isinstance(baudrate, bool) or not isinstance(baudrate, int) or baudrate <= 0:
            raise ValueError("波特率必须为正整数")
        if isinstance(queue_limit, bool) or not isinstance(queue_limit, int) or queue_limit <= 0:
            raise ValueError("queue_limit 必须为正整数")
        self.port, self.baudrate, self.mode = port, baudrate, mode
        self.queue_limit = queue_limit
        self._factory = serial_factory
        self.parser = ProtocolParser(mode)
        self._queue: deque[Frame] = deque()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._status, self._error = "idle", None
        self._queue_dropped = 0
        self._received_bytes = 0
        self._last_received: float | None = None

    @property
    def status(self) -> str:
        with self._lock:
            return self._status

    @property
    def error(self) -> str | None:
        with self._lock:
            return self._error

    @property
    def stats(self) -> dict:
        with self._lock:
            return {**self.parser.stats, "queue_dropped": self._queue_dropped,
                    "queued": len(self._queue), "received_bytes": self._received_bytes,
                    "last_error": self.parser.last_error,
                    "last_data_age_s": (None if self._last_received is None else
                                        time.monotonic() - self._last_received)}

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise RuntimeError("采集线程仍在运行，请等待连接释放")
            self.parser = ProtocolParser(self.mode)
            self._queue.clear()
            self._queue_dropped = self._received_bytes = 0
            self._last_received = None
            self._error, self._status = None, "connecting"
            self._stop.clear()
            self._thread = threading.Thread(target=self._read_loop, name="CLabSerial", daemon=True)
            self._thread.start()

    def drain(self, max_items: int = 2000) -> list[Frame]:
        if not isinstance(max_items, int) or max_items < 0:
            raise ValueError("max_items 必须为非负整数")
        with self._lock:
            return [self._queue.popleft() for _ in range(min(max_items, len(self._queue)))]

    def stop(self) -> None:
        # Never close/join here: a Windows Bluetooth driver may block on open or
        # close despite a read timeout.  The daemon worker owns native cleanup.
        self._stop.set()
        with self._lock:
            self._status = "stopped"

    def _read_loop(self) -> None:
        stream = None
        connected = False
        try:
            factory = self._factory
            if factory is None:
                from serial import serial_for_url
                factory = serial_for_url
            stream = factory(self.port, baudrate=self.baudrate, timeout=0.1,
                             write_timeout=0.1, do_not_open=True,
                             xonxoff=False, rtscts=False, dsrdtr=False)
            # Set inactive modem-control lines before opening where supported.
            stream.dtr = False
            stream.rts = False
            if self._stop.is_set():
                return
            stream.open()
            if self._stop.is_set():
                return
            connected = True
            with self._lock:
                self._status = "connected"
            while not self._stop.is_set():
                chunk = stream.read(4096)
                if self._stop.is_set():
                    break
                if not chunk:
                    if not stream.is_open:
                        raise OSError("端口已关闭")
                    # A timeout is normal and does not imply disconnection.
                    continue
                with self._lock:
                    self._received_bytes += len(chunk)
                    self._last_received = time.monotonic()
                    for frame in self.parser.feed(chunk):
                        if len(self._queue) >= self.queue_limit:
                            self._queue.popleft()
                            self._queue_dropped += 1
                        self._queue.append(frame)
        except Exception as exc:
            if not self._stop.is_set():
                with self._lock:
                    self._error = f"{type(exc).__name__}: {exc}"
                    self._status = "disconnected" if connected else "error"
        finally:
            if stream is not None:
                try:
                    stream.close()
                except Exception as exc:
                    if not self._stop.is_set():
                        with self._lock:
                            self._error = f"关闭端口失败：{exc}"
                            self._status = "error"
            if self._stop.is_set():
                with self._lock:
                    self._status = "stopped"
