// Offline only. After npm install and npx playwright install chromium, run
// node --test tests/space-live-ui.cjs from the project root.
const assert = require('node:assert/strict')
const { join } = require('node:path')
const { test } = require('node:test')
const { chromium } = require('playwright')

const origin = 'https://space-live.invalid'
const assets = new Map(['live.html', 'live.js', 'keys.js', 'live.css', 'app.css', 'icons.svg',
  'model.js', 'model/so101-lite.bin', 'model/three.module.min.js', 'model/three.core.min.js']
  .map(name => ['/' + name, join(__dirname, '..', name.startsWith('model') ? 'axis' : 'space', name)]))

// Both JPEG frames are generated in memory. No camera, real socket or server.
function fakeFeed() {
  const state = window.feed = {
    type: 'live', enabled: false, armed: false, busy: false, count: 0, aux: true,
    // Synthetic angles and the corresponding fixed-jaw reference in millimetres.
    pose: [308.43, -48.97, 72.92, 44.98, 10.16], jaw: 100,
    joints: {shoulder_pan:10, shoulder_lift:-10, elbow_flex:30, wrist_flex:25.02, wrist_roll:10.16, gripper:100},
    precision: {step:1, angle:1, feed:5, angleRate:4},
    speeds: {
      slow:   {step:5, gripStep:5, feed:25, rate:8, gripRate:5},
      normal: {step:10, gripStep:10, feed:50, rate:16, gripRate:8},
      fast:   {step:20, gripStep:20, feed:100, rate:32, gripRate:16}
    }
  }
  window.commands = []
  window.holdAges = []
  let pressedAt
  for (const event of ['pointerdown','keydown']) {
    document.addEventListener(event, e => { if (!e.repeat) pressedAt = performance.now() })
  }
  window.finishHold = () => Object.assign(state, { busy:false, active:null, holdId:null })
  document.addEventListener('pointerdown', e => { window.pointer = e.pointerId })
  window.WebSocket = class {
    static OPEN = 1
    readyState = 1
    constructor(url) {
      window.socketURL = String(url)
      const canvas = document.createElement('canvas')
      canvas.width = 32
      canvas.height = 18
      const jpeg = Uint8Array.from(atob(canvas.toDataURL('image/jpeg').split(',')[1]), c => c.charCodeAt(0))
      let seq = 0
      window.sendFeedback = () => this.onmessage({ data: JSON.stringify(state) })
      // WebView persists mappings through the local service. This isolated
      // browser context emulates the service's backing store across reloads.
      this.sendBindings = () => this.onmessage({data:JSON.stringify({
        type:'bindings', values:JSON.parse(localStorage.getItem('mockKeys') || '{}')
      })})
      setInterval(() => {
        if (!seq) this.sendBindings()
        window.sendFeedback()
        if (window.freezeVideo) return
        const bytes = new Uint8Array(8 + 2 * jpeg.length)
        const header = new DataView(bytes.buffer)
        header.setUint32(0, ++seq)
        header.setUint32(4, jpeg.length)
        bytes.set(jpeg, 8)
        bytes.set(jpeg, 8 + jpeg.length)
        this.onmessage({ data: bytes.buffer })
      }, 70)
    }
    send(text) {
      const msg = JSON.parse(text)
      if (msg.op === 'ack') { window.lastAck = msg.frame; return }
      if (msg.frame !== undefined && msg.frame !== window.lastAck) throw Error('Stale frame')
      window.commands.push(msg)
      if (msg.op === 'bindings') {
        localStorage.setItem('mockKeys',JSON.stringify(msg.values))
        queueMicrotask(this.sendBindings)
      }
      if (msg.op === 'enable') state.enabled = state.armed = true
      if (msg.op === 'step') state.busy = true
      if (msg.op === 'hold') {
        window.holdAges.push(performance.now() - pressedAt)
        state.count++
        Object.assign(state, { busy:true, active:msg.dir, holdId:msg.id })
        if (window.atLimit) window.finishHold()
      }
      if (msg.op === 'keep' && state.holdId === msg.id) state.pose[2] += .5
      if (msg.op === 'release' && state.holdId === msg.id) window.finishHold()
      if (msg.op === 'stop' || msg.op === 'cancel') {
        window.finishHold()
        state.enabled = state.armed = false
      }
    }
  }
}

