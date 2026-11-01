"""Frequency checks for the *implemented* sampled-data laboratory.

There is no continuous-PID substitution here: the integrator includes this
sample's error, backward-Euler derivative/setpoint weights follow b*r-y and
c*r-y, and the plant is exact ZOH including fractional execution delay.
Saturation, integral-separation switching and noise are deliberately outside
the integrator-active local linear analysis.

Primary references (definitions, not dependencies):
https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.dfreqresp.html
https://www.mathworks.com/help/control/ref/dynamicsystem.allmargin.html
https://www.mathworks.com/help/control/ug/two-degree-of-freedom-2-dof-pid-controllers.html
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import math

import numpy as np
from scipy.optimize import brentq, minimize_scalar

from controllab.core.advanced_control import LQRController, state_matrices
from controllab.core.control_core import Config, SimulationCancelled, advance


MAX_POLE_STATES = 160
MAX_FREQUENCY_POINTS = 24576


@dataclass
class FrequencyResult:
    f_hz: list
    magnitude_db: list
    phase_deg: list
    sensitivity_db: list
    closed_loop_db: list
    open_loop_poles: list
    closed_loop_poles: list
    zeros: list
    stats: dict
    warnings: list
    explanation: str
    method: str


def _check(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise SimulationCancelled()


def _pairs(values):
    return [[float(complex(v).real), float(complex(v).imag)] for v in values]


def _db(values):
    return (20 * np.log10(np.maximum(np.abs(values), 1e-15))).clip(-300, 300)


def _transition(c, span):
    """Exact analytic transition for a sub-sample span, including spans < Ts_min."""
    n = 1 if c.model == "first" else 2
    a = np.zeros((n, n))
    for j in range(n):
        initial = np.eye(n)[:, j]
        y, v = advance(c.model, initial[0], initial[1] if n == 2 else 0,
                       0, span, c.gain, c.tau, c.wn, c.zeta)
        a[:, j] = [y] if n == 1 else [y, v]
    y, v = advance(c.model, 0, 0, 1, span, c.gain, c.tau, c.wn, c.zeta)
    return a, np.array([y] if n == 1 else [y, v])


def _plant_parts(c):
    a, b = state_matrices(c)
    count = c.delay / c.dt
    nearest = round(count)
    if abs(count-nearest) <= 1e-9:
        return a, b[:, 0], np.zeros(len(a)), int(nearest), False
    m = math.floor(count)
    theta = c.delay - m * c.dt
    rest_a, new = _transition(c, c.dt-theta)
    _, first = _transition(c, theta)
    return a, new, rest_a @ first, m, True


def _plant_response(c, f_hz):
    a, new, old, m, fractional = _plant_parts(c)
    z = np.exp(2j * np.pi * np.asarray(f_hz, dtype=float) * c.dt)
    q = 1/z
    b = new[:, None] * q**m + old[:, None] * q**(m+1)
    if len(a) == 1:
        return b[0] / (z-a[0, 0]), np.zeros_like(z)
    den = (z-a[0, 0])*(z-a[1, 1]) - a[0, 1]*a[1, 0]
    y = ((z-a[1, 1])*b[0] + a[0, 1]*b[1]) / den
    v = (a[1, 0]*b[0] + (z-a[0, 0])*b[1]) / den
    return y, v


def sampled_plant_response(config, frequencies_hz):
    """Exact u[k] -> sampled output/velocity response, below Nyquist only."""
    c = config.validate()
    f = np.atleast_1d(np.asarray(frequencies_hz, dtype=float))
    if not np.all(np.isfinite(f)) or np.any(f <= 0) or np.any(f >= .5/c.dt):
        raise ValueError("频率应为大于 0 且低于 Nyquist 频率的有限数值。")
    return _plant_response(c, f)


def _pid_response(kp, ki, kd, c, f, reference_weights=False):
    q = np.exp(-2j*np.pi*np.asarray(f)*c.dt)
    integral = ki*c.dt/(1-q) if ki else np.zeros_like(q)
    alpha = c.tf/(c.tf+c.dt)
    derivative = kd/(c.tf+c.dt)*(1-q)/(1-alpha*q) if kd else np.zeros_like(q)
    cy = kp + integral + derivative
    cr = c.b*kp + integral + c.c*derivative if reference_weights else kp + integral
    return cy, cr


def _measurement_response(c, frequencies):
    if not c.measurement_tf:
        return np.ones_like(np.asarray(frequencies), dtype=complex)
    alpha = c.measurement_tf/(c.measurement_tf+c.dt)
    q = np.exp(-2j*np.pi*np.asarray(frequencies)*c.dt)
    return (1-alpha)/(1-alpha*q)


def sampled_measurement_response(config, frequencies_hz):
    """Exact implemented BE lowpass; quantization has no linear transfer.

    Frequencies include DC and Nyquist. The output describes the lowpass
    stage only; it does not claim a linear model of finite quantizer steps.
    """
    c = config.validate()
    f = np.atleast_1d(np.asarray(frequencies_hz, dtype=float))
    if not np.all(np.isfinite(f)) or np.any(f < 0) or np.any(f > .5/c.dt):
        raise ValueError("频率应为 0 至 Nyquist 之间的有限数值。")
    return _measurement_response(c, f)


def _loop_values(c, f):
    py, pv = _plant_response(c, f)
    measurement = _measurement_response(c, f)
    cy, cr = _pid_response(c.kp, c.ki, c.kd, c, f, reference_weights=True)
    if c.cascade:
        ci, _ = _pid_response(c.inner_kp, c.inner_ki, 0, c, f)
        inner = ci*pv
        outer_plant = ci*py/(1+inner)
        loop = cy*outer_plant*measurement
        closed = cr*outer_plant/(1+loop)
        return loop, 1/(1+loop), closed, inner
    loop = cy*py*measurement
    return loop, 1/(1+loop), cr*py/(1+loop), None


def sampled_loop_response(config, frequencies_hz):
    """Return L_y, outer sensitivity S, true r->y T, and optional inner L_v."""
    config.validate()
    if config.controller != "pid":
        raise ValueError("经典回路频响仅适用于 PID / 串级。")
    f = np.atleast_1d(np.asarray(frequencies_hz, dtype=float))
    if not np.all(np.isfinite(f)) or np.any(f <= 0) or np.any(f >= .5/config.dt):
        raise ValueError("频率应为大于 0 且低于 Nyquist 频率的有限数值。")
    return _loop_values(config, f)


def _controller_realization(c):
    """s+ = Ac*s+Bx*x+Br*r; u = Cs*s+Dx*x+Dr*r. No unused I/D states."""
    n = 1 if c.model == "first" else 2
    names = (["i"] if c.ki else []) + (["w"] if c.kd else [])
    if c.cascade and c.inner_ki:
        names.append("j")
    ns = len(names)
    ac = np.zeros((ns, ns))
    bx, br = np.zeros((ns, n)), np.zeros(ns)
    cs, dx = np.zeros(ns), np.zeros(n)
    g = c.kp+c.ki*c.dt
    dx[0], dr = -g, c.b*c.kp+c.ki*c.dt
    if "i" in names:
        i = names.index("i")
        cs[i] = ac[i, i] = 1
        bx[i, 0], br[i] = -c.ki*c.dt, c.ki*c.dt
    if "w" in names:
        i = names.index("w")
        alpha = c.tf/(c.tf+c.dt)
        cs[i] = c.kd/(c.tf+c.dt)
        dx[0] -= cs[i]
        ac[i, i], bx[i, 0] = alpha, 1-alpha
        br[i] = -(1-alpha)*c.c
        dr += cs[i]*c.c
    if c.cascade:
        inner_g = c.inner_kp+c.inner_ki*c.dt
        if "j" in names:
            i = names.index("j")
            ac[i] = c.inner_ki*c.dt*cs
            ac[i, i] += 1
            bx[i] = c.inner_ki*c.dt*dx
            bx[i, 1] -= c.inner_ki*c.dt
            br[i] = c.inner_ki*c.dt*dr
        cs, dx, dr = inner_g*cs, inner_g*dx, inner_g*dr
        dx[1] -= inner_g
        if "j" in names:
            cs[names.index("j")] += 1
    return ac, bx, br, cs, dx, dr


def _fixed_observer_controller(c, feedback, observer):
    """The actual core's fixed predictor + LAST posterior velocity feedback.

    z+= (Ao-LC)z + Bo*u + L*y, h+=Ev[(I-LC)z+L*y],
    u=Nr*r-Ky*y-Kv*h. h is absent for a first-order plant.
    """
    n = observer.n
    gain = np.asarray(observer.info()['gain'], dtype=float)
    feedback = np.asarray(feedback).ravel()
    ns = n+int(n > 1)
    ac, bx, br = np.zeros((ns, ns)), np.zeros((ns, n)), np.zeros(ns)
    cs, dx = np.zeros(ns), np.zeros(n)
    dx[0] = -feedback[0]
    dr = feedback[0]+(1/c.gain if c.model in ('first', 'second') else 0)
    if n > 1:
        cs[n] = -feedback[1]
    ac[:n, :n] = observer.a-gain[:, None] @ observer.c
    ac[:n] += observer.b @ cs[None, :]
    bx[:n] = observer.b @ dx[None, :]
    bx[:n, 0] += gain
    br[:n] = observer.b[:, 0]*dr
    if n > 1:
        ac[n, :n] = (np.eye(n)-gain[:, None] @ observer.c)[1]
        bx[n, 0] = gain[1]
    return ac, bx, br, cs, dx, dr


def _closed_realization(c, state_feedback=None, observer=None):
    a, new, old, m, fractional = _plant_parts(c)
    n, lag = len(a), m+int(fractional)
    if state_feedback is None:
        ac, bx, br, cs, dx, dr = _controller_realization(c)
    elif observer is not None:
        ac, bx, br, cs, dx, dr = _fixed_observer_controller(c, state_feedback, observer)
    else:
        ac, bx, br, cs = np.zeros((0, 0)), np.zeros((0, n)), np.zeros(0), np.zeros(0)
        dx = -np.asarray(state_feedback).ravel()
        dr = -dx[0] + (1/c.gain if c.model in ("first", "second") else 0)
    if c.measurement_tf:
        # All controller realizations use x[0] as the *measured* output and
        # any x[1] as ideal velocity. Substitute y_m=beta*y+alpha*h, h+=y_m,
        # adding the previous filtered sample as one controller-side state.
        alpha = c.measurement_tf/(c.measurement_tf+c.dt)
        beta, ns_old = 1-alpha, len(ac)
        ac_new = np.zeros((ns_old+1, ns_old+1))
        ac_new[:ns_old, :ns_old] = ac
        ac_new[:ns_old, -1] = bx[:, 0]*alpha
        ac_new[-1, -1] = alpha
        bx_new = np.vstack((bx, np.zeros((1, n))))
        bx_new[:ns_old, 0] *= beta
        bx_new[-1, 0] = beta
        cs = np.r_[cs, dx[0]*alpha]
        dx = dx.copy()
        dx[0] *= beta
        ac, bx, br = ac_new, bx_new, np.r_[br, 0.]
    ns = len(ac)
    total = n+ns+lag
    if total > MAX_POLE_STATES:
        return None
    af, bf = np.zeros((total, total)), np.zeros(total)
    uf = np.zeros(total)
    uf[:n], uf[n:n+ns] = dx, cs
    af[:n, :n] = a
    if ns:
        af[n:n+ns, :n], af[n:n+ns, n:n+ns] = bx, ac
        bf[n:n+ns] = br
    for vector, delay in ((new, m), (old, m+1)):
        if not np.any(vector):
            continue
        if delay == 0:
            af[:n] += vector[:, None]*uf
            bf[:n] += vector*dr
        else:
            af[:n, n+ns+delay-1] += vector
    if lag:
        af[n+ns], bf[n+ns] = uf, dr
        for j in range(1, lag):
            af[n+ns+j, n+ns+j-1] = 1
    return af, bf


def _resolvent(a, b, z):
    """(zI-A)^-1 b for the verified one/two-state observer model."""
    if len(a) == 1:
        return np.asarray([b[0]/(z-a[0, 0])])
    den = (z-a[0, 0])*(z-a[1, 1])-a[0, 1]*a[1, 0]
    return np.asarray([((z-a[1, 1])*b[0]+a[0, 1]*b[1])/den,
                       (a[1, 0]*b[0]+(z-a[0, 0])*b[1])/den])


def _lqr_tracking_response(c, ctrl, observer, frequencies):
    py, pv = _plant_response(c, frequencies)
    measurement = _measurement_response(c, frequencies)
    nr = ctrl.k[0, 0]+(1/c.gain if c.model in ('first', 'second') else 0)
    if observer is None or ctrl.n == 1:
        feedback = ctrl.k[0, 0]*measurement*py+(ctrl.k[0, 1]*pv if ctrl.n > 1 else 0)
        return py*nr/(1+feedback)
    z = np.exp(2j*np.pi*np.asarray(frequencies)*c.dt)
    gain = np.asarray(observer.info()['gain'], dtype=float)
    predictor = observer.a-gain[:, None] @ observer.c
    posterior = np.eye(ctrl.n)-gain[:, None] @ observer.c
    from_u = _resolvent(predictor, observer.b[:, 0], z)
    from_y = _resolvent(predictor, gain, z)
    # update() returns current posterior, but simulate() uses it next sample.
    fu = (posterior[1] @ from_u)/z
    fy = (posterior[1] @ from_y+gain[1])/z
    return py*nr/(1+ctrl.k[0, 1]*fu+(ctrl.k[0, 0]+ctrl.k[0, 1]*fy)*measurement*py)


def _grid(c, extra_poles=()):
    fs = 1/c.dt
    # Linear supplement resolves delay winding; local pole grids resolve lightly
    # damped resonances which a log grid alone can miss.
    desired = max(512, int(math.ceil(8*c.delay/c.dt)))
    count = min(MAX_FREQUENCY_POINTS-4096-3600, desired)
    f = [np.geomspace(fs*1e-10, fs*.5, 4096),
         np.linspace(fs*1e-10, fs*.5, count)]
    a, _ = state_matrices(c)
    candidates = list(np.linalg.eigvals(a)) + list(extra_poles)
    candidates = sorted((p for p in candidates if np.angle(p) > 1e-8),
                        key=lambda p: abs(abs(p)-1))[:8]
    for p in candidates:
        angle, radius = abs(np.angle(p)), abs(p)
        if 1e-8 < angle < np.pi and radius > .7:
            width = max(1e-9, abs(math.log(max(radius, 1e-300))))
            delta = np.geomspace(width*1e-4, min(np.pi, max(width*100, .01)), 200)
            theta = np.concatenate(([angle], angle-delta, angle+delta))
            f.append(theta[(theta > 0) & (theta < np.pi)]/(2*np.pi*c.dt))
    return np.unique(np.concatenate(f)), desired <= count


def _unwrap(response, expected_low_phase=0):
    phase = np.rad2deg(np.unwrap(np.angle(response)))
    if len(phase):
        phase += 360*round((expected_low_phase-phase[0])/360)
    return phase


def _roots_on_grid(f, values, function, cancel_event):
    roots = []
    for i in range(len(f)-1):
        if i % 256 == 0:
            _check(cancel_event)
        left, right = values[i:i+2]
        if not (math.isfinite(left) and math.isfinite(right)):
            continue
        if left == right == 0:
            continue
        if left == 0:
            root = float(f[i])
        elif left*right < 0:
            lo, hi = math.log(f[i]), math.log(f[i+1])
            def evaluated(logf):
                return float(function(math.exp(logf)))
            # Vector and scalar complex evaluation can differ by roundoff at
            # extremely narrow near-unit-circle roots. Recheck the exact scalar
            # bracket used by Brent rather than raising on a false sign flip.
            actual_left, actual_right = evaluated(lo), evaluated(hi)
            if actual_left*actual_right > 0:
                continue
            root = math.exp(brentq(evaluated, lo, hi, xtol=1e-13))
        else:
            continue
        if not roots or abs(math.log(root/roots[-1])) > 1e-7:
            roots.append(root)
    return roots


def _refine_hidden_roots(f, values, function, roots, nearby, tolerance,
                         cancel_event, valid=None):
    """Find touches and narrow pairs hidden between same-sign grid samples.

    Minimize the signed function, not its square: a tiny excursion through zero
    contains TWO roots and must not be silently reduced to one tangent. A touch
    within numerical tolerance is separately disclosed to the caller.
    """
    delta_left, delta_right = values[1:-1]-values[:-2], values[2:]-values[1:-1]
    extrema = ((delta_left*delta_right < 0)
               | ((delta_left == 0) ^ (delta_right == 0)))
    mask = extrema & (abs(values[1:-1]) < nearby) & np.isfinite(values[1:-1])
    if valid is not None:
        mask &= valid[1:-1] & valid[:-2] & valid[2:]
    indices = np.where(mask)[0]+1
    attempted, touches = 0, []
    limited = False
    for i in indices:
        _check(cancel_event)
        left, center, right = map(float, values[i-1:i+2])
        if not (left*right > 0 and left*center > 0 and right*center > 0):
            continue  # Already bracketed by the ordinary sign-change scan.
        if attempted >= 64:
            limited = True
            break
        attempted += 1
        sign = 1 if left > 0 else -1
        lo, hi = math.log(f[i-1]), math.log(f[i+1])
        def evaluate(logf):
            _check(cancel_event)
            return float(function(math.exp(logf)))
        fit = minimize_scalar(lambda logf: sign*evaluate(logf), bounds=(lo, hi),
                              method='bounded', options={'xatol': 1e-13, 'maxiter': 120})
        if not fit.success or min(fit.x-lo, hi-fit.x) < 1e-4*(hi-lo):
            continue
        minimum = sign*evaluate(fit.x)
        added = []
        if minimum < -tolerance:
            added = [math.exp(brentq(evaluate, lo, fit.x, xtol=1e-13)),
                     math.exp(brentq(evaluate, fit.x, hi, xtol=1e-13))]
        elif abs(minimum) <= tolerance:
            added = [math.exp(fit.x)]
            touches.append(dict(frequency_hz=added[0], residual=minimum, tolerance=tolerance))
        for root in added:
            if all(abs(math.log(root/old)) > 1e-7 for old in roots):
                roots.append(root)
    roots.sort()
    return limited, touches


def _margins(response, f, expected_phase, cancel_event=None, delay_s=0):
    vals = np.asarray(response(f), dtype=complex)
    phase = _unwrap(vals, expected_phase)
    db = _db(vals)
    gain_continuum = bool(np.all(abs(db) < 1e-9))
    gains = [] if gain_continuum else _roots_on_grid(f, db, lambda x: _db(response([x]))[0], cancel_event)
    if abs(float(_db(vals[-1:])[0])) < 1e-9 and (not gains or abs(math.log(gains[-1]/f[-1])) > 1e-7):
        if not gain_continuum:
            gains.append(float(f[-1]))
    gain_limited, gain_touches = (False, []) if gain_continuum else _refine_hidden_roots(
        f, db, lambda x: _db(response([x]))[0], gains, .1, 1e-9, cancel_event)
    gc = []
    for freq in gains:
        value = complex(response([freq])[0])
        principal = math.degrees(math.atan2(value.imag, value.real))
        branch = float(np.interp(math.log(freq), np.log(f), phase))
        unwrapped = principal+360*round((branch-principal)/360)
        pm = math.degrees(math.atan2(math.sin(math.radians(180+unwrapped)),
                                    math.cos(math.radians(180+unwrapped))))
        gc.append(dict(frequency_hz=freq, phase_deg=unwrapped, phase_margin_deg=pm,
                       delay_phase_deg=-360*freq*delay_s,
                       kind='tangent_within_tolerance' if any(abs(math.log(freq/t['frequency_hz'])) < 1e-7 for t in gain_touches) else 'crossing'))
    # imag(L)=0 with real(L)<0 captures every odd -180-degree branch, including
    # phase reversals, without assuming phase is monotone.
    candidates = _roots_on_grid(f, vals.imag, lambda x: response([x])[0].imag, cancel_event)
    if vals[-1].real < 0 and abs(vals[-1].imag) < 1e-10*abs(vals[-1]):
        if not candidates or abs(math.log(candidates[-1]/f[-1])) > 1e-7:
            candidates.append(float(f[-1]))
    sine_phase = vals.imag/np.maximum(abs(vals), 1e-300)
    def scaled_imag(frequency):
        value = complex(response([frequency])[0])
        return value.imag/max(abs(value), 1e-300)
    phase_limited, phase_touches = _refine_hidden_roots(
        f, sine_phase, scaled_imag, candidates, .05, 1e-12, cancel_event,
        valid=(vals.real < 0) & (abs(vals) > 1e-14))
    pc = []
    for freq in candidates:
        value = complex(response([freq])[0])
        if value.real >= 0 or abs(value) < 1e-14 or abs(value.imag) > 1e-6*abs(value):
            continue
        branch = float(np.interp(math.log(freq), np.log(f), phase))
        angle = -180+360*round((branch+180)/360)
        gd = float(_db([value])[0])
        pc.append(dict(frequency_hz=freq, phase_deg=angle, gain_db=gd, gain_margin_db=-gd,
                       kind='tangent_within_tolerance' if any(abs(math.log(freq/t['frequency_hz'])) < 1e-7 for t in phase_touches) else 'crossing'))
    limiting_pm = min(gc, key=lambda x: x["phase_margin_deg"]) if gc else None
    limiting_gm = min(pc, key=lambda x: abs(x["gain_margin_db"])) if pc else None
    return dict(gain_crossings=gc, phase_crossings=pc,
                phase_margin_deg=limiting_pm["phase_margin_deg"] if limiting_pm else None,
                gain_margin_db=limiting_gm["gain_margin_db"] if limiting_gm else None,
                gain_crossover_hz=limiting_pm["frequency_hz"] if limiting_pm else None,
                phase_crossover_hz=limiting_gm["frequency_hz"] if limiting_gm else None,
                delay_phase_at_crossover_deg=limiting_pm["delay_phase_deg"] if limiting_pm else None,
                phase_margin_status="coverage_limited" if gain_limited else "continuum" if gain_continuum else "finite" if gc else "no_crossing",
                gain_margin_status="coverage_limited" if phase_limited else "finite" if pc else "no_crossing",
                refinement_limited=bool(gain_limited or phase_limited),
                gain_touches_within_tolerance=gain_touches,
                phase_touches_within_tolerance=phase_touches,
                phase_margin_selection="smallest_signed_among_all_detected_crossings",
                gain_margin_selection="closest_to_0dB_among_all_detected_crossings")


def continuous_margins(numerator, denominator, delay_s=0, cancel_event=None):
    """Independent continuous-TF check helper; NOT used for sampled controllers.

    Scans 1e-8..1e6 rad/s. Returned crossings use Hz; unobserved crossings are
    None, never an invented infinite guarantee.
    """
    if not math.isfinite(delay_s) or not 0 <= delay_s <= 10:
        raise ValueError("时延应在 0～10 秒之间。")
    num, den = np.asarray(numerator, float), np.asarray(denominator, float)
    if num.ndim != 1 or den.ndim != 1 or not len(num) or not len(den) or not np.all(np.isfinite(num)) or not np.all(np.isfinite(den)) or not np.any(den):
        raise ValueError("传递函数系数无效。")
    def response(f):
        s = 2j*np.pi*np.asarray(f)
        return np.polyval(num, s)/np.polyval(den, s)*np.exp(-s*delay_s)
    def origin_count(coeff):
        count = 0
        for x in coeff[::-1]:
            if x != 0:
                break
            count += 1
        return count
    phase = -90*(origin_count(den)-origin_count(num))
    f = np.geomspace(1e-8/(2*np.pi), 1e6/(2*np.pi), 12000)
    return _margins(response, f, phase, cancel_event, delay_s)


def _poly_sum(a, b):
    return np.polyadd(a, b)


def _pid_poly(kp, ki, kd, c):
    alpha = c.tf/(c.tf+c.dt)
    den = np.array([1.])
    if ki:
        den = np.polymul(den, [1., -1.])
    if kd:
        den = np.polymul(den, [1., -alpha])
    integral = np.array([0.])
    if ki:
        integral = ki*c.dt*np.polymul([1., 0.], np.polydiv(den, [1., -1.])[0])
    ny = _poly_sum(kp*den, integral)
    nr = _poly_sum(c.b*kp*den, integral)
    if kd:
        derivative = kd/(c.tf+c.dt)*np.polymul([1., -1.], np.polydiv(den, [1., -alpha])[0])
        ny = _poly_sum(ny, derivative)
        nr = _poly_sum(nr, c.c*derivative)
    return ny, nr, den


def _plant_poly(c, output_index=0):
    a, new, old, m, fractional = _plant_parts(c)
    n = len(a)
    den = [1., -a[0, 0]] if n == 1 else [1., -np.trace(a), np.linalg.det(a)]
    def numerator(b):
        return np.array([b[0]]) if n == 1 else np.array([b[output_index], ((a-np.trace(a)*np.eye(n)) @ b)[output_index]])
    num = numerator(new)
    if fractional:
        num = _poly_sum(np.polymul(num, [1., 0.]), numerator(old))
    den = np.concatenate((den, np.zeros(m+int(fractional))))
    return num, den


def _return_polynomials(c):
    py, dp = _plant_poly(c)
    cy, _, dc = _pid_poly(c.kp, c.ki, c.kd, c)
    if c.measurement_tf:
        alpha = c.measurement_tf/(c.measurement_tf+c.dt)
        cy = np.polymul(cy, [1-alpha, 0.])
        dc = np.polymul(dc, [1., -alpha])
    if not c.cascade:
        return np.polymul(py, cy), np.polymul(dp, dc)
    pv, _ = _plant_poly(c, 1)
    ci, _, di = _pid_poly(c.inner_kp, c.inner_ki, 0, c)
    return (np.polymul(np.polymul(py, ci), cy),
            np.polymul(_poly_sum(np.polymul(dp, di), np.polymul(pv, ci)), dc))


def _pole_zero_lists(c, cancel_event):
    if c.delay/c.dt+6 > MAX_POLE_STATES:
        return [], []
    num, den = _return_polynomials(c)
    # Only exact/small numerical cancellations are removed from the displayed
    # transfer roots. Internal stability always uses the full state realization.
    _check(cancel_event)
    zeros = list(np.roots(np.trim_zeros(num, "f"))) if np.any(num) else []
    poles = list(np.roots(np.trim_zeros(den, "f")))
    kept = []
    for zero in zeros:
        if poles:
            j = min(range(len(poles)), key=lambda i: abs(poles[i]-zero))
            if abs(poles[j]-zero) < 1e-8:
                poles.pop(j)
                continue
        kept.append(zero)
    return _pairs(poles), _pairs(kept)


def _basic_stats(c):
    return dict(fs_hz=1/c.dt, nyquist_hz=.5/c.dt, delay_s=c.delay,
                measurement_tf=c.measurement_tf, measurement_quantum=c.measurement_quantum,
                measurement_linearization="quantizer_bypassed_nominal" if c.measurement_quantum else "exact_lowpass",
                gain_crossings=[], phase_crossings=[], phase_margin_deg=None,
                gain_margin_db=None, gain_crossover_hz=None, phase_crossover_hz=None,
                phase_margin_status="not_applicable", gain_margin_status="not_applicable",
                delay_phase_at_crossover_deg=None, closed_loop_stable=None,
                spectral_radius=None, ms=None, bandwidth_hz=None, fs_over_bandwidth=None)


def _closed_poles(realization, stats):
    if realization is None:
        stats["pole_status"] = "state_limit"
        return []
    poles = np.linalg.eigvals(realization[0])
    rho = float(np.max(np.abs(poles)))
    stable = bool(rho < 1-1e-9) if abs(rho-1) > 1e-9 else None
    stats.update(spectral_radius=rho, closed_loop_stable=stable,
                 pole_status="computed", internal_state_count=len(poles))
    return _pairs(poles)


def _tracking_bandwidth(stats, f, tracked, response):
    if stats['closed_loop_stable'] is not True:
        return
    level = abs(tracked[0])/math.sqrt(2)
    if level <= 1e-12:
        return
    changes = np.where((abs(tracked[:-1]) >= level) & (abs(tracked[1:]) < level))[0]
    if len(changes):
        i = changes[0]
        root = math.exp(brentq(lambda logf: abs(response([math.exp(logf)])[0])-level,
                              math.log(f[i]), math.log(f[i+1]), xtol=1e-13))
        stats.update(bandwidth_hz=root, fs_over_bandwidth=stats['fs_hz']/root)


def _sensitivity_peak(f, sensitivity, response, cancel_event):
    magnitude = abs(sensitivity)
    best = int(np.argmax(magnitude))
    peak, peak_frequency = float(magnitude[best]), float(f[best])
    local = np.where((magnitude[1:-1] >= magnitude[:-2]) & (magnitude[1:-1] >= magnitude[2:]))[0]+1
    for i in sorted(local, key=lambda j: magnitude[j], reverse=True)[:12]:
        _check(cancel_event)
        fit = minimize_scalar(lambda logf: -abs(response([math.exp(logf)])[0]),
                              bounds=(math.log(f[i-1]), math.log(f[i+1])), method='bounded',
                              options={'xatol': 1e-12})
        if -fit.fun > peak:
            peak, peak_frequency = float(-fit.fun), math.exp(fit.x)
    return peak, peak_frequency


def analyze_frequency(config: Config, cancel_event=None) -> FrequencyResult:
    """Bounded, cancellable linear check. No state, hardware, or Config mutation."""
    c = config.validate()
    _check(cancel_event)
    stats = _basic_stats(c)
    warnings = ["线性小信号检查不含输出/速度限幅、抗积分饱和切换、噪声或模型误差；裕度不能替代实机验证。"]
    if c.measurement_tf:
        warnings.append("已包含完整测量通道的后向欧拉低通 H(z)，不同于 PID 微分滤波；速度反馈仍按当前理想速度/观测器设置。")
    if c.measurement_quantum:
        warnings.append("测量量化为非线性：本页按量化器旁路的名义模型计算，不包含量化极限环，不能据此保证量化闭环稳定。")
    if c.controller in ("lqr", "mpc"):
        ctrl = LQRController(c)
        terminal = np.linalg.eigvals(ctrl.a-ctrl.b @ ctrl.k)
        stats.update(feedback_gain=ctrl.k.ravel().tolist(), terminal_lqr_poles=_pairs(terminal),
                     terminal_lqr_stable=bool(max(abs(terminal)) < 1),
                     observer_kind=c.observer, ideal_state_feedback=c.observer == 'off')
        if c.controller == "mpc":
            stats.update(pole_status="terminal_reference_only", pole_basis="terminal_lqr_without_delay",
                         nominal_terminal_spectral_radius=float(max(abs(terminal))),
                         terminal_reference_ideal_state_feedback=True)
            warnings.append("所示极点属于无时延终端 LQR 参照，不代表有限预测窗、Δu 代价或受约束 MPC 的实际闭环极点/稳定保证。")
            if c.measurement_tf:
                warnings.append("终端 LQR 参照不包含已启用的测量低通状态；请结合包含测量链的时域仿真。")
            if c.observer != 'off':
                warnings.append("终端 LQR 参照不含已启用观测器的估计反馈，也不包含 Kalman 启动时变增益。")
            return FrequencyResult([], [], [], [], [], _pairs(np.linalg.eigvals(ctrl.a)),
                                   _pairs(terminal), [], stats, warnings,
                                   "MPC 采用终端 Riccati 权重；这里只核查终端 LQR 设计。经典 SISO 增益/相位裕度不适用于这里的受约束状态反馈。",
                                   "mpc_terminal_lqr")
        if c.observer == 'kalman':
            stats.update(pole_status='time_varying_observer_not_analyzed',
                         pole_basis='unknown_kalman_startup_time_varying',
                         ideal_reference_poles=_pairs(terminal))
            warnings.append("Kalman 从单位初始协方差逐拍更新，启动增益随时间变化；本次不提供实际闭环极点、稳定性或跟踪带宽。理想 LQR 设计极点仅在结果摘要中保留为参照。")
            return FrequencyResult([], [], [], [], [], _pairs(np.linalg.eigvals(ctrl.a)), [], [],
                                   stats, warnings,
                                   "Kalman 启动过程是时变系统，不能把稳态增益或理想速度反馈的 A−BK 当作实际启动闭环证明；请结合时域仿真与估计误差验证。",
                                   'lqr_state_feedback')
        observer = None
        if c.observer == 'luenberger':
            from controllab.core.observer import StateObserver
            observer = StateObserver(c, kind='luenberger', pole_factor=c.observer_pole_factor,
                                     process_var=c.observer_q, measurement_var=c.observer_r)
            stats.update(observer_gain=observer.info()['gain'],
                         observer_velocity_timing='previous_sample_posterior',
                         observer_design_delay_compensation=False)
            warnings.append("包含固定 Luenberger 预测状态与上一拍后验速度反馈；观测器名义模型不补偿执行时延，时延只在真实对象通道中增广。")
        elif c.model != 'first':
            warnings.append("状态反馈使用理想速度状态；当前配置未启用速度估计器。")
        realization = _closed_realization(c, ctrl.k, observer)
        closed = _closed_poles(realization, stats)
        if realization is None:
            warnings.append(f"时延增广状态超过 {MAX_POLE_STATES}，未计算实际闭环极点，不能判断稳定。")
        f, coverage = _grid(c, [complex(*p) for p in closed])
        def tracking_response(frequencies):
            return _lqr_tracking_response(c, ctrl, observer, frequencies)
        tracked = tracking_response(f)
        _tracking_bandwidth(stats, f, tracked, tracking_response)
        stats['dc_tracking_gain'] = float(abs(tracked[0]))
        _check(cancel_event)
        stats["pole_basis"] = ('actual_luenberger_previous_posterior_velocity_and_delay' if observer is not None
                               else 'actual_delayed_discrete_state_feedback')
        explanation = ("u=Nr·r−Ky·y−Kv·h；Luenberger 的 z⁺=(Ao−LC)z+Bo·u+L·y，"
                       "h⁺=Ev[(I−LC)z+L·y]，h 是上一拍后验速度。极点来自对象、观测器、h 与执行时延的完整增广矩阵。"
                       if observer is not None else
                       "u = N·r − K·x，极点由实际采样对象、执行时延增广与 −K 共同构成。")
        if c.measurement_tf:
            explanation += " y 反馈及观测器测量输入先经过 H(z)；增广矩阵另含上一拍测量滤波状态，理想速度反馈仍未滤波。"
        return FrequencyResult(f.tolist(), [], [], [], _db(tracked).tolist(),
                               _pairs(np.linalg.eigvals(ctrl.a)), closed, [], stats, warnings,
                               explanation+" 此结论限于无饱和名义线性实现，未把状态反馈冒充单一输出 PID 回路。",
                               "lqr_state_feedback")
    stats.update(reference_weights={'b': c.b, 'c': c.c},
                 integral_separation_threshold=c.integral_separation,
                 linearization_basis='unsaturated_integrator_active')
    if c.integral_separation > 0:
        warnings.append("积分分离采用 |r−y|<ε 时积分开启的局部线性化；阈值外积分冻结时不适用，不能据此保证非线性全局稳定。")
    poles = _closed_poles(_closed_realization(c), stats)
    inner_realization, inner_poles = None, []
    if c.cascade:
        inner_realization = _closed_realization(replace(c, kp=0, ki=0, kd=0))
        if inner_realization is not None:
            inner_poles = list(np.linalg.eigvals(inner_realization[0]))
    f, coverage = _grid(c, [complex(*p) for p in poles]+inner_poles)
    loop, sensitivity, tracked, inner = _loop_values(c, f)
    _check(cancel_event)
    order = (1 if c.model == "position" else 2 if c.model == "double" else 0)
    order += 1 if c.ki else (-1 if c.kp == 0 and c.kd else 0)
    if not c.cascade:
        integer_delay = math.floor(c.delay/c.dt+1e-9)*c.dt
        phase = (_unwrap(loop*np.exp(2j*np.pi*f*integer_delay), -90*order)
                 -360*f*integer_delay)
    else:
        phase = _unwrap(loop, -90*order) if coverage else np.rad2deg(np.angle(loop))
    if coverage:
        margins = _margins(lambda frequencies: _loop_values(c, frequencies)[0], f,
                           -90*order, cancel_event, c.delay)
        stats.update(margins)
    else:
        stats.update(phase_margin_status="coverage_limited", gain_margin_status="coverage_limited")
    stats.update(crossing_search_complete=coverage and not stats.get('refinement_limited', False), frequency_points=len(f),
                 frequency_min_hz=float(f[0]), frequency_max_hz=float(f[-1]),
                 margin_scope="numeric_search_through_nyquist", dc_tracking_gain=float(abs(tracked[0])))
    stats['phase_representation'] = 'principal_wrapped' if c.cascade and not coverage else 'unwrapped'
    if not coverage:
        warnings.append("执行时延太长，频率网格达到上限；可能遗漏交越，当前裕度仅是已检出结果，不能用于通过判定。")
        if c.cascade:
            warnings.append("当前串级相位只显示 −180°～180°主值，网格不足以可靠展开全部相位绕转。")
    if stats.get('refinement_limited'):
        warnings.append("局部交越细化达到 64 个候选上限，交越搜索不完整；当前裕度不能作为通过依据。")
    if stats.get('gain_touches_within_tolerance') or stats.get('phase_touches_within_tolerance'):
        warnings.append("存在按数值容差识别的相切交越；频率与裕度属于数值估计，导出结果保留残差和容差。")
    if stats['phase_margin_status'] == 'continuum':
        warnings.append("回路幅值在数值容差内整段为 0 dB，存在连续交越，单一相位裕度不适用。")
    if stats["pole_status"] == "state_limit":
        warnings.append(f"时延增广状态超过 {MAX_POLE_STATES}，未计算闭环极点，稳定性待确认。")
    elif stats["closed_loop_stable"] is None:
        warnings.append("最大极点模接近单位圆（数值容差 1e−9），严格稳定性待确认。")
    open_poles, zeros = _pole_zero_lists(c, cancel_event)
    finite = np.isfinite(loop) & np.isfinite(sensitivity) & np.isfinite(tracked)
    if not np.all(finite):
        warnings.append("频段内存在奇异点；相应曲线显示已限幅，稳定性以极点检查为准。")
    # Ms and bandwidth have their usual stable-loop interpretation only.
    if stats["closed_loop_stable"] is True:
        peak, peak_frequency = _sensitivity_peak(f, sensitivity,
                                                lambda frequencies: _loop_values(c, frequencies)[1], cancel_event)
        stats.update(ms=peak, ms_frequency_hz=peak_frequency)
        _tracking_bandwidth(stats, f, tracked, lambda frequencies: _loop_values(c, frequencies)[2])
    else:
        warnings.append("闭环尚未确认严格稳定，不给出有稳定意义的 Ms 或 −3 dB 带宽。")
    if c.cascade:
        if coverage:
            inner_margin = _margins(lambda frequencies: _loop_values(c, frequencies)[3], f,
                                    -90*(1 if c.inner_ki else 0), cancel_event, c.delay)
        else:
            inner_margin = _basic_stats(c)
            inner_margin.update(phase_margin_status='coverage_limited', gain_margin_status='coverage_limited')
        # Exactly ONE structural position-integrator state is outside the speed
        # feedback loop. Other poles close to 1 can be real slow integral modes.
        velocity_poles = list(inner_poles)
        if velocity_poles:
            velocity_poles.pop(min(range(len(velocity_poles)), key=lambda i: abs(velocity_poles[i]-1)))
        if velocity_poles:
            inner_rho = float(max(abs(np.asarray(velocity_poles))))
            inner_margin['spectral_radius'] = inner_rho
            inner_margin['closed_loop_stable'] = bool(inner_rho < 1-1e-9) if abs(inner_rho-1) > 1e-9 else None
        else:
            inner_margin.update(spectral_radius=None, closed_loop_stable=None)
        stats["inner_loop"] = inner_margin
        if inner_margin.get('refinement_limited'):
            stats['crossing_search_complete'] = False
            warnings.append("速度内环局部交越细化达到上限，内环裕度覆盖不完整。")
        stats["loop_label"] = "位置外环返回比（速度内环已闭合）"
        warnings.append("串级速度反馈为模型理想速度；外环裕度需同时查看速度内环和完整闭环极点。")
        explanation = ("速度内环 Li=Ci·Pv，位置外环 Lo=Cy·Ci·Py/(1+Li)；"
                       "参考到位置 T=Cr·Ci·Py/(1+Li+Cy·Ci·Py)，外环 Cr=b·Kp+I+c·D，Cy=Kp+I+D。内环保持 1-DOF PI。")
    else:
        stats["loop_label"] = "测量反馈返回比 Cy·P"
        explanation = ("q=z⁻¹；I=Ki·Ts/(1−q)，Dy=Kd/(Tf+Ts)·(1−q)/(1−αq)，α=Tf/(Tf+Ts)。"
                       "Cy=Kp+I+Dy，Cr=b·Kp+I+c·Dy；L=Cy·P，S=1/(1+L)，T=Cr·P/(1+L)。")
    if c.measurement_tf:
        alpha = c.measurement_tf/(c.measurement_tf+c.dt)
        stats["measurement_filter_alpha"] = alpha
        if stats.get("gain_crossover_hz") is not None:
            stats["measurement_phase_at_crossover_deg"] = float(np.rad2deg(np.angle(
                _measurement_response(c, [stats["gain_crossover_hz"]])[0])))
        stats["loop_label"] = ("位置外环返回比 Cy·H·Ci·Py/(1+Li)" if c.cascade else "测量反馈返回比 Cy·P·H")
        explanation += (" 完整测量低通 H(z)=(1−a)/(1−a·z⁻¹)，a=Tm/(Tm+Ts)。"
                        "上述返回比分母中的外环反馈项须乘 H，参考分子不乘 H；内部极点已包含该状态。")
    explanation += (" P 由精确 ZOH 及小数采样时延分段构成。频率单位 Hz，分析至 Nyquist 边界（包含 z=−1 交越）；"
                    "检查所有已检出的交越，增益裕度选离 0 dB 最近者，相位裕度选最小有符号值；"
                    "无交越并不表示已证明无限安全。−360·f·时延是连续纯时延的相位参照，小数采样/串级的实际影响已含在曲线内。")
    _check(cancel_event)
    return FrequencyResult(f.tolist(), np.nan_to_num(_db(loop), nan=0).tolist(),
                           np.nan_to_num(phase, nan=0).tolist(),
                           np.nan_to_num(_db(sensitivity), nan=0).tolist(),
                           np.nan_to_num(_db(tracked), nan=0).tolist(),
                           open_poles, poles, zeros, stats, warnings, explanation, "cascade" if c.cascade else "pid")
