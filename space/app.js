import {applyLanguage, english, preference, save, t} from './language.js'

const $ = id => document.getElementById(id)
const all = sel => [...document.querySelectorAll(sel)]
const dirs = Object.fromEntries(all('[data-dir]').map(b => [b.dataset.dir, b]))
const speeds = all('[data-step]')
const outputs = ['x','y','z','pitch','roll','jaw'].map($)
const hotkeys = { KeyW: 'forward', KeyS: 'back', KeyA: 'left', KeyD: 'right', KeyE: 'up', KeyQ: 'down' }
const phases = ['', 'Lower over the cube', 'Grasp the cube', 'Lift the cube', 'Move left over the ring', 'Lower the cube', 'Release the cube', 'Raise the gripper']
const labels = Object.fromEntries(Object.entries(dirs).map(([dir, button]) =>
  [dir, button.firstElementChild.nextSibling.textContent.trim()]))
function write(el, value) {
  if (el.textContent !== value) el.textContent = value
}
function icon(el, name) {
  if (el.firstChild && el.dataset.icon === name) return
  el.dataset.icon = name
  el.innerHTML = '<svg aria-hidden="true" viewBox="0 0 24 24"><use href="/icons.svg#' + name + '"/></svg>'
}
all('i[data-icon]').forEach(el => icon(el, el.dataset.icon))

