"""Sample-synchronous teaching experiments in SI units, independent of device sessions."""
from dataclasses import dataclass
import math

import numpy as np
from scipy.integrate import solve_ivp
from scipy.signal import place_poles

from controllab.core.advanced_control import LQRController, state_matrices
from controllab.core.control_core import Config, advance
from controllab.core.observer import StateObserver
from controllab.core.motion_profile import plan_motion


DT = 0.02
TIME = np.arange(401) * DT


@dataclass
class Run:
    time: np.ndarray
    data: dict
    design: str


def _plant(m, c, k):
    if not all(math.isfinite(value) for value in (m, c, k)) or m <= 0 or c < 0 or k <= 0:
        raise ValueError("质量和刚度应为正，阻尼应为非负有限数。")
    return Config(
        model="second",
        gain=1 / k,
        wn=math.sqrt(k / m),
        zeta=c / (2 * math.sqrt(k * m)),
        dt=DT,
        duration=float(TIME[-1]),
    )


def spring(m=1.0, c=1.0, k=4.0, p0=0.0, v0=0.0, force=1.0, signal="step"):
    """A step begins at sample zero; the force is held over each time interval."""
    plant = _plant(m, c, k)
    if signal == "step":
        u = np.full(TIME.shape, force)
    elif signal == "sine":
        u = force * np.sin(2 * math.pi * 0.5 * TIME)
    else:
        raise ValueError("输入应为阶跃或 0.5 Hz 正弦。")
    x = np.zeros((len(TIME), 2))
    x[0] = [p0, v0]
    for i in range(len(TIME) - 1):
        x[i + 1] = advance("second", *x[i], u[i], DT, plant.gain, plant.tau, plant.wn, plant.zeta)
    a, b = state_matrices(plant)
    output = np.array([[1.0, 0.0]])
    reachable = np.linalg.matrix_rank(np.column_stack((b, a @ b)))
    observable = np.linalg.matrix_rank(np.vstack((output, output @ a)))
    note = (
        f"A = [[0, 1], [{-k/m:g}, {-c/m:g}]]    B = [0, {1/m:g}]ᵀ    C = [1, 0]    D = 0\n"
        f"A_d = [[{a[0,0]:.5f}, {a[0,1]:.5f}], [{a[1,0]:.5f}, {a[1,1]:.5f}]]    "
        f"B_d = [{b[0,0]:.6f}, {b[1,0]:.6f}]ᵀ    离散可控秩 {reachable}/2，可观秩 {observable}/2"
    )
    return Run(TIME, dict(p=x[:, 0], v=x[:, 1], u=u), note)


def feedback(
    method="pole",
    ideal=False,
    r=0.2,
    offset=True,
    noise=0.0,
    factor=4.0,
    limit=4.0,
    stiffness=4.0,
    qy=25.0,
    qv=1.0,
    effort=1.0,
    p0=0.0,
):
    """Predictor feedback: u[k] uses the prior at k, then y[k] corrects the next prior."""
    plant = _plant(1.0, 1.0, 4.0)
    actual = _plant(1.0, 1.0, stiffness)
    a, b = state_matrices(plant)
    observer = StateObserver(plant, pole_factor=factor)
    # The teaching observer always uses the open-loop nominal poles as its base.
    # Controller comparisons therefore keep the observer design identical.
    if method == "lqr":
        plant.qy, plant.qv, plant.effort = qy, qv, effort
        regulator = LQRController(plant)
        gain = regulator.k[0]
    elif method in ("pole", "fast"):
        poles = [-2.0, -3.0] if method == "pole" else [-4.0, -6.0]
        gain = place_poles(a, b, np.exp(DT * np.asarray(poles))).gain_matrix[0]
    else:
        raise ValueError("请选择极点配置或离散 LQR。")
    if not math.isfinite(limit) or limit <= 0 or not math.isfinite(noise) or noise < 0:
        raise ValueError("力限幅应为正，测量噪声标准差应非负。")
    base = np.array([p0, 0.0])
    initial_estimate = base + [0.15, -0.30] if offset else base
    observer.reset(*initial_estimate)
    data = {key: np.empty_like(TIME) for key in ("p", "v", "ph", "vh", "y", "ep", "ev", "u", "request", "r")}
    rng = np.random.default_rng(42)
    target = np.array([r, 0.0])
    for i in range(len(TIME)):
        p, v = base
        prior = observer.predicted_state
        ph, vh = prior
        y = p + noise * rng.standard_normal()
        chosen = base if ideal else prior
        request = float(4 * r - gain @ (chosen - target))
        u = min(limit, max(-limit, request))
        for key, value in (
            ("p", p),
            ("v", v),
            ("ph", ph),
            ("vh", vh),
            ("y", y),
            ("ep", p - ph),
            ("ev", v - vh),
            ("u", u),
            ("request", request),
            ("r", r),
        ):
            data[key][i] = value
        if i + 1 < len(TIME):
            observer.update(u, y)
            base = np.asarray(advance("second", p, v, u, DT, actual.gain, actual.tau, actual.wn, actual.zeta))
    info = observer.info()
    poles_k = np.linalg.eigvals(a - b @ gain[None, :])
    poles_text = ", ".join(f"{z:.4g}" for z in poles_k)
    gain_l = info["gain"]
    pole_l = info["poles"][0]
    sat = np.mean(np.abs(data["request"][:-1]) > limit)
    rms = np.sqrt(np.mean(data["ev"][TIME >= 4.0] ** 2))
    note = (
        f"K_d = [{gain[0]:.4f}, {gain[1]:.4f}]    z 闭环极点 {poles_text}    "
        f"L_d = [{gain_l[0]:.5f}, {gain_l[1]:.5f}]ᵀ    z 观测极点 {pole_l.real:.4f} ± {abs(pole_l.imag):.4f}j\n"
        f"全程限幅时间 {100*sat:.1f}%    4–8 s 速度估计误差 RMS {rms:.4f} m/s    "
        f"8 s 位置偏差 r−p = {r-data['p'][-1]:+.4f} m"
    )
    return Run(TIME, data, note)