async function layout(page, width, height) {
  await page.setViewportSize({ width, height })
  await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))))
  const issues = await page.evaluate(() => {
    const bad = []
    const root = document.documentElement
    if (root.scrollWidth > innerWidth || root.scrollHeight > innerHeight) bad.push('page overflow')
    const items = 'button,#limits,#link,#hardware,#rate,#counter,#notice,.coords,#wrist,#third,#model,.pair>div'
    for (const el of document.querySelectorAll(items)) {
      if (el.closest('#keyDialog')) continue
      const r = el.getBoundingClientRect()
      const label = el.id || el.textContent.trim() || el.title
      if (!r.width || !r.height || r.top < 0 || r.left < 0 || r.right > innerWidth || r.bottom > innerHeight)
        bad.push(label + ' clipped')
      if (el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1)
        bad.push(label + ' overflow')
      if (el.matches('button') && !el.contains(document.elementFromPoint(r.x + r.width/2, r.y + r.height/2)))
        bad.push(label + ' obscured')
    }
    return bad
  })
  assert.deepEqual(issues, [], width + '×' + height)
}

async function openFixture(t, traceViewer = false) {
  const browser = await chromium.launch({
    headless: true,
    executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH || undefined,
    args: ['--host-resolver-rules=MAP * ~NOTFOUND', '--enable-unsafe-swiftshader']
  })
  t.after(() => browser.close())
  const context = await browser.newContext({ offline: true, hasTouch:true, serviceWorkers: 'block', locale: 'zh-CN' })
  await context.route('**/*', route => {
    const url = new URL(route.request().url())
    const path = url.origin === origin && assets.get(url.pathname)
    if (traceViewer && path === assets.get('/model.js')) {
      return route.fulfill({ contentType:'application/javascript', body:`
        export function createModel() {
          window.poses = []
          window.recentered = 0
          return { update: angles => window.poses.push(angles.gripper), reset: () => window.recentered++ }
        }` })
    }
    return path ? route.fulfill({ path }) : route.abort()
  })
  await context.addInitScript(fakeFeed)
  const page = await context.newPage()
  page.setDefaultTimeout(3500)
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  t.after(() => assert.deepEqual(errors, []))
  await page.goto(origin + '/live.html#fixture')
  await page.waitForSelector('#manual:enabled')
  return page
}

test('Space Live smooths only the latest visual pose and goes idle at rest', async t => {
  const page = await openFixture(t, true)
  await page.waitForFunction(() => window.poses?.at(-1) === 100)
  const [initial, first, second] = await page.evaluate(() => {
    function sample(value) {
      window.feed.jaw = window.feed.joints.gripper = value
      window.sendFeedback()
      return { drawn:window.poses.at(-1), feedback:document.getElementById('jaw').textContent }
    }
    return [window.poses.length, sample(20), sample(95)]
  })
  assert.equal(initial, 1)
  assert.equal(first.feedback, '20.0')
  assert.equal(second.feedback, '95.0')
  assert.ok(first.drawn > 20 && first.drawn < 95 && second.drawn > first.drawn)
  await page.waitForFunction(() => window.poses.at(-1) === 95)
  const poses = await page.evaluate(() => window.poses)
  assert.deepEqual(poses.slice(1), poses.slice(1).sort((a,b) => a-b), 'no stale target or overshoot')
  await page.waitForFunction(ack => window.lastAck >= ack + 3, await page.evaluate(() => window.lastAck))
  assert.deepEqual(await page.evaluate(() => window.poses), poses, 'no redraw on unchanged feedback')
  assert.deepEqual(await page.evaluate(() => window.commands), [], 'the viewer never sends control commands')
})

