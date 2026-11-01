"""No COM access: transaction evidence, rejection and cancellation checks."""
from dataclasses import asdict
import struct
import threading
import unittest
from unittest.mock import patch
from controllab.core.control_core import Config
from controllab.io.parameter_transfer import (TransferClient, TransferError, TransferCancelled,
    decode_frame, encode_frame, parameter_values, parse_values, preview_frames, values_payload)


class FakePort:
    def __init__(self, fault=None, cancel=None):
        self.fault, self.cancel = fault, cancel
        self.pending = bytearray()
        self.requests = []
        self.current, self.revision = Config(), 5
        self.opened = self.closed = False

    def open(self):
        self.opened = True

    def close(self):
        self.closed = True

    def write(self, data):
        tx, verb, payload = decode_frame(data)
        self.requests.append(verb)
        if verb == "CAPS":
            answer, body = "CAPS", "OTHER" if self.fault == "caps" else "PID1"
        elif verb == "SET":
            self.revision, values = parse_values(payload)
            self.current = Config.from_dict(dict(asdict(self.current), **values))
            answer, body = "ACK", f"revision={self.revision+(1 if self.fault == 'ack' else 0)}"
            if self.cancel:
                self.cancel.set()
        else:
            values = parameter_values(self.current)
            pieces = [f"revision={self.revision}"]
            for key, value in values.items():
                value = struct.unpack("f", struct.pack("f", value))[0]
                if self.fault == "values" and "SET" in self.requests and key == "kp":
                    value += 1
                pieces.append(f"{key}={value:.17g}")
            answer, body = "VALUES", ";".join(pieces)
        reply = encode_frame(tx, answer, body)
        if self.fault == "crc":
            reply = reply[:-5]+b"0000\n"
        if self.fault != "timeout":
            self.pending.extend(reply)
        return len(data)-1 if self.fault == "short" else len(data)

    def read(self, size):
        result = bytes(self.pending[:size])
        del self.pending[:size]
        return result


class ParameterTransferTests(unittest.TestCase):
    def client(self, port):
        return TransferClient(port_factory=lambda *a, **k: port, timeout=.1)

    def test_all_four_exchanges_and_float32_readback_are_required(self):
        port = FakePort()
        c = Config(kp=2.3, measurement_tf=.04, measurement_quantum=.001)
        result = self.client(port).deploy("TEST", 115200, c)
        self.assertEqual(port.requests, ["CAPS", "GET", "SET", "GET"])
        self.assertEqual(result.previous_revision, 5)
        self.assertEqual(result.revision, port.revision)
        self.assertEqual(asdict(result.config), asdict(c))
        self.assertIsNot(result.config, c)
        self.assertAlmostEqual(result.readback["measurement_tf"], .04, places=7)
        self.assertTrue(port.closed)

    def test_protocol_and_device_faults_never_confirm_success(self):
        for fault in ("caps", "crc", "ack", "values", "short", "timeout"):
            with self.subTest(fault=fault):
                port = FakePort(fault)
                with self.assertRaises(TransferError):
                    self.client(port).deploy("TEST", 115200, Config())
                self.assertTrue(port.closed)
                if fault in ("caps", "crc", "short", "timeout"):
                    self.assertNotIn("SET", port.requests)

    def test_cancel_after_set_does_not_claim_that_application_was_undone(self):
        cancelled = threading.Event()
        port = FakePort(cancel=cancelled)
        with self.assertRaises(TransferCancelled):
            self.client(port).deploy("TEST", 115200, Config(kp=3), cancelled)
        self.assertEqual(port.current.kp, 3)
        self.assertTrue(port.closed)
        self.assertEqual(port.requests[-1], "SET")

    def test_unsupported_controller_and_invalid_values_do_not_open(self):
        for c in (Config(controller="lqr"), Config(model="position", cascade=True)):
            port = FakePort()
            with self.assertRaises(TransferError):
                self.client(port).deploy("TEST", 115200, c)
            self.assertFalse(port.opened)
        with self.assertRaises(TransferError):
            parameter_values(Config(kp=1e-100))

    def test_payload_requires_unique_complete_fields_and_uint32_version(self):
        payload = values_payload(Config(), 12)
        self.assertEqual(parse_values(payload)[0], 12)
        for bad in (payload+";kp=2", payload.replace("kp=1.6", "kp=nan"), payload.replace("kp=1.6", "kp=1_6"), payload.replace("revision=12", "revision=4294967296"), "kp=1"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_values(bad)

    def test_offline_preview_never_imports_serial_or_opens_port(self):
        with patch("serial.serial_for_url", side_effect=AssertionError("No hardware")):
            frames = preview_frames(Config())
        self.assertEqual([decode_frame(frame.encode())[1] for frame in frames], ["CAPS", "GET", "SET", "GET"])


if __name__ == "__main__":
    unittest.main()
