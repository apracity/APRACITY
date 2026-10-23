"""Small, observable state-feedback controllers for the local control laboratory.

The controller sees the current measured output and ideal velocity state. Execution
delay, disturbances and measurement noise remain part of the surrounding simulator.
The prediction models here deliberately do not contain a delay compensator.

Numerical APIs checked against the official SciPy documentation:
https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.cont2discrete.html
https://docs.scipy.org/doc/scipy/reference/generated/scipy.linalg.solve_discrete_are.html
https://docs.scipy.org/doc/scipy/reference/optimize.minimize-lbfgsb.html
"""

from __future__ import annotations

import math

import numpy as np
from scipy.linalg import block_diag, cho_factor, cho_solve, solve_discrete_are
from scipy.optimize import minimize
from scipy.signal import cont2discrete


def _number(config, name, low, high, include_low=True):
    value = getattr(config, name, None)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} 必须是有限数值。")
    if not (low <= value <= high if include_low else low < value <= high):
        raise ValueError(f"{name} 超出允许范围。")
    return float(value)


def state_matrices(config):
    """Return exact zero-order-hold A, B in the same [output, velocity] coordinates."""
    dt = _number(config, "dt", 0.0001, 0.2)
    gain = _number(config, "gain", 0.001, 100)
    model = getattr(config, "model", None)
    if model == "first":
        tau = _number(config, "tau", 0.0001, 100)
        ac = np.array([[-1.0 / tau]])
        bc = np.array([[gain / tau]])
    elif model == "second":
        wn = _number(config, "wn", 0.01, 100)
        zeta = _number(config, "zeta", 0, 5)
        ac = np.array([[0.0, 1.0], [-wn * wn, -2 * zeta * wn]])
        bc = np.array([[0.0], [gain * wn * wn]])
    elif model == "position":
        tau = _number(config, "tau", 0.0001, 100)
        ac = np.array([[0.0, 1.0], [0.0, -1.0 / tau]])
        bc = np.array([[0.0], [gain / tau]])
    elif model == "double":
        ac = np.array([[0.0, 1.0], [0.0, 0.0]])
        bc = np.array([[0.0], [gain]])
    else:
        raise ValueError("状态反馈模型无效。")
    n = len(ac)
    a, b, _, _, _ = cont2discrete((ac, bc, np.eye(n), np.zeros((n, 1))), dt, method="zoh")
    return a, b


class _StateController:
    def __init__(self, config):
        self.model = config.model
        self.gain = _number(config, "gain", 0.001, 100)
        self.dt = _number(config, "dt", 0.0001, 0.2)
        self.limit = _number(config, "limit", 0.001, 10000)
        self.qy = _number(config, "qy", 0.001, 10000)
        self.qv = _number(config, "qv", 0, 10000)
        self.effort = _number(config, "effort", 0.0001, 10000)
        self.a, self.b = state_matrices(config)
        self.n = self.a.shape[0]
        self.q = np.diag([self.qy] if self.n == 1 else [self.qy, self.qv])
        try:
            self.p = solve_discrete_are(self.a, self.b, self.q, np.array([[self.effort]]))
            self.k = np.linalg.solve(self.effort + self.b.T @ self.p @ self.b, self.b.T @ self.p @ self.a)
        except (np.linalg.LinAlgError, ValueError) as exc:
            raise ValueError("当前模型与权重无法得到稳定的状态反馈，请调整采样周期或模型参数。") from exc
        if not np.all(np.isfinite(self.k)):
            raise ValueError("状态反馈增益不是有限数值，请调整权重和模型参数。")
        poles = np.linalg.eigvals(self.a - self.b @ self.k)
        if np.max(np.abs(poles)) >= 1 + 1e-9:
            raise ValueError("当前采样模型的设计闭环没有稳定，请调整采样周期。")
        self.info = {
            "gain": self.k.ravel().tolist(),
            "discrete_poles": [str(complex(v)) for v in poles],
            "assumptions": "使用当前输出和理想速度反馈；设计模型不补偿额外执行时延。",
            "state_names": ["输出"] if self.n == 1 else ["输出", "速度"],
        }
        self.last_prediction = None

    def _values(self, reference, measured_y, rate):
        values = np.asarray([reference, measured_y, rate], dtype=float)
        if not np.all(np.isfinite(values)):
            raise ValueError("目标、测量值和速度必须是有限数值。")
        x = np.array([measured_y] if self.n == 1 else [measured_y, rate], dtype=float)
        target = np.array([reference] if self.n == 1 else [reference, 0], dtype=float)
        steady_input = reference / self.gain if self.model in ("first", "second") else 0.0
        return x, target, float(np.clip(steady_input, -self.limit, self.limit))


class LQRController(_StateController):
    def __init__(self, config):
        super().__init__(config)
        self.info["method"] = "lqr"

    def step(self, reference, measured_y, rate=0.0):
        x, target, feedforward = self._values(reference, measured_y, rate)
        output = feedforward - float((self.k @ (x - target)).item())
        if not math.isfinite(output):
            raise ValueError("LQR 输出超出数值范围，请调整参数。")
        return float(np.clip(output, -self.limit, self.limit))

    def describe(self):
        gains = ", ".join(f"{v:.4g}" for v in self.k.ravel())
        return f"LQR 增益 [{gains}]；Qy 越大越重视跟踪，R 越大越节省控制量。输出限幅 ±{self.limit:g}。"


