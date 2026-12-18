"""Manual RUA Space on the local SO-101. Preview until the user enables control.

No simulator, preprogrammed moves, torque switching or automatic resumption.
"""
import asyncio
import contextlib
from collections import deque
import json
import math
import os
from pathlib import Path
import secrets
import signal
import struct
import threading
import time
from datetime import datetime

from aiohttp import web, WSMsgType
import numpy as np

from arm import Arm
import camera
import aux_camera
import joints
from space_keys import load_keys, save_keys
from space_live_ik import AtLimit, JogPath, translate
from space_precision import HEIGHT, PRECISION, TRIMS, WRIST, PrecisionPath

ROOT = Path(__file__).resolve().parent
ORIGIN = 'http://127.0.0.1:8116'
VECTORS = dict(forward=(1,0,0), back=(-1,0,0), left=(0,1,0),
               right=(0,-1,0), up=(0,0,1), down=(0,0,-1))
GRIP = ('open', 'close')
DIRECTIONS = set(VECTORS) | set(GRIP) | TRIMS
# Tap steps in mm and jaw percentage points, hold feed in mm/s. Joint
# rates are normalized command units/s, independent of the sample rate.
SPEEDS = {
    'slow':   dict(step=5,  gripStep=5,  feed=25.,  rate=8.,  gripRate=5.),
    'normal': dict(step=10, gripStep=10, feed=50.,  rate=16., gripRate=8.),
    'fast':   dict(step=20, gripStep=20, feed=100., rate=32., gripRate=16.),
}
DEFAULT_SPEED = 'normal'
# The shared control profile uses 8 as its standard rate. A lower local
# setting caps every gear. Neither this threshold nor fine jogs follow gears.
STANDARD_RATE = 8.
PRECISION_RATE = 4.
# Live holds have their own scheduler. The shared 25 Hz setting still applies
# to taps. Keep any slower local configuration in both modes.
HOLD_HZ = 50


def require(valid, error):
    if not valid:
        raise ValueError(error)


def speed_config(speed):
    require(isinstance(speed, str) and speed in SPEEDS, '未知速度档')
    return SPEEDS[speed]


def plan(arm, state, direction, speed=DEFAULT_SPEED):
    config = speed_config(speed)
    arm.ready(state)
    if direction in TRIMS:
        return PrecisionPath(arm, state, direction, PRECISION_RATE).tap(state)
    if direction in GRIP:
        lo, hi = joints.bounds(arm, 'gripper')[:2]
        start = state['goal']['gripper']
        change = config['gripStep'] * (1 if direction == 'open' else -1)
        value = min(hi, max(lo, start + change))
        if value == start:
            raise AtLimit('夹爪已到校准行程端点，可直接反向调节')
        return {'gripper': value}
    require(direction in VECTORS, '未知方向')
    return translate(arm, state, VECTORS[direction], config['step'])


class Hold:
    """One press. Only matching heartbeats on newly displayed frames renew it."""
    TIMEOUT = .24

    def __init__(self, ident, frame):
        self.id = ident
        self.frame = frame
        self.deadline = time.monotonic() + self.TIMEOUT
        self.ended = threading.Event()

    def renew(self, frame):
        now = time.monotonic()
        if not self.ended.is_set() and frame > self.frame and now < self.deadline:
            self.deadline = now + self.TIMEOUT
            self.frame = frame

    def active(self):
        if self.ended.is_set():
            return False
        require(time.monotonic() < self.deadline, '长按信号中断，已停止')
        return True


