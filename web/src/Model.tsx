import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type * as Three from 'three'
import { Button } from '@/components/ui/button'
import { Limits } from './Figure'
import type { Teaches } from './Figure'
import { InlineMarkdown } from './Md'
import { useTheme } from './theme'

type Part = { node: string; label: string }
export type ModelData = { url: string; parts: Part[]; alt: string; teaches?: Teaches }
type Axis = 'x' | 'y' | 'z'

/** The loaded scene, changed only through these; built once per file. */
type Stage = {
  paint: (picked: number | null) => void
  pose: (spread: number, cut: number, axis: Axis) => void
}

const GHOST = 0.12

function palette() {
  const css = getComputedStyle(document.documentElement)
  return { part: css.getPropertyValue('--line-strong').trim(), picked: css.getPropertyValue('--teal').trim() }
}

async function build(canvas: HTMLCanvasElement, url: string, parts: Part[], onPick: (part: number | null) => void, signal: AbortSignal) {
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

export function ModelCard(props: { id: number; caption: string; data: unknown }) {
  const { t } = useTranslation()
  const d = props.data as ModelData
  const canvas = useRef<HTMLCanvasElement | null>(null)
  const [stage, setStage] = useState<Stage | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [picked, setPicked] = useState<number | null>(null)
  const [spread, setSpread] = useState(0)
  const [cut, setCut] = useState(0)
  const [axis, setAxis] = useState<Axis>('x')
  const theme = useTheme()

  useEffect(() => {
    if (!canvas.current) return
    const abort = new AbortController()
    let dispose = () => {}
    build(canvas.current, d.url, d.parts, setPicked, abort.signal)
      .then((built) => {
        if (!built) return
        dispose = built.dispose
        setStage(built.stage)
      })
      .catch((e: Error) => setError(e.message))
    return () => {
      abort.abort()
      dispose()
    }
    // a block's parts never change, so a refetched lesson keeps the scene
  }, [d.url]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => stage?.paint(picked), [stage, picked, theme])
  useEffect(() => stage?.pose(spread, cut, axis), [stage, spread, cut, axis])

  return (
    <section id={`block-${props.id}`} className="block flex flex-col gap-2 border-t border-border pt-6 break-inside-avoid first:border-t-0 first:pt-0">
      <div className="text-sm leading-snug font-medium text-ink-2 break-after-avoid">{t('block.model')}</div>
      {props.caption && <h2 className="m-0 text-lg"><InlineMarkdown>{props.caption}</InlineMarkdown></h2>}
      {error ? (
        <p className="text-sm text-destructive">{t('block.modelFailed', { error })}</p>
      ) : (
        <canvas ref={canvas} role="img" aria-label={d.alt} className="aspect-[16/10] w-full max-w-[720px] cursor-grab touch-none rounded border border-border bg-transparent print:hidden" />
      )}
      <div className="flex flex-wrap gap-2 print:hidden" role="group" aria-label={t('block.modelParts')}>
        {d.parts.map((p, i) => (
          <Button key={p.node} variant={picked === i ? 'default' : 'outline'} size="sm" aria-pressed={picked === i} onClick={() => setPicked(picked === i ? null : i)}>
            {p.label}
          </Button>
        ))}
      </div>
      <div className="grid grid-cols-[minmax(8rem,auto)_1fr] items-center gap-x-3 print:hidden">
        <label htmlFor={`${props.id}-spread`}>{t('block.modelExplode')}</label>
        <input id={`${props.id}-spread`} className="h-11 min-w-0 accent-primary" type="range" min={0} max={1} step={0.05} value={spread} onChange={(e) => setSpread(Number(e.target.value))} />
        <label htmlFor={`${props.id}-cut`}>{t('block.modelCut')}</label>
        <div className="flex items-center gap-2">
          <input id={`${props.id}-cut`} className="h-11 min-w-0 flex-1 accent-primary" type="range" min={0} max={0.95} step={0.05} value={cut} onChange={(e) => setCut(Number(e.target.value))} />
          {(['x', 'y', 'z'] as const).map((a) => (
            <Button key={a} variant={axis === a ? 'default' : 'outline'} size="sm" aria-pressed={axis === a} aria-label={t('block.modelAxis', { axis: a })} onClick={() => setAxis(a)}>
              {a}
            </Button>
          ))}
        </div>
      </div>
      <p className="hidden print:block">{d.alt}</p>
      <Limits teaches={d.teaches} />
    </section>
  )
}
