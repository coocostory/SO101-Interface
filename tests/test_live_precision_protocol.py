"""Space Live precision controls using synthetic images and an in-memory arm."""
import math
import unittest

import test_live_hold as fixture


class PrecisionProtocol(unittest.IsolatedAsyncioTestCase):
    # Borrow the fixture and WS helpers without discovering its tests twice.
    asyncSetUp = fixture.HoldTest.asyncSetUp
    asyncTearDown = fixture.HoldTest.asyncTearDown
    fake_camera = fixture.HoldTest.fake_camera
    until = fixture.HoldTest.until
    enable = fixture.HoldTest.enable
    hold = fixture.HoldTest.hold
    renewing = fixture.HoldTest.renewing
    running = fixture.HoldTest.running
    idle = fixture.HoldTest.idle
    observe_for = fixture.HoldTest.observe_for

    async def tap(self, direction, speed):
        count = self.session.count
        offset = len(self.bus.writes)
        await self.ws.send_json(dict(op='step', dir=direction, speed=speed, frame=self.frame))
        state = await self.idle(count + 1)
        commands = self.bus.writes[offset:]
        self.assertTrue(commands, direction)
        return state, commands

    def check_vertical(self, before, after, commands):
        allowed = {'shoulder_lift', 'elbow_flex', 'wrist_flex'}
        self.assertTrue(all(cmd and set(cmd) <= allowed for cmd in commands))
        self.assertLess(math.dist(before['pose'][:2], after['pose'][:2]), .4)
        self.assertAlmostEqual(before['pose'][3], after['pose'][3], delta=.12)
        self.assertEqual(before['joints']['wrist_roll'], after['joints']['wrist_roll'])
        self.assertEqual(before['jaw'], after['jaw'])

    async def test_lower_close_and_raise(self):
        await self.enable()
        start = await self.idle(0)
        precision = start['precision']
        for field, expected in [('step', 1), ('angle', 1), ('feed', 5), ('angleRate', 4)]:
            self.assertEqual(precision[field], expected)

        # Even in fast mode, fine descent should request only one millimetre.
        lower, commands = await self.tap('fineDown', 'fast')
        self.check_vertical(start, lower, commands)
        self.assertAlmostEqual(start['pose'][2] - lower['pose'][2], 1., delta=.25)
        closed, commands = await self.tap('close', 'slow')
        self.assertTrue(all(set(cmd) == {'gripper'} for cmd in commands))
        self.assertAlmostEqual(lower['jaw'] - closed['jaw'], 5.)
        raised, commands = await self.tap('fineUp', 'slow')
        self.check_vertical(closed, raised, commands)
        self.assertAlmostEqual(raised['pose'][2] - closed['pose'][2], 1., delta=.25)

    async def test_wrist_taps_move_one_joint_one_degree(self):
        await self.enable()
        before = await self.idle(0)
        for direction, joint, sign, speed in (
            ('pitchDown', 'wrist_flex', 1, 'fast'),
            ('pitchUp', 'wrist_flex', -1, 'slow'),
            ('rollMinus', 'wrist_roll', -1, 'fast'),
            ('rollPlus', 'wrist_roll', 1, 'normal'),
        ):
            with self.subTest(direction=direction):
                after, commands = await self.tap(direction, speed)
                self.assertTrue(all(set(cmd) == {joint} for cmd in commands))
                delta = after['joints'][joint] - before['joints'][joint]
                self.assertAlmostEqual(delta, sign, delta=.1)
                before = after

    async def test_hold_release_and_close_without_rearming(self):
        await self.enable()
        before = await self.idle(0)
        await self.hold(1, 'fineDown', 'fast')
        async with self.renewing(1):
            await self.running(1, 'fineDown')
            await self.observe_for(.4)
        await self.ws.send_json(dict(op='release', id=1))
        released = await self.idle(1)
        self.check_vertical(before, released, self.bus.writes)
        self.assertGreater(before['pose'][2] - released['pose'][2], 1.)
        count = len(self.bus.writes)
        await self.observe_for(.25)
        self.assertEqual(len(self.bus.writes), count)
        closed, commands = await self.tap('close', 'slow')
        self.assertTrue(all(set(cmd) == {'gripper'} for cmd in commands))
        self.assertLess(closed['jaw'], released['jaw'])

    async def test_unknown_precision_actions_are_rejected(self):
        await self.enable()
        for op in ('step', 'hold'):
            await self.ws.send_json(dict(op=op, id=1, dir='fineUnknown',
                                         frame=self.frame, speed='normal'))
            await self.until(lambda s: s.get('type') == 'error')
        self.assertEqual(self.session.count, 0)
        self.assertFalse(self.bus.writes)
