"""Static-reference calibration is not automatic attitude or drift detection."""
import copy
import unittest
import numpy as np

from controllab.core.channel_calibration import (IMU_CHANNELS, IMU_UNITS, apply_offsets,
    estimate_static_offsets, validate_channel_metadata)


class ChannelCalibrationTests(unittest.TestCase):
    def test_angular_rate_bias_is_removed_without_changing_measurement(self):
        t=np.arange(200)*.02
        gz=np.where(t <= 2, -.02, -.02+np.sin(t))
        original=gz.copy()
        result=estimate_static_offsets(t,{"gz":gz},0,2)
        self.assertAlmostEqual(result["offsets"]["gz"],-.02)
        self.assertEqual(result["samples"],101)
        self.assertEqual(result["std"]["gz"],0)
        corrected=apply_offsets({"gz":gz},result["offsets"])["gz"]
        np.testing.assert_array_equal(corrected[:101],0)
        np.testing.assert_allclose(corrected[101:],np.sin(t[101:]),atol=1e-15)
        np.testing.assert_array_equal(gz,original)

    def test_acceleration_reference_preserves_gravity_and_requires_explicit_value(self):
        t=np.arange(100)/50
        az=np.full(100,9.84665)
        with self.assertRaisesRegex(ValueError,"重力"):
            estimate_static_offsets(t,{"az":az},0,1)
        result=estimate_static_offsets(t,{"az":az},0,1,{"az":9.80665})
        self.assertAlmostEqual(result["offsets"]["az"],.04)
        np.testing.assert_allclose(apply_offsets({"az":az},result["offsets"])["az"],9.80665)

    def test_invalid_window_samples_and_reference_are_rejected(self):
        t=np.arange(20)/50
        for start,end in ((2,3),(1,0),(0,.02),(float("nan"),1)):
            with self.subTest(interval=(start,end)), self.assertRaises(ValueError):
                estimate_static_offsets(t,{"gz":np.zeros(20)},start,end)
        for series in ([0]*19,[0]*19+[float("inf")]):
            with self.assertRaises(ValueError):
                estimate_static_offsets(t,{"gz":series},0,1)
        with self.assertRaises(ValueError):
            estimate_static_offsets(t,{"gz":[1e308]*20},0,1)
        with self.assertRaises(ValueError):
            estimate_static_offsets(t,{"az":[0]*20},0,1,{"az":float("inf")})

    def test_metadata_is_copied_and_canonical_units_are_not_inferred_from_counts(self):
        channels={name:[0.,1.,2.,3.,4.] for name in IMU_CHANNELS}
        original=copy.deepcopy(channels)
        calibration={"offsets":{"gz":.1},"reference":{"gz":0.},"std":{"gz":.02},
                     "interval":{"start":0.,"end":1.},"samples":5}
        result=validate_channel_metadata(channels,None,None,calibration,5)
        self.assertEqual(result["active_channel"],"gz")
        self.assertEqual(result["channel_units"],IMU_UNITS)
        result["channels"]["gz"][0]=99
        result["calibration"]["offsets"]["gz"]=88
        self.assertEqual(channels,original)
        self.assertEqual(calibration["offsets"]["gz"],.1)
        bad_units=dict(IMU_UNITS,gz="deg/s")
        with self.assertRaisesRegex(ValueError,"SI"):
            validate_channel_metadata(channels,bad_units,None,None,5)

    def test_metadata_rejects_missing_axes_misalignment_and_invalid_calibration(self):
        channels={name:[0.]*5 for name in IMU_CHANNELS}
        for axis in ("wrong",{},[]):
            with self.subTest(axis=axis),self.assertRaises((ValueError,TypeError)):
                validate_channel_metadata(channels,None,axis,None,5)
        for bad in ({"gz":[0.]*5},dict(channels,gz=[0.]*4),dict(channels,gz=[True]*5),dict(channels,gz=[float("nan")]*5)):
            with self.assertRaises(ValueError):
                validate_channel_metadata(bad,None,None,None,5)
        for calibration in ({"offsets":{"az":1}}, {"std":{"gx":-1}}, {"offsets":{"gz":float("nan")}},
                            {"interval":{"start":1,"end":0}}, {"samples":True}):
            with self.subTest(calibration=calibration),self.assertRaises(ValueError):
                validate_channel_metadata(channels,None,None,calibration,5)

    def test_legacy_metadata_stays_absent(self):
        result=validate_channel_metadata(None,None,None,None,5)
        self.assertTrue(all(value is None for value in result.values()))
        with self.assertRaises(ValueError):
            validate_channel_metadata(None,None,"gz",None,5)


if __name__ == "__main__":
    unittest.main()
