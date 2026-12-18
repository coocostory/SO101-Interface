// Offline SO-101 viewer. The live pose is read-only and never drives a joint.
import * as T from './model/three.module.min.js'

const Z = new T.Vector3(0, 0, 1)
const HOME = { azimuth: 0.52, elevation: 0.43, zoom: 1 }
const clamp = T.MathUtils.clamp

function place(object, { p, q }) {
  object.position.fromArray(p)
  object.quaternion.fromArray(q).normalize()
}

// The printed parts have counterbores on a 14 mm bolt circle. The original
// visual meshes omit the fasteners. Instance the heads in joint coordinates.
function fasteners(joints) {
  const profile = [
    [2.38, 0],
    [2.38, 1.56],
    [2.1, 1.9],
    [1.14, 1.9],
    [1, 1.72],
    [0, 1.72],
  ]
  const geometry = new T.LatheGeometry(
    profile.map(([r, h]) => new T.Vector2(r / 1000, h / 1000)),
    16,
  )
  geometry.rotateX(Math.PI / 2)
  const colors = []
  for (let i = 0; i < geometry.attributes.position.count; i++) {
    const brightness = i % profile.length < 4 ? 0.78 : 0.018
    colors.push(brightness, brightness, brightness)
  }
  geometry.setAttribute('color', new T.Float32BufferAttribute(colors, 3))
  const steel = new T.MeshStandardMaterial({ vertexColors: true, roughness: 0.28, metalness: 0.32 })
  for (const [name, { link }] of joints) {
    const faces = name === 'wrist_roll' ? [-3] : name === 'wrist_flex' ? [-3, 39.2] : [-3.5, 39.9]
    const heads = new T.InstancedMesh(geometry, steel, 4 * faces.length)
    let index = 0
    for (const z of faces) {
      const matrix = new T.Matrix4().makeRotationX(z < 0 ? Math.PI : 0)
      for (const x of [-0.00495, 0.00495]) {
        for (const y of [-0.00495, 0.00495]) {
          heads.setMatrixAt(index++, matrix.setPosition(x, y, z / 1000))
        }
      }
    }
    link.add(heads)
  }
}

function unpack(buffer, scene) {
  const bytes = new DataView(buffer).getUint32(0, true)
  const description = new TextDecoder().decode(new Uint8Array(buffer, 4, bytes))
  const { bodies, meshes, scale } = JSON.parse(description)
  const joints = new Map()
  const hulls = []
  const materials = {
    shell: new T.MeshStandardMaterial({ color: 0xff7629, roughness: 0.44, metalness: 0.07 }),
    motor: new T.MeshStandardMaterial({ color: 0x30343b, roughness: 0.43, metalness: 0.18 }),
    steel: new T.MeshStandardMaterial({ color: 0xb8c5ce, roughness: 0.34, metalness: 0.48 }),
    mount: new T.MeshStandardMaterial({ color: 0x3c4854, roughness: 0.6 }),
    lens: new T.MeshStandardMaterial({ color: 0x102738, roughness: 0.14, metalness: 0.26 }),
  }
  for (const mesh of Object.values(meshes)) {
    const offset = 4 + bytes + mesh.offset
    const packed = new Int16Array(buffer, offset, 6 * mesh.vertices)
    const pos = new Float32Array(3 * mesh.vertices)
    const normal = new Int16Array(pos.length)
    for (let i = 0, k = 0; i < packed.length; i += 6) {
      for (let j = 0; j < 3; j++, k++) {
        pos[k] = packed[i + j] / scale
        normal[k] = packed[i + j + 3]
      }
    }
    const geo = new T.BufferGeometry()
    geo.setAttribute('position', new T.BufferAttribute(pos, 3))
    geo.setAttribute('normal', new T.BufferAttribute(normal, 3, true))
    geo.setIndex(new T.BufferAttribute(new Uint16Array(buffer, offset + packed.byteLength, mesh.count), 1))
    if (mesh.metal) {
      geo.addGroup(0, mesh.count - mesh.metal, 0)
      geo.addGroup(mesh.count - mesh.metal, mesh.metal, 1)
    }
    mesh.geometry = geo
    mesh.hull = new Float32Array(mesh.hull.map((value) => value / scale))
  }
  for (const body of bodies) {
    const link = new T.Group()
    const parent = body.parent < 0 ? scene : bodies[body.parent].link
    place(link, body)
    parent.add(link)
    body.link = link
    if (body.joint) {
      joints.set(body.joint, { link, zero: link.quaternion.clone(), limits: body.limits, angle: 0 })
    }
    for (const part of body.parts) {
      const mesh = meshes[part.mesh]
      let geo, material
      if (mesh) {
        geo = mesh.geometry
        if (mesh.metal) material = [materials.motor, materials.steel]
        else if (part.mesh.includes('camera_mount')) material = materials.mount
        else material = materials.shell
      } else if (part.mesh === 'wrist_camera_pcb') {
        geo = new T.BoxGeometry(...part.size.map((v) => 2 * v))
        material = materials.mount
      } else {
        const [r, half] = part.size
        geo = new T.CylinderGeometry(r, r, 2 * half, 32).rotateX(Math.PI / 2)
        material = materials.lens
      }
      const visual = new T.Mesh(geo, material)
      place(visual, part)
      link.add(visual)
      hulls.push([visual, mesh ? mesh.hull : geo.attributes.position.array])
    }
  }
  fasteners(joints)
  return { joints, hulls }
}

