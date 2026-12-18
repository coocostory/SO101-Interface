"""RUA Space local simulator. No shared controller, serial or webcam imports."""
import argparse
import asyncio
from contextlib import suppress
import math
from pathlib import Path
import socket
import struct
from time import monotonic
import webbrowser

from aiohttp import web, WSMsgType
import cv2
import mujoco
import numpy as np

from . import space_scene as scene
from .space_motion import Motion, pose, STEPS, TIMEOUT

ROOT = Path(__file__).resolve().parents[1]
IDENTITY = 'rua-space-v1'
DEMO = (('down', .050), ('close', None), ('up', .050), ('left', .170),
        ('down', .050), ('open', None), ('up', .050))


class Renderer:
    """Keep all offscreen rendering on the main thread for macOS."""

    def __init__(self, model):
        self._renderer = mujoco.Renderer(model, height=scene.HEIGHT, width=scene.WIDTH)
        self._opt = mujoco.MjvOption()
        self._opt.geomgroup[3:] = 0

    def capture(self, data, name):
        self._renderer.update_scene(data, camera=name, scene_option=self._opt)
        return self._renderer.render()

    def close(self):
        self._renderer.close()


class Viewer:
    def __init__(self, socket):
        self.socket = socket
        self.pending = None
        self.frame_time = 0.
        self.token = 0


class Simulator:
    def __init__(self):
        self.clients = set()
        self.owner = None
        self.last_input = self.sequence = 0
        self.model = scene.make_model()
        self.reset()
        self.renderer = Renderer(self.model)
        self.task = None

    def reset(self):
        self.data = scene.initial(self.model)
        self.motion = Motion(self.model, self.data, scene.OPEN, scene.CLOSE)
        self.owner = None
        self.done_since = None
        self.demo = 0
        self.demo_step = 5
        self.settling = None
        self.fault = ''

    def status(self, viewer):
        q = self.data.qpos[:6]
        point = pose(self.data) * [1000, 1000, 1000, 180/math.pi, 180/math.pi]
        joints = {self.model.joint(i).name: math.degrees(q[i]) for i in range(5)}
        lo, hi = self.model.jnt_range[5]
        joints['gripper'] = (q[5]-lo)*100/(hi-lo)
        jaw = float(np.clip((q[5]-scene.CLOSE)*100/(scene.OPEN-scene.CLOSE), 0, 100))
        cube = self.data.body('cube').xpos * 1000
        return dict(type='space', pose=point.tolist(), joints=joints, jaw=jaw,
                    cube=cube.tolist(), goal=[float(v)*1000 for v in scene.GOAL],
                    success=self.done_since is not None and self.data.time-self.done_since >= .25,
                    active=self.motion.active, other=self.owner not in (None, viewer),
                    demo=self.demo, notice=self.motion.notice, error=self.fault)

    def capture(self):
        outputs = []
        for name in ('wrist_cam', 'third'):
            rgb = self.renderer.capture(self.data, name)
            ok, jpg = cv2.imencode('.jpg', cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR),
                                    [cv2.IMWRITE_JPEG_QUALITY, 88])
            if not ok:
                raise ValueError('MuJoCo camera encoding failed')
            outputs.append(jpg.tobytes())
        self.sequence += 1
        return struct.pack('!II', self.sequence, len(outputs[0])) + b''.join(outputs)

    def stop(self, notice=''):
        self.motion.stop(notice)
        self.demo = 0
        self.owner = None

    def next_segment(self):
        if self.demo == len(DEMO) or self.motion.notice:
            self.stop(self.motion.notice)
            return
        self.motion.segment(*DEMO[self.demo], step=self.demo_step)
        self.demo += 1
        self.settling = None

    def advance(self, steps):
        self.motion.advance(steps)
        if not self.motion.active:
            if not self.demo:
                self.owner = None
            elif self.settling is None:
                self.settling = self.data.time
            elif self.data.time-self.settling >= (.36 if self.demo in (2, 6) else .23):
                self.next_segment()
        if not scene.success(self.data):
            self.done_since = None
        elif self.done_since is None:
            self.done_since = self.data.time

    def command(self, v, msg):
        if not isinstance(msg, dict):
            raise ValueError('Invalid message')
        op = msg.get('op')
        if op == 'ack':
            if v.pending and v.pending[0] == msg.get('frame'):
                v.frame_time = v.pending[1]
                v.pending = None
        elif op == 'stop':
            self.stop('Stopped')
        elif op in ('reset', 'demo'):
            if self.owner not in (None, v):
                raise ValueError('Another window is in control')
            if op == 'demo' and monotonic()-v.frame_time > .65:
                raise ValueError('Waiting for a fresh video frame')
            step = msg.get('step', 5)
            if type(step) is not int or step not in STEPS:
                raise ValueError('Invalid direction or speed')
            self.reset()
            if op == 'demo':
                self.owner = v
                self.demo_step = step
                self.next_segment()
        elif op == 'cancel':
            if self.owner is v:
                self.stop()
        elif op in ('press', 'renew', 'release'):
            key = msg.get('id')
            if type(key) is not int or key <= 0:
                raise ValueError('Invalid gesture ID')
            if op == 'press':
                if self.fault:
                    raise ValueError('Reset the scene to continue')
                if self.owner not in (None, v):
                    raise ValueError('Another window is in control')
                if key <= v.token or monotonic()-v.frame_time > .65:
                    raise ValueError('Waiting for a fresh video frame')
                if self.demo:
                    self.stop()
                self.motion.press(msg.get('dir'), msg.get('step'))
                self.last_input = monotonic()
                v.token = key
                self.owner = v
            elif self.owner is v and key == v.token and not self.demo:
                if op == 'release':
                    self.motion.release()
                    if not self.motion.active:
                        self.owner = None
                elif self.motion.held:
                    self.last_input = monotonic()
                    self.motion.renew()
        else:
            raise ValueError('Unknown command')

    async def websocket(self, request):
        if request.headers.get('Origin') != 'http://' + request.host:
            raise web.HTTPForbidden()
        ws = web.WebSocketResponse(max_msg_size=1024, heartbeat=5, compress=False)
        await ws.prepare(request)
        v = Viewer(ws)
        self.clients.add(v)
        try:
            async for event in ws:
                if event.type != WSMsgType.TEXT:
                    break
                try:
                    self.command(v, event.json())
                except (ValueError, TypeError) as exc:
                    if self.owner is v:
                        self.stop()
                    await ws.send_json(dict(type='error', error=str(exc)))
        finally:
            self.clients.discard(v)
            if self.owner is v:
                self.stop()
        return ws

    async def loop(self):
        last = video = state = monotonic()
        h = self.model.opt.timestep
        while True:
            if not self.clients:
                await asyncio.sleep(.03)
                last = video = state = monotonic()
                continue
            now = monotonic()
            if self.owner and (now-self.owner.frame_time > .65 or
                               (self.motion.held and now-self.last_input > TIMEOUT)):
                self.stop('Stopped · Lost input or video')
            try:
                steps = int((now-last)/h)
                if steps > 0 and not self.fault:
                    self.advance(min(steps, round(.08/h)))
                    last += steps*h
                if now >= state:
                    state = now + .025
                    for v in tuple(self.clients):
                        with suppress(ConnectionError):
                            await v.socket.send_json(self.status(v))
                if now >= video and not self.fault:
                    targets = [v for v in self.clients if v.pending is None]
                    if targets:
                        packet = self.capture()
                        for v in targets:
                            v.pending = self.sequence, now
                            with suppress(ConnectionError):
                                await v.socket.send_bytes(packet)
                    video = max(now, video + .04)
            except Exception as exc:
                self.stop()
                self.fault = str(exc) or 'Simulation interrupted. Reset the scene.'
                state = now + .1
            await asyncio.sleep(.002)

    async def start(self, app):
        self.task = asyncio.create_task(self.loop())

    async def close(self, app):
        if self.task:
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task
        for v in tuple(self.clients):
            await v.socket.close()
        self.renderer.close()


