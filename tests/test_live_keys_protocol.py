"""Local Space Live key binding messages with a temporary server and fake arm."""

import asyncio
import json
import unittest
from unittest.mock import patch

import test_live_manual as manual


class BindingProtocolTest(unittest.IsolatedAsyncioTestCase):
    # Reuse the synthetic camera and isolated TestServer without inheriting
    # the movement test cases. The fixture constructs ManualSession in a temp root.
    fake_camera = manual.ManualTest.fake_camera
    until = manual.ManualTest.until

    async def asyncSetUp(self):
        await manual.ManualTest.asyncSetUp(self)
        self.addAsyncCleanup(manual.ManualTest.asyncTearDown, self)
        self.path = self.session.keys_path
        self.assertNotEqual(self.path.resolve(), (manual.live.ROOT / '.local' / 'space-live-keys.json').resolve())
        self.assertTrue(self.path.is_relative_to(self.session.folder.parents[2]))
        self.assertFalse(self.path.exists())
        self.assertEqual(await self.ws.receive_json(timeout=2),
                         {'type': 'bindings', 'values': {}})

    async def asyncTearDown(self):
        self.assertEqual(self.session.count, 0)
        self.assertIsNone(self.session.task)
        self.assertFalse(self.bus.writes)

    async def change(self, values):
        await self.ws.send_json({'op': 'bindings', 'values': values})
        return await self.until(lambda msg: msg['type'] == 'bindings')

    async def reconnect(self):
        await self.ws.close()
        async with asyncio.timeout(2):
            while self.session.client is not None:
                await asyncio.sleep(0)
        self.ws = await self.client.ws_connect('/live-feed?key='+self.session.key,
                                               origin=self.origin)
        return await self.ws.receive_json(timeout=2)

    async def test_saved_keys_persist_across_connections_and_can_be_reset(self):
        values = {'down': 'KeyT', 'fineDown': 'Shift+KeyT', 'stop': 'Escape'}
        expected = {'type': 'bindings', 'values': values}
        self.assertEqual(await self.change(values), expected)
        self.assertEqual(json.loads(self.path.read_text()), values)
        self.assertEqual(await self.reconnect(), expected)
        self.assertEqual(await self.change({}), {'type': 'bindings', 'values': {}})
        self.assertEqual(await self.reconnect(), {'type': 'bindings', 'values': {}})
        self.assertTrue(self.session.interrupted)

    async def test_reject_changes_while_armed_then_allow_after_stop(self):
        old = {'pitchDown': 'Shift+ArrowDown'}
        new = {'pitchDown': 'KeyJ'}
        self.assertEqual((await self.change(old))['values'], old)
        await self.until(lambda msg: msg['type'] == 'live' and hasattr(self, 'frame'))
        await self.ws.send_json({'op': 'enable', 'frame': self.frame})
        await self.until(lambda msg: msg.get('enabled'))
        with patch.object(manual.live, 'save_keys') as save:
            response = await self.change(new)
            self.assertTrue(response['error'])
            self.assertNotIn('values', response)
            save.assert_not_called()
        self.assertEqual(json.loads(self.path.read_text()), old)
        await self.ws.send_json({'op': 'stop'})
        await self.until(lambda msg: msg.get('armed') is False)
        self.assertEqual((await self.change(new))['values'], new)
        self.assertEqual((await self.reconnect())['values'], new)

    async def test_already_disarmed_but_still_finishing_action_rejects_changes(self):
        self.assertTrue(self.session.interrupted)
        with patch.object(self.session, 'active', 'fineDown'):
            response = await self.change({'fineDown': 'KeyJ'})
            self.assertTrue(response['error'])
            self.assertFalse(self.path.exists())

    async def test_invalid_keys_and_write_errors_leave_saved_keys_intact(self):
        old = {'rollPlus': 'PageUp'}
        self.assertEqual((await self.change(old))['values'], old)
        for invalid in (None, {'wrong': 'KeyW'}, {'manual': 'Escape'},
                        {'close': 'KeyH', 'open': 'KeyH'}):
            with self.subTest(invalid=invalid):
                response = await self.change(invalid)
                self.assertTrue(response['error'])
                self.assertNotIn('values', response)
                self.assertEqual(json.loads(self.path.read_text()), old)
        with patch.object(manual.live, 'save_keys', side_effect=OSError('read only')):
            response = await self.change({'rollPlus': 'ArrowRight'})
            self.assertTrue(response['error'])
            self.assertNotIn('values', response)
        self.assertEqual((await self.reconnect())['values'], old)

    async def test_corrupt_file_reports_fallback_without_overwriting_it(self):
        self.path.parent.mkdir(exist_ok=True)
        self.path.write_text('{broken')
        response = await self.reconnect()
        self.assertEqual(response['type'], 'bindings')
        self.assertEqual(response['values'], {})
        self.assertTrue(response['error'])
        self.assertEqual(self.path.read_text(), '{broken')
        repaired = {'bindings': 'F2'}
        self.assertEqual((await self.change(repaired))['values'], repaired)
        self.assertEqual(await self.reconnect(), {'type': 'bindings', 'values': repaired})
