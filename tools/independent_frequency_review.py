"""Independent reviewer: actual-controller state map and near-boundary peak check."""
import json
import math
from dataclasses import replace
from pathlib import Path
import sys

import numpy as np
from scipy.linalg import expm
from scipy.optimize import brentq, minimize_scalar

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from controllab.core.control_core import Config, PID, advance
from controllab.core.advanced_control import LQRController
from controllab.core.frequency_analysis import analyze_frequency, sampled_loop_response


def actual_map(c):
    """Construct a linear map by exercising actual PID.step and advance, not backend matrices."""
    n = 1 if c.model == "first" else 2
    labels = ["y"] if n == 1 else ["y", "v"]
    outer = [] if c.controller == "lqr" else (["i"] if c.ki else [])+(["d", "previous"] if c.kd else [])
    inner = ["inner_i"] if c.cascade and c.inner_ki else []
    lag = int(math.ceil(c.delay/c.dt-1e-10))
    labels += outer+inner+["u-"+str(j+1) for j in range(lag)]
    ctrl = LQRController(c) if c.controller == "lqr" else None
    def step(x, reference):
        values = dict(zip(labels, x))
        y, v = values["y"], values.get("v", 0.)
        updated = {}
        if ctrl is not None:
            u = ctrl.step(reference, y, v)
        else:
            pid = PID(c.kp, c.ki, c.kd, c.dt, c.tf, 1e12, False)
            pid.integral, pid.derivative = values.get("i", 0.), values.get("d", 0.)
            pid.previous, pid.ready = values.get("previous", 0.), True
            u = pid.step(reference, y)
            updated.update(i=pid.integral, d=pid.derivative, previous=pid.previous)
            if c.cascade:
                inner_pid = PID(c.inner_kp, c.inner_ki, 0., c.dt, c.tf, 1e12, False)
                inner_pid.integral = values.get("inner_i", 0.)
                u = inner_pid.step(u, v)
                updated["inner_i"] = inner_pid.integral
        start = -c.delay
        idx = math.floor(start/c.dt+1e-9)
        boundary = (idx+1)*c.dt+c.delay
        first_dt = min(c.dt, max(0., boundary))
        for source, span in ((idx, first_dt), (idx+1, c.dt-first_dt)):
            if span > 1e-12:
                applied = u if source == 0 else values["u-"+str(-source)]
                y, v = advance(c.model, y, v, applied, span, c.gain, c.tau, c.wn, c.zeta)
        updated.update(y=y, v=v)
        for j in range(lag):
            updated["u-"+str(j+1)] = u if j == 0 else values["u-"+str(j)]
        return np.array([updated[name] for name in labels])
    size = len(labels)
    a = np.column_stack([step(np.eye(size)[:, j], 0.) for j in range(size)])
    b = step(np.zeros(size), 1.)
    return a, b


def matched_error(actual, expected):
    actual = list(z for z in actual if abs(z) > 1e-8)
    expected = list(z for z in expected if abs(z) > 1e-8)
    if len(actual) != len(expected):
        return None
    largest = 0.
    for z in expected:
        i = min(range(len(actual)), key=lambda j: abs(actual[j]-z))
        largest = max(largest, abs(actual.pop(i)-z))
    return float(largest)