function studio(scene) {
  scene.add(new T.HemisphereLight(0xf4f7ff, 0xa4adbb, 1.48))
  const light = (position, color, intensity) => {
    const l = new T.DirectionalLight(color, intensity)
    l.position.set(...position)
    scene.add(l)
    return l
  }
  light([0.38, -0.56, 0.88], 0xfff4e4, 2.25)
  light([-0.6, 0.66, 0.35], 0xcee5ff, 2.36)
  light([-0.45, -0.45, 0.24], 0xf0f5ff, 0.62)
  const ground = new T.PlaneGeometry(2, 2)
  const grid = new T.Mesh(
    ground,
    new T.ShaderMaterial({
      transparent: true,
      depthWrite: false,
      vertexShader: `
      varying vec2 xy;
      void main() {
        xy = position.xy;
        gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.);
      }`,
      fragmentShader: `
      varying vec2 xy;
      float line(vec2 v) {
        vec2 d = abs(fract(v - 0.5) - 0.5) / max(fwidth(v), vec2(0.0001));
        return 1. - smoothstep(0., 1.1, min(d.x, d.y));
      }
      void main() {
        float fade = 1. - smoothstep(0.14, 0.55, length(xy - vec2(0.11, 0.)));
        float grid = (line(xy * 25.) * 0.12 + line(xy * 5.) * 0.10) * fade;
        vec2 p = (xy - vec2(0.01, 0.)) / vec2(0.077, 0.058);
        float shadow = exp(-dot(p, p)) * 0.76;
        gl_FragColor = vec4(vec3(0.42, 0.51, 0.58) * (1. - shadow), grid + shadow);
        if (shadow > 0.) gl_FragColor.rgb *= grid / max(0.001, grid + shadow);
      }`,
    }),
  )
  grid.renderOrder = -2
  scene.add(grid)
}

function jointMarker() {
  const image = document.createElement('canvas')
  image.width = image.height = 128
  const c = image.getContext('2d')
  c.translate(64, 64)
  c.shadowColor = 'rgba(0,15,20,.7)'
  c.shadowBlur = 12
  c.beginPath()
  c.arc(0, 0, 43, 0, 2 * Math.PI)
  c.fillStyle = 'rgba(28,57,58,.44)'
  c.fill()
  c.strokeStyle = '#67e6d6'
  c.lineWidth = 6
  c.stroke()
  c.beginPath()
  c.arc(0, 0, 17, 0, 2 * Math.PI)
  c.fillStyle = '#87ffec'
  c.fill()
  const map = new T.CanvasTexture(image)
  map.colorSpace = T.SRGBColorSpace
  const marker = new T.Sprite(new T.SpriteMaterial({ map, depthTest: false, depthWrite: false }))
  marker.renderOrder = 10
  marker.visible = false
  return marker
}

