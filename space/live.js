import {setupKeys, setHint} from './keys.js'

const $ = id => document.getElementById(id)
const all = sel => [...document.querySelectorAll(sel)]
const dirs = Object.fromEntries(all('[data-dir]').map(b => [b.dataset.dir, b]))
const precisionButtons = all('[data-precision]')
const speedButtons = all('[data-speed]')
const labels = Object.fromEntries(Object.entries(dirs).map(([dir, button]) =>
  [dir, [...button.childNodes].find(node => node.nodeType === Node.TEXT_NODE && node.textContent.trim()).textContent.trim()]))
function write(el, value) {
  if (el.textContent !== value) el.textContent = value
}
function icon(el, name) {
  if (el.firstChild && el.dataset.icon === name) return
  el.dataset.icon = name
  el.innerHTML = '<svg aria-hidden="true" viewBox="0 0 24 24"><use href="/icons.svg#' + name + '"/></svg>'
}
all('i[data-icon]').forEach(el => icon(el, el.dataset.icon))

let model, socket, state, pending
let speed = 'normal'
const HOLD_MS = 150, KEEP_MS = 60
let gesture = null, nextId = 0
let received = 0, rendered = 0, waitAfter = 0, frame = null
let videoAt = -Infinity, stateAt = -Infinity
let error = '', stopped = false
let blurred = !document.hasFocus()
const keys = setupKeys({
  dirs, labels, speeds:speedButtons, feedback,
  cancel: () => stop('cancel'),
  save: values => send({op:'bindings', values})
})

// Project the base axes with the viewer's camera, independently of arm pose.
const compass = $('compass').getContext('2d')
let lastOrientation
function drawCompass(m) {
  const orientation = [m[0], m[1], m[4], m[5], m[8], m[9]].join(',')
  if (orientation === lastOrientation) return
  lastOrientation = orientation
  const c = compass
  c.clearRect(0, 0, 200, 200)
  c.font = 'bold 29px -apple-system, sans-serif'
  c.textAlign = 'center'
  c.textBaseline = 'middle'
  c.lineWidth = 5
  for (const i of [0, 1, 2].sort((a,b) => m[a*4+2]-m[b*4+2])) {
    const x = m[i*4], y = -m[i*4+1]
    c.strokeStyle = c.fillStyle = ['#ff9085','#78dbb2','#83baff'][i]
    c.beginPath()
    c.moveTo(100,100)
    c.lineTo(100+53*x,100+53*y)
    c.stroke()
    c.beginPath()
    c.arc(100+53*x,100+53*y,6,0,2*Math.PI)
    c.fill()
    const length = Math.max(.001, Math.hypot(x,y))
    const radius = 53+25/length
    c.fillText('XYZ'[i],100+radius*x,100+radius*y)
  }
}
// Smooth the viewer only. Numerical feedback and commands use the raw samples.
// The shared viewer draws at most once per 32 ms, so take a first step now
// and cover the remaining distance within one render interval. Never queue poses.
let drawnPose, targetPose, poseFrame = 0, poseAt = -Infinity
function showPose(joints) {
  if (!model || !joints) return
  const now = performance.now()
  const snap = !drawnPose || now - poseAt > 160 || document.hidden
  poseAt = now
  const names = Object.keys(joints).filter(k => Number.isFinite(joints[k]))
  if (names.every(k => targetPose?.[k] === joints[k])) return
  if (poseFrame) cancelAnimationFrame(poseFrame)
  const from = drawnPose
  targetPose = joints
  function advance() {
    const fraction = snap ? 1 : Math.min(1, .25 + .75 * (performance.now() - now) / 32)
    drawnPose = { ...joints }
    if (fraction < 1) {
      for (const k of names) {
        if (Number.isFinite(from[k])) drawnPose[k] = from[k] + (joints[k] - from[k]) * fraction
      }
    }
    poseFrame = fraction < 1 ? requestAnimationFrame(advance) : 0
    model.update(drawnPose)
  }
  advance()
}
import('./model.js').then(m => m.createModel($('model'), drawCompass)).then(viewer => {
  model = viewer
  showPose(state?.joints)
  $('modelNote').hidden = true
}).catch(error => {
  write($('modelNote'), '无法加载三维视图，请检查 WebGL')
  console.error(error)
})
$('recenter').onclick = () => model?.reset()

