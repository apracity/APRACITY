"""Run from the repository root to check the documented motor experiment."""
from pathlib import Path
import sys
from time import perf_counter
import json

import numpy as np
from scipy.linalg import expm

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from controllab.diagram.engine import Engine
from controllab.diagram.examples import example


def reference_speed():
    # State vector [current, speed, integral contribution, filtered error, 1].
    # The 1 rad/s step at t=.2 stays in the linear region.
    # v = (1.8 + .005/.02) * (1-speed) + integral - .25 * filtered_error
    a = np.array([
        [-20, -51, 20, -5, 41],
        [25, -5, 0, 0, 0],
        [0, -10, 0, 0, 10],
        [0, -50, 0, -50, 50],
        [0, 0, 0, 0, 0],
    ], dtype=float)
    advance = expm(.005 * a)
    state = np.array([0., 0., 0., 0., 1.])
    speeds = [0.] * 40
    for _ in range(761):
        speeds.append(state[1])
        voltage = 2.05*(1-state[1]) + state[2] - .25*state[3]
        assert abs(voltage) < 12
        state = advance @ state
    return speeds


if __name__ == "__main__":
    results = []
    for index in range(8):
        graph = example(index % 7)
        if index == 7:
            graph.duration = 500.
        start = perf_counter()
        run = Engine(graph).run()
        seconds = perf_counter() - start
        row = dict(case=index % 7, samples=len(run.time), seconds=round(seconds, 5))
        if index == 1:
            expected = np.array(reference_speed())
            row["max_speed_error"] = float(max(abs(expected - run.data["motor", 1])))
            assert row["max_speed_error"] < 1.e-5, row
        results.append(row)
    print(json.dumps(results, indent=2))
