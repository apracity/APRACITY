"""Exact, additive parameter steps shared by the desktop editing controls."""
from decimal import Decimal, InvalidOperation, localcontext


def _decimal(value, label):
    text = str(value).strip()
    if not text or len(text) > 128:
        raise ValueError(f"{label}应为有效有限数值。")
    try:
        number = Decimal(text)
    except (InvalidOperation, ValueError):
        raise ValueError(f"{label}应为有效有限数值。") from None
    if not number.is_finite() or abs(number.adjusted()) > 300:
        raise ValueError(f"{label}应为可表示的有限数值。")
    return number


def validate_numeric_step(step, *, integer=False, odd=False):
    """Validate a positive additive step; odd-valued fields require even steps."""
    value = _decimal(step, "步进")
    if value <= 0:
        raise ValueError("步进必须大于零。")
    if integer or odd:
        if value != value.to_integral_value():
            raise ValueError("整数参数的步进必须为正整数。")
    if odd and int(value) % 2 != 0:
        raise ValueError("奇数窗口的步进必须为正偶数，例如 2。")
    return value


def adjust_numeric_text(current, step, direction, *, minimum=None, maximum=None,
                        integer=False, odd=False):
    """Return exact current ± step text; invalid inputs never produce a value.

    Bounds apply to both the current value and the candidate. No clamping occurs.
    Decimal arithmetic keeps repeated steps such as 0.1 free of binary drift.
    """
    if isinstance(direction, bool) or direction not in (-1, 1):
        raise ValueError("调节方向必须为 -1 或 1。")
    value = _decimal(current, "当前参数")
    increment = validate_numeric_step(step, integer=integer, odd=odd)
    lower = None if minimum is None else _decimal(minimum, "下界")
    upper = None if maximum is None else _decimal(maximum, "上界")
    if lower is not None and upper is not None and lower > upper:
        raise ValueError("参数范围无效。")

    def validate(number):
        if (integer or odd) and number != number.to_integral_value():
            raise ValueError("当前参数与调节结果必须为整数。")
        if odd and int(number) % 2 != 1:
            raise ValueError("窗口必须为奇数，请先修正当前参数。")
        if lower is not None and number < lower:
            raise ValueError(f"参数不得小于 {lower:g}；未修改数值。")
        if upper is not None and number > upper:
            raise ValueError(f"参数不得大于 {upper:g}；未修改数值。")

    validate(value)
    # Align all decimal places before adding; do not depend on process-wide
    # Decimal precision, which another library is free to change.
    precision = max(len(value.as_tuple().digits), len(increment.as_tuple().digits))
    precision += abs(value.as_tuple().exponent - increment.as_tuple().exponent) + 4
    with localcontext() as context:
        context.prec = max(28, precision)
        candidate = value + increment * direction
    validate(candidate)
    if candidate == 0:
        return "0"
    text = format(candidate, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text
