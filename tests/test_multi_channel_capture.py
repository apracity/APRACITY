"""CL2 framing and selected-axis workflow use synthetic data, no physical COM."""
import copy
import csv
import ctypes
import json
import math
from pathlib import Path
import tempfile
import shutil
import subprocess
import tkinter as tk
import unittest
from unittest.mock import patch

from controllab.io.serial_transport import Frame, ProtocolParser, crc16_ccitt_false, encode_frame, encode_imu_frame
from controllab.core.channel_calibration import IMU_CHANNELS, IMU_UNITS
from controllab.ui.debug_ui import DebugPanel
from controllab.ui.design_theme import PALETTE, apply_styles
from controllab.ui.plot_widget import Plot


class MultiChannelProtocolTests(unittest.TestCase):
    def test_fragmented_crc_roundtrip_preserves_six_axes(self):
        expected=dict(zip(IMU_CHANNELS,(.1,-.2,9.8,.01,.02,-.03)))
        packet=encode_imu_frame(10,100,*expected.values())
        parser=ProtocolParser("cl2")
        frames=[]
        for byte in packet:
            frames.extend(parser.feed(bytes([byte])))
        self.assertEqual(len(frames),1)
        self.assertEqual(frames[0].channels,expected)
        self.assertEqual(frames[0].y,-.03)
        self.assertTrue(frames[0].crc_verified)
        self.assertEqual(parser.stats["accepted"],1)

    def test_mode_is_explicit_crc_failures_and_sequence_wrap_are_checked(self):
        packet=encode_imu_frame(0xffffffff,0xfffffff8,0,0,9.8,0,0,0)
        parser=ProtocolParser("cl2")
        frames=parser.feed(packet+encode_imu_frame(0,5,0,0,9.8,1,2,3))
        self.assertEqual(frames[1].t_ms,0x100000005)
        self.assertEqual(parser.stats["sequence_gaps"],0)
        self.assertEqual(ProtocolParser().feed(packet),[])
        self.assertEqual(ProtocolParser("cl2").feed(encode_frame(1,1,0,0,0)),[])
        broken=bytearray(encode_imu_frame(1,10,0,0,9.8,0,0,0))
        broken[4]=ord("8")
        self.assertEqual(parser.feed(bytes(broken)),[])
        self.assertEqual(parser.stats["crc_errors"],1)

    def test_cl1_default_and_csv_header_compatibility(self):
        frame=ProtocolParser().feed(encode_frame(1,20,1,2,3))[0]
        self.assertEqual(frame,Frame(1,20,1,2,3))
        self.assertIsNone(frame.channels)
        frames=ProtocolParser("csv").feed(b"seq,t_ms,ax,ay,az,gx,gy,gz\n0,0,1,2,3,4,5,6\n")
        self.assertEqual(frames[0].channels,dict(zip(IMU_CHANNELS,(1,2,3,4,5,6))))
        self.assertFalse(frames[0].crc_verified)
        self.assertTrue(frames[0].seq_from_device)

    def test_nonfinite_missing_axis_and_bad_uint_are_rejected(self):
        for values in ((True,0,0,0,0,0,0,0),(-1,0,0,0,0,0,0,0),(0,0,0,0,math.inf,0,0,0)):
            with self.subTest(values=values),self.assertRaises(ValueError):
                encode_imu_frame(*values)
        payload=b"CL2,1,20,0,0,9.8,0,0"
        packet=payload+f"*{crc16_ccitt_false(payload):04X}\n".encode()
        parser=ProtocolParser("cl2")
        self.assertEqual(parser.feed(packet),[])
        self.assertEqual(parser.stats["malformed"],1)

    def test_c_six_axis_encoder_matches_python_and_rejects_small_buffer(self):
        candidate=Path("D:/tools/JetBrains/CLion 2025.3.2/bin/mingw/bin/gcc.exe")
        compiler=str(candidate) if candidate.exists() else shutil.which("gcc")
        if compiler is None:
            self.skipTest("gcc unavailable")
        source=Path(__file__).resolve().parents[1]/"resources/telemetry/clab_telemetry.c"
        with tempfile.TemporaryDirectory() as directory:
            library=Path(directory)/"six_axis.dll"
            built=subprocess.run([compiler,"-B",str(Path(compiler).parent)+"/","-std=c99","-Wall","-Wextra","-Werror","-shared",
                                  str(source),"-o",str(library)],capture_output=True,text=True)
            self.assertEqual(built.returncode,0,built.stderr)
            native=ctypes.CDLL(str(library))
            try:
                native.clab_format_imu_frame.argtypes=[ctypes.c_char_p,ctypes.c_size_t,ctypes.c_uint32,ctypes.c_uint32]+[ctypes.c_double]*6
                native.clab_format_imu_frame.restype=ctypes.c_size_t
                buffer=ctypes.create_string_buffer(256)
                for values in ((.1,-.2,9.8,.01,.02,-.03),(1e-100,-1e100,0,1.25,-.75,math.pi)):
                    length=native.clab_format_imu_frame(buffer,len(buffer),42,1234,*values)
                    self.assertGreater(length,0)
                    frame=ProtocolParser("cl2").feed(buffer.raw[:length])[0]
                    self.assertEqual(list(frame.channels.values()),list(values))
                self.assertEqual(native.clab_format_imu_frame(buffer,10,0,0,0,0,0,0,0,0),0)
                self.assertEqual(native.clab_format_imu_frame(buffer,256,0,0,math.inf,0,0,0,0,0),0)
            finally:
                import _ctypes
                _ctypes.FreeLibrary(native._handle)


