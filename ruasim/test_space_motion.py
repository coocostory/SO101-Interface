"""Headless checks of the same press / release / renew loop used by RUA Space."""
import unittest

import numpy as np

from . import space_scene as scene
from .space_motion import Motion, TIMEOUT, pose


class SpaceMotionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = scene.make_model()

    def setUp(self):
        self.reset_motion()

    def reset_motion(self):
        self.data = scene.initial(self.model)
        self.motion = Motion(self.model, self.data, scene.OPEN, scene.CLOSE)

    def advance(self, seconds):
        self.motion.advance(round(seconds / self.model.opt.timestep))

    def tap(self, key, step=10, interval=.24):
        self.motion.press(key, step)
        self.advance(.04)
        self.motion.release()
        self.advance(interval - .04)
        self.assertIsNone(self.motion.active)
        self.assertFalse(self.motion.notice)

    def test_six_directions_at_each_step_size(self):
        directions = {"forward": (1, 0, 0), "back": (-1, 0, 0),
                      "left": (0, 1, 0), "right": (0, -1, 0),
                      "up": (0, 0, 1), "down": (0, 0, -1)}
        for step in (5, 10):
            for key, direction in directions.items():
                with self.subTest(step=step, key=key):
                    self.reset_motion()
                    start = pose(self.data)
                    self.tap(key, step)
                    delta = pose(self.data) - start
                    np.testing.assert_allclose(delta[:3] * 1000, np.multiply(direction, step), atol=.1)
                    np.testing.assert_allclose(np.degrees(delta[3:]), [0, 0], atol=.05)

    def test_wrist_pivots_about_tool(self):
        for key, angles in (("pitchUp", (5, 0)), ("pitchDown", (-5, 0)),
                            ("rollLeft", (0, 5)), ("rollRight", (0, -5))):
            with self.subTest(key=key):
                self.reset_motion()
                start = pose(self.data)
                self.motion.press(key, 5)
                self.motion.release()
                # Measure transient drift under load as well as the settled pose.
                peak = 0.
                for _ in range(round(.24 / self.model.opt.timestep)):
                    self.motion.advance(1)
                    delta = pose(self.data) - start
                    peak = max(peak, np.linalg.norm(delta[:3]))
                self.assertLess(peak, .0035)
                self.assertLess(np.linalg.norm(delta[:3]), .0001)
                np.testing.assert_allclose(np.degrees(delta[3:]), angles, atol=.05)

    def assert_stopped(self):
        self.assertIsNone(self.motion.active)
        self.assertFalse(self.motion.held)
        target = self.motion.q.copy()
        self.motion.renew()
        self.motion.release()
        self.advance(.5)
        np.testing.assert_array_equal(self.motion.q, target)

    def test_hold_continues_until_release(self):
        start = pose(self.data)
        self.motion.press("left", 10)
        for _ in range(6):
            self.advance(.12)
            self.motion.renew()
        self.assertEqual(self.motion.active, "left")
        self.assertGreater(pose(self.data)[1] - start[1], .05)
        self.motion.release()
        self.assert_stopped()
        self.assertFalse(self.motion.notice)

    def test_two_cruise_speeds(self):
        for step, expected in ((5, 75.), (10, 150.)):
            with self.subTest(step=step):
                self.reset_motion()
                self.motion.press("left", step)
                for _ in range(4):
                    self.advance(.1)
                    self.motion.renew()
                start = pose(self.data)[1]
                self.advance(.2)
                measured = (pose(self.data)[1] - start) * 1000 / .2
                self.assertAlmostEqual(measured, expected, delta=1.)

    def test_speed_does_not_shorten_reach_and_can_reverse(self):
        end = []
        for step in (5, 10):
            self.reset_motion()
            self.motion.press("forward", step)
            for _ in range(90):
                self.motion.renew()
                self.advance(.1)
                if not self.motion.active:
                    break
            self.assert_stopped()
            x = pose(self.data)[0]
            self.assertGreater(x, .44)
            self.tap("back", step, interval=.8)
            self.assertAlmostEqual(x-pose(self.data)[0], step/1000, delta=.0005)
            end.append(x)
        self.assertAlmostEqual(*end, delta=.001)

    def test_fast_pitch_does_not_confuse_cube_contact_with_arm_contact(self):
        self.motion.press("pitchDown", 10)
        self.motion.release()
        self.advance(.5)
        self.assertLess(np.degrees(pose(self.data)[3]), -6)
        self.assertNotIn("Contact", self.motion.notice)
        self.tap("pitchUp", 10, interval=.5)

    def test_hold_times_out_without_renewal(self):
        self.motion.press("left", 10)
        self.advance(TIMEOUT - .01)
        self.assertEqual(self.motion.active, "left")
        self.advance(.02)
        self.assert_stopped()
        self.assertTrue(self.motion.notice)
        self.tap("right")

    def test_stop_cancels_unfinished_tap(self):
        start = pose(self.data)
        self.motion.press("left", 10)
        self.motion.release()
        self.advance(.04)
        self.motion.stop()
        self.assert_stopped()
        travelled = pose(self.data)[1] - start[1]
        self.assertGreater(travelled, 0)
        self.assertLess(travelled, .009)

    def test_desk_contact_stops_jog_and_allows_reversal(self):
        self.motion.press("down", 10)
        for _ in range(15):
            self.advance(.08)
            if not self.motion.active:
                break
            self.motion.renew()
        self.assert_stopped()
        self.assertTrue(self.motion.notice)
        height = pose(self.data)[2]
        self.assertGreater(height, 0)
        self.assertLess(height, .01)
        self.tap("up")
        self.assertAlmostEqual(pose(self.data)[2] - height, .01, delta=.001)

    def test_preset_segment_stops_at_requested_distance(self):
        start = pose(self.data)
        self.motion.segment("left", .053)
        self.advance(1.)
        self.assert_stopped()
        self.assertFalse(self.motion.notice)
        np.testing.assert_allclose((pose(self.data) - start)[:3], [0, .053, 0], atol=.0001)

    def test_pick_and_place_by_repeated_taps(self):
        def sequence(key, times):
            for _ in range(times):
                self.tap(key, interval=.12)

        cube = self.data.body("cube")
        sequence("down", 5)
        self.tap("close", interval=.58)
        sequence("up", 5)
        self.assertGreater(cube.xpos[2], .06)
        sequence("left", 17)
        self.assertGreater(cube.xpos[2], .06)
        sequence("down", 5)
        self.assertFalse(scene.success(self.data))
        self.tap("open", interval=.58)
        sequence("up", 5)
        self.assertTrue(scene.success(self.data))
        self.assertLess(np.linalg.norm(cube.xpos - scene.GOAL), .004)


if __name__ == "__main__":
    unittest.main()