for (const camera of all('.camera')) {
  const canvas = camera.querySelector('canvas')
  let angle = 0
  function resize() {
    const box = canvas.parentElement
    const swap = angle%180 !== 0
    canvas.style.width = (swap ? box.clientHeight : box.clientWidth) + 'px'
    canvas.style.height = (swap ? box.clientWidth : box.clientHeight) + 'px'
    canvas.style.transform = 'rotate(' + angle + 'deg)'
  }
  new ResizeObserver(resize).observe(canvas.parentElement)
  camera.querySelector('.rotate').onclick = () => { angle = (angle+90)%360; resize() }
  camera.querySelector('.expand').onclick = e => {
    const expanded = camera.classList.toggle('big')
    e.currentTarget.setAttribute('aria-pressed', String(expanded))
    icon(e.currentTarget.firstElementChild, expanded ? 'minimize' : 'maximize')
  }
}

// A new action requires both the previous result and a newer wrist frame.
// Inputs received while another gesture owns the controls are never queued.
function fresh() {
  const now = performance.now()
  return socket?.readyState === WebSocket.OPEN && frame !== null &&
    now - videoAt < 400 && now - stateAt < 650
}
function profile(name) {
  const config = state?.speeds?.[name]
  return Number.isFinite(config?.step) && config.step > 0 &&
    Number.isFinite(config.gripStep) && config.gripStep > 0 ? config : null
}
function precision(s) {
  const p = s?.precision
  return p && [p.step,p.angle,p.feed,p.angleRate].every(n => Number.isFinite(n) && n > 0) ? p : null
}
function showPrecision(config) {
  for (const el of all('[data-step-mm]')) write(el, config ? config.step + ' mm' : '—')
  for (const el of all('[data-step-deg]')) write(el, config ? config.angle + '°' : '—')
  for (const b of precisionButtons) {
    const hint = !config ? '未收到微调参数' : b.dataset.precision === 'z'
      ? '尽量保持夹爪姿态 · 点按 ' + config.step + ' mm · 长按 ' + config.feed + ' mm/s'
      : '单独调腕，指尖会沿弧线移动 · 点按 ' + config.angle + '° · 长按 ' + config.angleRate + '°/s'
    setHint(b, hint)
  }
}
function showSpeed() {
  for (const button of speedButtons) {
    const choice = button.dataset.speed
    const config = profile(choice)
    button.disabled = !config || !!gesture || !!pending || !!state?.busy || stopped
    button.setAttribute('aria-pressed', String(choice === speed))
    const hint = config ? '点按 ' + config.step + ' mm · 长按目标 ' + config.feed +
      ' mm/s · 夹爪 ' + config.gripStep + '%' : '等待速度参数'
    setHint(button, hint)
  }
  const current = profile(speed)
  write($('step'), String(current?.step ?? '—'))
  write($('plus'), current ? '+' + current.gripStep + '%' : '')
  write($('minus'), current ? '−' + current.gripStep + '%' : '')
}
function canStart(dir) {
  return keys.ready && !document.hidden && !blurred && !pending && !stopped && fresh() &&
    (!dirs[dir]?.dataset.precision || !!precision(state)) &&
    state?.enabled === true && state.busy === false && !!profile(speed) && rendered > waitAfter
}
function feedback() {
  showSpeed()
  const live = fresh()
  const canMove = !gesture && canStart()
  const fine = precision(state)
  const active = state?.active || pending?.dir || gesture?.dir
  const armed = state?.armed === true
  $('manual').disabled = !keys.ready || !armed && (!live || document.hidden || stopped || !!pending || !!state?.busy)
  $('manual').classList.toggle('engaged', armed)
  write($('manual'), armed ? '停止控制' : '开启控制')
  for (const [name, b] of Object.entries(dirs)) {
    // Disabling the pressed element can drop capture before pointerup.
    b.disabled = gesture ? name !== gesture.dir : !canMove || !!b.dataset.precision && !fine
    b.classList.toggle('pressed', gesture?.dir === name && !gesture.holding)
    b.classList.toggle('moving', live && name === active && !!(state?.busy || pending || gesture?.holding))
  }
  $('cameras').classList.toggle('stale', !live)
  let status, note, style = 'warn'
  if (!live) {
    status = socket?.readyState === WebSocket.CLOSED ? '已断开' : '等待反馈'
    note = error || '等待实机反馈和腕部画面…'
    write($('fps'), '')
  } else if (stopped) {
    status = '正在停止'
    note = '已请求停止，请核对实机状态'
  } else if (gesture) {
    status = gesture.holding ? '连续控制' : '已按下'
    const kind = dirs[gesture.dir].dataset.precision
    const hint = kind === 'wrist' ? ' · 指尖沿弧线移动' : kind === 'z' ? ' · 尽量保持夹爪姿态' : ''
    note = labels[gesture.dir] + hint + (gesture.holding ? ' · 松开即停 · Esc 停止控制' : ' · 点按一步 · 长按连续')
    style = 'active'
  } else if (pending || state.busy) {
    status = '执行中'
    note = (labels[active] || '等待动作反馈') + '　·　Esc 停止'
    style = 'active'
  } else if (!profile(speed)) {
    status = '等待档位'
    note = '未收到有效步长，请检查实机连接'
  } else if (!state.enabled) {
    status = '仅预览'
    note = error || state.notice || '确认工作区无人且无障碍，再点击开启控制'
  } else if (blurred || document.hidden) {
    status = '暂停'
    note = '窗口未激活，请先查看实时画面'
  } else if (!canMove) {
    status = '等待新画面'
    note = error || '等待动作后的腕部画面…'
  } else {
    status = '实机控制已开启'
    note = error || state.notice || '点按一步 · 长按连续 · 松开即停 · Esc 停止控制'
    if (!error) style = ''
  }
  $('link').classList.toggle('live', canMove)
  $('link').classList.toggle('busy', style === 'active')
  write($('link'), status)
  $('foot').className = style
  write($('notice'), note)
}
function telemetry(s) {
  if (state?.busy || state?.enabled !== s.enabled || s.busy || stopped ||
      (state && state.count !== s.count)) waitAfter = received
  if (!s.enabled || s.busy || (pending && s.count > pending.count)) pending = null
  // The server can finish at a joint limit while the button remains down.
  // A delayed idle packet from before this hold still has the old count.
  if (gesture && (!s.armed || (!s.busy && (!s.enabled || s.count !== gesture.count)) ||
      (s.busy && (!gesture.holding || s.holdId !== gesture.id)))) clearGesture()
  if (stopped && !s.busy && !s.armed && !s.enabled) stopped = false
  if (s.enabled !== state?.enabled) error = ''
  state = s
  stateAt = performance.now()
  const fine = precision(s)
  if (dirs[gesture?.dir]?.dataset.precision && !fine) stop('cancel')
  showPrecision(fine)
  const values = [s.pose?.[0],s.pose?.[1],s.pose?.[2],s.jaw,s.joints?.wrist_flex,s.joints?.wrist_roll]
  for (const [i,id] of ['x','y','z','jaw','pitch','roll'].entries()) {
    const n = values[i]
    write($(id), !Number.isFinite(n) ? '—' : Math.abs(n) < .05 ? '0.0' : n.toFixed(1))
  }
  write($('count'), String(s.count ?? '—'))
  feedback()
  showPose(s.joints)
}
function send(msg) {
  if (socket?.readyState !== WebSocket.OPEN) return
  socket.send(JSON.stringify(msg))
}
function action(dir) {
  // Precision controls have a fixed increment and rate, independent of gear.
  return dirs[dir].dataset.precision ? {dir, frame} : {dir, frame, speed}
}
function step(dir) {
  if (!dirs[dir] || gesture || !canStart(dir)) return
  pending = {dir, count:state.count}
  error = ''
  waitAfter = received
  feedback()
  send({op:'step', ...action(dir)})
}
function clearGesture() {
  if (!gesture) return
  clearTimeout(gesture.timer)
  clearInterval(gesture.keep)
  gesture = null
}
function begin(dir, source, shift = false) {
  if (gesture || !canStart(dir)) return
  const g = gesture = {id: ++nextId, dir, source, shift, count:state.count, start:performance.now()}
  error = ''
  g.timer = setTimeout(() => {
    if (gesture !== g) return
    if (!canStart(dir)) return stop('cancel')
    g.holding = true
    pending = {dir, count:g.count}
    waitAfter = received
    send({op:'hold', ...action(dir), id:g.id})
    g.keep = setInterval(() => {
      if (gesture !== g) return
      if (!fresh() || blurred || document.hidden) return stop('cancel')
      send({op:'keep', id:g.id, frame})
    }, KEEP_MS)
    feedback()
  }, HOLD_MS)
  feedback()
}
function finish(source, allowTap) {
  const g = gesture
  if (!g || g.source !== source) return
  clearGesture()
  if (!fresh() || blurred || document.hidden) return stop('cancel')
  if (g.holding) {
    send({op:'release', id:g.id})
    waitAfter = received
  } else if (allowTap && performance.now() - g.start < HOLD_MS) {
    step(g.dir)
  }
  feedback()
}
function stop(op) {
  clearGesture()
  waitAfter = received
  stopped = true
  pending = null
  send({op})
  feedback()
}
for (const [dir,b] of Object.entries(dirs)) {
  b.onpointerdown = e => {
    if (!e.isPrimary || e.button !== 0 || gesture || !canStart(dir)) return
    b.setPointerCapture(e.pointerId)
    begin(dir, e.pointerId)
  }
  b.onpointerup = e => finish(e.pointerId, true)
  b.onpointercancel = b.onlostpointercapture = e => finish(e.pointerId, false)
  // Native accessibility activation can send just a click. Pointer clicks
  // already completed on pointerup and must never trigger a second command.
  b.onclick = e => { if (e.detail === 0) step(dir) }
  b.oncontextmenu = e => e.preventDefault()
}
// Speed changes are local to this window. They never start a move or arm control.
for (const button of speedButtons) {
  button.onclick = () => {
    if (button.disabled) return
    speed = button.dataset.speed
    feedback()
  }
}
$('stop').onclick = () => stop('stop')
function toggleControl(e) {
  if (!e.isTrusted || !keys.ready || $('manual').disabled) return
  if (state?.armed) return stop('stop')
  if (gesture || pending || !fresh() || document.hidden || !document.hasFocus() || state?.busy) return
  blurred = false
  error = ''
  waitAfter = received
  send({op:'enable', frame})
}
$('manual').onclick = toggleControl
window.addEventListener('keydown', e => {
  if (!e.isTrusted) return
  if (keys.open) return keys.record(e)
  if (e.code === 'Escape' || e.key === 'Escape') {
    e.preventDefault()
    if (!e.repeat) stop('stop')
    return
  }
  if (e.target.isContentEditable || e.target.matches?.('input,textarea,select')) return
  const activation = ['Enter','NumpadEnter','Space'].includes(e.code)
  if (e.ctrlKey || e.metaKey || e.altKey || e.isComposing || !keys.ready ||
      document.hidden || blurred || !document.hasFocus()) {
    if (activation) e.preventDefault()
    return
  }
  const button = keys.resolve(e)
  // A user binding takes precedence over native Enter / Space activation.
  const dir = button?.dataset.dir || (!button && !e.shiftKey && activation && e.target.dataset?.dir)
  if (!button && !dir) {
    if (activation && (e.repeat || e.shiftKey)) e.preventDefault()
    return
  }
  e.preventDefault()
  if (e.repeat || button?.disabled) return
  if (dir) return begin(dir, e.code, e.shiftKey)
  if (button === $('manual')) return toggleControl(e)
  // Do not expand an absent camera, or a panel hidden by the other view.
  if (button.getClientRects().length) button.click()
})
window.addEventListener('keyup', e => {
  if (!e.isTrusted) return
  if (gesture?.source === e.code || (gesture?.shift && e.code.startsWith('Shift') && !e.shiftKey)) {
    e.preventDefault()
    finish(gesture.source, true)
  }
})
function pause() {
  if (!blurred || state?.busy || pending || gesture) {
    blurred = true
    stop('cancel')
  }
}
function resume() {
  blurred = !document.hasFocus()
  waitAfter = received
  feedback()
}
window.addEventListener('blur', pause)
window.addEventListener('focus', resume)
window.addEventListener('pagehide', pause)
document.addEventListener('visibilitychange', () => document.hidden ? pause() : resume())
setInterval(() => {
  if (!fresh()) {
    if ((gesture || pending || state?.busy || state?.armed) && !stopped) stop('cancel')
    feedback()
  }
}, KEEP_MS)

