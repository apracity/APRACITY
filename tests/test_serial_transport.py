"""Protocol boundary and background acquisition tests; no physical COM opens."""
import ctypes
import math
from pathlib import Path
import queue
import shutil
import subprocess
import tempfile
import threading
import time
import unittest

from controllab.io.serial_transport import (Frame, ProtocolParser, SerialReceiver,
                              crc16_ccitt_false, encode_frame)


def packet(payload):
    data = payload.encode("ascii")
    return data + f"*{crc16_ccitt_false(data):04X}\n".encode("ascii")


def until(predicate, seconds=3):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return bool(predicate())


class FakeSerial:
    def __init__(self, *, fail_open=False):
        self.is_open = False
        self.dtr = True
        self.rts = True
        self.fail_open = fail_open
        self.messages = queue.Queue()
        self.open_lines = None
        self.close_event = threading.Event()

    def open(self):
        if self.fail_open:
            raise OSError("test open failure")
        self.open_lines = (self.dtr, self.rts)
        self.is_open = True

    def read(self, size=1):
        try:
            message = self.messages.get(timeout=0.02)
        except queue.Empty:
            return b""
        if isinstance(message, Exception):
            raise message
        return message

    def close(self):
        self.is_open = False
        self.close_event.set()


class ParserTests(unittest.TestCase):
    def test_known_crc_reference_vector(self):
        # Published CRC-16/CCITT-FALSE check value, independent of our encoder.
        self.assertEqual(crc16_ccitt_false(b"123456789"), 0x29B1)

    def test_fragmented_multiple_crlf_and_numeric_roundtrip(self):
        parser = ProtocolParser()
        original = encode_frame(1, 0, 0.125, -1.23456789012345, 1e-13)
        data = original[:-1] + b"\r\n" + encode_frame(2, 10, 1, 2, 3)
        frames = []
        for byte in data:
            frames.extend(parser.feed(bytes([byte])))
        self.assertEqual(len(frames), 2)
        self.assertEqual(frames[0], Frame(1, 0, 0.125, -1.23456789012345, 1e-13))
        self.assertEqual(frames[1].t_seconds, 0.01)
        self.assertEqual(parser.stats["accepted"], 2)

    def test_corruption_cannot_poison_following_frame(self):
        parser = ProtocolParser()
        bad = bytearray(encode_frame(1, 0, 1, 2, 3))
        bad[4] = ord("9")
        frames = parser.feed(bytes(bad) + encode_frame(2, 10, 1, 2, 3))
        self.assertEqual([f.seq for f in frames], [2])
        self.assertEqual(parser.stats["crc_errors"], 1)
        self.assertEqual(parser.stats["sequence_gaps"], 0)  # No observed predecessor.

    def test_strict_fields_reject_nonfinite_and_invalid_integer(self):
        bad_payloads = ["CL1,-1,0,1,2,3", "CL1,1,4294967296,1,2,3",
                        "CL1,1,1,NaN,2,3", "CL1,1,1,1e999,2,3",
                        "CL1,1,1,,2,3", "CL1,1,1,1_000,2,3",
                        "CL1,1,1,1,2,3,4", "CL1,1,1, 1,2,3"]
        parser = ProtocolParser()
        for payload in bad_payloads:
            self.assertEqual(parser.feed(packet(payload)), [])
        self.assertEqual(parser.stats["malformed"], len(bad_payloads))
        for values in [(True, 1, 1, 2, 3), (-1, 0, 1, 2, 3), (1, 0, math.nan, 2, 3)]:
            with self.assertRaises(ValueError):
                encode_frame(*values)

    def test_sequence_gap_duplicate_reordering_and_recovery(self):
        parser = ProtocolParser()
        frames = parser.feed(b"".join(encode_frame(seq, t, 0, 0, 0) for seq, t in
                                      [(10, 100), (13, 130), (13, 130), (11, 110), (14, 140)]))
        self.assertEqual([f.seq for f in frames], [10, 13, 14])
        self.assertEqual(parser.stats["sequence_gaps"], 2)
        self.assertEqual(parser.stats["duplicates"], 1)
        self.assertEqual(parser.stats["out_of_order"], 1)

    def test_timestamp_backwards_or_device_reset_is_reported(self):
        parser = ProtocolParser()
        frames = parser.feed(encode_frame(50, 1000, 0, 0, 0) + encode_frame(51, 0, 0, 0, 0))
        self.assertEqual(len(frames), 1)
        self.assertIn("重新开始采集", parser.last_error)
        self.assertEqual(parser.stats["out_of_order"], 1)
        self.assertEqual(parser.feed(encode_frame(0, 0, 0, 0, 0)), [])
        self.assertEqual(parser.stats["out_of_order"], 2)
        self.assertEqual(ProtocolParser().feed(encode_frame(0, 0, 0, 0, 0))[0].t_ms, 0)

    def test_uint32_sequence_and_timestamp_rollover(self):
        parser = ProtocolParser()
        frames = parser.feed(encode_frame(0xFFFFFFFF, 0xFFFFFFF8, 0, 0, 0) +
                             encode_frame(0, 5, 0, 0, 0) + encode_frame(1, 5, 0, 0, 0))
        self.assertEqual([f.t_ms for f in frames], [0xFFFFFFF8, 0x100000005, 0x100000005])
        self.assertEqual(parser.stats["sequence_gaps"], 0)

    def test_overlong_line_discarded_until_delimiter(self):
        parser = ProtocolParser(max_line=64)
        self.assertEqual(parser.feed(b"a" * 100), [])
        self.assertEqual(parser.feed(encode_frame(1, 1, 1, 1, 1)), [])
        frames = parser.feed(encode_frame(2, 2, 2, 2, 2))
        self.assertEqual([f.seq for f in frames], [2])
        self.assertEqual(parser.stats["buffer_overflow"], 1)

    def test_invalid_ascii_and_malformed_crc(self):
        parser = ProtocolParser()
        self.assertEqual(parser.feed(b"\xff\nCL1,1,1,0,0,0*ZZZZ\n\n"), [])
        self.assertEqual(parser.stats["malformed"], 2)

    def test_csv_requires_header_and_exact_column_order(self):
        parser = ProtocolParser("csv")
        self.assertEqual(parser.feed(b"0,1,2,3\n"), [])
        frames = parser.feed(b"t_ms,u,y,r\r\n0,1,2,3\n10,4,5,6\n")
        self.assertEqual(frames, [Frame(0, 0, 1, 2, 3, seq_from_device=False, crc_verified=False),
                                  Frame(1, 10, 4, 5, 6, seq_from_device=False, crc_verified=False)])
        self.assertEqual(parser.feed(b"20,1,2\n20,NaN,2,3\n"), [])
        self.assertEqual(parser.stats["malformed"], 3)
        self.assertEqual(parser.stats["sequence_gaps"], 0)  # Synthesized seq cannot measure device loss.

    def test_csv_with_device_sequence_counts_missing_values(self):
        parser = ProtocolParser("csv")
        frames = parser.feed(b"seq,t_ms,u,y,r\n10,0,1,2,3\n13,30,1,2,3\n")
        self.assertEqual([f.seq for f in frames], [10, 13])
        self.assertEqual(parser.stats["sequence_gaps"], 2)
        self.assertEqual(parser.feed(b"seq,t_ms,u,y,r\n"), [])
        self.assertIn("重新开始采集", parser.last_error)


