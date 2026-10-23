"""可重复的逐算法数值检查；不把有限测试当作一般证明或硬件验收。"""

from __future__ import annotations

import json
import math
import copy
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy.linalg import expm
from scipy.optimize import minimize

from controllab.core.advanced_control import LQRController, MPCController
from controllab.core.control_core import Config, PID, Trace, advance, identify_first_order, metrics, simulate
from controllab.core.data_analysis import process_signal
from controllab.core.model_identification import identify_model, simulate_fitted


AUDIT_LIMITATION = "通过这些有限测试不代表一般稳定性证明、任意数据上的准确性或硬件验收。"


def _check(condition, message):
    if not condition:
        raise AssertionError(message)


def _close(actual, expected, tolerance, message):
    error = float(np.max(np.abs(np.asarray(actual) - np.asarray(expected))))
    _check(math.isfinite(error) and error <= tolerance, f"{message}：误差 {error:.6g}，允许 {tolerance:.6g}")
    return error


def _amplitude(values, time, frequency):
    # 由独立正弦/余弦最小二乘估计幅值，避免用被审计的 FFT 作自己的检验基准。
    basis = np.column_stack((np.sin(2*np.pi*frequency*time), np.cos(2*np.pi*frequency*time), np.ones(len(time))))
    coefficients = np.linalg.lstsq(basis, values, rcond=None)[0]
    return float(np.hypot(coefficients[0], coefficients[1]))


def _raw():
    t = np.arange(100) / 100
    y = np.sin(2*np.pi*3*t) + 0.25
    result = process_signal(t, y, "raw")
    error = _close(result.processed, y, 0, "原始模式应原样保留数据")
    _check("rmse_processed" not in result.stats, "没有真值时不得推断准确度")
    with_truth = process_signal(t, y, "raw", truth=y-0.25)
    _close(with_truth.stats["rmse_processed"], 0.25, 1e-14, "只有明确提供真值才计算 RMSE")
    return ["原样保留每个样本", "未提供真值时不产生准确度指标", "独立真值下的 RMSE 与已知偏差一致"], {
        "identity_max_error": error, "known_bias_rmse": with_truth.stats["rmse_processed"]}


def _fft():
    fs, n = 100, 1000
    t = np.arange(n)/fs
    y = 3 + 2*np.cos(2*np.pi*5*t) + 0.5*(-1.0)**np.arange(n)
    result = process_signal(t, y, "raw")
    frequency = np.asarray(result.frequencies)
    _close(frequency[50], 5, 1e-12, "FFT 横轴应为物理频率 Hz")
    expected = [3, 2, 0.5]
    found = [result.raw_spectrum[0], result.raw_spectrum[50], result.raw_spectrum[-1]]
    error = _close(found, expected, 1e-11, "直流、正弦、奈奎斯特幅值归一化")
    odd_n = 999
    odd_y = 2*np.cos(2*np.pi*499*np.arange(odd_n)/odd_n)
    odd = process_signal(np.arange(odd_n)/100, odd_y, "raw")
    _close(odd.raw_spectrum[-1], 2, 1e-10, "奇数长度最高频格必须按普通单边频格加倍")
    return ["已知单频信号幅值恢复", "直流与奈奎斯特频格不加倍", "奇数长度频谱最高频格处理正确"], {
        "amplitude_max_error": error, "dc_amplitude": found[0], "sinusoid_amplitude": found[1], "nyquist_amplitude": found[2]}


def _moving_average():
    t, y = np.arange(7, dtype=float), np.array([0, 0, 3, 0, 0, 0, 0], dtype=float)
    result = process_signal(t, y, "moving_average", {"window": 3})
    error = _close(result.processed, [0, 0, 1, 1, 1, 0, 0], 1e-14, "三点因果均值的脉冲响应")
    dc = process_signal(t, np.full(7, 3.2), "moving_average", {"window": 3})
    _close(dc.processed, 3.2, 1e-13, "缩短前缀窗口不应补零改变直流")
    return ["三点均值的因果脉冲响应与手算一致", "记录开头保留常量，不补零"], {"impulse_max_error": error}


def _median():
    t, y = np.arange(101)/100, np.full(101, 2.0)
    y[50] = 100
    result = process_signal(t, y, "median", {"window": 5})
    error = _close(result.processed, 2, 0, "中值应消除孤立脉冲且保留背景")
    _check("后续样本" in result.info, "居中中值应明确标记使用未来数据")
    return ["五点中值消除单点脉冲", "常量背景与边界保留", "标记为使用后续样本的离线处理"], {"background_max_error": error}


def _lowpass():
    fs, frequency, cutoff = 100, 20, 2
    t = np.arange(2000)/fs
    y = np.sin(2*np.pi*frequency*t)
    result = process_signal(t, y, "lowpass", {"cutoff": cutoff})
    alpha = 1-math.exp(-2*math.pi*cutoff/fs)
    expected_gain = alpha/abs(1-(1-alpha)*np.exp(-2j*np.pi*frequency/fs))
    actual_gain = _amplitude(np.asarray(result.processed)[500:], t[500:], frequency)
    _close(actual_gain, expected_gain, 1e-10, "一阶离散传递函数的稳态正弦增益")
    irregular_t = np.array([0, .01, .02, .1, .2])
    response = process_signal(irregular_t, [0, 1, 1, 1, 1], "lowpass", {"cutoff": 1})
    interval_error = _close(response.processed, 1-np.exp(-2*np.pi*irregular_t), 1e-12, "低通系数必须使用真实时间间隔")
    return ["稳态正弦幅值符合已知离散传递函数", "非等间隔阶跃符合指数递推解析结果"], {
        "expected_gain": float(expected_gain), "measured_gain": actual_gain, "irregular_time_max_error": interval_error}