def execute(arm, direction, expected, guard, speed=DEFAULT_SPEED, *, hold=None, publish=None):
    """One serial worker per gesture. A hold never queues additional steps."""
    guard()
    config = speed_config(speed)
    s = arm._feedback()
    require(s['goal'] == expected['goal'], '外部目标发生变化，请重新观察')
    health = arm._check_health()
    hz = min(25, arm.control['hz'])
    if hold and hz == 25:
        hz = HOLD_HZ
    period = 1 / hz
    rate = config['gripRate' if direction in GRIP else 'rate']
    if arm.control['max_speed'] < STANDARD_RATE:
        rate = min(rate, arm.control['max_speed'])
    before = sent = s['goal']
    target = {}
    last_command = {}
    require(direction in DIRECTIONS, '未知方向')
    trim = None
    if direction in TRIMS:
        # Always use fine feed even if the last large move used fast mode.
        trim = PrecisionPath(arm, s, direction, min(arm.control['max_speed'], PRECISION_RATE))
        rate = trim.rate
    if hold and trim:
        jog = trim
    elif hold:
        vector = VECTORS[direction] if direction in VECTORS else (1 if direction=='open' else -1)
        jog = JogPath(arm, s, vector, config['feed'], rate)
    else:
        target = trim.tap(s) if trim else plan(arm, s, direction, speed)
        travel = max(abs(target[j]-before[j]) for j in target)
        steps = max(1, math.ceil(travel/(rate*period)))
        if direction in HEIGHT:
            steps = max(steps, math.ceil(PRECISION['step']/(PRECISION['feed']*period)))

    actual = s
    last = due = last_motion = time.monotonic()
    health_due = last + .12
    measured = s['position']
    intervals = deque(maxlen=4096)
    writes = 0
    contact = False
    limit = None
    while hold is None or hold.active():
        guard()
        if writes:
            actual = arm._feedback()
        # Verify the target register, independent of mechanical tracking error.
        require(max(abs(v-actual['goal'][j]) for j,v in sent.items()) < .11, '指令回读异常')
        if hold and hold.ended.is_set():
            break
        if publish:
            publish(actual)
        if hold:
            if any(actual['position'][j] != measured[j] for j in jog.names):
                measured = actual['position']
                last_motion = time.monotonic()
            require(time.monotonic()-last_motion < 1., '持续发送时编码器未变化，请检查机械臂')
        # With the faster jaw, sample contact before every closing command.
        if (direction == 'close' and writes) or (hold and time.monotonic() >= health_due) or (not hold and writes % 4 == 3):
            health = arm._check_health()
            health_due = time.monotonic() + .12
        if direction == 'close' and abs(health['Present_Load']['gripper']) > 230:
            contact = True
            break
        if hold:
            try:
                next_goal = jog.advance(actual, period)
            except AtLimit as exc:
                if not writes:
                    raise
                limit = str(exc)
                break
            # Schedule the write itself, rather than the start of a variable
            # duration read/IK pass. No catch-up bursts following slow I/O.
            slack = due - time.monotonic()
            if slack > 0 and hold.ended.wait(slack):
                break
        else:
            k = writes + 1
            if trim:
                next_goal = trim.sample(k/steps)
            else:
                next_goal = target if k == steps else {
                    j:before[j]+(target[j]-before[j])*k/steps for j in target}
        # Esc can arrive inside the IK pass, including on an overrun with
        # no wait. Finish the partial record before the disarmed guard runs.
        if hold and hold.ended.is_set():
            break
        for j, value in next_goal.items():
            lo, hi = joints.bounds(arm, j)[:2]
            require(math.isfinite(value) and lo <= value <= hi, f'{j} 目标超出校准行程')
        require(time.monotonic()-last < .16, '串口响应超时')
        guard()
        if hold and not hold.active():
            break
        stamp = time.monotonic()
        if writes:
            intervals.append((stamp-last)*1000)
        last = stamp
        arm._bus.sync_write('Goal_Position', next_goal)
        last_command = next_goal
        writes += 1
        sent = before | next_goal
        if hold:
            due = max(due + period, last + .90 * period)
            # Leave up to 14 ms for fresh encoder/mode/health reads and IK.
            slack = due - min(.014, .7*period) - time.monotonic()
            if slack > 0 and hold.ended.wait(slack):
                break
        else:
            time.sleep(period)
            if k == steps:
                break
    if hold is None:
        time.sleep(.19)
    final = arm._feedback()
    require(max(abs(v-final['goal'][j]) for j,v in sent.items()) < .11, '结束时目标变化')
    end_health = arm._check_health()
    change = np.asarray(arm.xyz(final['position'])) - arm.xyz(s['position'])
    if direction in GRIP:
        along = (final['position']['gripper']-s['position']['gripper'])*(1 if direction=='open' else -1)
    elif direction in HEIGHT:
        along = float(change[2]) * HEIGHT[direction]
    elif direction in WRIST:
        joint, sign = WRIST[direction]
        along = (final['position'][joint]-s['position'][joint])*joints.bounds(arm, joint)[2]*sign
    else:
        along = float(change @ VECTORS[direction])
    timing = dict(targetHz=hz)
    if intervals:
        timing.update(writeHz=round(1000*len(intervals)/sum(intervals),2),
                      p95Ms=round(float(np.percentile(intervals,95)),2),
                      maxMs=round(max(intervals),2))
    unit = '°' if direction in WRIST else '%' if direction in GRIP else 'mm'
    return dict(direction=direction, speed='precision' if trim else speed,
                profile=PRECISION if trim else config,
                rate=rate, before=s, after=final, alongUnit=unit,
                requested=last_command if hold else target, health=end_health,
                contact=contact, limit=limit, writes=writes,
                timing=timing, displacement=change.tolist(), along=along)