class ReceiverTests(unittest.TestCase):
    def make_receiver(self, **kwargs):
        fake = FakeSerial()
        calls = []
        def factory(port, **options):
            calls.append((port, options))
            return fake
        receiver = SerialReceiver("TEST_ONLY", serial_factory=factory, **kwargs)
        self.addCleanup(receiver.stop)
        return receiver, fake, calls

    def test_background_fragmented_receive_no_tx_and_inactive_lines(self):
        receiver, fake, calls = self.make_receiver()
        receiver.start()
        self.assertTrue(until(lambda: receiver.status == "connected"))
        data = encode_frame(1, 0, 1, 2, 3)
        fake.messages.put(data[:8])
        fake.messages.put(data[8:])
        self.assertTrue(until(lambda: receiver.stats["accepted"] == 1))
        self.assertEqual(receiver.drain(), [Frame(1, 0, 1, 2, 3)])
        self.assertEqual(fake.open_lines, (False, False))
        self.assertEqual(calls[0][1]["timeout"], 0.1)
        self.assertTrue(calls[0][1]["do_not_open"])
        receiver.stop()
        self.assertTrue(fake.close_event.wait(1))
        self.assertEqual(receiver.status, "stopped")

    def test_bounded_queue_keeps_recent_data_and_counts_loss(self):
        receiver, fake, _ = self.make_receiver(queue_limit=3)
        receiver.start()
        fake.messages.put(b"".join(encode_frame(i, i * 10, 0, i, 0) for i in range(10)))
        self.assertTrue(until(lambda: receiver.stats["accepted"] == 10))
        self.assertEqual(receiver.stats["queue_dropped"], 7)
        self.assertEqual([f.seq for f in receiver.drain(2)], [7, 8])
        self.assertEqual([f.seq for f in receiver.drain()], [9])
        self.assertEqual(receiver.stats["sequence_gaps"], 0)

    def test_open_failure_and_later_disconnect_reported(self):
        fake = FakeSerial(fail_open=True)
        receiver = SerialReceiver("TEST_ONLY", serial_factory=lambda *a, **k: fake)
        receiver.start()
        self.assertTrue(until(lambda: receiver.status == "error"))
        self.assertIn("open failure", receiver.error)
        self.assertTrue(fake.close_event.wait(1))
        receiver, fake, _ = self.make_receiver()
        receiver.start()
        self.assertTrue(until(lambda: receiver.status == "connected"))
        fake.messages.put(OSError("test unplug"))
        self.assertTrue(until(lambda: receiver.status == "disconnected"))
        self.assertIn("unplug", receiver.error)

    def test_stop_and_start_do_not_block_on_slow_native_open(self):
        release = threading.Event()
        fake = FakeSerial()
        def slow_factory(*args, **kwargs):
            release.wait(2)
            return fake
        receiver = SerialReceiver("TEST_ONLY", serial_factory=slow_factory)
        before = time.monotonic()
        receiver.start()
        self.assertLess(time.monotonic() - before, 0.2)
        before = time.monotonic()
        receiver.stop()
        self.assertLess(time.monotonic() - before, 0.2)
        release.set()
        self.assertTrue(fake.close_event.wait(1))
        self.assertIsNone(fake.open_lines)  # Stop during connect never opens it later.

    def test_actual_pyserial_loopback_only(self):
        # loop:// is entirely in-memory, never a physical serial port.
        import serial
        holder = []
        def factory(*args, **kwargs):
            stream = serial.serial_for_url(*args, **kwargs)
            holder.append(stream)
            return stream
        receiver = SerialReceiver("loop://", serial_factory=factory)
        self.addCleanup(receiver.stop)
        receiver.start()
        self.assertTrue(until(lambda: receiver.status == "connected"))
        # Only the test writes an artificial frame; the receiver never transmits.
        holder[0].write(encode_frame(7, 120, -3, 0.75, 1))
        self.assertTrue(until(lambda: receiver.stats["accepted"] == 1))
        self.assertEqual(receiver.drain(), [Frame(7, 120, -3, 0.75, 1)])
        receiver.stop()
        self.assertTrue(until(lambda: not holder[0].is_open))


