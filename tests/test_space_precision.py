"""Offline kinematics and register tests for the Space Live precision buttons."""
import unittest
from unittest.mock import patch

import numpy as np

import test_space_live as fixture
from space_live import AtLimit, Hold, execute, plan
from space_precision import HEIGHT, TRIMS, WRIST, PrecisionPath


class PrecisionTest(unittest.TestCase):
    setUp = fixture.LiveTests.setUp
    reset_bus = fixture.LiveTests.reset_bus
    continuous = fixture.LiveTests.continuous

    def spoon_pose(self):
        # Synthetic bent-elbow pose with a small offset between target and position.
        self.bus.position.update(zip(self.a.names,(13., .4, 36., 6., -55.)))
        self.bus.goal.update(zip(self.a.names,(13.3, 0., 35.7, 5.2, -54.7)))
        self.bus.bias={j:v-self.bus.goal[j] for j,v in self.bus.position.items()}

    def check_pitch(self, start):
        for command in self.bus.writes:
            self.assertEqual(set(command),set(self.a.names[1:4]))
            angles=[(command[j]-start[j])*s for j,s in zip(self.a.names[1:4],self.a.ik.scale[1:4])]
            self.assertAlmostEqual(sum(angles),0.,places=8)
            self.assertTrue(all(-100 <= v <= 100 for v in command.values()))

    @patch('space_live.time.sleep')
    def test_spoon_pose_taps(self,_):
        for name, sign in HEIGHT.items():
            self.reset_bus()
            self.spoon_pose()
            start=self.bus.state()
            result=execute(self.a,name,start,lambda:None,'fast')
            x,y,z=result['displacement']
            self.assertAlmostEqual(z,sign,delta=.10)
            self.assertLess(np.hypot(x,y),.1)
            self.check_pitch(start['goal'])
            self.assertEqual(result['alongUnit'],'mm')

    def test_precision_does_not_change_with_main_gear(self):
        for name in TRIMS:
            state=self.bus.state()
            self.assertEqual(plan(self.a,state,name,'slow'),plan(self.a,state,name,'fast'))

    def test_continuous_height_and_wrist(self):
        for name in TRIMS:
            self.reset_bus()
            self.spoon_pose()
            start=self.bus.state()
            result=self.continuous(name,'fast',50)
            if name in HEIGHT:
                self.check_pitch(start['goal'])
                self.assertAlmostEqual(result['along'],4.8,delta=.4)
                self.assertLess(np.linalg.norm(result['displacement'][:2]),.25)
            else:
                joint,sign=WRIST[name]
                self.assertTrue(all(set(w)=={joint} for w in self.bus.writes))
                self.assertGreater(sign*(self.bus.goal[joint]-start['goal'][joint]),0.)
                # The speed ceiling in normalized units can bind before 4°/s.
                scale = np.degrees(self.a.ik.scale[self.a.names.index(joint)])
                expected = min(4., 4. * scale) * .96
                self.assertAlmostEqual(result['along'],expected,delta=.1)
                self.assertEqual(result['alongUnit'],'°')

    def test_wrist_stops_at_both_calibrated_ends(self):
        for name,(joint,sign) in WRIST.items():
            self.reset_bus()
            self.bus.position[joint]=self.bus.goal[joint]=sign*100.
            with self.assertRaises(AtLimit):
                plan(self.a,self.bus.state(),name)
            with self.assertRaises(AtLimit):
                self.continuous(name,'slow',50)
            self.assertFalse(self.bus.writes)
            reverse=next(d for d, pair in WRIST.items() if pair==(joint,-sign))
            self.assertLess(abs(plan(self.a,self.bus.state(),reverse)[joint]),100.)

    def test_held_vertical_move_respects_saturated_pitch_joints(self):
        for joint in self.a.names[1:4]:
            self.bus.position[joint]=self.bus.goal[joint]=100.
        for name in HEIGHT:
            with self.assertRaises(AtLimit):
                plan(self.a,self.bus.state(),name)
            with self.assertRaises(AtLimit):
                self.continuous(name,'slow',50)
        self.assertFalse(self.bus.writes)

    def test_release_while_computing_trim(self):
        hold=Hold(1,1)
        advance=PrecisionPath.advance
        def release(*args):
            target=advance(*args)
            hold.ended.set()
            return target
        with patch.object(PrecisionPath,'advance',release):
            r=execute(self.a,'fineDown',self.bus.state(),lambda:None,hold=hold)
        self.assertEqual(r['writes'],0)
        self.assertFalse(self.bus.writes)