def _butterworth():
    fs, cutoff = 200, 5
    t = np.arange(4000)/fs
    measurements = {}
    for frequency in (1, 40):
        y = np.sin(2*np.pi*frequency*t)
        result = process_signal(t, y, "butterworth", {"cutoff": cutoff})
        actual = _amplitude(np.asarray(result.processed)[2000:], t[2000:], frequency)
        # 二阶模拟 Butterworth 经预畸变双线性变换后的数字幅频解析式。
        expected = 1/math.sqrt(1+(math.tan(math.pi*frequency/fs)/math.tan(math.pi*cutoff/fs))**4)
        _close(actual, expected, 2e-9, "二阶 Butterworth 的数字幅频特性")
        measurements[f"gain_{frequency}hz"] = actual
        measurements[f"expected_gain_{frequency}hz"] = expected
    dc = process_signal(t[:100], np.full(100, 2.0), "butterworth", {"cutoff": cutoff})
    _close(dc.processed, 2, 1e-11, "滤波初始状态应保留常量")
    return ["低频与高频增益符合预畸变双线性变换的理论值", "首样本稳态初始化保留直流"], measurements


def _notch():
    fs, center, quality = 200, 50, 20
    t = np.arange(4000)/fs
    y = np.sin(2*np.pi*center*t) + np.sin(2*np.pi*2*t)
    result = process_signal(t, y, "notch", {"center": center, "quality": quality})
    tail, tail_t = np.asarray(result.processed)[2000:], t[2000:]
    center_gain, slow_gain = _amplitude(tail, tail_t, center), _amplitude(tail, tail_t, 2)
    _check(center_gain < 1e-8, "已知中心频率应在稳态被抑制")
    beta = math.tan(math.pi*center/fs/quality)
    g = 1/(1+beta)
    z1 = np.exp(-2j*np.pi*2/fs)
    expected_slow = abs(g*(1+z1*z1)/(1+(2*g-1)*z1*z1))
    _close(slow_gain, expected_slow, 1e-9, "陷波之外的理论增益")
    return ["中心频率零点压低已知干扰", "远离陷波的低频增益符合理论值"], {
        "center_amplitude_after_transient": center_gain, "low_frequency_gain": slow_gain, "expected_low_frequency_gain": float(expected_slow)}


def _savgol():
    t = np.arange(301)/100
    y = 1.2 + 2*t + .1*t*t
    result = process_signal(t, y, "savgol", {"window": 21, "polyorder": 2})
    error = _close(result.processed, y, 1e-10, "二次局部拟合应保留二次多项式，包括端点")
    _check("后续样本" in result.info, "居中多项式平滑应标明离线前后窗口")
    return ["二次多项式在内部及两端保留", "明确居中窗口会使用后续样本"], {"polynomial_max_error": error}


def _kalman():
    t = np.array([0, .1, .4, .45, 1.0])
    y = np.array([0, 1, 2, 1, 0], dtype=float)
    q, r = .2, .3
    expected, estimate, covariance = [y[0]], float(y[0]), r
    for i, interval in enumerate(np.diff(t), 1):
        prior = covariance + q*interval
        gain = prior/(prior+r)
        estimate += gain*(y[i]-estimate)
        # 使用独立的 Joseph 协方差形式核对简化更新式。
        covariance = (1-gain)**2*prior + gain*gain*r
        expected.append(estimate)
    result = process_signal(t, y, "kalman", {"q": q, "r": r})
    error = _close(result.processed, expected, 1e-13, "过程方差率应按 q×Δt 累积")
    _close(result.stats["covariance_last"], covariance, 1e-13, "Joseph 协方差形式与简化形式一致")
    no_process = process_signal(t, y, "kalman", {"q": 0, "r": r})
    _close(no_process.processed, np.cumsum(y)/np.arange(1, len(y)+1), 1e-13, "零过程噪声等方差测量的累积均值")
    return ["不等时间间隔按过程方差率推进", "Joseph 形式核对协方差", "Q=0 时与等方差累积均值一致"], {
        "q_variance_per_second": q, "r_measurement_variance": r, "state_max_error": error, "final_covariance": covariance}


def _detrend():
    t = np.arange(401)/100
    polynomial = 2 + .3*t - .2*t*t + .1*t*t*t
    result = process_signal(t, polynomial, "detrend", {"degree": 3})
    error = _close(result.processed, 0, 1e-10, "三次去趋势应消除已知三次背景")
    y = 4 + 2*t + np.sin(2*np.pi*2*t)
    fitted = np.asarray(process_signal(t, y, "detrend", {"degree": 1}).processed)
    orthogonality = float(np.max(np.abs(np.column_stack((np.ones(len(t)), t)).T @ fitted))/len(t))
    _check(orthogonality < 1e-11, "最小二乘残差应与常量和直线基正交")
    return ["正确消除已知三次背景", "一次拟合残差满足最小二乘正交条件"], {
        "polynomial_residual_max": error, "normalized_normal_equation_residual": orthogonality}


def _pid():
    pid = PID(2, 3, 0, .1, 0, 10)
    error = _close([pid.step(1, 0) for _ in range(4)], [2.3, 2.6, 2.9, 3.2], 1e-13, "显式采样周期的 PI 累加")
    derivative = PID(0, 0, 1, .01, .02, 100)
    _close([derivative.step(0, 0), derivative.step(100, 0), derivative.step(100, .03)], [0, 0, -1], 1e-13,
           "测量微分应避免目标阶跃冲击并按 Tf 滤波")
    protected = PID(0, 1, 0, .1, 0, 1)
    for _ in range(100):
        protected.step(10, 0)
    _check(protected.integral <= 1, "抗饱和不能继续同向累积")
    reversed_output = protected.step(-1, 0)
    _check(reversed_output < 1, "反向误差应允许释放积分")
    return ["PI 积分包含 Ts，符合手算序列", "测量微分没有目标阶跃冲击", "条件积分冻结同向累积、允许反向释放"], {
        "pi_sequence_max_error": error, "antiwindup_reverse_output": reversed_output}