class MultiChannelCaptureUITests(unittest.TestCase):
    def setUp(self):
        self.root=tk.Tk()
        self.root.withdraw()
        self.errors=[]
        self.root.report_callback_exception=lambda kind,value,tb:self.errors.append(str(value))
        apply_styles(self.root,"Microsoft YaHei UI")
        self.published=[]
        with patch("controllab.ui.debug_ui.list_ports",return_value=[]):
            self.panel=DebugPanel(self.root,Plot,PALETTE,"Microsoft YaHei UI",tk.StringVar(),
                                  lambda data,**options:self.published.append((data,options)))
        self.panel.rows=ProtocolParser("cl2").feed(b"".join(
            encode_imu_frame(i,i*20,.03,-.02,9.84665,.01,.015,-.02 if i<=100 else .5)
            for i in range(200)))
        self.panel.source_name="六轴合成验收记录"
        self.panel.refresh_live()

    def tearDown(self):
        self.panel.shutdown()
        self.root.update_idletasks()
        self.root.destroy()
        self.assertEqual(self.errors,[])

    def test_channel_selection_changes_plot_and_payload_not_raw_or_fake_u(self):
        original=copy.deepcopy([frame.channels for frame in self.panel.rows])
        self.assertEqual(self.panel.active_channel.get(),"gz")
        self.panel.active_channel.set("ax")
        self.panel.channel_changed()
        self.assertTrue(self.panel.publish())
        data,_=self.published[-1]
        self.assertEqual(data["signal"],[.03]*200)
        self.assertEqual(data["channels"]["gz"][-1],.5)
        self.assertIsNone(data["u"])
        self.assertIsNone(data["r"])
        self.assertEqual(data["channel_units"],IMU_UNITS)
        self.assertEqual([frame.channels for frame in self.panel.rows],original)
        self.assertEqual(len(self.panel.input_plot.series),3)

    def test_static_gyro_calibration_changes_only_selected_values_and_can_be_cleared(self):
        self.panel.calibration_start.set("0")
        self.panel.calibration_end.set("2")
        self.assertTrue(self.panel.calibrate_channel())
        data=self.panel.recording()
        self.assertEqual(data["signal"][:101],[0.]*101)
        self.assertAlmostEqual(data["signal"][-1],.52)
        self.assertEqual(data["channels"]["gz"][:101],[-.02]*101)
        self.assertEqual(len(self.panel.live_plot.series),2)
        data["channels"]["gz"][0]=99
        self.assertEqual(self.panel.rows[0].channels["gz"],-.02)
        self.panel.clear_calibration()
        self.assertEqual(self.panel.recording()["signal"][:101],[-.02]*101)

    def test_accelerometer_has_no_implicit_zero_reference(self):
        self.panel.active_channel.set("az")
        self.panel.channel_changed()
        self.assertEqual(self.panel.calibration_expected.get(),"")
        self.assertFalse(self.panel.calibrate_channel())
        self.assertIn("重力",self.panel.calibration_note.get())
        self.panel.calibration_expected.set("9.80665")
        self.assertTrue(self.panel.calibrate_channel())
        self.assertAlmostEqual(self.panel.recording()["signal"][0],9.80665)

    def test_limited_snapshot_rebases_calibration_interval_with_the_samples(self):
        self.assertTrue(self.panel.calibrate_channel())
        data=self.panel.recording(limit=50)
        self.assertEqual(data["t"][0],0)
        self.assertAlmostEqual(data["calibration"]["interval"]["start"],-3.)
        self.assertAlmostEqual(data["calibration"]["interval"]["end"],-1.)
        self.assertEqual(self.panel.calibration["interval"],{"start":0.,"end":2.})
        self.assertAlmostEqual(data["signal"][0],.52)

    def test_export_keeps_all_original_axes_and_selected_corrected_signal(self):
        self.assertTrue(self.panel.calibrate_channel())
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"six_axes.csv"
            with patch("controllab.ui.debug_ui.filedialog.asksaveasfilename",return_value=str(path)):
                self.panel.export_capture()
            with path.open(encoding="utf-8-sig",newline="") as stream:
                rows=list(csv.DictReader(stream))
            metadata=json.loads(path.with_suffix(".capture.json").read_text(encoding="utf-8"))
        self.assertEqual(len(rows),200)
        self.assertEqual(set(IMU_CHANNELS)-set(rows[0]),set())
        self.assertAlmostEqual(float(rows[0]["gz"]),-.02)
        self.assertAlmostEqual(float(rows[0]["selected_signal"]),0.)
        self.assertEqual(rows[0]["active_channel"],"gz")
        self.assertEqual(metadata["active_channel"],"gz")
        self.assertEqual(metadata["channel_units"],IMU_UNITS)
        self.assertAlmostEqual(metadata["calibration"]["offsets"]["gz"],-.02)

    def test_sidecar_failure_is_reported_as_incomplete_export(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"six_axes.csv"
            with patch("controllab.ui.debug_ui.filedialog.asksaveasfilename",return_value=str(path)), \
                 patch.object(Path,"write_text",side_effect=OSError("test denied")):
                self.panel.export_capture()
            self.assertTrue(path.exists())
        self.assertIn("未完整导出",self.panel.connection_note.get())
        self.assertIn("未完整导出",self.panel.status.get())

    def test_six_axis_demo_uses_crc_and_does_not_open_serial(self):
        self.panel.rows=[]
        with patch("controllab.ui.debug_ui.SerialReceiver",side_effect=AssertionError("No COM")):
            self.panel.start_imu_demo()
            frames=self.panel._demo_frames()
        self.assertEqual(len(frames),10)
        self.assertEqual(self.panel.demo_parser.stats["crc_errors"],0)
        self.assertEqual(set(frames[0].channels),set(IMU_CHANNELS))
        self.assertEqual(frames[0].channels["az"],9.84665)


if __name__ == "__main__":
    unittest.main()
