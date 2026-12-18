const translations = new Map(Object.entries({
  "RUA Space · MuJoCo · SO-101 Cartesian Control": "RUA Space · MuJoCo · SO-101 空间控制仿真",
  "Connecting…": "连接仿真中",
  "MuJoCo Sim": "MuJoCo 仿真",
  "Simulation error": "仿真异常",
  "Place the cube in the teal ring": "把橙色方块放入青色圆环",
  "Success · Cube in the ring": "放置成功 · 方块已落入圆环",
  "Reset the arm, cube and task": "重置机械臂、方块和任务",
  "Reset": "重置场景",
  "Run demo": "演示抓放",
  "Stop demo": "停止演示",
  "Reset the scene and run a pick-and-place demo. Press Esc to stop.": "重置场景后演示抓放，可随时按 Esc 中断",
  "Switch to Chinese": "切换到英文",
  "Wrist camera": "腕部相机",
  "Third-person view": "第三人称",
  "Lift": "方块离桌",
  "To target": "距圆心",
  "Rotate wrist view": "旋转腕部画面",
  "Rotate third-person view": "旋转第三人称画面",
  "Rotate 90°": "旋转 90°",
  "Toggle large wrist view": "展开腕部画面",
  "Toggle large third-person view": "展开第三人称画面",
  "Expand / collapse": "展开 / 收起",
  "Live wrist view": "腕部实时画面",
  "Live external view": "外部实时画面",
  "Live pose": "实时姿态",
  "Reset 3D view": "还原三维视角",
  "Base axes in the current view": "随视角转动的底座坐标轴",
  "Drag to orbit · Scroll to zoom": "拖动旋转 · 滚轮缩放",
  "SO-101 live model. Drag to orbit and scroll to zoom.": "SO-101 实时模型，拖动旋转，滚轮缩放",
  "Loading 3D model…": "载入三维模型…",
  "3D view unavailable. Check WebGL.": "无法加载三维视图，请检查 WebGL",
  "Tool center": "夹爪中心",
  "Movement": "空间移动",
  "Speed": "速度档位",
  "Normal": "常规",
  "Fast": "快速",
  "Tap 5 mm · Hold 75 mm/s": "点按 5 mm，长按 75 mm/s",
  "Tap 10 mm · Hold 150 mm/s": "点按 10 mm，长按 150 mm/s",
  "Horizontal movement": "水平移动",
  "Vertical movement": "垂直移动",
  "Forward": "前进",
  "Back": "后退",
  "Left": "左移",
  "Right": "右移",
  "Up": "上升",
  "Down": "下降",
  "Stop": "停止",
  "Stop Esc": "停止 Esc",
  "Forward X+": "前进 X+",
  "Back X−": "后退 X−",
  "Left Y+": "左移 Y+",
  "Right Y−": "右移 Y−",
  "Up Z+": "上升 Z+",
  "Down Z−": "下降 Z−",
  "Pitch": "俯仰",
  "Roll": "旋转",
  "Gripper": "夹爪开度",
  "Tilt up": "抬头",
  "Tilt down": "低头",
  "Roll left": "左旋",
  "Roll right": "右旋",
  "Open": "张开",
  "Close": "闭合",
  "Demo": "演示",
  "Lower over the cube": "下降对准方块",
  "Grasp the cube": "夹住方块",
  "Lift the cube": "提起方块",
  "Move left over the ring": "左移至圆环上方",
  "Lower the cube": "放低方块",
  "Release the cube": "松开夹爪",
  "Raise the gripper": "抬起夹爪",
  "Tap to step · Hold to move · Release or press Esc to stop": "轻点走一步 · 长按连续移动 · 松开停止 · Esc 停止",
  "Waiting for local MuJoCo video…": "正在等待本机 MuJoCo 画面…",
  "Connecting to local MuJoCo…": "正在连接本机 MuJoCo…",
  "Another window is in control": "另一窗口正在操作",
  "Success · Press Reset to try again": "放置成功 · 点击「重置场景」再试一次",
  "Esc to stop": "Esc 停止",
  "Stopped": "已停止",
  "Stopped · Lost input or video": "输入或画面中断，已停止",
  "Stopped · Lost input": "输入中断，已停止",
  "Reach limit · Move in the opposite direction": "已到可达边界，请反向调节",
  "Contact blocked motion · Reverse direction": "接触受阻，请反向移动",
  "Invalid direction or speed": "无效的方向或步长",
  "Invalid message": "消息格式错误",
  "Invalid gesture ID": "手势编号无效",
  "Unknown command": "未知操作",
  "Waiting for a fresh video frame": "请等待最新仿真画面",
  "Reset the scene to continue": "请先重置场景",
  "MuJoCo camera encoding failed": "MuJoCo 相机编码失败",
  "Simulation interrupted. Reset the scene.": "仿真中断，请重置场景"
}))

export function preference(key, fallback) {
  try { return localStorage.getItem('space.' + key) ?? fallback }
  catch { return fallback }
}
export function save(key, value) {
  try { localStorage.setItem('space.' + key, value) }
  catch { /* The controls still work if persistent storage is unavailable. */ }
}
export const english = () => document.documentElement.lang === 'en'
export const t = key => english() ? key : translations.get(key) ?? key

// Keep references to static strings so switching language preserves the
// WebSocket, canvas contexts, pointer capture and current simulation state.
const bindings = []
const title = document.title
const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT)
for (let node = walker.nextNode(); node; node = walker.nextNode()) {
  const key = node.textContent.trim()
  if (translations.has(key)) bindings.push(() => { node.textContent = t(key) })
}
for (const el of document.querySelectorAll('[aria-label], [title]')) {
  for (const attr of ['aria-label','title']) {
    const key = el.getAttribute(attr)
    if (translations.has(key)) bindings.push(() => el.setAttribute(attr,t(key)))
  }
}
export function applyLanguage(language) {
  document.documentElement.lang = language === 'zh-CN' ? 'zh-CN' : 'en'
  document.title = t(title)
  bindings.forEach(apply => apply())
}