test('Space Live offline controls, step messages and window layouts', { timeout: 20000 }, async t => {
  const page = await openFixture(t)
  const wait = selector => page.waitForSelector(selector)
  const commands = () => page.evaluate(() => window.commands)
  await wait('#manual:enabled')
  assert.equal(await page.evaluate(() => window.socketURL), 'wss://space-live.invalid/live-feed?key=fixture')
  await page.waitForFunction(() => document.getElementById('modelNote').hidden)
  assert.deepEqual(await page.locator('.coords output').allTextContents(), ['308.4','-49.0','72.9'])
  assert.equal(await page.innerText('#limits'), '仅机械关节限位')
  assert.deepEqual(await page.locator('[data-speed]').evaluateAll(els => els.map(el =>
    el.textContent.match(/低速|常规|高速/)?.[0])), ['低速', '常规', '高速'])
  assert.equal(await page.locator('[data-dir]:disabled').count(), 14)
  await page.click('#manual')
  await wait('[data-dir]:enabled')
  assert.equal((await commands())[0].op, 'enable')
  for (const [speed, mm, dir] of [['normal',10,'up'], ['slow',5,'close'], ['fast',20,'open']]) {
    const before = (await commands()).length
    if (speed !== 'normal') await page.click('[data-speed=' + speed + ']')
    assert.equal(await page.getAttribute('[data-speed][aria-pressed=true]', 'data-speed'), speed)
    assert.equal(await page.innerText('#step'), String(mm))
    assert.equal(await page.innerText('#plus'), '+' + mm + '%')
    assert.equal(await page.innerText('#minus'), '−' + mm + '%')
    assert.equal((await commands()).length, before, 'changing speed must not send a command')
    await layout(page, 940, 660)
    await layout(page, 1152, 768)
    await layout(page, 1440, 900)
    await page.click('[data-dir=' + dir + ']')
    await page.keyboard.press('w')
    const sent = (await commands()).slice(before)
    assert.equal(sent.length, 1, 'no second command while busy')
    assert.ok(sent[0].frame > 0)
    assert.deepEqual(sent[0], { op: 'step', dir, speed, frame: sent[0].frame })
    assert.equal(await page.locator('[data-dir]:disabled').count(), 14)
    await page.evaluate(() => { window.feed.busy = false; window.feed.count++ })
    await wait('[data-dir]:enabled')
  }
  await page.keyboard.press('Escape')
  assert.equal((await commands()).at(-1).op, 'stop')
  await wait('#manual:not(.engaged)')
  await page.reload()
  await wait('#manual:enabled')
  assert.equal(await page.getAttribute('[data-speed][aria-pressed=true]', 'data-speed'), 'normal')
})

test('Precision taps, wrist readouts, fixed rates and unavailable controls', async t => {
  const page = await openFixture(t)
  const ready = () => page.waitForFunction(() => document.querySelectorAll('[data-dir]:enabled').length === 14)
  const commands = () => page.evaluate(() => window.commands)
  assert.equal(await page.getAttribute('.coords .note','title'), '模型估算，非两指中点')
  assert.equal(await page.innerText('#pitch'), '25.0')
  assert.equal(await page.innerText('#roll'), '10.2')
  await page.click('#manual')
  await ready()
  const actions = ['fineUp','fineDown','pitchUp','pitchDown','rollMinus','rollPlus']
  assert.deepEqual(await page.locator('[data-precision]').evaluateAll(els => els.map(e => e.dataset.dir)),actions)
  for (const speed of ['normal','slow','fast']) {
    await page.click('[data-speed=' + speed + ']')
    assert.deepEqual(await page.locator('[data-step-mm]').allTextContents(), ['1 mm','1 mm'])
    assert.deepEqual(await page.locator('[data-step-deg]').allTextContents(), ['1°','1°'])
  }
  for (const dir of actions) {
    const before = (await commands()).length
    const button = page.locator('[data-dir=' + dir + ']')
    assert.match(await button.getAttribute('title'),dir.startsWith('fine') ? /5 mm\/s/ : /弧线.*4°\/s/)
    await button.click()
    const sent = (await commands()).slice(before)
    assert.deepEqual(sent, [{op:'step',dir,frame:sent[0].frame}])
    assert.ok(sent[0].frame > 0)
    await page.evaluate(() => { window.feed.busy = false; window.feed.count++ })
    await ready()
  }
  await page.evaluate(() => {
    Object.assign(window.feed.joints,{wrist_flex:-100.5,wrist_roll:-157.01})
    window.sendFeedback()
  })
  await layout(page,940,660)
  assert.equal(await page.innerText('#pitch'),'-100.5')
  assert.equal(await page.innerText('#roll'),'-157.0')
  await layout(page,1440,900)
  const before = await commands()
  for (const precision of [undefined, {step:0,angle:1,feed:5,angleRate:4}, {step:1,angle:1,feed:5}]) {
    await page.evaluate(p => { window.feed.precision=p; window.sendFeedback() },precision)
    assert.equal(await page.locator('[data-precision]:enabled').count(),0)
    assert.equal(await page.locator('[data-dir]:enabled').count(),8)
    await page.evaluate(() => document.querySelector('[data-dir=fineDown]').dispatchEvent(new MouseEvent('click')))
    assert.deepEqual(await commands(),before)
  }
})

