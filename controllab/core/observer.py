"""Discrete state observers for the local control laboratory.

The module is deliberately pure numerics: it imports no Tk, serial or device
code.  ``StateObserver`` reconstructs the state that the LQR / MPC controllers
currently receive from the simulator's ideal ``rate`` channel.  The model is
the exact zero-order-hold discretization returned by
``advanced_control.state_matrices(config)`` in the coordinates
``[output y, velocity v]``; a first-order plant has the single state ``[y]``.

Design notes (see also ``learning_notes.py``, LQR topic around p.70 and Kalman
topic around p.76):

* Observer poles should normally be 2--5 times faster than the controller
  poles.  ``pole_factor`` expresses that speed-up in discrete time.
* Luenberger is a transparent pole-placement design: with an accurate model it
  is cheap and predictable, but a high gain also amplifies measurement noise.
* Kalman explicitly trades model uncertainty (``process_var``, Q) against
  measurement noise (``measurement_var``, R).  It is preferable when the
  measurement is noisy or the model is only approximate; Q and R here are noise
  variances, not LQR/MPC cost weights.
* The observer uses the nominal, delay-free model.  Like ``advanced_control``,
  it does **not** compensate an extra execution delay (``Config.delay``), and it
  makes no claim of having been validated on real hardware.

Luenberger pole rule implemented here (deterministic and testable):

1. Take the base poles ``p`` from ``A - B K`` of the same LQR Riccati design
   when ``config.controller`` is ``"lqr"`` or ``"mpc"`` (MPC has no fixed
   closed-loop poles, so its cost weights are represented by the LQR design);
   otherwise take ``eig(A)`` of the plant.
2. Write each base pole as ``p = r * exp(1j * theta)``.
   If ``r < 1 - 1e-9`` use ``r_obs = r ** pole_factor``; a pole on or outside
   the unit circle (an integrator / marginally stable plant) is pulled inside
   with ``r_obs = 1 / pole_factor``.
3. Keep the angle, i.e. ``p_obs = r_obs * exp(1j * theta)``, and clamp
   ``r_obs`` to ``[1e-6, 1 - 1e-6]``.
4. Place the poles of ``A - L C`` at those ``p_obs`` with the SISO Ackermann
   formula.

The update implemented for Luenberger is the standard predictor form::

    x[k+1] = A x[k] + B u[k] + L (y[k] - C x[k])
    e[k+1] = (A - L C) e[k]

The returned estimate is the current corrected readout
``x[k] + L (y[k] - C x[k])`` so callers get ``(y_hat, v_hat)`` for sample
``k``.  For n == 1 the second value is always ``0.0``; no fictitious velocity
state is created.

Kalman uses the usual discrete predict/update recursion with Joseph-form
covariance updates; ``update(u, y)`` returns the posterior estimate at the
current sample and then predicts the next sample with ``u``.
"""

from __future__ import annotations

import math
import numbers

import numpy as np
from scipy.linalg import solve_discrete_are

from controllab.core.advanced_control import LQRController, state_matrices
from controllab.core.configuration import Config


_MIN_POLE = 1e-6
_MAX_POLE = 1.0 - 1e-6


def _finite_number(value, name):
    """Return a finite Python float, rejecting bools, NaN and infinities."""
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise ValueError(f"{name} 必须是有限数值。")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} 必须是有限数值。")
    return result


def _positive_number(value, name):
    result = _finite_number(value, name)
    if result <= 0.0:
        raise ValueError(f"{name} 必须大于 0。")
    return result


def _as_config(config):
    """Accept a Config or a validated dict and return a validated Config copy."""
    if isinstance(config, Config):
        return config.validate()
    if isinstance(config, dict):
        return Config.from_dict(config)
    raise ValueError("config 必须是 Config 或参数字典。")


