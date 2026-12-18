// Physical key codes keep letter shortcuts independent of the active input source.
// Use the same table for dispatch, key hints and the editor.
const groups = [
  [
    ['空间移动', {forward:'KeyW', back:'KeyS', left:'KeyA', right:'KeyD', up:'KeyE', down:'KeyQ'}],
    ['高度微调', {fineUp:'KeyR', fineDown:'KeyF'}]
  ],
  [
    ['手腕与夹爪', {pitchUp:'KeyI', pitchDown:'KeyK', rollMinus:'KeyJ', rollPlus:'KeyL', open:'KeyZ', close:'KeyX'}],
    ['速度档位', {slow:'Digit1', normal:'Digit2', fast:'Digit3'}]
  ],
  [
    ['操作台', {manual:'Shift+Enter', stop:'Escape', bindings:'KeyB'}],
    ['画面与模型', {wristRotate:'KeyC', wristExpand:'KeyV', auxRotate:'KeyN', auxExpand:'KeyM', recenter:'KeyH'}]
  ]
]
const defaults = Object.assign({}, ...groups.flat().map(([, entries]) => entries))
const $ = id => document.getElementById(id)
const symbols = {
  Escape:'Esc', Enter:'↵', Backspace:'⌫', Space:'空格', Delete:'Del', Insert:'Ins',
  ArrowUp:'↑', ArrowDown:'↓', ArrowLeft:'←', ArrowRight:'→', PageUp:'PgUp', PageDown:'PgDn',
  NumpadEnter:'N↵', NumpadMultiply:'N*', NumpadAdd:'N+', NumpadSubtract:'N−',
  NumpadDivide:'N/', NumpadDecimal:'N.', BracketLeft:'[', BracketRight:']',
  Backquote:'\x60', Minus:'-', Equal:'=', Backslash:'\\', Semicolon:';', Quote:"'",
  Comma:',', Period:'.', Slash:'/'
}
const allowed = code => code !== 'Escape' && (Object.hasOwn(symbols, code) || /^(Key[A-Z]|Digit\d|Numpad\d|F([1-9]|1[0-2])|Home|End)$/.test(code))
function display(key, compact = false) {
  const code = key.replace(/^Shift\+/, '')
  const name = symbols[code] || code.replace(/^(Key|Digit)/,'').replace(/^Numpad/,'N')
  const value = !compact && code === 'Enter' ? 'Enter' : name
  return (code === key ? '' : compact ? '⇧' : 'Shift + ') + value
}
function aria(key) {
  const code = key.replace(/^Shift\+/, '')
  const symbol = symbols[code]
  const name = symbol?.length === 1 && !['Enter','Backspace'].includes(code) && !code.startsWith('Arrow')
    ? symbol : code.replace(/^(Key|Digit)/,'')
  return (key === code ? '' : 'Shift+') + name
}
export function setHint(button, hint) {
  const title = hint + (button.dataset.shortcut ? ' · ' + button.dataset.shortcut : '')
  if (button.title !== title) button.title = title
}