const cameras = ['wrist','third'].map(id => $(id).getContext('2d', {alpha:false}))
let frames = 0, start = performance.now()
async function video(data) {
  const arrival = performance.now()
  const serial = ++received
  const header = new DataView(data)
  const seq = header.getUint32(0)
  const split = 8 + header.getUint32(4)
  if (split <= 8 || split > data.byteLength) throw Error('无效的腕部画面')
  const parts = [data.slice(8,split)]
  if (data.byteLength > split) parts.push(data.slice(split))
  const images = await Promise.all(parts.map(b =>
    createImageBitmap(new Blob([b], {type:'image/jpeg'}))))
  try {
    if (serial <= rendered || socket.readyState !== WebSocket.OPEN) return
    images.forEach((img,i) => {
      const ctx = cameras[i]
      ctx.drawImage(img, 0, 0, ctx.canvas.width, ctx.canvas.height)
    })
    const second = images.length === 2
    if (!second && !$('auxPanel').hidden) {
      for (const panel of all('.camera.big')) {
        panel.classList.remove('big')
        const expand = panel.querySelector('.expand')
        expand.setAttribute('aria-pressed','false')
        icon(expand.firstElementChild,'maximize')
      }
    }
    $('auxPanel').hidden = !second
    send({op:'ack', frame:seq})
    frame = seq
    videoAt = arrival
    rendered = serial
    frames++
    if (arrival - start >= 1000) {
      write($('fps'), Math.round(frames * 1000 / (arrival - start)) + ' FPS')
      start = arrival
      frames = 0
    }
    feedback()
  } finally {
    images.forEach(img => img.close())
  }
}
function connect() {
  const key = location.hash.slice(1)
  if (!key) {
    error = '未收到本次实机测试的连接凭据'
    return
  }
  const url = new URL('/live-feed', location.origin)
  url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
  url.searchParams.set('key', key)
  socket = new WebSocket(url)
  socket.binaryType = 'arraybuffer'
  socket.onmessage = e => {
    if (typeof e.data !== 'string') {
      video(e.data).catch(() => {
        error = '画面解码中断，已请求停止'
        stop('cancel')
        socket.close()
      })
      return
    }
    const s = JSON.parse(e.data)
    if (s.type === 'bindings') keys.receive(s)
    else if (s.type === 'live') telemetry(s)
    else if (s.type === 'error') {
      if (gesture?.holding) send({op:'release', id:gesture.id})
      clearGesture()
      pending = null
      error = s.error || '动作未执行，请检查实机反馈'
      waitAfter = received
      feedback()
    }
  }
  socket.onclose = () => {
    clearGesture()
    pending = null
    state = null
    frame = null
    error ||= '实机连接断开，请检查设备并重新打开 APP'
    keys.disconnect()
    feedback()
  }
}
connect()
feedback()
