"""Protocol tests using in-memory pipes. No compiler or hardware is required."""
import asyncio
import io
import json
import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import aux_camera
import camera


def packet(jpeg, age=0):
    timestamp = int((time.monotonic() - age) * 1_000_000)
    return camera.HEADER.pack(len(jpeg), timestamp) + jpeg


class ListCommandTests(unittest.TestCase):
    def test_list_without_uid_only_uses_discovery(self):
        rows = [{"id": "usb", "name": "Camera", "kind": "external"},
                {"id": "phone", "name": "iPhone", "kind": "iphone"}]
        proc = SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(json.dumps(rows).encode(), b"")))
        with (patch.dict(os.environ, SO101_CAMERA_UID=""),
              patch.object(camera, "_compile"),
              patch.object(asyncio, "create_subprocess_exec", return_value=proc) as spawn,
              patch("sys.stdout", new_callable=io.StringIO) as stdout):
            camera.main(["--list"])
        spawn.assert_awaited_once()
        self.assertEqual(spawn.call_args.args, (camera.BINARY, "--list"))
        self.assertEqual(json.loads(stdout.getvalue()), rows)


class CameraTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.proc = SimpleNamespace(
            stdout=asyncio.StreamReader(), stderr=asyncio.StreamReader(),
            returncode=None, kill=Mock(), communicate=AsyncMock(),
        )
        self.enterContext(patch.dict(os.environ, SO101_CAMERA_UID="fake-wrist"))
        self.compile = self.enterContext(patch.object(camera, "_compile"))
        self.spawn = self.enterContext(patch.object(
            asyncio, "create_subprocess_exec", return_value=self.proc,
        ))
        self.frames = camera.frames()
        self.addAsyncCleanup(self.frames.aclose)

    async def test_missing_or_blank_uid_blocks_both_views_before_build_or_spawn(self):
        for value in (None, "", " \t\n"):
            with self.subTest(value=value):
                os.environ.pop("SO101_CAMERA_UID", None)
                if value is not None:
                    os.environ["SO101_CAMERA_UID"] = value
                with self.assertRaisesRegex(camera.CameraError, "SO101_CAMERA_UID"):
                    await anext(camera.frames())
                with self.assertRaisesRegex(camera.CameraError, "SO101_CAMERA_UID"):
                    await aux_camera.devices()
        self.compile.assert_not_called()
        self.spawn.assert_not_awaited()

    async def test_optional_view_excludes_only_the_exact_wrist_uid(self):
        os.environ["SO101_CAMERA_UID"] = "  fake-wrist  "
        rows = [{"id": "fake-wrist", "name": "Camera", "kind": "iphone"},
                {"id": "phone", "name": "Camera", "kind": "iphone"},
                {"id": "usb", "name": "Camera", "kind": "external"}]
        self.proc.returncode = 0
        self.proc.communicate.return_value = json.dumps(rows).encode(), b""
        self.assertEqual(await aux_camera.devices(), rows[1:])
        self.assertEqual(self.spawn.call_args.args, (aux_camera.BINARY, "--list"))

    async def test_discovery_failure(self):
        self.proc.returncode = 1
        self.proc.communicate.return_value = b"", b"framework log"
        with self.assertRaisesRegex(camera.CameraError, "discovery failed"):
            await camera.devices()
        self.proc.returncode = 0
        self.proc.communicate.return_value = b"incomplete JSON", b""
        with self.assertRaisesRegex(camera.CameraError, "invalid JSON"):
            await camera.devices()

    async def test_discovery_timeout_reaps_helper(self):
        self.proc.communicate.side_effect = [TimeoutError(), (b"", b"")]
        with self.assertRaisesRegex(camera.CameraError, "timed out"):
            await camera.devices()
        self.proc.kill.assert_called_once()
        self.assertEqual(self.proc.communicate.await_count, 2)

    async def test_stale_or_future_frames_discarded_and_close_kills_helper(self):
        old = b"\xff\xd8old\xff\xd9"
        current = b"\xff\xd8fresh\xff\xd9"
        self.proc.stdout.feed_data(packet(old, 1) + packet(old, -1) + packet(current))
        self.assertEqual(await anext(self.frames), current)
        self.assertEqual(self.spawn.call_args.args, (camera.BINARY, "--wrist", "fake-wrist"))
        await self.frames.aclose()
        self.proc.kill.assert_called_once()
        self.proc.communicate.assert_awaited_once()

    async def test_timeout_on_missing_frames(self):
        with patch.object(camera, "FRAME_TIMEOUT", .01):
            with self.assertRaisesRegex(camera.CameraError, "lighting"):
                await anext(self.frames)
        self.proc.kill.assert_called_once()

    async def test_reject_incomplete_jpeg_and_bad_size(self):
        for data in [packet(b"bad data"), camera.HEADER.pack(10_000_000, 0)]:
            with self.subTest(data=data), self.assertRaises(camera.CameraError):
                self.proc.stdout.feed_data(data)
                await camera._next_frame(self.proc.stdout)

    async def test_process_error(self):
        self.proc.stdout.feed_eof()
        self.proc.stderr.feed_data(b"framework log\nCAMERA: Permission denied\n")
        self.proc.stderr.feed_eof()
        self.proc.returncode = 1
        with self.assertRaisesRegex(camera.CameraError, "^Permission denied$"):
            await anext(self.frames)
        self.proc.kill.assert_not_called()
        self.spawn.assert_awaited_once()

    async def test_cancel_mid_frame(self):
        self.proc.stdout.feed_data(packet(b"\xff\xd8first\xff\xd9") + camera.HEADER.pack(100, 0))
        await anext(self.frames)
        task = asyncio.create_task(anext(self.frames))
        await asyncio.sleep(0)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.proc.kill.assert_called_once()
        self.proc.communicate.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