def make_app(port):
    @web.middleware
    async def local(request, handler):
        if request.host != f'127.0.0.1:{port}':
            raise web.HTTPForbidden()
        return await handler(request)

    app = web.Application(middlewares=[local])
    sim = Simulator()
    assets = {f'/{s}': ROOT/'space'/s for s in ('app.css', 'app.js', 'language.js', 'icons.svg')}
    assets.update({'/space': ROOT/'space/index.html', '/icon.svg': ROOT/'axis/icon.svg',
                   '/model.js': ROOT/'axis/model.js'})
    for name in ('three.core.min.js', 'three.module.min.js', 'so101-lite.bin'):
        assets['/model/'+name] = ROOT/'axis/model'/name

    async def static(request):
        return web.FileResponse(assets[request.path], headers={
            'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
            'Content-Security-Policy': f"default-src 'self'; connect-src 'self' ws://127.0.0.1:{port}; "
                                       "object-src 'none'; frame-ancestors 'none'; base-uri 'none'"})

    async def identify(request):
        return web.Response(text=IDENTITY)

    async def index(request):
        raise web.HTTPFound('/space')

    for route in assets:
        app.router.add_get(route, static)
    app.router.add_get('/', index)
    app.router.add_get('/simulation-id', identify)
    app.router.add_get('/space-feed', sim.websocket)
    app.on_startup.append(sim.start)
    app.on_shutdown.append(sim.close)
    return app


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8103,
                        help='Loopback port, or 0 to allocate a free port')
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args()
    if args.port and (not 1024 <= args.port <= 65535 or args.port in (8101, 8102, 8116)):
        parser.error('Choose a dedicated simulator port such as 8103')

    # Keep the socket bound from port allocation through the server handoff.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(('127.0.0.1', args.port))
        port = listener.getsockname()[1]
        url = f'http://127.0.0.1:{port}/space'
        app = make_app(port)

        def ready(_):
            print(f'RUA Space simulator at {url}', flush=True)
            if not args.no_browser:
                asyncio.get_running_loop().call_later(.5, webbrowser.open, url)

        web.run_app(app, sock=listener, print=ready)
