"""Reproduce CPU, parser and allocation checks. No serial ports are opened."""
from pathlib import Path
import gc
import json
import statistics
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import tracemalloc


def measure():
    sys.path.insert(0, str(Path.cwd()))
    import numpy as np
    from controllab.core.control_core import Config, simulate
    from controllab.core.data_analysis import process_signal
    from controllab.io.serial_transport import ProtocolParser, encode_frame
    cfg = Config(duration=6, dt=.001)
    x = np.arange(100000)*.001
    y = np.sin(2*np.pi*20*x)
    frames = b"".join(encode_frame(i, i, 1., .5, 2.) for i in range(5000))

    def parse():
        reader = ProtocolParser()
        for i in range(0, len(frames), 512):
            reader.feed(frames[i:i+512])
        assert reader.stats["accepted"] == 5000

    timings = {}
    for key, task in (("pid_6001", lambda: simulate(cfg)), ("cl1_5000", parse),
                      ("lowpass_fft_100000", lambda: process_signal(x, y, "lowpass", {"cutoff": 15.}))):
        task()
        samples = []
        for _ in range(5):
            start = time.process_time_ns()
            task()
            samples.append(round((time.process_time_ns()-start)/1e6, 3))
        timings[key] = samples
    tracemalloc.start()
    for _ in range(5):
        simulate(Config())
    gc.collect()
    initial = tracemalloc.get_traced_memory()[0]
    for _ in range(50):
        simulate(Config())
    gc.collect()
    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    print(json.dumps(dict(cpu_ms=timings, median_ms={k:statistics.median(v) for k,v in timings.items()},
                          retained_bytes=current-initial, peak_bytes=peak)))


if __name__ == "__main__":
    if "--child" in sys.argv:
        measure()
    else:
        root = Path(__file__).resolve().parents[2]
        out = root / "verification"
        out.mkdir(exist_ok=True)
        metrics = {}
        with TemporaryDirectory(dir=out) as temp:
            for key, folder in (("b3b3f06", Path(temp)), ("working", root)):
                if key != "working":
                    paths = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", key, "controllab"],
                                                    cwd=root).decode().splitlines()
                    # Use a git archive in the temporary directory, never switch branches.
                    import zipfile
                    import io
                    archive = subprocess.check_output(["git", "archive", "--format=zip", key, "controllab"], cwd=root)
                    with zipfile.ZipFile(io.BytesIO(archive)) as src:
                        for path in paths:
                            if path.endswith(".py"):
                                src.extract(path, folder)
                metrics[key] = json.loads(subprocess.check_output(
                    [sys.executable, "-B", str(Path(__file__).resolve()), "--child"], cwd=folder))
        text = json.dumps(metrics, indent=2)
        (out/"refactor-cpu.json").write_text(text, encoding="utf-8")
        print(text)