def _cascade():
    config = Config(model="position", cascade=True, kp=2, ki=0, kd=0, inner_kp=1, inner_ki=0,
                    dt=.02, duration=.4, gain=1.3, tau=.25, limit=3, rate_limit=2)
    trace = simulate(config)
    y, v, expected = 0.0, 0.0, []
    for _ in range(8):
        rate_target = max(-config.rate_limit, min(config.rate_limit, config.kp*(config.target-y)))
        u = max(-config.limit, min(config.limit, config.inner_kp*(rate_target-v)))
        expected.append(u)
        equilibrium = config.gain*u
        decay = math.exp(-config.dt/config.tau)
        y, v = y+equilibrium*config.dt+(v-equilibrium)*config.tau*(1-decay), equilibrium+(v-equilibrium)*decay
    error = _close(trace.u[:8], expected, 1e-12, "外环输出速度目标，内环按速度误差输出执行量")
    saturated = simulate(Config(model="position", cascade=True, target=100, kp=10, ki=0,
                                inner_kp=2, inner_ki=0, rate_limit=.2))
    _close(saturated.u[0], .4, 1e-12, "外环速度限幅不能与执行器限幅混淆")
    return ["两环级联输出与独立手算递推一致", "外环速度限幅与内环执行限幅独立"], {
        "first_eight_commands_max_error": error, "outer_limited_first_actuator_input": saturated.u[0]}


def _lqr():
    residuals, radii = [], []
    for model in ("first", "second", "position", "double"):
        c = Config(controller="lqr", model=model, gain=1.4, dt=.02)
        ctrl = LQRController(c)
        a, b, p = ctrl.a, ctrl.b, ctrl.p
        residual = a.T@p@a-p-(a.T@p@b)@np.linalg.solve(ctrl.effort+b.T@p@b, b.T@p@a)+ctrl.q
        residuals.append(float(np.linalg.norm(residual)/(1+np.linalg.norm(p))))
        radii.append(float(np.max(np.abs(np.linalg.eigvals(a-b@ctrl.k)))))
        expected_equilibrium_input = .7/c.gain if model in ("first", "second") else 0
        _close(ctrl.step(.7, .7, 0), expected_equilibrium_input, 1e-12, "可实现定常目标的平衡前馈")
    _check(max(residuals) < 1e-10, "离散 Riccati 残差超出容差")
    _check(max(radii) < 1, "被检验的无饱和设计极点必须在单位圆内")
    scalar = LQRController(Config(controller="lqr", gain=1.4, dt=.02))
    a, b, q, r = scalar.a.item(), scalar.b.item(), scalar.qy, scalar.effort
    middle = r*(1-a*a)-q*b*b
    positive_p = (-middle+math.sqrt(middle*middle+4*b*b*q*r))/(2*b*b)
    expected_k = b*positive_p*a/(r+b*b*positive_p)
    scalar_error = _close(scalar.k.item(), expected_k, 1e-11, "标量 Riccati 正根的闭式反馈增益")
    return ["四类模型均满足离散 Riccati 方程残差检查", "无饱和线性设计极点在单位圆内", "标量闭式解独立核对反馈增益"], {
        "maximum_normalized_riccati_residual": max(residuals), "maximum_unsaturated_design_pole_radius": max(radii),
        "scalar_gain_error": scalar_error}


def _mpc():
    first_move_errors = []
    for model in ("first", "second", "position", "double"):
        c = Config(controller="mpc", model=model, gain=1.4, dt=.02, limit=1000, smoothness=0)
        lqr, mpc = LQRController(c), MPCController(c)
        first_move_errors.append(abs(mpc.step(1, .3, -.2)-lqr.step(1, .3, -.2)))
    _check(max(first_move_errors) < 1e-8, "可实现平衡目标、无约束、零 Δu 权重和 Riccati 终端代价下首步应等价于 LQR")
    c = Config(controller="mpc", model="position", dt=.1, limit=.7, qy=20, qv=.3, effort=.1,
               horizon=7, smoothness=.8)
    ctrl = MPCController(c)
    x, target, previous = np.array([.3, .5]), np.array([1., 0.]), .15
    ctrl.previous = previous
    ctrl.step(1, x[0], x[1])
    def direct_rollout(plan):
        state, cost, last = x.copy(), 0.0, previous
        for i, u in enumerate(plan):
            state = ctrl.a@state+ctrl.b[:, 0]*u
            error = state-target
            weight = ctrl.p if i == c.horizon-1 else ctrl.q
            cost += float(error@weight@error)+c.effort*u*u+c.smoothness*(u-last)**2
            last = u
        return cost
    reference = minimize(direct_rollout, np.zeros(c.horizon), method="SLSQP", bounds=[(-c.limit, c.limit)]*c.horizon,
                         options={"ftol": 1e-12, "maxiter": 1000})
    _check(reference.success, "独立逐步预测优化器未收敛")
    plan_error = _close(ctrl.plan, reference.x, 8e-6, "凝聚 QP 与独立状态递推优化的控制计划")
    _check(float(np.max(np.abs(ctrl.plan))) <= c.limit+1e-10, "预测序列违反输入盒约束")
    _close(ctrl.previous, ctrl.plan[0], 0, "每次只执行优化序列的首项")
    return ["无约束理想情形下首步与 LQR 一致", "与独立逐步状态预测 SLSQP 优化交叉核对", "控制计划满足输入限幅，仅执行首项"], {
        "maximum_unconstrained_first_move_difference": max(first_move_errors), "independent_plan_max_difference": plan_error,
        "plan_peak_input": float(np.max(np.abs(ctrl.plan))), "input_limit": c.limit}


