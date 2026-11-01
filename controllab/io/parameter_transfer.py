"""Explicit, cancellable CP1 parameter transactions; never opens a port on import."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import math
import re
import struct
import time
import uuid

from controllab.core.control_core import Config
from controllab.io.serial_transport import crc16_ccitt_false


PARAMETER_KEYS = ("dt", "kp", "ki", "kd", "tf", "b", "c", "integral_separation", "limit",
                  "antiwindup", "measurement_tf", "measurement_quantum")
_ID = re.compile(r"[A-Za-z0-9]{1,24}\Z")
_MAX_LINE = 2048
_LIMITS = {"dt": (.0001, .2), "kp": (0., 10000.), "ki": (0., 10000.), "kd": (0., 10000.),
           "tf": (0., 10.), "b": (0., 1.), "c": (0., 1.), "integral_separation": (0., 1e6),
           "limit": (.001, 10000.), "measurement_tf": (0., 10.), "measurement_quantum": (0., 10000.)}


class TransferError(ValueError):
    """A transaction did not provide evidence of applied device parameters."""


class TransferCancelled(TransferError):
    pass


@dataclass(frozen=True)
class TransferResult:
    config: Config
    revision: int
    id: str
    port: str
    baud: int
    readback: dict
    previous_revision: int


def parameter_values(config):
    c = Config.from_dict(asdict(config))
    if c.controller != "pid" or c.cascade:
        raise TransferError("CP1 当前只支持单环 PID；串级、LQR 和 MPC 请使用各自固件接口。")
    result = {}
    for key in PARAMETER_KEYS:
        value = getattr(c, key)
        if key == "antiwindup":
            result[key] = int(value)
            continue
        single = struct.unpack("f", struct.pack("f", value))[0]
        if not math.isfinite(single) or (value != 0 and single == 0):
            raise TransferError(f"{key} 不能由固件 float32 表示，请调整数量级。")
        result[key] = float(value)
    return result


def _revision(value):
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 0xFFFFFFFF:
        raise TransferError("参数版本应为 uint32 整数。")
    return value


def encode_frame(transaction_id, verb, payload=""):
    if not isinstance(transaction_id, str) or not _ID.fullmatch(transaction_id):
        raise TransferError("事务 ID 应为 1～24 个字母或数字。")
    if verb not in ("CAPS", "GET", "SET", "VALUES", "ACK", "ERR"):
        raise TransferError("CP1 动词无效。")
    if (not isinstance(payload, str) or any(char in payload for char in ",*\r\n")
            or any(not 33 <= ord(char) <= 126 for char in payload)):
        raise TransferError("CP1 内容含保留分隔符。")
    try:
        body = f"CP1,{transaction_id},{verb},{payload}".encode("ascii")
    except UnicodeEncodeError as exc:
        raise TransferError("CP1 只使用 ASCII。") from exc
    if len(body)+6 > _MAX_LINE:
        raise TransferError("CP1 帧过长。")
    return body+f"*{crc16_ccitt_false(body):04X}\n".encode("ascii")


def decode_frame(line):
    try:
        if len(line) > _MAX_LINE:
            raise TransferError("CP1 响应帧过长。")
        text = bytes(line).decode("ascii").rstrip("\r\n")
        body, checksum = text.rsplit("*", 1)
        if len(checksum) != 4 or not re.fullmatch(r"[0-9A-Fa-f]{4}", checksum):
            raise TransferError("CP1 校验字段无效。")
        if crc16_ccitt_false(body.encode("ascii")) != int(checksum, 16):
            raise TransferError("CP1 CRC 校验失败，未确认参数。")
        parts = body.split(",")
        if len(parts) != 4 or parts[0] != "CP1":
            raise TransferError("CP1 字段数或版本无效。")
        encode_frame(parts[1], parts[2], parts[3])
        return parts[1], parts[2], parts[3]
    except (ValueError, TypeError, UnicodeError) as exc:
        if isinstance(exc, TransferError):
            raise
        raise TransferError("无法解析 CP1 响应。") from exc


def values_payload(config, revision):
    values = parameter_values(config)
    return ";".join([f"revision={_revision(revision)}"] +
                    [f"{key}={values[key]:.9g}" for key in PARAMETER_KEYS])


def parse_values(payload):
    parts = payload.split(";")
    fields = {}
    for item in parts:
        pair = item.split("=")
        if len(pair) != 2 or pair[0] in fields:
            raise TransferError("参数回读有重复或无效字段。")
        fields[pair[0]] = pair[1]
    if set(fields) != set(PARAMETER_KEYS) | {"revision"}:
        raise TransferError("参数回读未包含且仅包含当前协议所需的全部字段。")
    if not fields["revision"].isdigit():
        raise TransferError("回读版本不是 uint32。")
    revision = _revision(int(fields.pop("revision")))
    values = {}
    for key, text in fields.items():
        if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", text):
            raise TransferError(f"回读 {key} 不是十进制数值。")
        try:
            number = float(text)
        except ValueError as exc:
            raise TransferError(f"回读 {key} 不是数值。") from exc
        if not math.isfinite(number):
            raise TransferError("回读包含非有限数值。")
        if key == "antiwindup":
            if number not in (0., 1.):
                raise TransferError("回读 antiwindup 必须是 0 或 1。")
            values[key] = bool(number)
        else:
            values[key] = number
    # Same limits as the actual simulation / generated PID implementation.
    checked = dict(values)
    for key, (low, high) in _LIMITS.items():
        # A legitimate float32 endpoint can straddle the decimal Python bound
        # (e.g. Ts=.2 -> .20000000298). Normalize only for range validation;
        # preserve and compare the actual returned device value afterwards.
        if checked[key] < low and math.isclose(checked[key], low, rel_tol=3e-6, abs_tol=0.):
            checked[key] = low
        if checked[key] > high and math.isclose(checked[key], high, rel_tol=3e-6, abs_tol=0.):
            checked[key] = high
    Config(**checked).validate()
    return revision, values


def preview_frames(config, revision=1, transaction_id="OFFLINE"):
    """Generate four host requests for offline review, without opening hardware."""
    payload = values_payload(config, revision)
    return [encode_frame(transaction_id+str(i), verb, data).decode("ascii") for i, (verb, data) in enumerate(
        (("CAPS", ""), ("GET", ""), ("SET", payload), ("GET", "")), 1)]


class TransferClient:
    def __init__(self, port_factory=None, timeout=2.):
        if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or not math.isfinite(timeout) or not .1 <= timeout <= 30:
            raise TransferError("响应超时应为 0.1～30 秒。")
        self.port_factory, self.timeout = port_factory, float(timeout)

    @staticmethod
    def _cancel(cancel):
        if cancel is not None and cancel.is_set():
            raise TransferCancelled("参数事务已取消；设备可能已收到 SET，请重新回读确认实际状态。")

    def deploy(self, port, baud, config, cancel_event=None, progress=None):
        snapshot = Config.from_dict(asdict(config))
        requested = parameter_values(snapshot)
        if not isinstance(port, str) or not port.strip():
            raise TransferError("请明确选择一个 COM 端口。")
        if isinstance(baud, bool) or not isinstance(baud, int) or not 1200 <= baud <= 3000000:
            raise TransferError("波特率应为 1200～3000000 的整数。")
        self._cancel(cancel_event)
        token = uuid.uuid4().hex[:12]
        revision = int(uuid.uuid4().hex[:8], 16)
        receive_buffer = bytearray()
        device = None
        notify = progress or (lambda message: None)
        try:
            factory = self.port_factory
            if factory is None:
                import serial
                factory = serial.serial_for_url
            notify(f"正在打开 {port}，读取设备能力；尚未发送参数。")
            device = factory(port, baudrate=baud, timeout=.1, write_timeout=.5, do_not_open=True)
            device.open()
            self._cancel(cancel_event)

            def exchange(verb, payload, expected, index):
                self._cancel(cancel_event)
                tx = token+str(index)
                frame = encode_frame(tx, verb, payload)
                if device.write(frame) != len(frame):
                    raise TransferError("串口未完整写入请求，事务未确认。")
                deadline = time.monotonic()+self.timeout
                while time.monotonic() < deadline:
                    self._cancel(cancel_event)
                    chunk = device.read(256)
                    if chunk:
                        receive_buffer.extend(chunk)
                        if len(receive_buffer) > _MAX_LINE*4:
                            raise TransferError("设备响应超出缓冲限制。")
                    while b"\n" in receive_buffer:
                        line, _, rest = receive_buffer.partition(b"\n")
                        receive_buffer[:] = rest
                        if not line.startswith(b"CP1,"):
                            continue
                        response_id, response_verb, value = decode_frame(line)
                        if response_id != tx:
                            continue
                        if response_verb == "ERR":
                            raise TransferError(f"设备拒绝参数事务：{value}")
                        if response_verb != expected:
                            raise TransferError(f"预期 {expected}，收到 {response_verb}，未确认参数。")
                        return value
                raise TransferError(f"等待 {expected} 超时。设备需要实现 CP1；尚未完成参数确认。")

            if exchange("CAPS", "", "CAPS", 1) != "PID1":
                raise TransferError("设备未声明支持 PID1 原子应用和真实回读，未发送 SET。")
            notify("已确认 CP1/PID1，读取设备当前参数。")
            previous_revision, _ = parse_values(exchange("GET", "", "VALUES", 2))
            notify(f"当前版本 {previous_revision}；发送版本 {revision}，等待 ACK。")
            ack = exchange("SET", values_payload(snapshot, revision), "ACK", 3)
            if ack != f"revision={revision}":
                raise TransferError("ACK 参数版本不匹配；必须重新回读设备状态。")
            notify("收到 ACK，正在回读全部参数；此时仍未确认成功。")
            applied_revision, readback = parse_values(exchange("GET", "", "VALUES", 4))
            if applied_revision != revision:
                raise TransferError("回读参数版本与发送版本不一致。")
            for key in PARAMETER_KEYS:
                expected, actual = requested[key], readback[key]
                if key == "antiwindup":
                    same = bool(expected) == actual
                else:
                    same = not (expected != 0 and actual == 0) and math.isclose(expected, actual, rel_tol=3e-6, abs_tol=0.)
                if not same:
                    raise TransferError(f"回读 {key}={actual!r} 与发送值 {expected!r} 不匹配；未登记部署成功。")
            self._cancel(cancel_event)
            return TransferResult(snapshot, revision, token, port, baud, readback, previous_revision)
        except TransferError:
            raise
        except Exception as exc:
            raise TransferError(f"参数传输失败：{exc}") from exc
        finally:
            if device is not None:
                try:
                    device.close()
                except Exception:
                    pass