def trajectory_tracking(profile="trapezoid", distance=0.6, vmax=0.35, amax=0.7, jmax=2.8,
                        feedforward=True, limit=4., mass=1.):
    """Compare identical PD feedback with and without nominal inverse-dynamics feedforward."""
    if not math.isfinite(limit) or limit <= 0:
        raise ValueError("力限幅必须为正。")
    reference = plan_motion(TIME, distance, vmax, amax, jmax, profile)
    r, vr, ar = reference.position, reference.velocity, reference.acceleration
    plant = _plant(mass, 1., 4.)
    ff = ar + vr + 4*r if feedforward else np.zeros_like(TIME)
    state = np.zeros((len(TIME), 2))
    request, u = np.empty_like(TIME), np.empty_like(TIME)
    for i, (pos, vel) in enumerate(state):
        request[i] = ff[i] + 16*(r[i]-pos) + 6*(vr[i]-vel)
        u[i] = min(limit, max(-limit, request[i]))
        if i+1 < len(TIME):
            state[i+1] = advance("second", pos, vel, u[i], DT, plant.gain, plant.tau, plant.wn, plant.zeta)
    p, v = state.T
    error = r-p
    clipped = np.mean(np.abs(request[:-1]) > limit)
    note = (f"计划到位 {reference.duration:.3f} s    ·    8 s 跟踪 RMS {np.sqrt(np.mean(error**2)):.4f} m"
            f"    ·    限幅时间 {100*clipped:.1f}%    ·    末端偏差 {error[-1]:+.4f} m\n"
            f"名义 m=1 kg，实际 m={mass:g} kg，c=1 N·s/m，k=4 N/m。位置、速度反馈增益为 16 N/m、6 N·s/m。")
    return Run(TIME, dict(p=p, v=v, r=r, vr=vr, ar=ar, error=error, ff=ff, request=request, u=u), note)


def modal_structure(input_coupling=1.0, output_coupling=1.0, decay=2.5, initial=0.6, force=1.0):
    """Two independent stable modes with switchable actuator and sensor coupling."""
    if not all(map(math.isfinite, (input_coupling, output_coupling, decay, initial, force))) or decay <= 1:
        raise ValueError("请使用有限参数，并令第二模态衰减率大于 1。")
    rates = np.array([1.0, decay])
    b = np.array([1.0, input_coupling])
    c = np.array([[1.0, output_coupling]])
    a_d = np.diag(np.exp(-rates * DT))
    b_d = (b * -np.expm1(-rates * DT) / rates)[:, None]
    reach = np.column_stack((b_d, a_d @ b_d))
    observe = np.vstack((c, c @ a_d))
    rank_c, rank_o = (np.linalg.matrix_rank(matrix) for matrix in (reach, observe))
    sigma_c, sigma_o = (np.linalg.svd(matrix, compute_uv=False)[-1] for matrix in (reach, observe))
    transient = np.exp(-TIME[:, None] * rates)
    states = transient * [0.0, initial] + (1 - transient) * b * force / rates
    y = (states @ c.T).ravel()
    note = (
        f"离散可控秩 {rank_c}/2（σmin={sigma_c:.3g}）    "
        f"离散可观秩 {rank_o}/2（σmin={sigma_o:.3g}）\n"
        f"连续极点 −1、−{decay:g} s⁻¹    B = [1, {input_coupling:g}]ᵀ    "
        f"C = [1, {output_coupling:g}]"
    )
    return Run(TIME, dict(x1=states[:, 0], x2=states[:, 1], y=y,
                          y2=output_coupling * states[:, 1], u=np.full_like(TIME, force)), note)


