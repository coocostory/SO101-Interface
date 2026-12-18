// Run against a dedicated RUA Space simulator. See docs/simulator.md.
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const { existsSync } = require('node:fs')
const { join } = require('node:path')
const { createInterface } = require('node:readline')
const { test } = require('node:test')
const { setTimeout: sleep } = require('node:timers/promises')
const { chromium } = require('playwright')

const axes = ['x', 'y', 'z', 'pitch', 'roll', 'jaw']
const moves = [
  ['forward', 'x', 1, 'w'], ['back', 'x', -1, 's'],
  ['left', 'y', 1, 'a'], ['right', 'y', -1, 'd'],
  ['up', 'z', 1, 'e'], ['down', 'z', -1, 'q'],
]
const directions = [...moves.map(m => m[0]), 'pitchUp', 'pitchDown', 'rollLeft', 'rollRight', 'open', 'close']
const steps = [5, 10]
const button = name => '[data-dir="' + name + '"]'
const step = mm => '[data-step="' + mm + '"]'
const distance = (a, b) => Math.hypot(a.x - b.x, a.y - b.y, a.z - b.z)

async function simulationURL(t) {
  if (process.env.SPACE_URL) return new URL(process.env.SPACE_URL)
  const cwd = join(__dirname, '..')
  const local = join(cwd, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python')
  const python = process.env.PYTHON || (existsSync(local) ? local : 'python')
  const sim = spawn(python, ['-m', 'ruasim.space_service', '--port', '0', '--no-browser'], {
    cwd, stdio: ['ignore', 'pipe', 'inherit']
  })
  const lines = createInterface({ input: sim.stdout })
  t.after(async () => {
    lines.close()
    if (sim.pid && sim.exitCode === null && sim.signalCode === null) {
      const closed = once(sim, 'close')
      sim.kill()
      await closed
    }
  })
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(Error('Simulator startup timed out')), 20000)
    sim.once('error', error => { clearTimeout(timer); reject(error) })
    sim.once('exit', code => { clearTimeout(timer); reject(Error('Simulator exited with code ' + code)) })
    lines.on('line', line => {
      const prefix = 'RUA Space simulator at '
      if (line.startsWith(prefix)) {
        clearTimeout(timer)
        resolve(new URL(line.slice(prefix.length)))
      }
    })
  })
}

async function verifySimulation(space) {
  assert.ok(space.protocol === 'http:' && space.hostname === '127.0.0.1' && space.port &&
    space.href === space.origin + '/space', 'Expected a local /space URL')
  assert.ok(!['8101', '8102', '8116'].includes(space.port), 'Space requires a dedicated simulation port')
  const response = await fetch(space.origin + '/simulation-id', {
    redirect: 'error', signal: AbortSignal.timeout(3000),
  })
  assert.equal(response.status, 200)
  assert.ok(Buffer.from(await response.arrayBuffer()).equals(Buffer.from('rua-space-v1')),
    'Refusing to operate anything except the RUA Space simulator')
}

async function layout(page, width, height) {
  await page.setViewportSize({ width, height })
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
  const controls = [...directions.map(button), ...steps.map(step), '#language', '#reset', '#stop', '#demo']
  const issues = await page.evaluate(({ controls, axes }) => {
    const issues = []
    const root = document.documentElement
    if (root.scrollWidth > innerWidth || root.scrollHeight > innerHeight) issues.push('page overflow')
    for (const selector of [...controls, ...axes.map(id => '#' + id)]) {
      const el = document.querySelector(selector)
      const b = el?.getBoundingClientRect()
      if (!b?.width || !b.height || b.left < 0 || b.top < 0 || b.right > innerWidth || b.bottom > innerHeight) {
        issues.push(selector + ' clipped or missing')
      } else if (controls.includes(selector) &&
                 !el.contains(document.elementFromPoint(b.x + b.width / 2, b.y + b.height / 2))) {
        issues.push(selector + ' obscured')
      } else if (controls.includes(selector) && el.scrollWidth > el.clientWidth + 1) {
        issues.push(selector + ' label overflow')
      }
    }
    return issues
  }, { controls, axes })
  assert.deepEqual(issues, [], await page.getAttribute('html', 'lang') + ' ' + width + '×' + height + ' layout')
}

