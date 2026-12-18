"""RUA Space long presses over the isolated, fake-servo manual WS fixture."""
import asyncio
import contextlib
import time
import unittest

import test_live_manual as manual


class HoldTest(unittest.IsolatedAsyncioTestCase):
    # Reuse the local TestServer, FakeServo, synthetic JPEGs and frame ACKs
    # without inheriting the unrelated single-step test cases.
    asyncSetUp = manual.ManualTest.asyncSetUp
    asyncTearDown = manual.ManualTest.asyncTearDown
    fake_camera = manual.ManualTest.fake_camera
    until = manual.ManualTest.until

    async def enable(self):
        await self.until(lambda s: s.get('type') == 'live' and hasattr(self, 'frame'))
        await self.ws.send_json(dict(op='enable', frame=self.frame))
        state = await self.until(lambda s: s.get('enabled'))
        self.assertIsNone(state['holdId'])

    async def hold(self, token, direction, speed='normal'):
        await self.ws.send_json(dict(op='hold', dir=direction, speed=speed,
                                     frame=self.frame, id=token))

    @contextlib.asynccontextmanager
    async def renewing(self, token, *, fixed_frame=None):
        async def keep():
            while True:
                await asyncio.sleep(.06)
                frame = self.frame if fixed_frame is None else fixed_frame
                await self.ws.send_json(dict(op='keep', frame=frame, id=token))

        task = asyncio.create_task(keep())
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def running(self, token, direction):
        state = await self.until(lambda s: s.get('type') == 'live'
                                 and s.get('holdId') == token and self.bus.writes)
        self.assertTrue(state['busy'] and state['armed'])
        self.assertEqual(state['active'], direction)
        return state

    async def idle(self, count, armed=True):
        state = await self.until(lambda s: s.get('type') == 'live' and s['count'] == count
                                 and not s['busy'] and (s['enabled'] if armed else not s['armed']))
        self.assertIsNone(state['holdId'])
        self.assertIsNone(state['active'])
        self.assertEqual(state['armed'], armed)
        return state

    async def observe_for(self, seconds):
        # Keep acknowledging fresh pictures even when intentionally withholding
        # key renewals, so input timeout cannot be confused with camera loss.
        end = time.monotonic() + seconds
        return await self.until(lambda s: s.get('type') == 'live' and time.monotonic() >= end)

    async def test_continuous_motion_release_no_queue_and_reverse(self):
        await self.enable()
        origin_y = self.session.arm.xyz(self.bus.position)[1]
        await self.hold(1, 'left')
        async with self.renewing(1):
            state = await self.running(1, 'left')
            first_frame = self.frame
            # Neither another hold nor a single step may queue behind the
            # active motion, even if both arrive within one render interval.
            await self.hold(2, 'open')
            await self.ws.send_json(dict(op='step', dir='close', frame=self.frame))
            await self.observe_for(.45)
            midway = len(self.bus.writes)
            current = await self.observe_for(.55)
            self.assertEqual(current['holdId'], 1)
            self.assertEqual(current['count'], 1)
            self.assertGreater(self.frame, first_frame)
            self.assertGreater(len(self.bus.writes), midway)
            self.assertGreater(current['pose'][1] - origin_y, state['step'])
        await self.ws.send_json(dict(op='release', id=1))
        released = await self.idle(1)
        writes = len(self.bus.writes)
        await self.ws.send_json(dict(op='keep', frame=self.frame, id=1))
        still = await self.observe_for(.32)
        self.assertEqual(still['count'], 1)
        self.assertEqual(len(self.bus.writes), writes)
        self.assertFalse(any('gripper' in w for w in self.bus.writes))

        await self.hold(3, 'right')
        async with self.renewing(3):
            await self.running(3, 'right')
            # A delayed release belongs to the retired gesture only.
            await self.ws.send_json(dict(op='release', id=1))
            state = await self.observe_for(.35)
            self.assertEqual(state['holdId'], 3)
        await self.ws.send_json(dict(op='release', id=3))
        reversed_state = await self.idle(2)
        self.assertLess(reversed_state['pose'][1], released['pose'][1])

    async def test_gripper_endpoint_stays_armed_and_allows_reversal(self):
        self.bus.bias['gripper'] = 0.
        self.bus.position['gripper'] = self.bus.goal['gripper'] = 99.
        await self.enable()
        await self.hold(1, 'open', 'fast')
        async with self.renewing(1):
            state = await self.idle(1)
        self.assertAlmostEqual(state['jaw'], 100.)
        self.assertTrue(self.bus.writes)
        self.assertTrue(all(set(w) == {'gripper'} and 99 <= w['gripper'] <= 100
                            for w in self.bus.writes))
        await self.ws.send_json(dict(op='release', id=1))
        await self.hold(2, 'close')
        async with self.renewing(2):
            await self.running(2, 'close')
            await self.observe_for(.18)
        await self.ws.send_json(dict(op='release', id=2))
        state = await self.idle(2)
        self.assertLess(state['jaw'], 100.)

    async def test_fast_close_stops_on_contact_while_renewals_continue(self):
        await self.enable()
        contact = []
        def health():
            if len(self.bus.writes) >= 3:
                contact.append(len(self.bus.writes))
            return {'Present_Load': {'gripper': 240 if contact else 0}}
        self.session.arm._check_health = health
        initial = self.bus.position['gripper']
        await self.hold(1, 'close', 'fast')
        async with self.renewing(1):
            state = await self.idle(1)
            await self.observe_for(.18)
        self.assertTrue(contact)
        self.assertEqual(len(self.bus.writes), contact[0])
        self.assertLess(state['jaw'], initial)
        self.assertTrue(all(set(w) == {'gripper'} for w in self.bus.writes))
        await self.ws.send_json(dict(op='step', dir='open', speed='slow', frame=self.frame))
        reopened = await self.idle(2)
        self.assertAlmostEqual(reopened['jaw'] - state['jaw'], 5.)

    async def test_missing_renewal_disarms_despite_live_video(self):
        await self.enable()
        await self.hold(1, 'open')
        await self.running(1, 'open')
        await self.idle(1, armed=False)
        self.assertTrue(self.session.live())
        writes = len(self.bus.writes)
        await self.ws.send_json(dict(op='keep', frame=self.frame, id=1))
        await self.ws.send_json(dict(op='release', id=1))
        state = await self.observe_for(.32)
        self.assertFalse(state['armed'])
        self.assertEqual(len(self.bus.writes), writes)

    async def test_stale_frame_cannot_extend_hold(self):
        await self.enable()
        stale = self.frame
        await self.observe_for(.55)
        await self.hold(1, 'open')
        async with self.renewing(1, fixed_frame=stale):
            await self.idle(1, armed=False)
        self.assertTrue(self.session.live())
        self.assertGreater(self.frame, stale)

    async def test_stop_cannot_be_undone_by_keep(self):
        await self.enable()
        await self.hold(1, 'up')
        async with self.renewing(1):
            await self.running(1, 'up')
            await self.ws.send_json(dict(op='stop'))
            await self.idle(1, armed=False)
            writes = len(self.bus.writes)
            state = await self.observe_for(.32)
        self.assertFalse(state['armed'])
        self.assertEqual(len(self.bus.writes), writes)

    async def test_invalid_and_replayed_hold_ids_never_write(self):
        await self.enable()
        for token in (0, -1, True, None, '1', 1.5):
            await self.hold(token, 'open')
            state = await self.observe_for(.09)
            self.assertEqual(state['count'], 0, token)
            self.assertFalse(self.bus.writes)
            if not state['armed']:
                await self.enable()
        await self.hold(7, 'open')
        async with self.renewing(7):
            await self.running(7, 'open')
        await self.ws.send_json(dict(op='release', id=7))
        await self.idle(1)
        writes = len(self.bus.writes)
        for token in (7, 6):
            await self.hold(token, 'close')
            state = await self.observe_for(.12)
            self.assertEqual(state['count'], 1)
            self.assertEqual(len(self.bus.writes), writes)