def _fopdt():
    t = np.arange(701)*.01
    u = np.where(t < 1, 0., 2.)
    y = np.where(t <= 1.12, 0., 2.8*(1-np.exp(-(t-1.12)/.45)))
    trace = Trace(t.tolist(), [2.8]*len(t), y.tolist(), u.tolist(), y.tolist(), [0]*len(t))
    found = identify_first_order(trace)
    _close(found["gain"], 1.4, .0001, "已知开环模型的增益")
    _close(found["tau"], .45, .001, "28.3%/63.2% 交点的时间常数")
    _close(found["delay"], .12, .001, "已知纯时延")
    multi = Trace(t.tolist(), [0]*len(t), y.tolist(), np.sin(t).tolist(), y.tolist(), [0]*len(t))
    rejected = False
    try:
        identify_first_order(multi)
    except ValueError:
        rejected = True
    _check(rejected, "多变化输入不能作为单开环阶跃辨识")
    return ["已知增益、时间常数和时延恢复", "拒绝多变化输入冒充单开环阶跃"], found


def _plant(model):
    maximum_error, cases = 0.0, 0
    for dt in (.001, .02, .15):
        for damping in ((0, .35, 1, 1.8, 5) if model == "second" else (.35,)):
            gain, tau, wn, u = 1.4, .25, 7., .6
            if model == "first":
                a, b, initial = np.array([[-1/tau]]), np.array([[gain/tau]]), np.array([.2])
            elif model == "second":
                a, b, initial = np.array([[0., 1.], [-wn*wn, -2*damping*wn]]), np.array([[0.], [gain*wn*wn]]), np.array([.2, -.1])
            elif model == "position":
                a, b, initial = np.array([[0., 1.], [0., -1/tau]]), np.array([[0.], [gain/tau]]), np.array([.2, -.1])
            else:
                a, b, initial = np.array([[0., 1.], [0., 0.]]), np.array([[0.], [gain]]), np.array([.2, -.1])
            n = len(initial)
            augmented = np.zeros((n+1, n+1))
            augmented[:n, :n], augmented[:n, n:] = a, b
            exact = expm(augmented*dt)@np.concatenate((initial, [u]))
            y, v = advance(model, initial[0], 0 if n == 1 else initial[1], u, dt, gain, tau, wn, damping)
            actual = [y] if n == 1 else [y, v]
            maximum_error = max(maximum_error, _close(actual, exact[:n], 2e-11, "解析对象推进与增广矩阵指数核对"))
            cases += 1
    return [f"{cases} 个采样周期／阻尼工况与独立矩阵指数核对", "输入在每一段内保持常量，初始状态非零"], {
        "checked_cases": cases, "matrix_exponential_max_error": maximum_error}


def _performance_metrics():
    t = np.arange(6001)*.001
    errors = []
    for sign in (1, -1):
        y = sign*(1-np.exp(-t))
        trace = Trace(t.tolist(), [sign]*len(t), y.tolist(), [0]*len(t), y.tolist(), [0]*len(t))
        found = metrics(trace)
        errors.append(abs(found["rise"]-math.log(9)))
        _close(found["overshoot"], 0, 0, "正负单调阶跃不应报告超调")
        _close(found["rise"], math.log(9), 1e-6, "一阶单位时间常数 10%～90% 上升时间")
        _close(found["settling"], -math.log(.02), .0011, "2% 调节时间允许一个采样点误差")
    varying = simulate(Config(signal="sine"))
    _check(metrics(varying)["overshoot"] is None, "变化参考不适用单阶跃超调指标")
    return ["正、负一阶阶跃的上升时间与解析式一致", "有限采样调节时间在一个采样周期内", "变化参考不套用单阶跃超调"], {"maximum_rise_time_error": max(errors)}


def _fractional_delay():
    c = Config(kp=1, ki=0, delay=.015, dt=.01)
    tr = simulate(c)
    _close(tr.y[1], 0, 0, "控制指令不能早于时延作用")
    expected = 1-math.exp(-.005/c.tau)
    error = _close(tr.y[2], expected, 1e-12, "1.5 个采样周期时延必须分段推进")
    return ["纯时延之前不产生响应", "非整数采样时延按切换时刻分段，不直接取整"], {
        "delay_seconds": c.delay, "sample_period_seconds": c.dt, "first_effect_max_error": error}


def _arx_experiment(delay=3):
    rng = np.random.default_rng(4017)
    count, dt, gain, tau, offset = 480, .02, 1.7, .32, .35
    levels = rng.uniform(-1.5, 2, math.ceil(count/13))
    inputs = np.repeat(levels, 13)[:count]
    output = [offset+gain*inputs[0]]
    decay = math.exp(-dt/tau)
    for k in range(count-1):
        equilibrium = gain*inputs[max(0, k-delay)]+offset
        output.append(equilibrium+(output[-1]-equilibrium)*decay)
    return np.arange(count)*dt, inputs, np.asarray(output)


def _arx_identification():
    maximum_error, found_delay = 0.0, None
    for delay in (0, 3):
        t, inputs, output = _arx_experiment(delay)
        found = identify_model(t, inputs, output, method="arx", max_delay=8)
        expected = [1.7, .32, delay*.02, .35]
        maximum_error = max(maximum_error, _close([found.gain, found.tau, found.delay, found.offset], expected, 1e-9,
                                                  "ARX 精确 ZOH 模型的增益、时间常数、额外时延和输出偏置"))
        _check(found.stats["delay_samples"] == delay, "零时延不能多算一个固有采样递推周期")
        _close(simulate_fitted(t, inputs, found, initial_y=output[0]), output, 1e-9, "ARX 自由运行回放与独立生成数据一致")
        _check(found.transferable, "已知正增益稳定一阶模型应可映射")
        found_delay = found.delay
    return ["独立连续一阶 ZOH 数据恢复 K、τ、L 和偏置", "分别检查零时延与三个额外采样时延", "明确初始状态的自由运行回放吻合"], {
        "parameter_max_error": maximum_error, "nonzero_transport_delay_seconds": found_delay}