class CTransmitterTests(unittest.TestCase):
    def test_compiled_c_matches_protocol_and_reference_crc(self):
        candidate = Path("D:/tools/JetBrains/CLion 2025.3.2/bin/mingw/bin/gcc.exe")
        compiler = str(candidate) if candidate.exists() else shutil.which("gcc")
        if compiler is None:
            self.skipTest("gcc unavailable")
        source = Path(__file__).resolve().parents[1] / "resources/telemetry/clab_telemetry.c"
        with tempfile.TemporaryDirectory() as directory:
            library = Path(directory) / "clab_telemetry.dll"
            built = subprocess.run([compiler, "-B", str(Path(compiler).parent) + "/",
                                    "-std=c99", "-Wall", "-Wextra", "-Werror", "-shared",
                                    str(source), "-o", str(library)], capture_output=True, text=True)
            self.assertEqual(built.returncode, 0, built.stderr)
            native = ctypes.CDLL(str(library))
            native.clab_crc16_ccitt_false.argtypes = [ctypes.c_char_p, ctypes.c_size_t]
            native.clab_crc16_ccitt_false.restype = ctypes.c_uint16
            self.assertEqual(native.clab_crc16_ccitt_false(b"123456789", 9), 0x29B1)
            native.clab_format_frame.argtypes = [ctypes.c_char_p, ctypes.c_size_t,
                ctypes.c_uint32, ctypes.c_uint32, ctypes.c_double, ctypes.c_double, ctypes.c_double]
            native.clab_format_frame.restype = ctypes.c_size_t
            for seq, t_ms, u, y, r in [(0, 0, 0, 0, 1), (42, 1234, 1.25, -0.75, 2),
                                     (0xFFFFFFFF, 0xFFFFFFFF, 1e-15, -1e20, 3.141592653589793)]:
                buffer = ctypes.create_string_buffer(192)
                length = native.clab_format_frame(buffer, len(buffer), seq, t_ms, u, y, r)
                self.assertGreater(length, 0)
                frames = ProtocolParser().feed(buffer.raw[:length])
                self.assertEqual(frames, [Frame(seq, t_ms, u, y, r)])
            self.assertEqual(native.clab_format_frame(buffer, 8, 0, 0, 1, 2, 3), 0)
            self.assertEqual(native.clab_format_frame(buffer, 192, 0, 0, math.inf, 2, 3), 0)
            # Explicit unload permits removing the temporary DLL on Windows.
            import _ctypes
            _ctypes.FreeLibrary(native._handle)


if __name__ == "__main__":
    unittest.main(verbosity=2)
