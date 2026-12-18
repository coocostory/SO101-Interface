"""Offline motion tests using synthetic calibration and in-memory registers."""
import unittest
from unittest.mock import patch
import numpy as np
from arm import Arm, JOINTS
from space_live import AtLimit, execute, plan, Hold, VECTORS, SPEEDS, HOLD_HZ, JogPath


def fake_calibration():
    spans = [2500, 2200, 2200, 2100, 3600, 1500]
    return {joint: dict(id=index, drive_mode=0, homing_offset=0,
                        range_min=2048-span//2, range_max=2048+span//2)
            for index,(joint,span) in enumerate(zip(JOINTS,spans), 1)}


class FakeServo:
    def __init__(self):
        self.writes = []
        self.position = dict(zip(JOINTS, (10., -2., 26., 39., -54., 30.)))
        self.bias = dict(zip(JOINTS, (-.3, .4, 3., .5, -.2, -.3)))
        self.goal={j:v-self.bias[j] for j,v in self.position.items()}

    def state(self):
        return dict(position=dict(self.position),goal=dict(self.goal),mode={j:0 for j in self.goal},
                    torque={j:1 for j in self.goal})

    def sync_write(self,register,command):
        assert register=='Goal_Position'
        self.writes.append(command)
        self.goal.update(command)
        for j,g in command.items():self.position[j]=g+self.bias[j]


class LiveTests(unittest.TestCase):
    def setUp(self):
        self.a=Arm(fake_calibration())
        self.reset_bus()

    def reset_bus(self):
        self.bus=FakeServo()
        self.a._bus=self.bus
        self.a._feedback=self.bus.state
        self.a._check_health=lambda:{'Present_Load':{'gripper':0}}

    def test_six_directions_keep_support_at_each_speed(self):
        for speed, mm in [('slow',5), ('normal',10), ('fast',20)]:
            for key,v in VECTORS.items():
                with self.subTest(speed=speed, direction=key):
                    state=self.bus.state()
                    goal=plan(self.a,state,key,speed)
                    predicted=state['position']|{j:g+self.bus.bias[j] for j,g in goal.items()}
                    d=np.subtract(self.a.xyz(predicted),self.a.xyz(state['position']))
                    np.testing.assert_allclose(d,np.multiply(v,mm),atol=.5)
                    self.assertNotIn('gripper',goal)
        self.assertFalse(self.bus.writes)

    def peak_command_rate(self, before, hz):
        previous=before.copy()
        peak=0.
        for cmd in self.bus.writes:
            peak=max(peak,max(abs(v-previous[j]) for j,v in cmd.items())*hz)
            previous.update(cmd)
        return peak

    @patch('space_live.time.sleep')
    def test_interpolation_changes_with_speed(self,_):
        for direction,limits in [('forward',(8,16,32)), ('open',(5,8,16))]:
            peak_rates=[]
            for speed,limit,step in zip(('slow','normal','fast'),limits,(5,10,20)):
                with self.subTest(direction=direction,speed=speed):
                    self.reset_bus()
                    before=self.bus.goal.copy()
                    result=execute(self.a,direction,self.bus.state(),lambda:None,speed)
                    peak=self.peak_command_rate(before,25)
                    self.assertEqual(result['rate'],limit)
                    self.assertLessEqual(peak,limit+1e-8)
                    self.assertAlmostEqual(result['along'],step,delta=.5)
                    self.assertEqual(result['speed'],speed)
                    self.assertEqual(self.bus.writes[-1],result['requested'])
                    peak_rates.append(peak)
            self.assertTrue(0 < peak_rates[0] < peak_rates[1] < peak_rates[2],peak_rates)

    @patch('space_live.time.sleep')
    def test_one_step(self,_):
        d=execute(self.a,'up',self.bus.state(),lambda:None)
        self.assertEqual(d['speed'],'normal')
        self.assertAlmostEqual(d['along'],10,delta=.25)
        self.assertTrue(all('gripper' not in cmd for cmd in self.bus.writes))

    @patch('space_live.time.sleep')
    def test_cancel(self,_):
        def stop():
            if len(self.bus.writes)==2:raise ValueError('stop')
        with self.assertRaisesRegex(ValueError,'stop'):
            execute(self.a,'left',self.bus.state(),stop)
        self.assertEqual(len(self.bus.writes),2)

    def test_grip_limits(self):
        self.bus.position['gripper']=65.
        for start,direction,end in [(11.,'close',1.),(1.,'close',0.),(55.,'open',65.),(99.,'open',100.)]:
            self.bus.goal['gripper']=start
            self.assertEqual(plan(self.a,self.bus.state(),direction),{'gripper':end})
        for endpoint,direction,reverse in [(0.,'close','open'),(100.,'open','close')]:
            self.bus.goal['gripper']=endpoint
            with self.assertRaises(AtLimit):plan(self.a,self.bus.state(),direction)
            self.assertNotEqual(plan(self.a,self.bus.state(),reverse)['gripper'],endpoint)

    def test_changed_target_or_invalid_state_rejected(self):
        s=self.bus.state()
        self.bus.goal['wrist_roll']+=1.
        with self.assertRaises(ValueError):execute(self.a,'left',s,lambda:None)
        for field, value in [('position',-101.),('goal',100.1),('goal',float('nan')),
                             ('torque',0),('mode',1)]:
            s=self.bus.state()
            s[field]['elbow_flex']=value
            with self.assertRaises(ValueError):plan(self.a,s,'left')
        self.assertFalse(self.bus.writes)

    @patch('space_live.time.sleep')
    def test_elbow_lag_and_newer_reading_can_move(self,_):
        previous=self.bus.state()
        self.bus.position['elbow_flex']+=20.
        self.bus.bias['elbow_flex']+=20.
        result=execute(self.a,'up',previous,lambda:None,'fast')
        self.assertAlmostEqual(result['along'],20.,delta=.5)
        self.assertTrue(self.bus.writes)

    @patch('space_live.time.sleep')
    def test_calibrated_travel_beyond_old_urdf_and_bench(self,_):
        for pose in ([0]*5,[11,-2,26,96,-54],[100,0,0,0,0]):
            self.bus.position.update(zip(self.a.names,pose))
            self.bus.goal=self.bus.position.copy()
            self.bus.bias=dict.fromkeys(self.bus.goal,0.)
            result=execute(self.a,'forward',self.bus.state(),lambda:None,'fast')
            self.assertGreater(result['along'],19.)
        for command in self.bus.writes:
            self.assertTrue(all(-100 <= x <= 100 for x in command.values()))

    def test_saturated_axes_and_quantized_motion(self):
        for pose in [[100]*5,[-100]*5,[-71,62,31,54,64]]:
            self.bus.position.update(zip(self.a.names,pose))
            self.bus.goal=self.bus.position.copy()
            accepted=0
            for key,v in VECTORS.items():
                try:
                    goal=plan(self.a,self.bus.state(),key)
                except AtLimit:
                    continue
                accepted+=1
                self.assertTrue(all(-100 <= x <= 100 for x in goal.values()))
                move=np.subtract(self.a.xyz(self.bus.position|goal),self.a.xyz(self.bus.position))
                along=move @ v
                self.assertGreater(along,np.linalg.norm(move-np.multiply(along,v)))
            self.assertGreater(accepted,0)

    @patch('space_live.time.sleep')
    def test_grip_contact_does_not_prevent_opening(self,_):
        self.a._check_health=lambda:{'Present_Load':{'gripper':240}}
        d=execute(self.a,'close',self.bus.state(),lambda:None,'slow')
        self.assertTrue(d['contact'])
        self.assertFalse(self.bus.writes)
        d=execute(self.a,'open',self.bus.state(),lambda:None,'slow')
        self.assertFalse(d['contact'])
        self.assertTrue(self.bus.writes)

    def continuous(self, direction, speed, count, read_cost=None):
        # Simulate count control periods with fresh heartbeats, without
        # sleeping. Any old per-step settle delay would fail the test.
        with patch('space_live.time.monotonic',return_value=1.) as clock, \
                patch('space_live.time.sleep',side_effect=AssertionError('unexpected pause')):
            hold=Hold(1,1)
            if read_cost:
                def feedback():
                    clock.return_value+=read_cost(len(self.bus.writes))
                    return self.bus.state()
                self.a._feedback=feedback
            def wait(duration):
                self.assertGreater(duration,0.)
                self.assertLessEqual(duration,1/HOLD_HZ+1e-9)
                clock.return_value+=duration
                hold.renew(hold.frame+1)
                return len(self.bus.writes) >= count
            with patch.object(hold.ended,'wait',side_effect=wait):
                return execute(self.a,direction,self.bus.state(),lambda:None,speed,hold=hold)

    def test_continuous_all_directions_and_speeds(self):
        for direction in (*VECTORS,'open','close'):
            distance=0.
            for speed in ('slow','normal','fast'):
                with self.subTest(speed=speed,direction=direction):
                    self.reset_bus()
                    result=self.continuous(direction,speed,HOLD_HZ)
                    self.assertEqual(result['writes'],HOLD_HZ)
                    self.assertEqual(result['timing']['writeHz'],HOLD_HZ)
                    self.assertGreater(result['along'],distance)
                    distance=result['along']
                    for command in self.bus.writes:
                        self.assertTrue(all((0 if j=='gripper' else -100)<=v<=100
                                            for j,v in command.items()))

    def test_hold_measured_joint_jaw_and_tool_rates(self):
        # Forward reaches the joint cap in this pose; lateral motion leaves
        # enough headroom to measure the requested Cartesian feed instead.
        for speed,rate,grip,feed in [('slow',8,5,25),('normal',16,8,50),('fast',32,16,100)]:
            for direction,limit in [('forward',rate),('open',grip),('left',rate)]:
                with self.subTest(direction=direction,speed=speed):
                    self.reset_bus()
                    before=self.bus.goal.copy()
                    result=self.continuous(direction,speed,HOLD_HZ)
                    peak=self.peak_command_rate(before,HOLD_HZ)
                    self.assertLessEqual(peak,limit+1e-8)
                    if direction=='left':
                        y=[self.a.xyz({j:v+self.bus.bias[j] for j,v in cmd.items()})[1]
                           for cmd in self.bus.writes]
                        self.assertAlmostEqual((y[-1]-y[-11])*HOLD_HZ/10,feed,delta=.01*feed)
                    else:
                        self.assertGreater(peak,.98*limit)

    @patch('space_live.time.sleep')
    def test_slower_device_profile_caps_every_gear_for_taps_and_holds(self,_):
        self.a.control['max_speed']=6.
        for speed in ('slow','normal','fast'):
            for direction in ('forward','open'):
                limit=5. if speed=='slow' and direction=='open' else 6.
                for hold in (False,True):
                    with self.subTest(speed=speed,direction=direction,hold=hold):
                        self.reset_bus()
                        before=self.bus.goal.copy()
                        if hold:
                            result=self.continuous(direction,speed,HOLD_HZ)
                        else:
                            result=execute(self.a,direction,self.bus.state(),lambda:None,speed)
                        self.assertEqual(result['rate'],limit)
                        peak=self.peak_command_rate(before,HOLD_HZ if hold else 25)
                        self.assertLessEqual(peak,limit+1e-8)
                        self.assertGreater(peak,.85*limit)

    def test_precision_limits_and_trajectory_independent_of_gear(self):
        for direction in ('fineDown','pitchDown','rollPlus'):
            reference=None
            for speed in ('slow','normal','fast'):
                with self.subTest(direction=direction,speed=speed):
                    self.reset_bus()
                    result=self.continuous(direction,speed,HOLD_HZ)
                    self.assertEqual(result['speed'],'precision')
                    if direction=='fineDown':
                        self.assertEqual(result['rate'],4.)
                    else:
                        # The speed ceiling in normalized units can bind before 4°/s.
                        scale = np.degrees(self.a.ik.scale[self.a.names.index('wrist_flex' if direction=='pitchDown' else 'wrist_roll')])
                        expected = min(4., 4. * scale) * .96
                        self.assertAlmostEqual(result['along'],expected,delta=.1)
                    if reference is None:
                        reference=self.bus.writes
                    else:
                        self.assertEqual(self.bus.writes,reference)

    def test_jog_has_smooth_start_and_no_segment_speed_resets(self):
        for direction in VECTORS:
            self.reset_bus()
            start=self.bus.position.copy()
            self.continuous(direction,'normal',HOLD_HZ)
            points=[self.a.xyz(start)]
            for write in self.bus.writes:
                pose=start|{j:v+self.bus.bias[j] for j,v in write.items()}
                points.append(self.a.xyz(pose))
            velocities=np.diff(points,axis=0) @ VECTORS[direction] * HOLD_HZ
            self.assertTrue(0 < velocities[0] < velocities[1] < velocities[2])
            self.assertLess(max(abs(np.diff(velocities[10:]))),1.)
            self.assertLess(max(velocities),SPEEDS['normal']['feed']+1.)

    def test_write_deadlines_absorb_variable_serial_cost(self):
        r=self.continuous('left','normal',HOLD_HZ,lambda n:.010 if n%3 else .004)
        self.assertEqual(r['timing']['p95Ms'],1000/HOLD_HZ)
        self.assertEqual(r['timing']['writeHz'],HOLD_HZ)
        self.reset_bus()
        r=self.continuous('left','normal',HOLD_HZ,lambda n:.040 if n==7 else .004)
        self.assertLess(r['timing']['writeHz'],HOLD_HZ)
        self.assertGreater(r['timing']['maxMs'],40.)
        # A missed slot must not create an extra-large step.
        goals=np.array([list(w.values()) for w in self.bus.writes])
        self.assertLessEqual(np.max(abs(np.diff(goals,axis=0))),r['rate']/HOLD_HZ+1e-9)

    def test_fractional_targets_survive_quantized_feedback(self):
        def quantize(register,command):
            self.bus.writes.append(command)
            # Emulate the servo's integer register conversion, including its
            # truncation bias. With a reduced cap the jaw advances <1 tick.
            tick=100/1500
            for name,value in command.items():
                self.bus.goal[name]=np.floor(value/tick)*tick
                self.bus.position[name]=self.bus.goal[name]
        self.bus.sync_write=quantize
        self.a.control['max_speed']=3.
        self.bus.goal['gripper']=self.bus.position['gripper']=0.
        result=self.continuous('open','slow',HOLD_HZ)
        self.assertAlmostEqual(result['along'],3.,delta=.25)

    def test_hold_does_not_wind_up_at_an_endpoint(self):
        for d, position in [('open',100.), ('close',0.)]:
            self.bus.goal['gripper']=self.bus.position['gripper']=position
            with self.assertRaises(AtLimit):
                self.continuous(d,'fast',5)
        self.assertFalse(self.bus.writes)

    def test_release_during_planning_prevents_first_write(self):
        hold=Hold(1,1)
        advance=JogPath.advance
        def release(*args):
            target=advance(*args)
            hold.ended.set()
            return target
        with patch.object(JogPath,'advance',release):
            r=execute(self.a,'up',self.bus.state(),lambda:None,hold=hold)
        self.assertEqual(r['writes'],0)
        self.assertFalse(self.bus.writes)

    def test_escape_during_late_ik_records_only_committed_commands(self):
        with patch('space_live.time.monotonic',return_value=1.) as clock:
            hold=Hold(1,1)
            advance=JogPath.advance
            def interrupt(*args):
                command=advance(*args)
                if self.bus.writes:
                    clock.return_value+=.030
                    hold.ended.set()
                return command
            def guard():
                if hold.ended.is_set():
                    raise ValueError('已停止')
            with patch.object(JogPath,'advance',interrupt):
                r=execute(self.a,'left',self.bus.state(),guard,hold=hold)
        self.assertEqual(len(self.bus.writes),1)
        self.assertEqual(r['writes'],1)
        self.assertEqual(r['requested'],self.bus.writes[0])

    def test_no_indefinite_hold_on_frozen_encoders(self):
        def stalled(register,command):
            self.bus.goal.update(command)
            self.bus.writes.append(command)
        self.bus.sync_write=stalled
        with self.assertRaisesRegex(ValueError,'编码器未变化'):
            self.continuous('open','normal',2*HOLD_HZ)
        self.assertLessEqual(len(self.bus.writes),HOLD_HZ+1)

if __name__=='__main__':unittest.main()