def _arx_validation_split():
    t, inputs, output = _arx_experiment(delay=0)
    original = identify_model(t, inputs, output, method="arx", max_delay=0)
    split = int(len(t)*.7)
    altered = output.copy()
    altered[split:] += 2.5
    changed = identify_model(t, inputs, altered, method="arx", max_delay=0)
    _close([changed.a, changed.b, changed.intercept], [original.a, original.b, original.intercept], 0,
           "固定时延下验证输出不得重新拟合系数")
    _close(changed.fit_y, original.fit_y, 0, "自由运行不能在验证段用测量值重新播种")
    _check(changed.stats["validation_rmse"] > 2.49 and not changed.transferable, "验证段未建模偏置必须显露为模型误差")
    _check(original.stats["train_end"] == split, "拟合／验证边界应按 70% 分段")
    _check(original.stats["parameters_fit_on_validation"] is False, "验证段不能用于拟合回归系数")
    _check(original.stats["validation_used_for_selection"] is True, "必须标明验证段参与时延选择，不能称独立无偏测试")
    return ["前 70% 系数拟合与后 30% 评分分离", "固定时延后污染验证输出不改变参数或自由运行曲线", "明确验证段仍参与时延选择"], {
        "train_samples": split, "validation_samples": len(t)-split,
        "unmodelled_offset_validation_rmse": changed.stats["validation_rmse"]}


def _automatic_tuning():
    from controllab.core.auto_tuning import recommend_controller
    t, inputs, output = _arx_experiment(delay=3)
    identified = identify_model(t, inputs, output, method="arx", max_delay=8)
    base = Config(kp=.1, ki=0, kd=0, dt=.02, duration=3, limit=2, target=1)
    measurements = {}
    for goal in ("balanced", "low_overshoot"):
        result = recommend_controller(identified, base, goal=goal)
        _check(result.before_score is not None and result.after_score <= result.before_score+1e-12,
               "当前参数必须包含在候选内，返回方案分数不能更差")
        _check(result.config.dt == base.dt and result.config.limit == base.limit and result.config.duration == base.duration,
               "推荐不能静默改变原始采样周期、限幅或观测时长")
        _close([result.config.gain, result.config.tau, result.config.delay],
               [identified.gain, identified.tau, identified.delay], 0, "推荐必须使用当前记录辨识出的连续模型")
        actual = simulate(result.config)
        _close(result.recommended.y, actual.y, 0, "推荐输出必须对应实际完整仿真")
        _close(result.recommended.u, actual.u, 0, "推荐执行量必须对应实际完整仿真")
        _check(max(map(abs, actual.u)) <= base.limit, "推荐执行量超出当前限幅")
        errors = [base.target-value for value in actual.y]
        independent_rmse = math.sqrt(sum(value*value for value in errors)/len(errors))
        independent_iae = sum(.5*(abs(errors[i-1])+abs(errors[i]))*(actual.t[i]-actual.t[i-1])
                              for i in range(1, len(errors)))
        _close(result.after_stats["rmse"], independent_rmse, 1e-12, "推荐 RMSE 与独立误差累积一致")
        _close(result.after_stats["iae"], independent_iae, 1e-12, "推荐 IAE 与独立梯形积分一致")
        _check(1 < result.tested_count <= 91, "有限候选搜索应明确报告受检数量")
        _check(any("不代表" in warning for warning in result.warnings) and any("硬件" in warning for warning in result.warnings),
               "推荐必须明确模型内有限候选与硬件验证边界")
        measurements.update({f"{goal}_before_score": result.before_score, f"{goal}_after_score": result.after_score,
                             f"{goal}_tested_candidates": result.tested_count, f"{goal}_rmse": independent_rmse})
    insufficient = copy.deepcopy(identified)
    insufficient.stats["validation_input_excited"] = False
    rejected = False
    try:
        recommend_controller(insufficient, base)
    except ValueError:
        rejected = True
    _check(rejected, "验证段无输入激励时必须拒绝自动推荐")
    return ["已知一阶输入输出先重新辨识，再在两种目标下搜索", "返回方案不劣于同一目标下原参数并保持 Ts／限幅／时长",
            "实际响应及独立 RMSE／IAE 与报告一致", "验证段激励不足时拒绝自动推荐"], measurements