export function setupKeys({dirs, labels, speeds, cancel, save, feedback}) {
  const dialog = $('keyDialog'), status = $('keyStatus'), swap = $('swapKeys')
  const buttons = {...dirs, manual:$('manual'), stop:$('stop'), bindings:$('bindings'), recenter:$('recenter')}
  for (const b of speeds) buttons[b.dataset.speed] = b
  for (const name of ['wrist','aux']) {
    const panel = $(name + 'Panel')
    buttons[name + 'Rotate'] = panel.querySelector('.rotate')
    buttons[name + 'Expand'] = panel.querySelector('.expand')
  }
  const names = {...labels, manual:'开启 / 停止控制', bindings:'快捷键设置', stop:'停止控制',
    wristExpand:'展开 / 收起腕部画面', auxExpand:'展开 / 收起第二画面'}
  const hints = {}, rows = {}
  let mapping = defaults, lookup = new Map()
  let editing, conflict, ready = false, saving = false

  function message(text, warn = false) {
    status.textContent = text
    status.classList.toggle('warn', warn)
  }
  function render() {
    for (const [action,key] of Object.entries(mapping)) {
      const button = buttons[action], row = rows[action]
      const backup = action === 'stop' && key !== 'Escape'
      button.dataset.key = display(key, true)
      button.dataset.shortcut = display(key) + (backup ? ' / Esc' : '')
      button.setAttribute('aria-keyshortcuts', aria(key) + (backup ? ' Escape' : ''))
      const kbd = button.querySelector('kbd')
      if (kbd) kbd.textContent = button.dataset.key
      setHint(button, hints[action])
      row.classList.toggle('changed', key !== defaults[action])
      row.setAttribute('aria-pressed', String(action === editing))
      row.lastElementChild.textContent = action === editing ? '请按键…' : display(key)
      row.disabled = saving
    }
    $('resetKeys').disabled = saving
    $('closeKeys').disabled = saving
    swap.hidden = !conflict || mapping[editing] === 'Escape'
    $('restoreKey').hidden = !editing || !!conflict || mapping[editing] === defaults[editing]
  }
  function select(action) {
    editing = action
    conflict = null
    message(action ? '正在设置「' + names[action] + '」 · 按 Esc 取消' : '键位自动保存到本机')
    render()
  }
  for (const column of groups) {
    const section = document.createElement('section')
    for (const [title, entries] of column) {
      const h = document.createElement('h3')
      h.textContent = title
      section.append(h)
      for (const action of Object.keys(entries)) {
        const b = buttons[action]
        names[action] ||= b.getAttribute('aria-label') || b.textContent
        hints[action] = b.title || names[action]
        const row = rows[action] = document.createElement('button')
        row.dataset.bind = action
        row.append(names[action], document.createElement('kbd'))
        row.onclick = () => select(action)
        section.append(row)
      }
    }
    $('keyGroups').append(section)
  }

  // Apply only the mapping acknowledged by the service. Do not re-arm the
  // controls on close, after a failed save, or when the window regains focus.
  function receive({values, error}) {
    const wasSaving = saving
    saving = false
    editing = conflict = null
    if (values) {
      const config = {...defaults, ...values}
      const unique = new Set(Object.values(config))
      if (unique.size !== Object.keys(defaults).length ||
          Object.entries(config).some(([action, key]) => !Object.hasOwn(defaults,action) ||
            typeof key !== 'string' || !(action === 'stop' && key === 'Escape' || allowed(key.replace(/^Shift\+/,''))))) {
        error = '键位有冲突或无效，已载入默认设置'
        mapping = defaults
      } else mapping = config
      lookup = new Map(Object.entries(mapping).map(([name,key]) => [key,name]))
      ready = true
      $('bindings').disabled = false
    }
    render()
    message(error || (wasSaving ? '已保存到本机' : '键位自动保存到本机'), !!error)
    if (error && !dialog.open) open()
    feedback()
  }
  function update(values) {
    if (!ready || saving) return
    saving = true
    editing = conflict = null
    message('正在保存…')
    render()
    save(values)
  }
  function open() {
    if (!ready || dialog.open) return
    cancel()
    dialog.showModal()
    $('keyTitle').focus()
    feedback()
  }
  function close() {
    if (saving) return
    select(null)
    dialog.close()
    feedback()
  }
  $('bindings').onclick = open
  $('resetKeys').onclick = () => update({})
  $('restoreKey').onclick = () => { if (editing) assign(defaults[editing]) }
  $('closeKeys').onclick = close
  swap.onclick = () => {
    if (conflict && mapping[editing] !== 'Escape') {
      update({...mapping, [editing]:mapping[conflict], [conflict]:mapping[editing]})
    }
  }
  dialog.oncancel = e => {
    e.preventDefault()
    if (editing) select(null)
    else close()
  }
  window.addEventListener('blur', () => { if (editing) select(null) })
  function record(e) {
    if (e.code === 'Escape' || e.key === 'Escape') {
      e.preventDefault()
      if (!e.repeat) editing ? select(null) : close()
      return
    }
    if (!editing || saving) {
      // Keep ordinary Tab and activation available for keyboard navigation.
      if (e.repeat || (e.shiftKey && e.code !== 'Tab')) e.preventDefault()
      return
    }
    e.preventDefault()
    if (e.repeat || e.isComposing || e.code.startsWith('Shift')) return
    conflict = null
    if (e.ctrlKey || e.metaKey || e.altKey || !allowed(e.code)) {
      message('请使用单键或 Shift 组合键，避开系统快捷键', true)
      render()
      return
    }
    assign((e.shiftKey ? 'Shift+' : '') + e.code)
  }
  function assign(key) {
    const owner = lookup.get(key)
    if (owner === editing) return select(null)
    if (owner) {
      conflict = owner
      message(display(key) + ' 已被「' + names[owner] + '」占用，请换键' +
        (mapping[editing] === 'Escape' ? '' : '或交换'), true)
      render()
      return
    }
    update({...mapping, [editing]:key})
  }
  return {
    receive, record,
    get open() { return dialog.open },
    get ready() { return ready && !dialog.open && !saving },
    resolve(e) { return buttons[lookup.get((e.shiftKey ? 'Shift+' : '') + e.code)] },
    disconnect() {
      ready = saving = false
      $('bindings').disabled = true
      if (dialog.open) close()
    }
  }
}
