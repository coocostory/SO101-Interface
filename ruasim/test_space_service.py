"""Exercise the real Space command handlers and physics without opening a port."""
from time import monotonic
import unittest
from unittest.mock import patch

import numpy as np

from .space_service import Simulator, Viewer


class SpaceServiceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # These tests feed frame acknowledgements directly. No GL context needed.
        with patch('ruasim.space_service.Renderer'):
            cls.sim = Simulator()

    def setUp(self):
        self.sim.reset()
        self.viewer = Viewer(None)
        self.viewer.frame_time = monotonic()

    def command(self, op, **kwargs):
        self.sim.command(self.viewer, dict(op=op, **kwargs))

    def test_demo_both_speeds(self):
        durations = []
        for step in (5, 10):
            self.viewer.frame_time = monotonic()
            self.command('demo', step=step)
            peak = 0
            for _ in range(1000):
                self.sim.advance(10)
                peak = max(peak, self.sim.data.body('cube').xpos[2])
                if not self.sim.demo:
                    break
            status = self.sim.status(self.viewer)
            self.assertIsNone(self.sim.owner)
            self.assertTrue(status['success'])
            self.assertGreater(peak, .06)
            self.assertLess(np.linalg.norm(np.subtract(status['cube'], status['goal'])), 4.)
            durations.append(self.sim.data.time)
        self.assertLess(durations[1], durations[0])

    def test_stop_cancels_all_remaining_demo_segments(self):
        self.command('demo', step=10)
        self.sim.advance(80)
        self.command('stop')
        pos = self.sim.motion.q.copy()
        for _ in range(30):
            self.sim.advance(50)
        np.testing.assert_array_equal(pos, self.sim.motion.q)
        self.assertIsNone(self.sim.owner)
        self.assertFalse(self.sim.demo)

    def test_frame_required_and_expired_ack_is_not_enough(self):
        self.viewer.frame_time = 0.
        with self.assertRaises(ValueError):
            self.command('demo')
        self.viewer.pending = 41, monotonic() - 1.
        self.command('ack', frame=41)
        with self.assertRaises(ValueError):
            self.command('press', id=1, dir='up', step=5)
        self.viewer.pending = 42, monotonic()
        self.command('ack', frame=42)
        self.command('press', id=2, dir='up', step=5)
        self.assertEqual(self.sim.motion.active, 'up')

    def test_only_owner_commands_but_any_viewer_can_stop(self):
        other = Viewer(None)
        other.frame_time = monotonic()
        self.command('press', id=1, dir='up', step=5)
        self.assertTrue(self.sim.status(other)['other'])
        with self.assertRaises(ValueError):
            self.sim.command(other, dict(op='reset'))
        self.sim.command(other, dict(op='cancel'))
        self.assertIs(self.sim.owner, self.viewer)
        self.command('press', id=2, dir='left', step=5)
        self.command('release', id=1)
        self.assertTrue(self.sim.motion.held)
        self.sim.command(other, dict(op='stop'))
        self.assertIsNone(self.sim.motion.active)
        self.assertIsNone(self.sim.owner)


if __name__ == '__main__':
    unittest.main()