def _frequency_analysis():
    from dataclasses import replace
    from controllab.core.frequency_analysis import analyze_frequency, continuous_margins
    config = Config(kp=2.3, ki=0, kd=0, tau=.37, dt=.02, gain=1.4)
    result = analyze_frequency(config)
    # Independent exact ZOH scalar recursion: y[k+1]=(a-b*Kp)y[k]+b*Kp*r[k].
    a = math.exp(-config.dt/config.tau)
    b = config.gain*(1-a)
    expected_pole = a-b*config.kp
    _check(len(result.closed_loop_poles) == 1, "纯比例一阶对象不得添加不存在的积分或微分状态")
    pole = complex(*result.closed_loop_poles[0])
    _close([pole.real, pole.imag], [expected_pole, 0.], 1e-12, "离散 P 闭环极点应为 a−bKp")
    expected_gm = 20*math.log10((1+a)/(b*config.kp))
    _close(result.stats["gain_margin_db"], expected_gm, 1e-9, "Nyquist 处的离散 P 增益裕度")
    _check(result.stats["closed_loop_stable"] is True, "受检验的极点在单位圆内，应明确报告名义稳定")
    critical = (1+a)/b
    marginal = analyze_frequency(replace(config, kp=critical))
    unstable = analyze_frequency(replace(config, kp=1.1*critical))
    _check(marginal.stats["closed_loop_stable"] is None, "单位圆边界不能当严格稳定")
    _check(unstable.stats["closed_loop_stable"] is False, "极点越过 −1 时必须报告名义不稳定")
    # |100/[jw(jw+2)(jw+10)]|=1 -> x(x+4)(x+100)=10000, x=w².
    positive = [root.real for root in np.roots([1., 104., 400., -10000.])
                if abs(root.imag) < 1e-10 and root.real > 0]
    wc = math.sqrt(positive[0])
    expected_pm = 90-math.degrees(math.atan(wc/2)+math.atan(wc/10))
    reference = continuous_margins([100.], [1., 12., 20., 0.])
    delayed = continuous_margins([100.], [1., 12., 20., 0.], .05)
    _close(reference["gain_crossover_hz"]*2*math.pi, wc, 1e-9, "经典三阶例子的交越角频率")
    _close(reference["phase_margin_deg"], expected_pm, 1e-8, "经典三阶例子的相位裕度")
    _close(reference["gain_margin_db"], 20*math.log10(2.4), 1e-8, "经典三阶例子的增益裕度")
    phase_loss = reference["phase_margin_deg"]-delayed["phase_margin_deg"]
    _close(phase_loss, math.degrees(wc*.05), 1e-8, "纯时延在同一幅值交越处仅增加相位损失")
    mpc = analyze_frequency(Config(controller="mpc", delay=.3))
    _check(mpc.stats["closed_loop_stable"] is None and mpc.stats["gain_margin_db"] is None,
           "MPC 的终端 LQR 参考不得冒充实际受约束闭环稳定性或经典增益裕度")
    _check(mpc.stats["terminal_lqr_stable"] is True and not mpc.f_hz,
           "MPC 应仅标注理想终端 LQR 参考，不绘制虚假的实际频响")
    return ["离散一阶纯比例极点 a−bKp 与 Nyquist 增益裕度符合解析式",
            "临界单位圆边界与不稳定增益不能显示严格稳定",
            "经典三阶交越、相位／增益裕度和时延相位损失与独立标量公式一致",
            "MPC 终端 LQR 参考不替代实际受约束闭环结论"], {
                "zoh_a": a, "zoh_b": b, "expected_sampled_pole": expected_pole,
                "measured_sampled_pole": [pole.real, pole.imag],
                "expected_gain_margin_db": expected_gm, "measured_gain_margin_db": result.stats["gain_margin_db"],
                "critical_kp": critical, "reference_crossover_rad_s": wc,
                "reference_phase_margin_deg": reference["phase_margin_deg"],
                "reference_gain_margin_db": reference["gain_margin_db"],
                "delay_0_05s_phase_loss_deg": phase_loss,
                "mpc_actual_stability": mpc.stats["closed_loop_stable"],
                "mpc_terminal_lqr_stable": mpc.stats["terminal_lqr_stable"]}


def _acquisition_health():
    from controllab.core.acquisition_health import analyze_acquisition
    times = [i*10/1000 for i in range(64)]
    sequence = [(0xFFFFFFFD+i+2*(i >= 8)) & 0xFFFFFFFF for i in range(64)]
    result = analyze_acquisition(times, [0.]*64, seq=sequence, declared_dt=.01,
                                 bandwidth_hz=20., transport_stats={"sequence_gaps": 7})
    _close(result.stats["effective_fs"], 100., 1e-10, "由设备毫秒时间恢复有效采样率")
    _close(result.stats["dt_ratio"], 1., 1e-12, "记录周期与声明 Ts 的比值")
    _check(result.stats["sequence_wrap_count"] == 1 and result.stats["sequence_missing_count"] == 2,
           "uint32 正常回绕不应被计作丢帧，独立跳号应计入缺失")
    _check(result.stats["transport_stats"]["sequence_gaps"] == 7,
           "来源会话统计应保留且不能与本窗口缺失数相加")
    boundary = next(row for row in result.rows if row["code"] == "samples_per_bandwidth")
    _check(result.stats["sampling_risk"] == "high" and boundary["severity"] == "error",
           "五倍采样边界即使有浮点舍入也应要求先修正")
    unknown = analyze_acquisition(times, [0.]*64, transport_stats={"sequence_gaps": 7})
    _check(unknown.stats["sequence_missing_count"] is None,
           "未提供真实设备序号时，不能用会话统计或时间间隔补造窗口丢帧数")
    irregular_t = times[:]
    irregular_t[32:] = [value+.01 for value in irregular_t[32:]]
    irregular = analyze_acquisition(irregular_t, np.sin(np.arange(64)))
    _check(irregular.stats["irregular"] and not irregular.stats["spectrum_available"],
           "非等间隔记录不能静默插值后给出原始频谱")
    duplicate = analyze_acquisition([0., .01, .01, .02], [0., 1., 2., 3.])
    _check(duplicate.stats["duplicate_timestamp_count"] == 1 and duplicate.stats["effective_fs"] is None,
           "同毫秒重复时间戳应显示错误，不排序或捏造有效采样率")
    return ["设备时间间隔及当前 Ts 比值与已知时钟一致",
            "缺少真实序号显示未知；uint32 回绕与独立丢帧分开计数",
            "当前窗口缺失与来源会话统计分开，不相加",
            "五倍采样筛查边界考虑浮点误差；非均匀或重复时间戳不伪造频谱"], {
                "effective_fs_hz": result.stats["effective_fs"], "median_dt_s": result.stats["median_dt"],
                "window_missing_sequences": result.stats["sequence_missing_count"],
                "sequence_wrap_count": result.stats["sequence_wrap_count"],
                "source_session_missing_sequences": result.stats["transport_stats"]["sequence_gaps"],
                "unknown_window_missing_sequences": unknown.stats["sequence_missing_count"],
                "samples_per_bandwidth": result.stats["samples_per_bandwidth"],
                "irregular_spectrum_available": irregular.stats["spectrum_available"],
                "duplicate_timestamp_count": duplicate.stats["duplicate_timestamp_count"]}