class ManualSession:
    def __init__(self,arm,aux_id=None):
        self.arm,self.aux_id=arm,aux_id
        self.key=secrets.token_hex(16)
        self.keys_path=ROOT/'.local'/'space-live-keys.json'
        self.folder=ROOT/'data'/'verification'/datetime.now().strftime('Space-Live-%Y%m%d-%H%M%S')
        self.folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.events=(self.folder/'events.jsonl').open('a',buffering=1)
        self.client=self.task=self.state=self.pending=None
        self.active=self.hold=None
        self.latest={}
        self.seq=self.count=self.acked=self.last_ack=0
        self.acks={}
        self.notice='请确认运动范围内无人且无障碍，再点击「开启控制」'
        self.interrupted=True
        self.started=time.monotonic()
        self.probe_at=0.
        self.after_frame=0.
        self.lastgoal=None
        self.last_owner=time.monotonic()

    def log(self,kind,**fields):
        row=dict(t=round(time.monotonic()-self.started,4),kind=kind,**fields)
        print(json.dumps(row,ensure_ascii=False),file=self.events)

    def revoke(self,reason):
        self.interrupted=True
        if self.hold:
            self.hold.ended.set()
        self.notice=reason
        self.log('disarmed',reason=reason)

    def live(self):
        now=time.monotonic()
        return ('wrist' in self.latest and now-self.latest['wrist'].captured_at < .32
                and (not self.aux_id or ('aux' in self.latest and now-self.latest['aux'].captured_at < .42))
                and now-self.last_ack<.45 and self.client and not self.client.closed)

    def guard(self):
        require(not self.interrupted and not (self.folder/'STOP').exists(), '已停止')
        require(self.live(), '画面已中断，停止发送')

    def snapshot(self, tag):
        self.log('observation',tag=tag,state=self.state,
                 xyz=self.arm.xyz(self.state['position']) if self.state else None)

    def enable(self, frame):
        require(self.state and self.acknowledged(frame) and self.live(), '请等待新的相机画面')
        require(not self.active and not (self.task and not self.task.done()), '请等待动作结束')
        require(not (self.folder/'STOP').exists(), '已停止，请检查现场')
        require(self.interrupted, '控制已经开启')
        new = self.arm._feedback()
        require(new['goal'] == self.state['goal'], '外部目标发生变化，请重新检查')
        self.arm._check_health()
        require(self.live(), '画面中断，请重新检查')
        self.interrupted = False
        self.after_frame = time.monotonic()
        self.notice = '已开启 · 点按一步，长按连续运动，松开停止 · Esc 停止控制'
        self.log('manual_enable')

    def acknowledged(self, frame):
        if type(frame) is not int:
            return False
        stamp = self.acks.get(frame, 0)
        return stamp > self.after_frame and time.monotonic() - stamp < .4

    async def read_camera(self, name, factory):
        while True:
            try:
                async with contextlib.aclosing(factory()) as feed:
                    async for img in feed:
                        self.latest[name]=img
                raise camera.CameraError('相机连接已中断')
            except Exception as exc:
                self.latest.pop(name,None)
                self.revoke(f'{exc} · 等待重连，请重新开启控制')
                await asyncio.sleep(2)

    def status(self):
        values=joints.telemetry(self.arm,self.state)
        angles={j:d['value'] for j,d in values.items()}
        pitch=90-sum(angles[j] for j in self.arm.names[1:4])
        xyz=self.arm.xyz(self.state['position'])
        enabled=bool(self.live() and not self.interrupted and self.last_ack>self.after_frame)
        return dict(type='live', armed=not self.interrupted, enabled=enabled, busy=self.active is not None,
                    holdId=self.hold.id if self.hold and self.active else None,
                    speeds=SPEEDS,precision=PRECISION,step=SPEEDS[DEFAULT_SPEED]['step'],
                    gripStep=SPEEDS[DEFAULT_SPEED]['gripStep'],active=self.active,
                    pose=[*xyz,pitch,angles['wrist_roll']],joints=angles,
                    jaw=angles['gripper'],notice=self.notice,aux=bool(self.aux_id),count=self.count)

    async def monitor(self):
        last_state=last_send=last_image=last_capture=0.
        while True:
            await asyncio.sleep(.007)
            now=time.monotonic()
            if self.active is None and now-last_state>.09:
                try:
                    new=self.arm._feedback()
                    if self.lastgoal and new['goal']!=self.lastgoal:
                        self.revoke('外部目标变化，需重新核对')
                    self.state=new
                    self.lastgoal=new['goal']
                    if now-self.probe_at>1:
                        self.probe_at=now
                        self.log('check',health=self.arm._check_health(),state=new)
                    last_state=now
                except Exception as exc:
                    self.revoke(str(exc))
                    self.state=None
                    raise
            if not self.interrupted and (self.folder/'STOP').exists():
                self.revoke('已停止')
            if not self.interrupted and not self.live():
                self.revoke('画面中断 · 恢复后请重新开启控制')
            ws=self.client
            if ws is None or ws.closed:
                continue
            try:
                if self.state and now-last_send>(.036 if self.active else .075):
                    await ws.send_json(self.status())
                    last_send=now
                if self.pending and now-self.pending[1]>.9:
                    self.pending=None
                if 'wrist' in self.latest and now-last_image>.030 and not self.pending:
                    a=self.latest['wrist']
                    b=self.latest.get('aux',b'')
                    # JPEG encoding can take longer than one frame. Compare
                    # capture times to each other, not to the last send time.
                    if a.captured_at<=last_capture or now-a.captured_at>.3:continue
                    self.seq+=1
                    self.pending=(self.seq,a.captured_at)
                    await ws.send_bytes(struct.pack('!II',self.seq,len(a))+a+b)
                    last_image=now
                    last_capture=a.captured_at
            except ConnectionError:
                self.revoke('窗口连接中断')

    def observe(self,hold,state):
        # The serial lane alone reads hardware. Update the model and telemetry
        # on the event loop even while a single gesture lasts many seconds.
        if self.hold is hold:
            self.state=state
            self.lastgoal=state['goal']

    async def perform(self,direction,speed,hold=None):
        self.active=direction
        self.count+=1
        tag=f'{self.count:03d}-{direction}'
        self.snapshot(tag+'-start')
        self.log('start',count=self.count,direction=direction,
                 speed='precision' if direction in TRIMS else speed,
                 holdId=hold.id if hold else None)
        loop=asyncio.get_running_loop()
        def publish(state):
            loop.call_soon_threadsafe(self.observe,hold,state)
        try:
            record=await asyncio.to_thread(execute,self.arm,direction,self.state,self.guard,speed,
                                           hold=hold,publish=publish if hold else None)
            self.state=record['after']
            self.lastgoal=self.state['goal']
            self.log('result',count=self.count,**record)
            if not self.interrupted:
                if record['limit']:
                    self.notice=record['limit']
                elif record['contact']:
                    self.notice='夹爪检测到负载，已停止闭合'
                elif direction in GRIP:
                    self.notice=f"动作 {self.count} · 夹爪开度 {self.state['position']['gripper']:.1f}%"
                elif direction in WRIST:
                    name = joints.LABELS[WRIST[direction][0]]
                    self.notice=f"{name} · 沿所选方向实测转动 {record['along']:.1f}°"
                elif direction in HEIGHT:
                    x, y, _ = record['displacement']
                    self.notice=f"沿所选方向估算移动 {record['along']:.1f} mm · 水平偏移 {math.hypot(x,y):.1f} mm"
                else:
                    self.notice=f"动作 {self.count} · 沿所选方向估算移动 {record['along']:.1f} mm"
        except AtLimit as exc:
            if not self.interrupted:
                self.notice=str(exc)
            self.log('limit',direction=direction,speed=speed,reason=str(exc))
        except Exception as exc:
            # A cancelled write may have landed after the last feedback frame.
            # Preserve the actual stop reason when the idle poll resynchronizes.
            self.lastgoal=None
            self.revoke(str(exc))
            self.log('failed',direction=direction,error=str(exc))
        finally:
            self.after_frame=time.monotonic()
            if hold:
                hold.ended.set()
                self.hold=None
            else:
                await asyncio.sleep(.12)
            self.snapshot(tag+'-end')
            self.active=None

    async def dispatch(self,request):
        if request.headers.get('Origin')!=ORIGIN or not secrets.compare_digest(request.query.get('key',''),self.key):
            raise web.HTTPForbidden()
        if self.client is not None:
            raise web.HTTPConflict()
        ws=web.WebSocketResponse(max_msg_size=1024, heartbeat=4, compress=False)
        self.client=ws
        try:
            # The native window has an ephemeral WebKit data store. Only the
            # authenticated local owner can read or change its key bindings.
            try:
                bindings=dict(type='bindings',values=load_keys(self.keys_path))
            except (OSError, ValueError):
                bindings=dict(type='bindings',values={},error='无法读取键位，已载入默认设置')
            await ws.prepare(request)
            await ws.send_json(bindings)
            self.pending=None
            self.last_ack=0
            self.acks.clear()
            last_hold_id=0
            self.log('connected')
            async for event in ws:
                if event.type!=WSMsgType.TEXT: break
                msg=event.json()
                op=msg.get('op')
                if op=='ack':
                    if self.pending and self.pending[0]==msg.get('frame'):
                        self.acked,self.last_ack=self.pending
                        self.acks[self.acked]=self.last_ack
                        self.acks.pop(self.acked-12,None)
                        self.pending=None
                elif op in ('keep','release'):
                    hold=self.hold
                    ident=msg.get('id')
                    # A late keep/release for a finished gesture is inert.
                    if hold and type(ident) is int and ident==hold.id:
                        if op=='release':
                            hold.ended.set()
                        elif self.acknowledged(msg.get('frame')) and self.live():
                            hold.renew(msg['frame'])
                elif op in ('stop','cancel'):
                    self.revoke('已停止 · 维持原力矩 · 确认后可重新开启')
                elif op=='bindings':
                    try:
                        require(self.interrupted and not self.active, '请先停止控制')
                        save_keys(self.keys_path,msg.get('values'))
                    except (OSError, ValueError):
                        await ws.send_json(dict(type='bindings',error='保存失败，请确认已停止控制并检查配置目录'))
                    else:
                        await ws.send_json(dict(type='bindings',values=msg['values']))
                elif op=='enable':
                    try:
                        self.enable(msg.get('frame'))
                    except Exception as exc:
                        self.revoke(str(exc))
                        await ws.send_json(dict(type='error',error=str(exc)))
                elif op in ('step','hold'):
                    name=msg.get('dir')
                    ident=msg.get('id')
                    if op=='hold' and (type(ident) is not int or not last_hold_id < ident < 2**53):
                        await ws.send_json(dict(type='error',error='长按编号无效或已过期'))
                        continue
                    speed=msg.get('speed',DEFAULT_SPEED)
                    if not isinstance(speed,str) or speed not in SPEEDS:
                        self.log('rejected',direction=name,speed=speed)
                        await ws.send_json(dict(type='error',error='未知速度档'))
                        continue
                    if (not self.state or self.active or (self.task and not self.task.done())
                            or not self.status()['enabled'] or not self.acknowledged(msg.get('frame'))
                            or not isinstance(name,str) or name not in DIRECTIONS):
                        self.log('rejected',direction=name)
                        await ws.send_json(dict(type='error',error='请检查控制状态并等待动作后的新画面'))
                    else:
                        if op=='hold':
                            last_hold_id=ident
                            self.hold=Hold(ident,msg['frame'])
                        self.task=asyncio.create_task(self.perform(name,speed,self.hold))
                else:
                    self.revoke('无效指令')
        finally:
            self.revoke('窗口已断开')
            self.client=None
            self.last_owner=time.monotonic()
        return ws


