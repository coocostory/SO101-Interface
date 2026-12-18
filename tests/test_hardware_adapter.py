"""Run without hardware, LeRobot, personal settings or calibration files."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np

from arm import Arm, JOINTS, validate_calibration
from space_live import load_settings
from test_space_live import FakeServo, fake_calibration


class FollowerAdapter(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.path = self.base / "synthetic.json"
        self.path.write_text(json.dumps(fake_calibration()))

    def test_settings_are_plain_data_and_environment_takes_precedence(self):
        config = self.base / ".env"
        config.write_text("# comment\nSO101_CAMERA_UID=some camera\nSO101_PORT=/dev/fixture\n"
                          f"SO101_CALIBRATION={self.path}\n")
        with patch.dict(os.environ, {"SO101_CAMERA_UID":"override"}, clear=True):
            with self.assertRaises(ValueError):
                Arm.from_environment()
            load_settings(config)
            self.assertEqual(os.environ["SO101_CAMERA_UID"], "override")
            arm = Arm.from_environment()
            self.assertEqual(arm.port, "/dev/fixture")
            self.assertEqual(arm.ik.cal, fake_calibration())
            self.assertIsNone(arm._bus)
            config.write_text("PATH=unused")
            with self.assertRaises(ValueError):
                load_settings(config)

    def test_calibration_rejected_before_connect(self):
        for field, bad in (("id", 6), ("drive_mode", 1), ("range_min", -10),
                           ("range_max", 4096), ("homing_offset", None)):
            cal = fake_calibration()
            cal["shoulder_pan"][field] = bad
            with self.assertRaises(ValueError):
                validate_calibration(cal)
        with self.assertRaises(ValueError):
            validate_calibration({})

    @patch("arm.follower")
    def test_calibration_mismatch_never_writes(self, follower):
        robot = follower.return_value
        robot.is_calibrated = False
        arm = Arm(fake_calibration(), port="/dev/fixture", path=self.path)
        with self.assertRaisesRegex(ValueError, "calibration"):
            with arm.connect():
                self.fail("unexpected connection")
        robot.bus.disconnect.assert_called_once_with(disable_torque=False)
        robot.bus.sync_write.assert_not_called()
        robot.calibrate.assert_not_called()
        self.assertIsNone(arm._bus)

    def test_encoder_read_beyond_clamped_endpoint(self):
        arm = Arm(fake_calibration())
        state = FakeServo().state()
        state["position"]["shoulder_pan"] = -100.
        arm._bus = Mock()
        raw = dict.fromkeys(JOINTS, 2048)
        raw["shoulder_pan"] = 0
        arm._bus.sync_read.side_effect = [state[k] for k in ("position","goal","torque","mode")] + [raw]
        with self.assertRaises(ValueError):
            arm._feedback()
        arm._bus.sync_write.assert_not_called()

    def test_tool_frame_is_rigid_and_independent_of_moving_jaw(self):
        arm = Arm(fake_calibration())
        pos = FakeServo().position
        pose = arm.ik.fk([pos[j] for j in arm.names])
        np.testing.assert_allclose(pose[:3,:3].T @ pose[:3,:3], np.eye(3), atol=1e-7)
        np.testing.assert_allclose(arm.xyz(pos),arm.xyz(pos | {"gripper": 0.}))