def _diagnosis():
    from dataclasses import asdict
    from controllab.core.diagnosis import diagnose_recording
    config = Config()
    original = asdict(config)
    times = [i*.01 for i in range(400)]
    refs, outputs, inputs = [1.]*400, [0.]*400, [config.limit]*400
    raw_inputs = inputs[:]
    result = diagnose_recording(times, refs, outputs, inputs, config)
    saturation = [item for item in result.items if item.code == "sustained_limit_contact"]
    _check(len(saturation) == 1, "已知长期触及限幅的记录应给出可核验假设")
    item = saturation[0]
    _check(item.evidence and item.verify and item.next_experiment,
           "每项诊断必须包含实际证据、验证方法与下一次实验，而不是只报故障名")
    _close(result.stats["saturation_fraction"], 1., 1e-12, "全段限幅的持续时长比例")
    _close(result.stats["longest_saturation_s"], times[-1]-times[0], 1e-12, "限幅持续时间应来自实际采样间隔")
    _check(asdict(config) == original and inputs == raw_inputs, "诊断不得改动控制参数或原始实测数据")
    _check(len(result.items) <= 3 and not any(hasattr(entry, "probability") for entry in result.items),
           "规则最多给三项证据优先假设，不给未经校准的概率")
    holding = diagnose_recording(times, refs, refs[:], [1.]*400, config)
    _check(not holding.items and any("不表示" in line for line in holding.warnings),
           "零跟踪误差下的正常保持输入不能单独被断言为积分累积，未触发规则也不是稳定认证")
    return ["长期输入限幅线索具备证据、验证和下一次实验",
            "限幅比例及持续时间与独立时长计算一致",
            "规则不修改 Config 或记录，最多三项且没有虚假概率",
            "正常保持输入不冒充积分累积，未发现异常不等于稳定认证"], {
                "saturation_fraction": result.stats["saturation_fraction"],
                "longest_saturation_s": result.stats["longest_saturation_s"],
                "diagnosis_codes": [entry.code for entry in result.items],
                "normal_holding_diagnosis_count": len(holding.items),
                "config_unchanged": asdict(config) == original, "record_unchanged": inputs == raw_inputs}