const motionKeys = {
  w:'forward', s:'back', a:'left', d:'right', e:'up', q:'down',
  r:'fineUp', f:'fineDown', i:'pitchUp', k:'pitchDown', j:'rollMinus', l:'rollPlus',
  z:'open', x:'close'
}
const viewKeys = {
  '#bindings':'B', '#manual':'Shift+Enter', '#stop':'Escape', '#recenter':'H',
  '#wristPanel .rotate':'C', '#wristPanel .expand':'V',
  '#auxPanel .rotate':'N', '#auxPanel .expand':'M',
  '[data-speed=slow]':'1', '[data-speed=normal]':'2', '[data-speed=fast]':'3'
}
const readyToMove = page => page.waitForFunction(() => document.querySelectorAll('[data-dir]:enabled').length === 14)
const messages = page => page.evaluate(() => window.commands)
const shortcut = (page,selector) => page.getAttribute(selector,'aria-keyshortcuts')
async function completeStep(page) {
  await page.evaluate(() => { window.feed.busy=false; window.feed.count++; window.sendFeedback() })
  await readyToMove(page)
}

test('All main buttons have working default shortcuts with matching labels', {timeout:20000}, async t => {
  const page = await openFixture(t,true)
  const keys = {...viewKeys}
  for (const [key,dir] of Object.entries(motionKeys)) keys['[data-dir='+dir+']']=key.toUpperCase()
  const count = await page.locator('header button, main button').count()
  assert.equal(count, Object.keys(keys).length)
  for (const [selector,key] of Object.entries(keys)) {
    const label = await shortcut(page,selector)
    assert.equal(label?.toLowerCase(),key.toLowerCase(),selector)
  }
  await page.waitForFunction(() => window.poses?.length > 0)
  await page.keyboard.press('h')
  assert.equal(await page.evaluate(() => window.recentered),1)
  for (const [panel,rotate,expand] of [['wristPanel','c','v'],['auxPanel','n','m']]) {
    const camera=page.locator('#'+panel)
    await page.keyboard.press(rotate)
    assert.match(await camera.locator('canvas').evaluate(el => el.style.transform),/rotate\(90deg\)/)
    await page.keyboard.press(expand)
    assert.equal(await camera.locator('.expand').getAttribute('aria-pressed'),'true')
    await page.keyboard.press(expand)
    assert.equal(await camera.locator('.expand').getAttribute('aria-pressed'),'false')
  }
  for (const [key,gear,step] of [['1','slow','5'],['3','fast','20'],['2','normal','10']]) {
    await page.keyboard.press(key)
    assert.equal(await page.getAttribute('[data-speed='+gear+']','aria-pressed'),'true')
    assert.equal(await page.innerText('#step'),step)
  }
  await page.keyboard.press('w')
  assert.deepEqual(await messages(page),[], 'preview, view and gear shortcuts never start motion')
  await page.keyboard.press('Shift+Enter')
  await readyToMove(page)
  assert.equal((await messages(page))[0].op,'enable')
  for (const [key,dir] of Object.entries(motionKeys)) {
    const cursor = (await messages(page)).length
    await page.keyboard.press(key)
    const sent = (await messages(page)).slice(cursor)
    assert.equal(sent.length,1,dir)
    const expected = {op:'step',dir,frame:sent[0].frame}
    if (!/^(fine|pitch|roll)/.test(dir)) expected.speed='normal'
    assert.deepEqual(sent[0],expected)
    assert.ok(sent[0].frame>0)
    await completeStep(page)
  }
  await page.keyboard.press('Shift+Enter')
  await page.waitForSelector('#manual:not(.engaged)')
  assert.equal((await messages(page)).at(-1).op,'stop')
})