export async function createModel(canvas, onView) {
  const response = await fetch(new URL('./model/so101-lite.bin', import.meta.url))
  if (!response.ok) throw new Error('SO-101 模型资源不可用')
  const scene = new T.Scene()
  const { joints, hulls } = unpack(await response.arrayBuffer(), scene)
  const renderer = new T.WebGLRenderer({ canvas, alpha: true, antialias: true })
  renderer.setClearColor(0, 0)
  const gl = renderer.getContext()
  let fence = null,
    lastRender = -Infinity
  const camera = new T.OrthographicCamera(-1, 1, 1, -1, 0.05, 4)
  camera.up.copy(Z)
  studio(scene)
  const marker = jointMarker()
  scene.add(marker)
  let width = 0,
    height = 0,
    pending = 0
  let active = null
  const view = { ...HOME }
  const projection = new T.Matrix4()
  const point = new T.Vector3()
  const bounds = new T.Box3()
  const outline = new Float32Array(hulls.reduce((n, [, points]) => n + (2 * points.length) / 3, 0))
  const title = canvas.parentElement.querySelector('h2')
  const hint = canvas.parentElement.querySelector('.orbit')
  let leftInset, rightInset, footerInset

  function render() {
    pending = 0
    if (!width || !height) return
    // One pose in flight. Coalesce encoder samples when graphics fall behind.
    // A queued stack of old frames delays pointer-up, camera ACKs and telemetry.
    if (performance.now() - lastRender < 32) return invalidate()
    if (fence) {
      if (gl.getSyncParameter(fence, gl.SYNC_STATUS) === gl.UNSIGNALED) return invalidate()
      gl.deleteSync(fence)
    }
    lastRender = performance.now()
    const { azimuth, elevation, zoom } = view
    camera.position
      .set(Math.sin(azimuth), -Math.cos(azimuth), Math.tan(elevation))
      .normalize()
      .multiplyScalar(1.7)
    camera.lookAt(0, 0, 0)
    camera.updateMatrixWorld()
    onView?.(camera.matrixWorldInverse.elements)
    scene.updateMatrixWorld()
    // Keep the whole changing silhouette in frame. Project a small support
    // hull in camera space instead of fitting the arm's much larger world AABB.
    bounds.makeEmpty()
    let index = 0
    for (const [object, points] of hulls) {
      projection.multiplyMatrices(camera.matrixWorldInverse, object.matrixWorld)
      for (let k = 0; k < points.length; k += 3) {
        bounds.expandByPoint(point.fromArray(points, k).applyMatrix4(projection))
        outline[index++] = point.x
        outline[index++] = point.y
      }
    }
    const { min, max } = bounds
    const aspect = width / height
    const cx = (max.x + min.x) / 2,
      cy = (max.y + min.y) / 2
    const sx = width * (title ? 0.54 : 0.5),
      sy = height * 0.49
    let scale = Math.min(((width - sx) * 1.84) / (max.x - min.x), (height * 0.87) / (max.y - min.y))
    // Preserve room for the panel's title, reset button, and instructions
    // only at their corners. The rest of the canvas remains usable.
    for (let i = 0; title && i < outline.length; i += 2) {
      const dx = outline[i] - cx,
        dy = cy - outline[i + 1]
      const inset = dx < 0 ? leftInset : dy < 0 ? rightInset : footerInset
      if (inset && !(dx < 0 && dy > 0)) {
        scale = Math.min(scale, Math.max(Math.abs((inset.x - sx) / dx), Math.abs((inset.y - sy) / dy)))
      }
    }
    const h = height / (scale * zoom)
    const x = cx - ((sx - width / 2) * h) / height,
      y = cy + ((sy - height / 2) * h) / height
    camera.left = x - (h * aspect) / 2
    camera.right = x + (h * aspect) / 2
    camera.top = y + h / 2
    camera.bottom = y - h / 2
    camera.updateProjectionMatrix()
    marker.visible = joints.has(active)
    if (marker.visible) {
      marker.position.setFromMatrixPosition(joints.get(active).link.matrixWorld)
      marker.scale.setScalar((32 * h) / height)
    }
    renderer.render(scene, camera)
    fence = gl.fenceSync(gl.SYNC_GPU_COMMANDS_COMPLETE, 0)
    gl.flush()
  }
  function invalidate() {
    if (!pending) pending = requestAnimationFrame(render)
  }
  function update(angles, joint = null) {
    let changed = false
    for (const [name, state] of joints) {
      const value = angles?.[name]
      if (!Number.isFinite(value)) continue
      // Physical arm axes use degrees, with the URDF / MJCF signs unchanged.
      // Jaw feedback is a percentage of travel; the model spans -10° to +100°.
      const [lo, hi] = state.limits
      const angle =
        name === 'gripper' ? lo + (hi - lo) * clamp(value / 100, 0, 1) : T.MathUtils.degToRad(value)
      if (angle === state.angle) continue
      state.angle = angle
      state.link.quaternion.copy(state.zero)
      state.link.rotateZ(angle)
      changed = true
    }
    if (changed || active !== joint) {
      active = joint
      invalidate()
    }
  }
  function resize() {
    width = canvas.clientWidth
    height = canvas.clientHeight
    if (!width || !height) return
    if (title) {
      const rect = canvas.getBoundingClientRect()
      const label = title.getBoundingClientRect()
      leftInset = { x: label.right - rect.left + 10, y: label.bottom - rect.top + 10 }
      rightInset = { x: width - 57, y: 50 }
      const footer = hint?.getBoundingClientRect()
      if (footer) footerInset = { x: footer.left - rect.left - 8, y: footer.top - rect.top - 8 }
    }
    renderer.setPixelRatio(Math.min(2, window.devicePixelRatio || 1))
    renderer.setSize(width, height, false)
    invalidate()
  }
  function reset() {
    Object.assign(view, HOME)
    invalidate()
  }

  let drag = null
  canvas.style.touchAction = 'none'
  canvas.style.cursor = 'grab'
  canvas.addEventListener('pointerdown', (e) => {
    if (!e.isPrimary || e.button !== 0) return
    canvas.setPointerCapture(e.pointerId)
    canvas.style.cursor = 'grabbing'
    drag = { id: e.pointerId, x: e.clientX, y: e.clientY }
  })
  canvas.addEventListener('pointermove', (e) => {
    if (drag?.id !== e.pointerId) return
    view.azimuth -= (e.clientX - drag.x) * 0.009
    view.elevation = clamp(view.elevation + (e.clientY - drag.y) * 0.008, 0.045, 1.48)
    drag.x = e.clientX
    drag.y = e.clientY
    invalidate()
  })
  canvas.addEventListener('lostpointercapture', () => {
    drag = null
    canvas.style.cursor = 'grab'
  })
  canvas.addEventListener(
    'wheel',
    (e) => {
      e.preventDefault()
      const pixels = e.deltaY * (e.deltaMode === 1 ? 16 : 1)
      view.zoom = clamp(view.zoom * Math.exp(-pixels * 0.0018), 0.6, 2.6)
      invalidate()
    },
    { passive: false },
  )
  canvas.addEventListener('dblclick', reset)
  canvas.addEventListener('webglcontextrestored', () => {
    fence = null
    invalidate()
  })
  const observer = new ResizeObserver(() => {
    if (width !== canvas.clientWidth || height !== canvas.clientHeight) resize()
  })
  observer.observe(canvas)
  resize()
  return { update, reset, resize }
}