def run_audit():
    """返回逐项结果，失败保留在该行，供界面查看；不写文件、不修改参数。"""
    specs = [
        ("raw", "原始数据", _raw, ["实数有限样本；只有显式传入的可信参考才用于误差评价。"], "https://numpy.org/doc/stable/reference/generated/numpy.mean.html"),
        ("moving_average", "滑动平均", _moving_average, ["按样本数计算因果窗口；不等间隔数据的实际窗口时长会变化。"], "有限长度均匀加权 FIR 的算术定义"),
        ("median", "中值去尖峰", _median, ["奇数居中窗口，离线使用后续样本；边界复制，不能保证保留真实窄脉冲。"], "https://docs.scipy.org/doc/scipy/reference/generated/scipy.ndimage.median_filter.html"),
        ("lowpass", "一阶低通", _lowpass, ["采用指数系数 a=1−exp(−2πfcΔt)，不是笔记示例的后向欧拉系数；因果处理会有滞后。"], "用户参考笔记第 15～16 页；一阶离散传递函数频率响应"),
        ("butterworth", "二阶 Butterworth", _butterworth, ["等间隔采样、二阶因果低通；非等间隔数据会插值后计算，频谱只作近似。"], "https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.butter.html"),
        ("notch", "陷波滤波", _notch, ["中心频率低于奈奎斯特频率；本检查等待启动瞬态消失，不证明随频干扰也能被消除。"], "用户参考笔记第 18 页；https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.iirnotch.html"),
        ("savgol", "局部多项式平滑", _savgol, ["奇数居中窗口、阶数小于窗口长度；离线使用未来数据，不能当作等延迟实时滤波。"], "https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.savgol_filter.html"),
        ("kalman", "一维卡尔曼估计", _kalman, ["标量随机游走；Q 为过程方差率，按秒累积；R 为测量方差。该模型不等于完整运动估计器。"], "用户参考笔记第 76～77 页；标量 Kalman 与 Joseph 协方差方程"),
        ("detrend", "多项式去趋势", _detrend, ["对整段记录离线最小二乘拟合；会主动移除慢变化，不把去趋势残差当作原信号准确值。"], "最小二乘正规方程的残差正交条件；用户参考笔记第 46 页"),
        ("fft", "单边幅度谱", _fft, ["等间隔采样、矩形窗；测试正弦落在 FFT 频格上，非整周期记录会有谱泄漏。"], "用户参考笔记第 13 页；https://numpy.org/doc/stable/reference/generated/numpy.fft.rfft.html"),
        ("pid", "PID 与抗积分饱和", _pid, ["固定周期、并联连续增益定义；对测量值微分；抗饱和是条件积分，不是任意执行链的全局保护。"], "用户参考笔记第 37～40 页；https://www.mathworks.com/help/simulink/slref/discretepidcontroller.html"),
        ("cascade", "位置／速度串级 PID", _cascade, ["两环同周期、独立状态；内环使用理想速度反馈；外环速度限幅与执行量限幅不同。"], "用户参考笔记第 49～51 页；两环反馈结构与一阶惯性解析解"),
        ("lqr", "LQR 状态反馈", _lqr, ["线性可稳定模型、正输入代价和可用状态反馈；极点结论只对应无饱和、无额外时延的设计模型。"], "用户参考笔记第 69～70 页；https://docs.scipy.org/doc/scipy/reference/generated/scipy.linalg.solve_discrete_are.html"),
        ("mpc", "MPC 预测控制", _mpc, ["线性模型、常值窗口目标、输入盒约束；非线性、完整状态安全约束、时延补偿不在本示例内。"], "用户参考笔记第 71～72 页；凸二次规划、Riccati 终端代价与滚动时域"),
        ("fopdt", "开环一阶时延辨识", _fopdt, ["单次开环阶跃、阶跃前样本充分、末段近似稳定；增益和时间常数只解释受检数据。"], "用户参考笔记第 45～47 页；一阶指数响应 28.3%/63.2% 交点法"),
        ("plant_first", "一阶惯性对象 ZOH", lambda: _plant("first"), ["连续线性模型；每个推进区间中输入保持常量。"], "G(s)=K/(τs+1)；增广系统矩阵指数"),
        ("plant_second", "二阶振荡对象 ZOH", lambda: _plant("second"), ["连续线性二阶模型；覆盖欠阻尼、临界阻尼与过阻尼样例。"], "G(s)=Kωn²/(s²+2ζωns+ωn²)；增广系统矩阵指数"),
        ("plant_position", "积分惯性对象 ZOH", lambda: _plant("position"), ["状态为输出和变化率；连续线性模型、区间内恒定输入。"], "τv̇+v=Ku，ẏ=v；增广系统矩阵指数"),
        ("plant_double", "双积分对象 ZOH", lambda: _plant("double"), ["理想双积分、区间内恒定加速度；未加入摩擦与未建模动态。"], "ÿ=Ku；恒加速度解析公式与增广矩阵指数"),
        ("metrics", "阶跃响应指标", _performance_metrics, ["单次非零阶跃；调节时间只覆盖当前观测窗口，末段均值不证明无限时间稳态。"], "用户参考笔记第 32 页；单位时间常数一阶指数响应"),
        ("fractional_delay", "非整数采样执行时延", _fractional_delay, ["时延只作用于已生成控制量；按已知切换时刻分段，不含通信抖动。"], "零阶保持延迟输入的一阶指数响应"),
        ("arx", "ARX 动态最小二乘辨识", _arx_identification, ["等间隔、线性时不变一阶对象、输入输出同步且激励充分；噪声可能造成普通 ARX 最小二乘偏差。"], "用户参考笔记第 46～47 页；精确 ZOH 一阶模型与带常数项线性回归"),
        ("arx_validation", "ARX 验证与时延选择", _arx_validation_split, ["前 70% 拟合系数，后 30% 选择时延及评分；该段参与模型选择，不能当作另一组独立新实验。"], "留出系数拟合、自由运行验证和模型选择的数据边界"),
        ("auto_tuning", "一阶模型 PI／PID 自动推荐", _automatic_tuning,
         ["仅在通过质量门槛的正增益稳定一阶 ARX 或自动选择得到的一阶模型上搜索有限 PI／PID 候选；验证段参与模型或时延选择。",
          "评分对应当前阶跃、Ts、限幅和观测窗口，不宣称全局最优或真实硬件最优；不能替代另一组独立数据与硬件验证。"],
         "Skogestad (2003), PI 种子公式 (23)–(24)：https://www.nt.ntnu.no/users/skoge/publications/2003/tuningPID/finalpaper.pdf"),
        ("frequency_analysis", "采样实现的频域与名义极点体检", _frequency_analysis,
         ["只分析当前线性模型的实际离散实现；限幅、条件积分、噪声和未建模动态不包含在局部频响中。",
          "闭环极点独立判定名义稳定；所有检测交越都应检查，裕度筛查阈值不构成稳定保证。",
          "MPC 只显示理想终端 LQR 参考，不把它当作实际受约束闭环稳定性或经典回路裕度。"],
         "精确 ZOH 标量递推 y[k+1]=ay[k]+bu[k]；https://www.mathworks.com/help/control/ref/dynamicsystem.allmargin.html"),
        ("acquisition_health", "原始采样时序与序号体检", _acquisition_health,
         ["输入时间以秒计，应是设备采样时间；PC 接收时间包含缓冲与调度，不能替代设备时钟。",
          "窗口序号缺失与来源会话计数分开；无真实序号显示未知。非均匀时间不静默插值计算频谱。",
          "采样/带宽比仅作工程筛查；高频能量不证明混叠，u/y 相关峰包含对象动态，不是通信时延。"],
         "时间间隔的均值、总体标准差与百分位定义；uint32 模运算；https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.correlate.html"),
        ("diagnosis", "原始记录证据与下一次实验", _diagnosis,
         ["当前软件 Config 仅为对照，不能证明实机已使用这些参数；需核对单位、限幅和部署出处。",
          "诊断是最多三项可验证假设，按证据优先而非故障概率；不自动改参数，不向设备写入。",
          "单靠超调、非零保持输入、窄带谱峰或离散阶梯，不直接判断应增加积分、共振、混叠或极限环。"],
         "原始实测记录的逐间隔限幅时长统计与证据规则；用户优化建议经理论审查后的适用边界"),
    ]
    records = []
    for key, title, function, assumptions, source in specs:
        record = {"key": key, "title": title, "status": "failed", "tests": [], "measurements": {},
                  "assumptions": assumptions+[AUDIT_LIMITATION], "source": source}
        try:
            tests, measurements = function()
            record.update(status="passed", tests=tests, measurements=measurements)
        except Exception as exc:
            record["tests"] = ["数值检查未通过："+str(exc)]
            record["error"] = type(exc).__name__+": "+str(exc)
        records.append(record)
    return records


def main():
    records = run_audit()
    passed = sum(record["status"] == "passed" for record in records)
    output = {"generated_at": datetime.now(timezone.utc).isoformat(), "records": records,
              "summary": {"total": len(records), "passed": passed, "failed": len(records)-passed,
                          "limitation": AUDIT_LIMITATION}}
    path = Path(__file__).resolve().parents[2]/"verification"/"algorithm_audit.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(output, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    print(json.dumps(output["summary"], ensure_ascii=False))
    for record in records:
        if record["status"] == "failed":
            print(record["key"]+": "+record["tests"][0])
    return 0 if passed == len(records) else 1


if __name__ == "__main__":
    raise SystemExit(main())
