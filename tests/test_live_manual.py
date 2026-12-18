"""Exercise the hand-off protocol with synthetic camera data and encoder readings."""
import asyncio
import contextlib
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from aiohttp import WSMsgType
from aiohttp.test_utils import TestServer, TestClient

from test_space_live import FakeServo, fake_calibration
from arm import Arm
import camera
import space_live as live


class ManualTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bus = FakeServo()
        a = Arm(fake_calibration())
        a._bus = self.bus
        a._feedback = self.bus.state
        a._check_health = lambda: {'Present_Load': {'gripper': 0}}
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        with patch.object(live,'ROOT',Path(temp.name)):
            self.session = live.ManualSession(a)
        self.addCleanup(self.session.events.close)
        self.client = TestClient(TestServer(live.make_app(self.session)))
        await self.client.start_server()
        self.origin = str(self.client.make_url('/')).rstrip('/')
        self.addr = patch.object(live, 'ORIGIN', self.origin)
        self.addr.start()
        self.addCleanup(self.addr.stop)
        self.ws = await self.client.ws_connect('/live-feed?key='+self.session.key,origin=self.origin)
        self.sending = True
        self.tasks = [asyncio.create_task(self.session.monitor()),
                      asyncio.create_task(self.fake_camera())]

    async def fake_camera(self):
        while True:
            if self.sending:
                f = camera.JPEG(b'simulated frame')
                f.captured_at = time.monotonic()
                self.session.latest['wrist'] = f
            await asyncio.sleep(.02)

    async def asyncTearDown(self):
        await self.ws.close()
        if self.session.task:
            await self.session.task
        for task in self.tasks:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await self.client.close()

    async def until(self, condition):
        async with asyncio.timeout(4):
            while True:
                msg=await self.ws.receive()
                if msg.type==WSMsgType.BINARY:
                    self.frame=int.from_bytes(msg.data[:4],'big')
                    await self.ws.send_json(dict(op='ack',frame=self.frame))
                elif msg.type==WSMsgType.TEXT:
                    if condition(msg.json()): return msg.json()
                else:
                    self.fail('unexpected disconnect')

    async def test_preview_enable_step_cancel(self):
        await self.until(lambda s:s.get('type')=='live' and hasattr(self,'frame'))
        await self.ws.send_json(dict(op='step',dir='up',frame=self.frame))
        await self.until(lambda s:s.get('type')=='error')
        self.assertFalse(self.bus.writes)
        await self.ws.send_json(dict(op='enable',frame=self.frame))
        await self.until(lambda s:s.get('enabled'))
        self.assertFalse(self.bus.writes)
        await self.ws.send_json(dict(op='step',dir='up',frame=self.frame))
        await self.until(lambda s:s.get('busy'))
        await self.ws.send_json(dict(op='step',dir='up',frame=self.frame))
        await self.until(lambda s:s.get('type')=='error')
        await self.until(lambda s:s.get('enabled') and not s['busy'])
        self.assertEqual(self.session.count,1)
        self.assertTrue(self.bus.writes)
        await self.ws.send_json(dict(op='cancel'))
        await self.until(lambda s:s.get('armed') is False)
        self.assertTrue(self.session.interrupted)

    async def test_frame_timeout_stays_disarmed_after_recovery(self):
        await self.until(lambda s:s.get('type')=='live' and hasattr(self,'frame'))
        await self.ws.send_json(dict(op='enable',frame=self.frame))
        await self.until(lambda s:s.get('enabled'))
        self.sending=False
        await self.until(lambda s:s.get('armed') is False)
        last=self.frame
        self.sending=True
        await self.until(lambda s:self.frame>last and s.get('armed') is False)
        self.assertFalse(self.bus.writes)

    async def test_newer_exposure_is_sent_even_if_encoded_after_previous_send(self):
        self.sending=False
        # Both exposures predate the first WebSocket send. The second JPEG
        # finishes encoding later and must not be discarded as a duplicate.
        stamp=time.monotonic()-.12
        def image(captured):
            f=camera.JPEG(b'simulated frame')
            f.captured_at=captured
            return f
        self.session.latest['wrist']=image(stamp)
        await self.until(lambda s:hasattr(self,'frame'))
        first=self.frame
        self.session.latest['wrist']=image(stamp+.035)
        await self.until(lambda s:self.frame>first)
        self.assertEqual(self.frame,first+1)

    async def test_speed_selection_and_reversing_at_endpoint(self):
        self.bus.position['gripper']=self.bus.goal['gripper']=100.
        self.bus.bias['gripper']=0.
        status=await self.until(lambda s:s.get('type')=='live' and hasattr(self,'frame'))
        self.assertEqual((status['step'],status['gripStep']),(10,10))
        fields=('step','gripStep','feed','rate','gripRate')
        self.assertEqual({k:tuple(v[f] for f in fields) for k,v in status['speeds'].items()},
                         {'slow':(5,5,25,8,5), 'normal':(10,10,50,16,8),
                          'fast':(20,20,100,32,16)})
        await self.ws.send_json(dict(op='enable',frame=self.frame))
        await self.until(lambda s:s.get('enabled'))
        for speed in (None, 16, 'turbo', ['fast']):
            await self.ws.send_json(dict(op='step',dir='close',speed=speed,frame=self.frame))
            failure=await self.until(lambda s:s.get('type')=='error')
            self.assertIn('速度档',failure['error'])
        self.assertEqual(self.session.count,0)
        await self.ws.send_json(dict(op='step',dir='open',speed='fast',frame=self.frame))
        status=await self.until(lambda s:s.get('count')==1 and s['enabled'] and not s['busy'])
        self.assertIn('端点',status['notice'])
        self.assertFalse(self.bus.writes)
        await self.ws.send_json(dict(op='step',dir='close',speed='slow',frame=self.frame))
        status=await self.until(lambda s:s.get('count')==2 and s['enabled'] and not s['busy'])
        self.assertEqual(status['jaw'],95.)
        self.assertEqual(self.bus.writes[-1],{'gripper':95.})

    async def test_small_measured_movement_keeps_manual_control(self):
        await self.until(lambda s:s.get('type')=='live' and hasattr(self,'frame'))
        await self.ws.send_json(dict(op='enable',frame=self.frame))
        await self.until(lambda s:s.get('enabled'))
        def hold_position(register, command):
            self.bus.goal.update(command)
            self.bus.writes.append(command)
        self.bus.sync_write=hold_position
        await self.ws.send_json(dict(op='step',dir='up',speed='fast',frame=self.frame))
        status=await self.until(lambda s:s.get('count')==1 and not s['busy'])
        self.assertTrue(status['armed'])
        self.assertIn('0.0 mm',status['notice'])
        self.assertTrue(self.bus.writes)
