"""Rest-to-rest reference motion of one linear axis in SI units."""
from dataclasses import dataclass
import math

import numpy as np


@dataclass
class MotionReference:
    position: np.ndarray
    velocity: np.ndarray
    acceleration: np.ndarray
    duration: float


def plan_motion(time, distance, vmax, amax, jmax, profile):
    """Sample the analytic reference at the supplied times, holding the endpoints."""
    t = np.asarray(time, dtype=float)
    if t.ndim != 1 or not np.all(np.isfinite(t)):
        raise ValueError("时间应为一维有限数值。")
    if not math.isfinite(distance) or not all(math.isfinite(x) and x > 0 for x in (vmax, amax, jmax)):
        raise ValueError("行程应为有限数值，运动限值必须为正。")
    if profile not in ("trapezoid", "s_curve"):
        raise ValueError("轨迹应选梯形或 S 形。")
    length = abs(distance)
    position = np.zeros_like(t)
    velocity = np.zeros_like(t)
    acceleration = np.zeros_like(t)
    if length == 0:
        return MotionReference(position, velocity, acceleration, 0.0)

    if profile == "trapezoid":
        peak = min(vmax, math.sqrt(length * amax))
        ramp = peak / amax
        coast = max(0.0, length / peak - ramp)
        segments = [(ramp, amax, 0), (coast, 0, 0), (ramp, -amax, 0)]
    else:
        # First design the fastest acceleration ramp reaching vmax. If the move
        # is too short for it, solve the rest-to-rest distance with no cruise.
        ramp = min(amax / jmax, math.sqrt(vmax / jmax))
        flat = max(0.0, vmax / (jmax * ramp) - ramp)
        coast = length / vmax - (2 * ramp + flat)
        if coast < 0:
            coast = 0.0
            ramp = min(amax / jmax, (length / (2 * jmax)) ** (1 / 3))
            flat = max(0.0, (math.sqrt(ramp*ramp + 4*length/(jmax*ramp)) - 3*ramp) / 2)
        a = jmax * ramp
        segments = [(ramp, 0, jmax), (flat, a, 0), (ramp, a, -jmax), (coast, 0, 0),
                    (ramp, 0, -jmax), (flat, -a, 0), (ramp, -a, jmax)]

    start = p = v = 0.0
    for duration, a, j in segments:
        if duration <= 0:
            continue
        end = start + duration
        active = (t >= start) & (t < end)
        tau = t[active] - start
        position[active] = p + tau*(v + tau*(a/2 + tau*j/6))
        velocity[active] = v + tau*(a + tau*j/2)
        acceleration[active] = a + j*tau
        p += duration*(v + duration*(a/2 + duration*j/6))
        v += duration*(a + duration*j/2)
        start = end
    position[t >= start] = length
    sign = math.copysign(1, distance)
    return MotionReference(sign*position, sign*velocity, sign*acceleration, start)