def _shrink_poles(base_poles, factor):
    """Apply the documented radius mapping while preserving each angle."""
    desired = []
    for pole in np.asarray(base_poles, dtype=complex).ravel():
        radius = abs(pole)
        if radius >= 1.0 - 1e-9:
            new_radius = 1.0 / factor
        else:
            new_radius = radius ** factor
        new_radius = min(max(new_radius, _MIN_POLE), _MAX_POLE)
        if abs(pole.imag) <= 1e-12:
            desired.append(complex(math.copysign(new_radius, pole.real), 0.0))
        else:
            angle = math.atan2(pole.imag, pole.real)
            desired.append(complex(new_radius * math.cos(angle),
                                   new_radius * math.sin(angle)))
    result = np.asarray(desired, dtype=complex)
    if result.shape != (len(base_poles),):
        raise ValueError("观测器极点数量与状态数量不一致。")
    return result


def _ackermann_observer_gain(a, c, poles):
    """SISO Ackermann formula for L such that eig(A - L C) == poles."""
    n = a.shape[0]
    observability = np.vstack([c @ np.linalg.matrix_power(a, i) for i in range(n)])
    if np.linalg.matrix_rank(observability) < n:
        raise ValueError("当前模型对输出测量不可观测，无法配置观测器极点。")
    coefficients = np.poly(np.asarray(poles, dtype=complex))
    coefficients = np.real_if_close(coefficients, tol=1000)
    if np.iscomplexobj(coefficients):
        if np.max(np.abs(coefficients.imag)) > 1e-8:
            raise ValueError("观测器极点无法组成实系数特征多项式。")
        coefficients = coefficients.real
    polynomial = np.linalg.matrix_power(a, n)
    for index in range(1, n + 1):
        polynomial = polynomial + coefficients[index] * np.linalg.matrix_power(a, n - index)
    selector = np.zeros((n, 1))
    selector[-1, 0] = 1.0
    try:
        gain = polynomial @ np.linalg.solve(observability, selector)
    except np.linalg.LinAlgError as exc:
        raise ValueError("观测器极点配置失败，请检查采样周期和模型参数。") from exc
    gain = np.asarray(gain, dtype=float)
    if not np.all(np.isfinite(gain)):
        raise ValueError("观测器增益不是有限数值，请调整采样周期或极点倍数。")
    return gain


def _base_poles(config, a):
    """Return (poles, source, note) used as the observer-pole reference."""
    if getattr(config, "controller", None) in ("lqr", "mpc"):
        note = ""
        if config.controller == "mpc":
            note = "MPC 没有固定闭环极点，基准取同权重的 LQR 闭环极点。"
        try:
            designed = LQRController(config)
            poles = np.linalg.eigvals(designed.a - designed.b @ designed.k)
            if np.all(np.isfinite(poles)):
                return poles, "controller", note
        except (ValueError, np.linalg.LinAlgError, FloatingPointError) as exc:
            fallback = f"控制器极点不可用，回退到对象极点：{exc}"
            return np.linalg.eigvals(a), "plant", (note + " " + fallback).strip()
    return np.linalg.eigvals(a), "plant", ""


def _poles_match(actual, desired):
    actual = np.sort_complex(np.asarray(actual, dtype=complex).ravel())
    desired = np.sort_complex(np.asarray(desired, dtype=complex).ravel())
    if actual.shape != desired.shape:
        return False
    tolerance = 1e-7 * max(1.0, float(np.max(np.abs(desired))))
    return float(np.max(np.abs(actual - desired))) <= tolerance