def compare_observers(measurement_sigma=0.02, process_sigma=0.003, factor=4.0,
                      process_var=9e-6, measurement_var=4e-4):
    """Compare current priors using identical inputs and noisy position samples."""
    if not all(math.isfinite(value) and value >= 0 for value in (measurement_sigma, process_sigma)):
        raise ValueError("实际噪声标准差应为有限非负数。")
    plant = _plant(1.0, 1.0, 4.0)
    a, b = state_matrices(plant)
    luenberger = StateObserver(plant, pole_factor=factor)
    kalman = StateObserver(plant, kind="kalman", process_var=process_var, measurement_var=measurement_var)
    rng = np.random.default_rng(42)
    process_noise = process_sigma * rng.standard_normal((len(TIME) - 1, 2))
    measurement_noise = measurement_sigma * rng.standard_normal(len(TIME))
    u = np.sin(2 * math.pi * 0.6 * TIME)
    states, estimates_l, estimates_k = (np.empty((len(TIME), 2)) for _ in range(3))
    states[0] = [0.18, -0.1]
    y = np.empty_like(TIME)
    for i in range(len(TIME)):
        estimates_l[i], estimates_k[i] = luenberger.predicted_state, kalman.predicted_state
        y[i] = states[i, 0] + measurement_noise[i]
        if i + 1 < len(TIME):
            luenberger.update(u[i], y[i])
            kalman.update(u[i], y[i])
            states[i + 1] = a @ states[i] + b[:, 0] * u[i] + process_noise[i]
    error_l, error_k = states - estimates_l, states - estimates_k
    tail = TIME >= 2.0
    rms_l, rms_k = (np.sqrt(np.mean(errors[tail] ** 2, axis=0)) for errors in (error_l, error_k))
    note = (
        f"2–8 s 位置 RMSE　龙伯格 {rms_l[0]:.4g} m　Kalman {rms_k[0]:.4g} m\n"
        f"2–8 s 速度 RMSE　龙伯格 {rms_l[1]:.4g} m/s　Kalman {rms_k[1]:.4g} m/s"
    )
    return Run(TIME, dict(p=states[:, 0], v=states[:, 1], y=y, u=u,
                          pl=estimates_l[:, 0], vl=estimates_l[:, 1],
                          pk=estimates_k[:, 0], vk=estimates_k[:, 1],
                          el=error_l[:, 1], ek=error_k[:, 1]), note)


def pendulum(angle=15.0, omega=0.0, damping=0.12):
    """Unit point mass, massless 1 m rod, downward equilibrium, zero applied torque."""
    if not all(math.isfinite(value) for value in (angle, omega, damping)) or damping < 0:
        raise ValueError("请使用有限的初态和非负阻尼。")
    start = [math.radians(angle), omega]

    def derivatives(t, x):
        theta, w, linear, rate = x
        return [w, -9.81 * math.sin(theta) - damping * w, rate, -9.81 * linear - damping * rate]

    sol = solve_ivp(
        derivatives, (0.0, TIME[-1]), start * 2, t_eval=TIME, method="DOP853", rtol=1e-10, atol=1e-12
    )
    if not sol.success:
        raise ValueError(sol.message)
    theta, w, linear, rate = sol.y
    error = theta - linear
    note = (
        f"θ̈ = −9.81 sin θ − {damping:g} ω；线性模型将 sin θ 换成 θ。   m = 1 kg，ℓ = 1 m，u = 0 N·m。\n"
        f"两模型初态相同；0–8 s 的最大 |θ非线性−θ线性| = {np.max(np.abs(error)):.4f} rad"
        f"（{np.degrees(np.max(np.abs(error))):.2f}°）。"
    )
    return Run(TIME, dict(theta=theta, omega=w, linear=linear, rate=rate, error=error), note)