class MPCController(_StateController):
    def __init__(self, config):
        super().__init__(config)
        horizon = getattr(config, "horizon", None)
        if isinstance(horizon, bool) or not isinstance(horizon, (int, float)) or not math.isfinite(horizon) or int(horizon) != horizon or not 2 <= horizon <= 60:
            raise ValueError("预测步数 N 必须是 2～60 之间的整数。")
        self.horizon = int(horizon)
        self.smoothness = _number(config, "smoothness", 0, 10000)
        self.previous = 0.0
        self.plan = np.zeros(self.horizon)
        # X = Phi*x + Gamma*U；预测 x[1] ... x[N]。
        powers = [np.eye(self.n)]
        for _ in range(self.horizon):
            powers.append(powers[-1] @ self.a)
        self.phi = np.vstack(powers[1:])
        self.gamma = np.zeros((self.horizon * self.n, self.horizon))
        for row in range(self.horizon):
            for col in range(row + 1):
                self.gamma[row*self.n:(row+1)*self.n, col:col+1] = powers[row-col] @ self.b
        # 末端权重取 LQR 的 Riccati 解，短预测窗也能考虑窗外的状态代价。
        self.qbar = block_diag(*([self.q] * (self.horizon - 1) + [self.p]))
        self.difference = np.eye(self.horizon)
        for i in range(1, self.horizon):
            self.difference[i, i-1] = -1
        self.hessian = self.gamma.T @ self.qbar @ self.gamma + self.effort * np.eye(self.horizon)
        self.hessian += self.smoothness * self.difference.T @ self.difference
        self.hessian = (self.hessian + self.hessian.T) / 2
        self.factor = cho_factor(self.hessian, lower=True, check_finite=True)
        self.scale = max(float(np.max(np.abs(self.hessian))), 1e-12)
        self.normal_hessian = self.hessian / self.scale
        self.info.update({"method": "mpc", "horizon": self.horizon, "horizon_seconds": self.horizon * self.dt,
                          "input_constraint": [-self.limit, self.limit],
                          "assumptions": "每次重算有限时域控制量，只执行首项；目标在预测窗内保持不变，使用理想速度反馈。设计模型不补偿额外执行时延。"})

    def _linear_cost(self, x, target, feedforward):
        desired = np.tile(target, self.horizon)
        error = self.phi @ x - desired
        delta_target = np.zeros(self.horizon)
        delta_target[0] = self.previous
        return (self.gamma.T @ self.qbar @ error
                - self.effort * feedforward * np.ones(self.horizon)
                - self.smoothness * self.difference.T @ delta_target)

    def _solve(self, gradient):
        unconstrained = cho_solve(self.factor, -gradient, check_finite=True)
        if np.all(np.abs(unconstrained) <= self.limit + 1e-10):
            return np.clip(unconstrained, -self.limit, self.limit)
        normal_gradient = gradient / self.scale
        warm = np.concatenate((self.plan[1:], self.plan[-1:]))
        initial = np.clip(warm, -self.limit, self.limit)
        def objective(plan):
            hp = self.normal_hessian @ plan
            return 0.5 * float(plan @ hp) + float(normal_gradient @ plan), hp + normal_gradient
        result = minimize(objective, initial, method="L-BFGS-B", jac=True,
                          bounds=[(-self.limit, self.limit)] * self.horizon,
                          options={"ftol": 1e-14, "gtol": 1e-9, "maxiter": 700, "maxls": 50})
        plan = np.asarray(result.x, dtype=float)
        if plan.shape != (self.horizon,) or not np.all(np.isfinite(plan)) or np.any(np.abs(plan) > self.limit + 1e-8):
            raise ValueError("MPC 求解没有得到有限且满足限幅的控制序列，请调整权重或预测步数。")
        gradient_at_plan = self.normal_hessian @ plan + normal_gradient
        # 盒约束 KKT：在上界只需梯度非正，在下界只需梯度非负。
        projected = gradient_at_plan.copy()
        projected[(plan >= self.limit - 1e-7) & (projected < 0)] = 0
        projected[(plan <= -self.limit + 1e-7) & (projected > 0)] = 0
        tolerance = 2e-6 * max(1.0, float(np.max(np.abs(normal_gradient))))
        if not result.success or float(np.max(np.abs(projected))) > tolerance:
            raise ValueError("MPC 优化尚未收敛，请缩短预测窗或避免极端权重。")
        return np.clip(plan, -self.limit, self.limit)

    def step(self, reference, measured_y, rate=0.0):
        x, target, feedforward = self._values(reference, measured_y, rate)
        gradient = self._linear_cost(x, target, feedforward)
        if not np.all(np.isfinite(gradient)):
            raise ValueError("MPC 预测代价超出数值范围，请调整参数。")
        plan = self._solve(gradient)
        self.plan = plan
        self.previous = float(plan[0])
        prediction = (self.phi @ x + self.gamma @ plan).reshape(self.horizon, self.n)
        self.last_prediction = {"time": [self.dt * (i+1) for i in range(self.horizon)],
                                "output": prediction[:, 0].tolist(), "input": plan.tolist()}
        return self.previous

    def describe(self):
        return (f"MPC 预测 {self.horizon} 步 / {self.horizon*self.dt:g} s，输入约束 ±{self.limit:g}。"
                "Qy 增大更重视跟踪，R 增大更节省控制量，Δu 权重增大更平滑。")


def make_controller(config):
    method = getattr(config, "controller", None)
    if method == "lqr":
        return LQRController(config)
    if method == "mpc":
        return MPCController(config)
    raise ValueError("请选择 LQR 或 MPC 状态反馈控制器。")