class StateObserver:
    """Discrete Luenberger or Kalman observer for the plant in ``state_matrices``."""

    def __init__(self, config, kind="luenberger", pole_factor=3.0,
                 process_var=1e-4, measurement_var=1e-2):
        self.config = _as_config(config)
        if kind not in ("luenberger", "kalman"):
            raise ValueError("观测器类型必须是 luenberger 或 kalman。")
        self.kind = kind
        self.model = self.config.model
        self.dt = _finite_number(self.config.dt, "dt")
        self.pole_factor = _finite_number(pole_factor, "pole_factor")
        if not 1.0 <= self.pole_factor <= 50.0:
            raise ValueError("pole_factor 应在 1～50 之间。")
        self.process_var = _positive_number(process_var, "process_var")
        self.measurement_var = _positive_number(measurement_var, "measurement_var")

        self.a, self.b = state_matrices(self.config)
        self.n = self.a.shape[0]
        if self.n not in (1, 2):
            raise ValueError("观测器只支持一阶或二阶状态模型。")
        self.c = np.zeros((1, self.n))
        self.c[0, 0] = 1.0
        self.state_names = ["输出"] if self.n == 1 else ["输出", "速度"]
        self.delay_compensation = False
        self.base_source = "plant"
        self.base_note = ""
        self._assumptions = (
            "使用无延迟的离散名义模型；状态坐标为 [输出, 速度]（一阶对象只有输出），"
            "测量矩阵 C=[1,0]（一阶 C=[1]），速度不是直接测量量。设计模型不补偿额外执行时延；"
            "未建模动态和噪声统计需要按实际装置另行标定。"
        )

        if kind == "luenberger":
            self._design_luenberger()
        else:
            self._design_kalman()
        self.reset()

    def _design_luenberger(self):
        base_poles, source, note = _base_poles(self.config, self.a)
        self.base_source = source
        self.base_note = note
        self._base_poles = np.asarray(base_poles, dtype=complex)
        desired = _shrink_poles(self._base_poles, self.pole_factor)
        self._gain = _ackermann_observer_gain(self.a, self.c, desired)
        actual = np.linalg.eigvals(self.a - self._gain @ self.c)
        if not np.all(np.isfinite(actual)):
            raise ValueError("观测器闭环极点不是有限数值，请调整采样周期。")
        if np.max(np.abs(actual)) >= 1.0 + 1e-9:
            raise ValueError("观测器设计没有稳定，请调整 pole_factor 或采样周期。")
        if not _poles_match(actual, desired):
            raise ValueError("观测器极点配置没有达到目标位置，请调整采样周期。")
        self._poles = actual
        self._assumptions += (
            " Luenberger 使用输出误差和固定增益；极点越靠原点收敛越快，"
            "但高增益也会放大测量噪声。"
        )

    def _design_kalman(self):
        self._q = self.process_var * np.eye(self.n)
        self._r = np.array([[self.measurement_var]])
        try:
            covariance = solve_discrete_are(self.a.T, self.c.T, self._q, self._r)
        except (ValueError, np.linalg.LinAlgError) as exc:
            raise ValueError("Kalman 稳态增益无法求解，请调整噪声方差或采样周期。") from exc
        innovation_covariance = self.c @ covariance @ self.c.T + self._r
        scale = float(innovation_covariance[0, 0])
        if not math.isfinite(scale) or scale <= 0.0:
            raise ValueError("Kalman 新息方差无效，请调整噪声方差。")
        self._gain = (covariance @ self.c.T) / scale
        self._gain = np.asarray(self._gain, dtype=float)
        if not np.all(np.isfinite(self._gain)):
            raise ValueError("Kalman 稳态增益不是有限数值，请调整噪声方差。")
        error_map = self.a @ (np.eye(self.n) - self._gain @ self.c)
        self._poles = np.linalg.eigvals(error_map)
        if not np.all(np.isfinite(self._poles)) or np.max(np.abs(self._poles)) >= 1.0 + 1e-9:
            raise ValueError("Kalman 误差模型没有稳定，请调整噪声方差或采样周期。")
        self._base_poles = np.linalg.eigvals(self.a)
        self.base_source = "plant"
        self._assumptions += (
            " Kalman 的 Q=process_var*I、R=measurement_var 是噪声方差假设，"
            "不是 LQR/MPC 的 Q/R 代价权重；Q 增大更相信测量，R 增大更平滑。"
        )

    def reset(self, y0=0.0, v0=0.0):
        """Reset the estimate; the next update starts from this prior."""
        y0 = _finite_number(y0, "y0")
        v0 = _finite_number(v0, "v0")
        self._x = np.array([y0] if self.n == 1 else [y0, v0], dtype=float)
        if self.kind == "kalman":
            # A unit initial covariance is deliberately neutral; callers that
            # know a better prior covariance can set ``_p`` after reset.
            self._p = np.eye(self.n)
            self._last_gain = self._gain.ravel().copy()

    @property
    def predicted_state(self):
        """Prior for the current sample, before consuming its measurement."""
        return self._x.copy()

    def update(self, u, y):
        """Consume one sample and return the estimated ``(y_hat, v_hat)``.

        ``u`` is the control applied during the current sampling interval and
        ``y`` is the current measurement.  For a first-order plant the second
        returned value is exactly ``0.0``.
        """
        u = _finite_number(u, "u")
        y = _finite_number(y, "y")
        if self.kind == "luenberger":
            innovation = y - float((self.c @ self._x).item())
            correction = self._gain.ravel() * innovation
            x_post = self._x + correction
            # Standard predictor form: the error map is A - L C.
            self._x = self.a @ self._x + self.b[:, 0] * u + correction
        else:
            innovation_variance = float((self.c @ self._p @ self.c.T).item()) + float(self._r[0, 0])
            if not math.isfinite(innovation_variance) or innovation_variance <= 0.0:
                raise ValueError("Kalman 新息方差超出数值范围。")
            gain = (self._p @ self.c.T) / innovation_variance
            innovation = y - float((self.c @ self._x).item())
            x_post = self._x + gain.ravel() * innovation
            identity_minus = np.eye(self.n) - gain @ self.c
            posterior = identity_minus @ self._p @ identity_minus.T + gain @ self._r @ gain.T
            posterior = (posterior + posterior.T) / 2.0
            self._x = self.a @ x_post + self.b[:, 0] * u
            self._p = self.a @ posterior @ self.a.T + self._q
            self._p = (self._p + self._p.T) / 2.0
            self._last_gain = gain.ravel().copy()
            if not np.all(np.isfinite(self._p)):
                raise ValueError("Kalman 协方差超出数值范围，请调整噪声方差。")
        if not np.all(np.isfinite(x_post)) or not np.all(np.isfinite(self._x)):
            raise ValueError("观测器状态超出数值范围，请调整参数。")
        y_hat = float((self.c @ x_post).item())
        if not math.isfinite(y_hat):
            raise ValueError("观测器输出超出数值范围，请调整参数。")
        if self.n == 1:
            return y_hat, 0.0
        v_hat = float(x_post[1])
        if not math.isfinite(v_hat):
            raise ValueError("观测器速度估计超出数值范围，请调整参数。")
        return y_hat, v_hat

    def info(self):
        """Return a fresh dictionary of the design, without hardware claims."""
        data = {
            "kind": self.kind,
            "model": self.model,
            "dt": self.dt,
            "state_names": list(self.state_names),
            "pole_factor": self.pole_factor,
            "poles": [complex(value) for value in self._poles],
            "discrete_poles": [str(complex(value)) for value in self._poles],
            "gain": [float(value) for value in self._gain.ravel()],
            "base_poles": [complex(value) for value in self._base_poles],
            "base_source": self.base_source,
            "delay_compensation": self.delay_compensation,
            "assumptions": self._assumptions,
        }
        if self.base_note:
            data["base_note"] = self.base_note
        if self.kind == "kalman":
            data.update({
                "process_var": self.process_var,
                "measurement_var": self.measurement_var,
                "Q": self._q.tolist(),
                "R": self._r.tolist(),
                "kalman_gain": [float(value) for value in self._gain.ravel()],
            })
        return data