async function settings(page, lang, mm) {
  assert.equal(await page.evaluate(() => document.documentElement.lang), lang)
  assert.match(await page.innerText(button('forward')), lang === 'en' ? /Forward/ : /前进/)
  assert.equal(await page.locator('[data-step]').count(), steps.length)
  for (const size of steps) {
    assert.equal(await page.getAttribute(step(size), 'aria-pressed'), String(size === mm))
  }
}

test('RUA Space simulator, Cartesian controls and stop paths', { timeout: 90000 }, async t => {
  const space = await simulationURL(t)
  await verifySimulation(space)
  const browser = await chromium.launch({
    executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH || undefined,
    args: ['--enable-unsafe-swiftshader'],
  })
  t.after(() => browser.close())
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 }, locale: 'zh-CN', hasTouch: true, serviceWorkers: 'block',
  })
  await context.route('**/*', route => new URL(route.request().url()).origin === space.origin
    ? route.continue() : route.abort())
  await context.routeWebSocket(url => url.href !== 'ws://' + space.host + '/space-feed', ws => ws.close())
  const page = await context.newPage()
  page.setDefaultTimeout(5000)
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  let frames = 0, scene
  page.on('websocket', ws => {
    ws.on('framesent', ({ payload }) => {
      if (JSON.parse(payload).op === 'ack') frames++
    })
    ws.on('framereceived', ({ payload }) => {
      if (typeof payload !== 'string') return
      const msg = JSON.parse(payload)
      if (msg.type === 'space') scene = msg
      if (msg.error) errors.push(msg.error)
      if (msg.other) errors.push('Another viewer is controlling the scene')
    })
  })
  await page.goto(space.href)
  assert.equal(page.url(), space.href)

  const pose = () => page.evaluate(keys => Object.fromEntries(keys.map(key => {
    const raw = document.getElementById(key)?.textContent.trim()
    return [key, raw ? Number(raw) : NaN]
  })), axes)
  async function until(label, predicate, timeout = 3500) {
    const deadline = performance.now() + timeout
    let p
    do {
      assert.deepEqual(errors, [])
      p = await pose()
      if (axes.every(key => Number.isFinite(p[key])) && predicate(p)) return p
      await sleep(25)
    } while (performance.now() < deadline)
    assert.fail(label + ' timed out at ' + JSON.stringify(p))
  }
  await until('simulation ready', () => frames >= 2, 8000)
  await page.waitForFunction(() => document.getElementById('modelNote').hidden)
  await settings(page, 'en', 5)
  await layout(page, 1440, 900)
  await layout(page, 940, 660)
  await page.click(step(10))
  await page.click('#language')
  await settings(page, 'zh-CN', 10)
  await layout(page, 940, 660)
  await layout(page, 1440, 900)
  await page.reload()
  const onReload = frames
  await until('simulation after reload', () => frames >= onReload + 2, 8000)
  await settings(page, 'zh-CN', 10)
  await page.click('#language')
  await settings(page, 'en', 10)
  await page.click('#reset')
  await sleep(300)
  const home = await until('home', p => p.jaw > 95)
  async function reset() {
    await page.click('#reset')
    await until('reset', p => distance(home, p) <= 1 && Math.abs(p.pitch - home.pitch) <= 1 &&
      Math.abs(p.roll - home.roll) <= 1 && Math.abs(p.jaw - home.jaw) <= 1)
  }
  async function translate([name, axis, sign, key], mm, keyboard = false) {
    const before = await pose()
    const label = (keyboard ? key : name) + ' ' + mm + 'mm'
    if (keyboard) await page.keyboard.press(key)
    else await page.click(button(name))
    const delta = p => sign * (p[axis] - before[axis])
    await until(label, p => delta(p) >= mm - 1)
    await sleep(160)
    const after = await pose()
    assert.ok(Math.abs(delta(after) - mm) <= 1.01, label + ' moved ' + delta(after) + 'mm')
    for (const other of ['x', 'y', 'z'].filter(x => x !== axis)) {
      assert.ok(Math.abs(after[other] - before[other]) <= 1.01, label + ' drifted on ' + other)
    }
  }

  // Check that the restored fast setting also controls the actual tap distance.
  for (const move of moves) await translate(move, 10)
  await page.click('#language')
  await settings(page, 'zh-CN', 10)
  await page.click(step(5))
  await settings(page, 'zh-CN', 5)
  for (const move of moves) await translate(move, 5)
  await layout(page, 940, 660)
  for (const move of moves) await translate(move, 5, true)
  await reset()
  for (const [axis, first, second] of [
    ['pitch', 'pitchUp', 'pitchDown'], ['roll', 'rollLeft', 'rollRight'],
  ]) {
    const before = await pose()
    await page.click(button(first))
    await until(first, p => p[axis] - before[axis] >= 4)
    await sleep(200)
    const peak = await pose()
    assert.ok(Math.abs(peak[axis] - before[axis] - 5) <= 1, first + ' should turn 5 degrees')
    await page.click(button(second))
    await until(second, p => peak[axis] - p[axis] >= 4)
    await sleep(200)
    const after = await pose()
    assert.ok(Math.abs(after[axis] - before[axis]) <= 1, second + ' did not reverse the turn')
  }
  await page.click(button('close'))
  await until('close', p => p.jaw < 5)
  await page.click(button('open'))
  await until('open', p => p.jaw > 95)

  // Keep the original input held after interruption to catch unintended restarts.
  const cdp = await context.newCDPSession(page)
  for (const reason of ['release', 'blur', 'cancel', 'Escape', 'stop']) {
    await reset()
    const mm = reason === 'release' || reason === 'Escape' ? 10 : 5
    await page.click(step(mm))
    const before = await pose()
    const firstFrame = frames
    const box = await page.locator(button('left')).boundingBox()
    const x = box.x + box.width / 2, y = box.y + box.height / 2
    if (reason === 'cancel') {
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y }] })
    } else if (reason === 'Escape' || reason === 'stop') {
      await page.keyboard.down('a')
    } else {
      await page.mouse.move(x, y)
      await page.mouse.down()
    }
    await until(reason + ' continuous motion', p => p.y - before.y > 2 * mm)
    if (reason === 'release') await page.mouse.up()
    if (reason === 'blur') await page.evaluate(() => window.dispatchEvent(new Event('blur')))
    if (reason === 'cancel') await cdp.send('Input.dispatchTouchEvent', { type: 'touchCancel', touchPoints: [] })
    if (reason === 'Escape') await page.keyboard.press('Escape')
    if (reason === 'stop') await page.click('#stop')
    await sleep(200)
    const stopped = await pose()
    await sleep(300)
    assert.ok(distance(stopped, await pose()) <= 0.5, reason + ' did not stop')
    assert.ok(frames > firstFrame + 2, reason + ' lost simulation video')
    if (reason === 'blur') await page.mouse.up()
    if (reason === 'Escape' || reason === 'stop') await page.keyboard.up('a')
    await sleep(100)
    assert.ok(distance(stopped, await pose()) <= 0.5, reason + ' restarted on release')
  }
  await reset()
  if (process.env.SPACE_DEMO === '1') {
    const done = page.locator('#task.done')
    const playing = page.locator('#demo.playing')
    assert.equal(await done.count(), 0)
    assert.equal(await playing.count(), 0)
    const start = frames
    await page.click('#demo')
    await playing.waitFor({ state: 'visible' })
    await until('pick and place', () => scene?.success === true, 45000)
    await done.waitFor({ state: 'visible' })
    await playing.waitFor({ state: 'detached' })
    assert.ok(frames > start + 2, 'no fresh video during demo')
    assert.ok(Math.hypot(scene.cube[0] - scene.goal[0], scene.cube[1] - scene.goal[1]) <= 48,
      'cube did not land in the target ring')
    await reset()
    await done.waitFor({ state: 'detached' })
    assert.equal(scene.success, false)
  }
  assert.deepEqual(errors, [])
})
