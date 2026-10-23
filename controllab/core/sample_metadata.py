"""Validate optional acquisition metadata without changing sample values."""
from numbers import Real
import math


TRANSPORT_COUNTERS = ("accepted", "malformed", "crc_errors", "sequence_gaps", "duplicates",
                      "out_of_order", "buffer_overflow", "queue_dropped")


def validate_sequence(values, length):
    if values is None:
        return None
    if isinstance(values, (str, bytes, dict)):
        raise ValueError("采样序号必须是与记录等长的整数序列。")
    try:
        result = list(values)
    except TypeError:
        raise ValueError("采样序号必须是与记录等长的整数序列。") from None
    if len(result) != length:
        raise ValueError("采样序号与时间列长度不同。")
    for value in result:
        if (isinstance(value, bool) or not isinstance(value, Real) or not 0 <= value <= 0xFFFFFFFF
                or not math.isfinite(value) or int(value) != value):
            raise ValueError("采样序号应为 0～4294967295 的整数；溢出回绕保留原始序号。")
    return [int(value) for value in result]


def validate_transport_stats(value):
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("传输统计必须是计数字典。")
    result = {}
    for key in TRANSPORT_COUNTERS:
        if key not in value:
            continue
        count = value[key]
        if (isinstance(count, bool) or not isinstance(count, Real) or not 0 <= count <= 2**63-1
                or not math.isfinite(count) or int(count) != count):
            raise ValueError(f"传输计数 {key} 应为非负整数。")
        result[key] = int(count)
    return result