def run():
    cases = [Config(model=model, kp=1.7, ki=2.1, kd=.09, delay=delay, limit=10000)
             for model in ("first", "second", "position", "double") for delay in (0., .023)]
    cases += [Config(model="position", cascade=True, kp=2.3, ki=.4, kd=.11, inner_kp=1.7, inner_ki=5., delay=.023, limit=10000),
              Config(kp=1.6, ki=0, kd=0, limit=10000), Config(kp=1.6, ki=0, kd=.1, limit=10000),
              Config(controller="lqr", model="position", delay=.023, limit=10000)]
    checks = []
    for c in cases:
        a, b = actual_map(c)
        result = analyze_frequency(c)
        eig = np.linalg.eigvals(a)
        backend = [complex(*z) for z in result.closed_loop_poles]
        err = matched_error(backend, eig)
        frequency_errors = []
        if c.controller == "pid":
            for f in (.31, 1.71, 9.3):
                z = np.exp(2j*np.pi*f*c.dt)
                actual_y = np.linalg.solve(z*np.eye(len(a))-a, b)[0]
                expected_y = sampled_loop_response(c, [f])[2][0]
                frequency_errors.append(float(abs(actual_y-expected_y)))
        checks.append(dict(model=c.model, controller=c.controller, cascade=c.cascade, delay=c.delay,
                           ki=c.ki, kd=c.kd, pole_error=err,
                           reference_transfer_error=max(frequency_errors) if frequency_errors else None))
    # Independent second-order P: locate the exact discrete stability boundary,
    # then compare the reported Ms with a local extremum around its own closed pole.
    ac = np.array([[0., 1.], [-25., -3.5]])
    bc = np.array([[0.], [25.]])
    whole = expm(np.block([[ac, bc], [np.zeros((1, 3))]])*.01)
    ad, bd = whole[:2, :2], whole[:2, 2]
    def rho(kp):
        return max(abs(np.linalg.eigvals(ad-bd[:, None]*np.array([[kp, 0.]]))))
    low, high = 0., 1000.
    for _ in range(70):
        mid = (low+high)/2
        if rho(mid) < 1:
            low = mid
        else:
            high = mid
    peak_checks = []
    for relative in (.001, .00001, .0000001):
        kp = low*(1-relative)
        c = Config(model="second", kp=kp, ki=0, kd=0, dt=.01)
        result = analyze_frequency(c)
        closed = np.linalg.eigvals(ad-bd[:, None]*np.array([[kp, 0.]]))
        pole = max(closed, key=lambda z: z.imag)
        fp = math.atan2(pole.imag, pole.real)/(.02*math.pi)
        def sensitivity(f):
            z = np.exp(2j*np.pi*f*.01)
            plant = np.linalg.solve(z*np.eye(2)-ad, bd)[0]
            return 1/(1+kp*plant)
        width = -math.log(abs(pole))/(.02*math.pi)
        opt = minimize_scalar(lambda delta: -float(abs(sensitivity(fp+width*delta))), bounds=(-10., 10.), method="bounded", options={"xatol": 1e-12})
        peak_frequency = fp+width*opt.x
        true_ms = float(abs(sensitivity(peak_frequency)))
        peak_checks.append(dict(kp=kp, relative_distance_to_boundary=relative, pole_radius=float(abs(pole)),
                                peak_hz=float(peak_frequency), reported_ms=result.stats["ms"], refined_ms=true_ms,
                                understatement_factor=true_ms/result.stats["ms"], stable=result.stats["closed_loop_stable"]))
    close_cfg = Config(model="second", kp=1., ki=20., kd=.034562410612986434, tf=.02, wn=5., zeta=.35, dt=.01)
    center = 5.990050193264388
    imag_loop = lambda f: sampled_loop_response(close_cfg, [f])[0][0].imag
    exact_crossings = [brentq(imag_loop, center*(1-.001), center, xtol=1e-13),
                       brentq(imag_loop, center, center*(1+.001), xtol=1e-13)]
    close_result = analyze_frequency(close_cfg)
    detected_crossings = [row["frequency_hz"] for row in close_result.stats["phase_crossings"]]
    nearby = {"kd": close_cfg.kd, "independent_phase_crossings_hz": exact_crossings,
              "detected_phase_crossings_hz": detected_crossings,
              "both_detected": all(any(abs(f-g) < 1e-6 for g in detected_crossings) for f in exact_crossings)}
    inner_boundaries = []
    for ki in (1e-8, 1e-12):
        result = analyze_frequency(Config(model="position", cascade=True, kp=3., ki=0., inner_kp=2., inner_ki=ki))
        inner_boundaries.append({"inner_ki": ki, "whole_loop_stable": result.stats["closed_loop_stable"],
                                 "inner_loop_stable": result.stats["inner_loop"]["closed_loop_stable"],
                                 "whole_spectral_radius": result.stats["spectral_radius"]})
    output = {"actual_core_parity": checks, "closed_resonance_peaks": peak_checks,
              "nearby_phase_crossings": nearby, "near_unit_inner_integral_boundaries": inner_boundaries,
              "all_core_parity_pass": all(row["pole_error"] is not None and row["pole_error"] < 1e-8 and
                  (row["reference_transfer_error"] is None or row["reference_transfer_error"] < 1e-8) for row in checks)}
    (Path(__file__).resolve().parents[1]/"verification"/"independent_frequency_review.json").write_text(json.dumps(output, indent=2, allow_nan=False), encoding="utf-8")
    print(json.dumps(output, indent=2, allow_nan=False))


if __name__ == "__main__":
    run()