test('Key editor disarms, prevents collisions, persists changes and restores defaults', {timeout:20000}, async t => {
  const page = await openFixture(t)
  const entry = name => page.locator('#keyDialog [data-bind='+name+']')
  const dialog = page.locator('#keyDialog')
  const forward = () => shortcut(page,'[data-dir=forward]')
  async function reload() {
    await page.reload()
    await page.waitForSelector('#manual:enabled')
  }
  async function edit(name,key) {
    await entry(name).click()
    await page.keyboard.press(key)
  }
  await page.keyboard.press('Shift+Enter')
  await readyToMove(page)
  await page.keyboard.press('b')
  await dialog.waitFor({state:'visible'})
  assert.equal((await messages(page)).at(-1).op,'cancel')
  await page.waitForFunction(() => !window.feed.armed)
  for (const [width,height] of [[940,660],[1152,768],[1440,900]]) {
    await page.setViewportSize({width,height})
    const fits = await dialog.evaluate(el => {
      const box=el.getBoundingClientRect()
      return box.left>=0 && box.top>=0 && box.right<=innerWidth && box.bottom<=innerHeight &&
        el.scrollWidth<=el.clientWidth+1 &&
        [...el.querySelectorAll('button')].every(b => b.scrollWidth<=b.clientWidth+1 && b.scrollHeight<=b.clientHeight+1)
    })
    assert.ok(fits, 'editor fits '+width+'×'+height)
  }
  const cursor=(await messages(page)).length
  await page.keyboard.press('w')
  await page.keyboard.press('Shift+Enter')
  await page.keyboard.press('f',{delay:300})
  assert.ok(await dialog.isVisible())
  assert.deepEqual((await messages(page)).slice(cursor), [], 'editing cannot arm or move the robot')
  await edit('forward','Escape')
  assert.ok(await dialog.isVisible(), 'first Escape cancels key recording')
  await page.keyboard.press('Escape')
  await dialog.waitFor({state:'hidden'})
  assert.equal((await forward()).toUpperCase(),'W')
  await page.click('#bindings')
  await edit('forward','a')
  assert.match(await page.innerText('#keyStatus'),/占用|冲突|重复|已.*(绑定|用|分配)/)
  assert.equal((await forward()).toUpperCase(),'W')
  assert.equal((await shortcut(page,'[data-dir=left]')).toUpperCase(),'A')
  assert.ok(!(await messages(page)).some(m=>m.op==='bindings'))
  await edit('forward','t')
  assert.equal((await forward()).toUpperCase(),'T')
  await edit('stop','g')
  await page.click('#closeKeys')
  await dialog.waitFor({state:'hidden'})
  assert.equal((await messages(page)).filter(m=>m.op==='bindings').length,2)
  assert.equal(await page.locator('[data-dir]:enabled').count(),0, 'closing settings must not re-arm')
  await reload()
  assert.equal((await forward()).toUpperCase(),'T')
  assert.match(await shortcut(page,'#stop'),/Escape/i)
  assert.match(await shortcut(page,'#stop'),/\bg\b/i)
  await page.keyboard.press('Shift+Enter')
  await readyToMove(page)
  await page.keyboard.press('w')
  assert.deepEqual((await messages(page)).map(m=>m.op),['enable'])
  await page.keyboard.down('t')
  await page.waitForFunction(() => window.commands.filter(m => m.op==='keep').length>=2)
  await page.keyboard.up('t')
  await readyToMove(page)
  const held=await messages(page)
  assert.deepEqual(held.filter(m=>m.op==='hold').map(m=>m.dir),['forward'])
  assert.deepEqual(held.at(-1),{op:'release',id:held.find(m=>m.op==='hold').id})
  for (const key of ['g','Escape']) {
    if (key==='Escape') {
      await page.keyboard.press('Shift+Enter')
      await readyToMove(page)
    }
    await page.keyboard.press(key)
    await page.waitForSelector('#manual:not(.engaged)')
    assert.equal((await messages(page)).at(-1).op,'stop')
  }
  await page.keyboard.press('b')
  await page.click('#resetKeys')
  await page.click('#closeKeys')
  await reload()
  assert.equal((await forward()).toUpperCase(),'W')
  assert.equal(await shortcut(page,'#stop'),'Escape')
  await page.keyboard.press('Shift+Enter')
  await readyToMove(page)
  await page.keyboard.press('t')
  await page.keyboard.press('w')
  assert.deepEqual((await messages(page)).map(m=>m.op),['enable','step'])
  assert.equal((await messages(page)).at(-1).dir,'forward')
})