let model, state, socket, input, token = 0, step = preference('step', '5') === '10' ? 10 : 5
let frameAt = -Infinity, stateAt = -Infinity, frameCount = 0, lastFPS = 0
let message = '', messageUntil = 0
function send(op, props) {
  if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({op, ...props}))
}
const fresh = () => performance.now() - Math.min(frameAt, stateAt) < 570
const ready = () => fresh() && !state?.error && !state?.other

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
import('./model.js').then(m => m.createModel($('model'), drawCompass)).then(viewer => {
  model = viewer
  if (state) model.update(state.joints)
  $('modelNote').hidden = true
}).catch(error => {
  write($('modelNote'), t('3D view unavailable. Check WebGL.'))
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

function telemetry(s) {
  model?.update(s.joints)
  const values = [...s.pose, s.jaw]
  outputs.forEach((el, i) =>
    write(el, Math.abs(values[i]) < .05 ? '0.0' : values[i].toFixed(1)))
  const distance = Math.hypot(s.cube[0]-s.goal[0], s.cube[1]-s.goal[1])
  write($('cubeInfo'), t('Lift') + ' ' + Math.max(0, Math.round(s.cube[2]-s.goal[2])) + ' mm　' + t('To target') + ' ' + Math.round(distance) + ' mm')
  $('task').classList.toggle('done', s.success)
  icon($('task').firstElementChild, s.success ? 'circle-check' : 'focus-2')
  write($('task').lastElementChild, t(s.success ? 'Success · Cube in the ring' : 'Place the cube in the teal ring'))
  $('demo').classList.toggle('playing', !!s.demo)
  icon($('demo').firstElementChild, s.demo ? 'player-stop' : 'player-play')
  write($('demo').lastElementChild, t(s.demo ? 'Stop demo' : 'Run demo'))
  feedback()
}
function feedback() {
  const s = state, live = fresh() && !s?.error
  const canMove = live && !s?.other
  $('link').classList.toggle('live', live)
  write($('link'), t(live ? 'MuJoCo Sim' : s?.error ? 'Simulation error' : 'Connecting…'))
  $('reset').disabled = !s || s.other
  $('demo').disabled = !canMove
  for (const b of speeds) b.disabled = !!s?.demo
  for (const [name, button] of Object.entries(dirs)) {
    button.disabled = !canMove
    button.classList.toggle('moving', live && name === s.active)
  }
  let note = 'Tap to step · Hold to move · Release or press Esc to stop', style = ''
  if (s?.error || !live || s?.other || performance.now() < messageUntil || s?.notice) {
    style = 'warn'
    note = s?.error || (!live ? 'Waiting for local MuJoCo video…' : s.other ? 'Another window is in control' :
      performance.now() < messageUntil ? message : s.notice)
  } else if (s.demo || s.active) {
    style = 'active'
    const action = s.demo ? t('Demo') + ' ' + s.demo + ' / 7　' + t(phases[s.demo]) :
      t(labels[s.active]) + (english() ? '' : '中')
    note = action + '　·　' + t('Esc to stop')
  } else if (s.success) {
    style = 'done'
    note = 'Success · Press Reset to try again'
  }
  $('foot').className = style
  write($('notice'), t(note))
}
function clearInput() {
  if (input) dirs[input.dir].classList.remove('pressed')
  input = null
}
function interrupt(op = 'cancel') {
  clearInput()
  send(op, op === 'demo' ? {step} : {})
}
function press(dir, source) {
  if (!ready()) return
  if (input) interrupt()
  messageUntil = 0
  input = {dir, source, id: ++token}
  dirs[dir].classList.add('pressed')
  send('press', {dir, id:token, step})
}
function release(source) {
  if (input?.source !== source) return
  send('release', {id:input.id})
  clearInput()
}
for (const [name, b] of Object.entries(dirs)) {
  b.onpointerdown = e => {
    if (e.button !== 0 || !e.isPrimary) return
    b.setPointerCapture(e.pointerId)
    press(name, e.pointerId)
  }
  b.onpointerup = e => release(e.pointerId)
  b.onpointercancel = b.onlostpointercapture = e => {
    if (input?.source === e.pointerId) interrupt()
  }
  b.oncontextmenu = e => e.preventDefault()
  b.onclick = e => {
    // Accessibility actions can arrive as a click without pointer events.
    if (!e.detail && !input) { press(name, 'tap'); release('tap') }
  }
}
window.addEventListener('keydown', e => {
  if (e.key === 'Escape') { interrupt('stop'); return }
  if (e.altKey || e.metaKey || e.ctrlKey || e.isComposing) return
  const dir = hotkeys[e.code] || (['Space','Enter'].includes(e.code) && e.target.dataset?.dir)
  if (!dir) return
  e.preventDefault()
  if (!e.repeat) press(dir, e.code)
})
window.addEventListener('keyup', e => release(e.code))
window.addEventListener('blur', () => interrupt())
window.addEventListener('pagehide', () => interrupt())
document.addEventListener('visibilitychange', () => { if (document.hidden) interrupt() })
$('stop').onclick = () => interrupt('stop')
$('reset').onclick = () => interrupt('reset')
$('demo').onclick = () => interrupt(state?.demo ? 'stop' : 'demo')
function showSpeed() {
  for (const b of speeds) {
    b.setAttribute('aria-pressed', String(Number(b.dataset.step) === step))
  }
  write($('rate'), step + ' mm · ' + (step * 15) + ' mm/s')
}
for (const b of speeds) {
  b.onclick = () => {
    step = Number(b.dataset.step)
    save('step', step)
    showSpeed()
  }
}
$('language').onclick = () => {
  const language = english() ? 'zh-CN' : 'en'
  save('language', language)
  applyLanguage(language)
  if (state) telemetry(state)
  else feedback()
  model?.resize()
}
applyLanguage(preference('language', 'en'))
showSpeed()
setInterval(() => {
  if (!fresh()) {
    if (input) interrupt()
    feedback()
  } else if (input) send('renew', {id:input.id})
}, 60)

const cameras = ['wrist','third'].map(id => $(id).getContext('2d', {alpha:false}))
async function video(ws, data) {
  const header = new DataView(data)
  const split = 8 + header.getUint32(4)
  const frames = await Promise.all([data.slice(8,split), data.slice(split)].map(
    bytes => createImageBitmap(new Blob([bytes], {type:'image/jpeg'}))))
  try {
    if (socket !== ws || ws.readyState !== WebSocket.OPEN) return
    frames.forEach((frame, i) => cameras[i].drawImage(frame, 0, 0))
    send('ack', {frame:header.getUint32(0)})
    frameAt = performance.now()
    frameCount++
    if (frameAt-lastFPS >= 1000) {
      write($('fps'), Math.round(1000*frameCount/(frameAt-lastFPS)) + ' FPS')
      lastFPS = frameAt
      frameCount = 0
    }
  } finally {
    frames.forEach(frame => frame.close())
  }
}
function connect() {
  const ws = socket = new WebSocket('ws://' + location.host + '/space-feed')
  ws.binaryType = 'arraybuffer'
  lastFPS = performance.now()
  frameCount = 0
  ws.onmessage = e => {
    if (typeof e.data !== 'string') {
      video(ws, e.data).catch(() => ws.close())
      return
    }
    const s = JSON.parse(e.data)
    if (s.type === 'space') {
      state = s
      stateAt = performance.now()
      telemetry(s)
    }
    else if (s.error) {
      clearInput()
      message = s.error
      messageUntil = performance.now() + 1800
    }
  }
  ws.onclose = () => {
    clearInput()
    state = null
    stateAt = frameAt = -Infinity
    write($('fps'), '')
    feedback()
    setTimeout(connect, 850)
  }
}
feedback()
connect()
