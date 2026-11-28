import type * as Three from 'three'

export type Part = { node: string; label: string }
export type Axis = 'x' | 'y' | 'z'

/** The loaded scene, changed only through these; built once per file. */
export type Stage = {
  paint: (picked: number | null) => void
  pose: (spread: number, cut: number, axis: Axis) => void
}

const GHOST = 0.12

function palette() {
  const css = getComputedStyle(document.documentElement)
  return { part: css.getPropertyValue('--line-strong').trim(), picked: css.getPropertyValue('--teal').trim() }
}

export async function build(canvas: HTMLCanvasElement, url: string, parts: Part[], onPick: (part: number | null) => void, signal: AbortSignal) {
  const three = await import('three')
  const { GLTFLoader } = await import('three/examples/jsm/loaders/GLTFLoader.js')
  const { OrbitControls } = await import('three/examples/jsm/controls/OrbitControls.js')
  const gltf = await new GLTFLoader().loadAsync(url)
  if (signal.aborted) return null

  const renderer = new three.WebGLRenderer({ canvas, antialias: true, alpha: true })
  renderer.localClippingEnabled = true
  const scene = new three.Scene()
  scene.add(new three.HemisphereLight(0xffffff, 0x444444, 2.2), gltf.scene)
  const sun = new three.DirectionalLight(0xffffff, 1.5)
  scene.add(sun)

  const box = new three.Box3().setFromObject(gltf.scene)
  const centre = box.getCenter(new three.Vector3())
  const radius = box.getBoundingSphere(new three.Sphere()).radius
  const camera = new three.PerspectiveCamera(35, 1, radius / 100, radius * 100)
  camera.position.copy(centre).add(new three.Vector3(1, 0.8, 1.4).setLength(radius * 3))
  const controls = new OrbitControls(camera, canvas)
  controls.target.copy(centre)

  const objects = parts.map((p) => gltf.scene.getObjectByName(three.PropertyBinding.sanitizeNodeName(p.node)))
  let root: Three.Object3D = gltf.scene
  while (root.children.length === 1) root = root.children[0]
  const pieces = [...root.children]
  const homes = pieces.map((o) => o.position.clone())
  const pushes = pieces.map((o) => {
    const away = new three.Box3().setFromObject(o).getCenter(new three.Vector3()).sub(centre)
    return away.lengthSq() > 0 ? away.setLength(radius * 0.35) : away
  })
  const plane = new three.Plane()
  const meshes = new Map<Three.Mesh, number | null>()
  gltf.scene.traverse((o) => {
    if (!(o instanceof three.Mesh)) return
    let owner: Three.Object3D | null = o
    while (owner && !objects.includes(owner)) owner = owner.parent
    o.material = new three.MeshStandardMaterial({ metalness: 0.1, roughness: 0.6, side: three.DoubleSide, clippingPlanes: [plane] })
    meshes.set(o, owner ? objects.indexOf(owner) : null)
  })

  const render = () => {
    sun.position.copy(camera.position)
    renderer.render(scene, camera)
  }
  const resize = () => {
    const { clientWidth: w, clientHeight: h } = canvas
    renderer.setPixelRatio(window.devicePixelRatio)
    renderer.setSize(w, h, false)
    camera.aspect = w / h
    camera.updateProjectionMatrix()
    render()
  }
  const sizes = new ResizeObserver(resize)
  sizes.observe(canvas)
  controls.addEventListener('change', render)

  const ray = new three.Raycaster()
  let down = { x: 0, y: 0 }
  const press = (e: PointerEvent) => (down = { x: e.clientX, y: e.clientY })
  const pick = (e: PointerEvent) => {
    if (Math.hypot(e.clientX - down.x, e.clientY - down.y) > 4) return
    const r = canvas.getBoundingClientRect()
    ray.setFromCamera(new three.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1), camera)
    const hit = ray.intersectObjects([...meshes.keys()], false).find((h) => plane.distanceToPoint(h.point) >= 0)
    onPick(hit ? (meshes.get(hit.object as Three.Mesh) ?? null) : null)
  }
  canvas.addEventListener('pointerdown', press)
  canvas.addEventListener('pointerup', pick)

  const paint = (picked: number | null) => {
    const colours = palette()
    for (const [mesh, part] of meshes) {
      const m = mesh.material as Three.MeshStandardMaterial
      const ghost = picked !== null && part !== picked
      m.color.set(picked !== null && part === picked ? colours.picked : colours.part)
      m.transparent = ghost
      m.opacity = ghost ? GHOST : 1
      m.depthWrite = !ghost
    }
    render()
  }
  const pose = (spread: number, cut: number, axis: Axis) => {
    pieces.forEach((o, i) => {
      const parent = o.parent!
      const home = parent.localToWorld(homes[i].clone())
      o.position.copy(parent.worldToLocal(home.add(pushes[i].clone().multiplyScalar(spread))))
    })
    const normal = new three.Vector3(axis === 'x' ? -1 : 0, axis === 'y' ? -1 : 0, axis === 'z' ? -1 : 0)
    plane.set(normal, box.max[axis] - cut * (box.max[axis] - box.min[axis]))
    render()
  }

  const dispose = () => {
    sizes.disconnect()
    controls.dispose()
    canvas.removeEventListener('pointerdown', press)
    canvas.removeEventListener('pointerup', pick)
    renderer.dispose()
  }
  return { stage: { paint, pose } satisfies Stage, dispose }
}