test('Swap, single restore, Shift release, Space override and opening settings mid-hold', async t => {
  const page = await openFixture(t, true)
  const choose = name => page.click('#keyDialog [data-bind=' + name + ']')
  const press = key => page.keyboard.press(key)
  const assign = async (name,key) => { await choose(name); await press(key) }
  await press('b')
  assert.equal(await page.locator('button[data-bind]').count(),25)
  await assign('forward','a')
  await page.click('#swapKeys')
  assert.equal(await shortcut(page,'[data-dir=left]'),'W')
  assert.equal(await shortcut(page,'[data-dir=forward]'),'A')
  await assign('stop','g')
  await choose('stop')
  await page.click('#restoreKey')
  assert.equal(await shortcut(page,'#stop'),'Escape')
  await assign('manual','Shift+m')
  await assign('right','Shift+ArrowRight')
  await assign('open','Space')
  await assign('bindings','F2')
  await page.click('#closeKeys')
  await press('Shift+Enter')
  await press('b')
  assert.equal(await page.locator('#keyDialog[open]').count(),0)
  assert.equal((await messages(page)).filter(m=>m.op==='enable').length,0)
  await press('Shift+m')
  await readyToMove(page)
  // A bound Space must not also activate the focused movement button.
  await page.focus('[data-dir=down]')
  await press('Space')
  assert.deepEqual((await messages(page)).filter(m=>m.op==='step').map(m=>m.dir),['open'])
  await completeStep(page)
  await page.keyboard.down('Shift')
  await page.keyboard.down('ArrowRight')
  await page.waitForFunction(() => window.commands.at(-1).op === 'keep')
  await page.keyboard.up('Shift')
  await readyToMove(page)
  await page.keyboard.up('ArrowRight')
  assert.equal((await messages(page)).at(-1).op,'release')
  await page.keyboard.down('w')
  await page.waitForFunction(() => window.commands.at(-1).op === 'keep')
  await press('F2')
  await page.keyboard.up('w')
  await page.waitForSelector('#keyDialog[open]')
  await page.waitForTimeout(260)
  const sent = await messages(page)
  assert.deepEqual(sent.filter(m=>m.op==='hold').map(m=>m.dir),['right','left'])
  assert.equal(sent.at(-1).op,'cancel')
  assert.equal(sent.filter(m=>m.op==='release').length,1)
  assert.equal(await page.locator('[data-dir]:enabled').count(),0)
})