def make_app(trial):
    @web.middleware
    async def local(request,handler):
        if 'http://'+request.host != ORIGIN:
            raise web.HTTPForbidden()
        return await handler(request)

    app=web.Application(middlewares=[local])
    paths={'/live':ROOT/'space/live.html','/model.js':ROOT/'axis/model.js'}
    for name in ('live.js','keys.js','app.css','live.css','icons.svg'):
        paths['/'+name]=ROOT/'space'/name
    for name in ('three.core.min.js','three.module.min.js','so101-lite.bin'):
        paths['/model/'+name]=ROOT/'axis/model'/name
    async def static(request):
        return web.FileResponse(paths[request.path],headers={
            'Cache-Control':'no-store','Referrer-Policy':'no-referrer',
            'Content-Security-Policy':"default-src 'self'; connect-src 'self' ws://127.0.0.1:8116; "
                                      "object-src 'none'; frame-ancestors 'none'; base-uri 'none'"})
    for route in paths:
        app.router.add_get(route,static)
    app.router.add_get('/live-feed',trial.dispatch)
    return app


async def serve(arm,aux_id):
    trial=ManualSession(arm,aux_id)
    runner=web.AppRunner(make_app(trial),access_log=None)
    await runner.setup()
    await web.TCPSite(runner,'127.0.0.1',8116).start()
    stop=asyncio.Event()
    loop=asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM,stop.set)
    print('LIVE_URL '+ORIGIN+'/live#'+trial.key,flush=True)
    tasks=[asyncio.create_task(trial.monitor()),
           asyncio.create_task(trial.read_camera('wrist',camera.frames))]
    if aux_id:
        tasks.append(asyncio.create_task(trial.read_camera('aux',lambda:
            camera.capture(aux_camera.BINARY,'--stream',aux_id,disconnected='外部视角已断开'))))
    try:
        while not stop.is_set():
            if trial.client is None and time.monotonic()-trial.last_owner>60:
                break
            if tasks[0].done():
                await tasks[0]
                break
            await asyncio.sleep(.05)
    finally:
        trial.revoke('会话已结束')
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        if trial.task:
            await asyncio.shield(trial.task)
        if trial.client:
            await trial.client.close()
        await runner.cleanup()
        loop.remove_signal_handler(signal.SIGTERM)
        trial.events.close()


def load_settings(path):
    """Read the three deployment settings as plain data, never shell code."""
    if not path.exists():
        return
    names = {'SO101_PORT', 'SO101_CALIBRATION', 'SO101_CAMERA_UID'}
    for line in path.read_text(encoding='utf-8').splitlines():
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        key, sep, value = line.partition('=')
        if not sep or key.strip() not in names:
            raise ValueError('Invalid entry in .env. See .env.example for supported keys.')
        os.environ.setdefault(key.strip(), value.strip())


async def main(with_iphone):
    load_settings(ROOT / '.env')
    camera.wrist_uid()
    uid=None
    if with_iphone:
        choices=[x['id'] for x in await aux_camera.devices() if x['kind']=='iphone']
        require(len(choices)==1,'无法确定外部相机')
        uid=choices[0]
    arm=Arm.from_environment()
    with arm.connect():
        state=arm._feedback()
        arm._check_health()
        print('只读核对通过',arm.xyz(state['position']),flush=True)
        await serve(arm,uid)


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('--manual',action='store_true',required=True)
    parser.add_argument('--iphone',action='store_true')
    asyncio.run(main(parser.parse_args().iphone))