test('Space Live tap, hold, release and interruption paths', { timeout: 30000 }, async t => {
  const page = await openFixture(t)
  const commands = () => page.evaluate(() => window.commands)
  const ready = () => page.waitForFunction(() => document.querySelectorAll('[data-dir]:enabled').length === 14)
  const enable = async () => { await page.click('#manual'); await ready() }
  const nextFrames = () => page.evaluate(() => new Promise(done => {
    const target = window.lastAck + 3
    function check() { window.lastAck >= target ? done() : requestAnimationFrame(check) }
    check()
  }))
  await enable()
  await page.click('[data-speed=fast]')
  await page.setViewportSize({width:940, height:660})
  let lastId = 0
  async function hold(dir, start) {
    const offset = (await commands()).length
    await start()
    await page.waitForFunction(n => window.commands.slice(n).filter(m => m.op === 'keep').length >= 2, offset)
    const [begin, ...keeps] = (await commands()).slice(offset)
    const expected = {op:'hold',dir,id:begin.id,frame:begin.frame}
    if (!/^(fine|pitch|roll)/.test(dir)) expected.speed='fast'
    assert.deepEqual(begin, expected)
    assert.ok(Number.isSafeInteger(begin.id) && begin.id > lastId && begin.frame > 0)
    lastId = begin.id
    assert.ok(keeps.every(m => m.op === 'keep' && m.id === lastId && m.frame >= begin.frame))
    assert.equal(await page.locator('[data-dir]:enabled').count(), 1)
    assert.equal(await page.getAttribute('[data-dir]:enabled', 'data-dir'), dir)
    assert.equal(await page.locator('[data-speed]:disabled').count(), 3)
    await page.keyboard.press('s')
    await layout(page, 940, 660)
  }
  async function finish(action) {
    await action()
    const sent = await commands()
    assert.deepEqual(sent.at(-1), {op:'release', id:lastId})
    await ready()
    await nextFrames()
    assert.deepEqual(await commands(), sent, 'no extra click, release or keep')
    assert.match(await page.innerText('#manual'), /停止控制/)
  }

  // Keyboard tap runs exactly once on keyup.
  await page.keyboard.down('e')
  assert.equal((await commands()).at(-1).op, 'enable')
  await page.keyboard.up('e')
  assert.deepEqual((await commands()).map(m => m.op), ['enable','step'])
  assert.equal((await commands()).at(-1).dir, 'up')
  await page.evaluate(() => { window.feed.busy = false; window.feed.count++ })
  await ready()
  const mouse = async dir => { await page.hover('[data-dir=' + dir + ']'); await page.mouse.down() }
  await hold('right', () => mouse('right'))
  await page.mouse.move(10, 10)
  await finish(() => page.mouse.up())
  await hold('open', () => mouse('open'))
  await finish(async () => {
    await page.evaluate(() => document.querySelector('[data-dir=open]').releasePointerCapture(window.pointer))
    await page.mouse.move(12, 12)
    await page.mouse.up()
  })

  const cdp = await page.context().newCDPSession(page)
  const box = await page.locator('[data-dir=close]').boundingBox()
  const touch = (type, points = []) => cdp.send('Input.dispatchTouchEvent', {type, touchPoints:points})
  const touchStart = () => touch('touchStart', [{x:box.x+box.width/2, y:box.y+box.height/2}])
  const before = await commands()
  await touchStart()
  await touch('touchCancel')
  await nextFrames()
  assert.deepEqual(await commands(), before)
  await hold('close', touchStart)
  await finish(() => touch('touchCancel'))
  await hold('close', touchStart)
  await finish(() => touch('touchEnd'))
  await page.tap('[data-dir=close]')
  assert.equal((await commands()).at(-1).op, 'step')
  await page.evaluate(() => { window.feed.busy = false; window.feed.count++ })
  await ready()

  await hold('fineDown', () => mouse('fineDown'))
  await finish(() => page.mouse.up())
  for (const [key,dir] of [['f','fineDown'],['i','pitchUp'],['j','rollMinus'],['x','close']]) {
    await hold(dir, () => page.keyboard.down(key))
    await finish(() => page.keyboard.up(key))
  }
  for (const [key,dir] of [['w','forward'], ['Enter','open'], ['Space','down'],
                             ['Enter','pitchDown'], ['Space','rollPlus']]) {
    await page.focus('[data-dir=' + dir + ']')
    await hold(dir, () => page.keyboard.down(key))
    await page.keyboard.down(key) // repeat
    await finish(() => page.keyboard.up(key))
  }
  // A held pointer must not restart motion after encountering a joint limit.
  await hold('down', () => mouse('down'))
  await page.evaluate(() => window.finishHold())
  await ready()
  const atLimit = await commands()
  await nextFrames()
  await page.mouse.up()
  await nextFrames()
  assert.deepEqual(await commands(), atLimit)

  // The limit may be hit before the server even publishes a busy sample.
  await page.evaluate(() => { window.atLimit = true })
  const offset = (await commands()).length
  await page.focus('[data-dir=close]')
  await page.keyboard.down('Space')
  await page.waitForFunction(n => window.commands.length > n, offset)
  await ready()
  await page.evaluate(() => { window.atLimit = false })
  const ended = await commands()
  assert.equal(ended[offset].op, 'hold')
  await page.keyboard.down('Space')
  await page.keyboard.up('Space')
  await nextFrames()
  assert.deepEqual(await commands(), ended)

  for (const why of ['blur','stale','Escape']) {
    await hold('left', () => page.keyboard.down('a'))
    if (why === 'blur') await page.evaluate(() => window.dispatchEvent(new Event('blur')))
    if (why === 'stale') await page.evaluate(() => { window.freezeVideo = true })
    if (why === 'Escape') await page.keyboard.press('Escape')
    await page.waitForFunction(op => window.commands.at(-1).op === op, why === 'Escape' ? 'stop' : 'cancel')
    const stopped = await commands()
    await page.evaluate(() => { window.freezeVideo = false; window.dispatchEvent(new Event('focus')) })
    await page.keyboard.up('a')
    await nextFrames()
    assert.deepEqual(await commands(), stopped)
    assert.equal(await page.locator('[data-dir]:disabled').count(), 14)
    assert.match(await page.innerText('#manual'), /开启控制/)
    if (why !== 'Escape') await enable()
  }
  const delays = await page.evaluate(() => window.holdAges)
  const earliest = Math.min(...delays)
  t.diagnostic('First hold delay over ' + delays.length + ' gestures, minimum ' + earliest.toFixed(1) + ' ms')
  assert.ok(earliest >= 145 && earliest < 195, '150 ms hold threshold')
})
