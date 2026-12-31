import type * as Three from 'three'
import { VIRIDIS } from './legend'
import type { Room } from './modelStage'

/** What stands above the model in the room: the field's legend and whom the model is owed to. */
export type Sign = { legend?: { title: string; min: string; max: string }; credit?: string; rtl: boolean }
/** The model as the learner has it on screen, in the file's units: its box, and the side turned to them as an angle about y. */
export type Subject = { box: Three.Box3; facing: number }

// glTF counts in metres, but a file may be written in any unit: a longest side out of these bounds is no real size
const SMALLEST = 0.1
const LARGEST = 1.5
const USUAL = 0.5
const BELOW_EYES = 0.3
const SIGN_WIDTH = 0.4
const SIGN_GAP = 0.04
const SIGN_PIXELS = 1024
// a surface whose normal leans further from upright than this is no floor or table
const LEVEL = 0.8
// what surrounds the model in VR: light enough for grey parts, darker than the sign
const SURROUND = '#c9d1cf'

/** The factor from the file's units to metres in the room. */
export function roomScale(box: Three.Box3) {
  const longest = Math.max(box.max.x - box.min.x, box.max.y - box.min.y, box.max.z - box.min.z)
  if (!(longest > 0)) return 1
  return longest >= SMALLEST && longest <= LARGEST ? 1 : USUAL / longest
}

/** The longest side of the model in the room, in metres; null when no part is in view. */
export function roomSize(box: Three.Box3) {
  if (box.isEmpty()) return null
  return Math.max(box.max.x - box.min.x, box.max.y - box.min.y, box.max.z - box.min.z) * roomScale(box)
}

export function subject({ three, model, camera }: Room): Subject {
  model.updateWorldMatrix(true, true)
  const box = new three.Box3()
  model.traverseVisible((o) => {
    if (o instanceof three.Mesh) box.union(new three.Box3().setFromObject(o, true))
  })
  const centre = box.getCenter(new three.Vector3())
  return { box, facing: Math.atan2(camera.position.x - centre.x, camera.position.z - centre.z) }
}

/** From the file's units to the room: the middle of the model's underside at `at`, its facing side turned to `toward`. */
export function placement(three: typeof Three, { box, facing }: Subject, at: Three.Vector3, toward: number) {
  const scale = roomScale(box)
  const centre = box.getCenter(new three.Vector3())
  return new three.Matrix4()
    .makeTranslation(at)
    .multiply(new three.Matrix4().makeRotationY(toward - facing))
    .multiply(new three.Matrix4().makeScale(scale, scale, scale))
    .multiply(new three.Matrix4().makeTranslation(-centre.x, -box.min.y, -centre.z))
}

/** Where the underside goes when no surface is known: straight ahead, clear of the viewer, the middle a little below the eyes. */
export function ahead(three: typeof Three, { box }: Subject, eye: Three.Vector3, look: Three.Quaternion) {
  const size = box.getSize(new three.Vector3()).multiplyScalar(roomScale(box))
  const forward = new three.Vector3(0, 0, -1).applyQuaternion(look).setY(0)
  if (forward.lengthSq() < 1e-6) forward.set(0, 0, -1)
  const at = forward.setLength(0.8 + Math.hypot(size.x, size.z) / 2).add(eye)
  at.y = eye.y - BELOW_EYES - size.y / 2
  return at
}

function lines(ink: CanvasRenderingContext2D, text: string, width: number) {
  const out = ['']
  for (const word of text.split(/\s+/)) {
    const longer = out.at(-1) ? `${out.at(-1)} ${word}` : word
    if (out.at(-1) && ink.measureText(longer).width > width) out.push(word)
    else out[out.length - 1] = longer
  }
  return out
}

function viridis(ink: CanvasRenderingContext2D, from: number, to: number) {
  const gradient = ink.createLinearGradient(from, 0, to, 0)
  for (const [place, colour] of VIRIDIS) gradient.addColorStop(place, colour)
  return gradient
}

/** The sign as a picture, or null when there is nothing to say. */
function signTexture(three: typeof Three, sign: Sign) {
  if (!sign.legend && !sign.credit) return null
  const canvas = document.createElement('canvas')
  const ink = canvas.getContext('2d')!
  const pad = 40
  const width = SIGN_PIXELS - 2 * pad
  const font = (px: number) => `${px}px system-ui, sans-serif`
  ink.font = font(44)
  const title = sign.legend ? lines(ink, sign.legend.title, width) : []
  ink.font = font(30)
  const credit = sign.credit ? lines(ink, sign.credit, width) : []
  canvas.width = SIGN_PIXELS
  canvas.height = 2 * pad + title.length * 56 + (sign.legend ? 116 : 0) + credit.length * 40
  ink.fillStyle = '#ffffff'
  ink.fillRect(0, 0, canvas.width, canvas.height)
  ink.fillStyle = '#1c1c1c'
  ink.textBaseline = 'top'
  ink.direction = sign.rtl ? 'rtl' : 'ltr'
  const start = sign.rtl ? SIGN_PIXELS - pad : pad
  let y = pad
  ink.font = font(44)
  for (const line of title) {
    ink.fillText(line, start, y, width)
    y += 56
  }
  if (sign.legend) {
    ink.fillStyle = viridis(ink, pad, pad + width)
    ink.fillRect(pad, y, width, 40)
    ink.fillStyle = '#1c1c1c'
    ink.direction = 'ltr'
    ink.font = font(40)
    ink.textAlign = 'left'
    ink.fillText(sign.legend.min, pad, y + 52, width / 2)
    ink.textAlign = 'right'
    ink.fillText(sign.legend.max, pad + width, y + 52, width / 2)
    ink.textAlign = 'start'
    ink.direction = sign.rtl ? 'rtl' : 'ltr'
    y += 116
  }
  ink.font = font(30)
  for (const line of credit) {
    ink.fillText(line, start, y, width)
    y += 40
  }
  const texture = new three.CanvasTexture(canvas)
  texture.colorSpace = three.SRGBColorSpace
  return { texture, height: (SIGN_WIDTH * canvas.height) / canvas.width }
}

function showing(three: typeof Three, model: Three.Object3D) {
  const shown: Three.Mesh[] = []
  model.traverseVisible((o) => {
    if (o instanceof three.Mesh) shown.push(o)
  })
  return shown
}

/** Where on viridis each vertex colour lies, as the texture coordinate that reads that colour from a strip of it. */
export function viridisPlaces(three: typeof Three, colours: Three.BufferAttribute | Three.InterleavedBufferAttribute) {
  const steps = 256
  const strip = Array.from({ length: steps }, (_, i) => {
    const place = i / (steps - 1)
    const next = Math.max(1, VIRIDIS.findIndex(([p]) => p >= place))
    const [[from, a], [to, b]] = [VIRIDIS[next - 1], VIRIDIS[next]]
    const [low, high] = [a, b].map((c) => new three.Color(c).convertLinearToSRGB())
    return low.lerp(high, (place - from) / (to - from))
  })
  const uv = new Float32Array(colours.count * 2)
  const colour = new three.Color()
  // a field repeats its colours, so each 8-bit colour is searched for once
  const known = new Map<number, number>()
  for (let v = 0; v < colours.count; v++) {
    const hex = colour.setRGB(colours.getX(v), colours.getY(v), colours.getZ(v)).getHex()
    let place = known.get(hex)
    if (place === undefined) {
      colour.convertLinearToSRGB()
      const off = strip.map((s) => (s.r - colour.r) ** 2 + (s.g - colour.g) ** 2 + (s.b - colour.b) ** 2)
      place = off.indexOf(Math.min(...off)) / (steps - 1)
      known.set(hex, place)
    }
    uv[v * 2] = place
    uv[v * 2 + 1] = 0.5
  }
  return new three.BufferAttribute(uv, 2)
}

/** The geometry with each face also seen from behind: USDZ files from three.js have one-sided surfaces only. */
export function twoSided(three: typeof Three, source: Three.BufferGeometry) {
  const { position, uv } = source.attributes
  let normal = source.attributes.normal
  if (!normal) {
    const bare = new three.BufferGeometry().setAttribute('position', position).setIndex(source.index)
    bare.computeVertexNormals()
    normal = bare.attributes.normal
  }
  const count = position.count
  const twice = (a: Three.BufferAttribute | Three.InterleavedBufferAttribute, size: number, sign: number) => {
    const out = new Float32Array(count * size * 2)
    for (let v = 0; v < count; v++)
      for (let c = 0; c < size; c++) {
        out[v * size + c] = a.getComponent(v, c)
        out[(count + v) * size + c] = sign * a.getComponent(v, c)
      }
    return new three.BufferAttribute(out, size)
  }
  const corners = source.index ? source.index.count : count
  const index = new Uint32Array(corners * 2)
  for (let i = 0; i < corners; i += 3) {
    const [a, b, c] = [0, 1, 2].map((k) => (source.index ? source.index.getX(i + k) : i + k))
    index.set([a, b, c], i)
    index.set([count + a, count + c, count + b], corners + i)
  }
  const out = new three.BufferGeometry()
  out.setAttribute('position', twice(position, 3, 1)).setAttribute('normal', twice(normal, 3, -1))
  if (uv) out.setAttribute('uv', twice(uv, 2, 1))
  return out.setIndex(new three.BufferAttribute(index, 1))
}

function meanColour(three: typeof Three, colours: Three.BufferAttribute | Three.InterleavedBufferAttribute) {
  const sum = new three.Color(0, 0, 0)
  for (let v = 0; v < colours.count; v++) sum.add(new three.Color(colours.getX(v), colours.getY(v), colours.getZ(v)))
  return sum.multiplyScalar(1 / colours.count)
}

/** The parts in view, standing in metres at the origin and facing +z. Quick Look draws no vertex colours and lights every
 * surface, so a field glows from a strip of its colour map; without a map to read them by, a part's colours become their mean. */
export function quickLookModel(three: typeof Three, room: Room, strip: Three.Texture | null) {
  const place = placement(three, subject(room), new three.Vector3(), 0)
  const stand = new three.Group()
  for (const mesh of showing(three, room.model)) {
    const seen = mesh.material as Three.MeshStandardMaterial | Three.MeshBasicMaterial
    const material = new three.MeshStandardMaterial({ transparent: seen.transparent, opacity: seen.opacity, metalness: 0.1, roughness: 0.6 })
    const { position, normal, color } = mesh.geometry.attributes
    const geometry = new three.BufferGeometry().setAttribute('position', position).setIndex(mesh.geometry.index)
    if (normal) geometry.setAttribute('normal', normal)
    if (!seen.vertexColors) material.color.copy(seen.color)
    else {
      material.color.set(0)
      material.emissive.set(0xffffff)
      if (strip) {
        geometry.setAttribute('uv', viridisPlaces(three, color))
        material.emissiveMap = strip
      } else material.emissive.copy(meanColour(three, color))
    }
    const copy = new three.Mesh(twoSided(three, geometry), material)
    copy.name = 'part'
    copy.matrixAutoUpdate = false
    copy.matrix.multiplyMatrices(place, mesh.matrixWorld)
    stand.add(copy)
  }
  return stand
}

/** The model as a USDZ file for iOS Quick Look, made in the browser; whole, as the format has no cutting plane. */
export async function quickLookFile(room: Room, sign: Sign) {
  const { three } = room
  const { USDZExporter } = await import('three/examples/jsm/exporters/USDZExporter.js')
  let strip: Three.Texture | null = null
  if (sign.legend) {
    const canvas = document.createElement('canvas')
    Object.assign(canvas, { width: 256, height: 4 })
    const ink = canvas.getContext('2d')!
    ink.fillStyle = viridis(ink, 0.5, 255.5)
    ink.fillRect(0, 0, 256, 4)
    strip = new three.CanvasTexture(canvas)
    strip.colorSpace = three.SRGBColorSpace
  }
  const stand = quickLookModel(three, room, strip)
  const picture = signTexture(three, sign)
  if (picture) {
    const { box } = subject(room)
    const material = new three.MeshStandardMaterial({ color: 0, emissive: 0xffffff, emissiveMap: picture.texture, roughness: 1 })
    const board = new three.Mesh(new three.PlaneGeometry(SIGN_WIDTH, picture.height), material)
    board.name = 'sign'
    board.position.y = (box.max.y - box.min.y) * roomScale(box) + SIGN_GAP + picture.height / 2
    board.updateMatrix()
    stand.add(board)
  }
  return new Blob([await new USDZExporter().parseAsync(stand)], { type: 'model/vnd.usdz+zip' })
}

/** Shows the model in a WebXR session until it ends, then gives the page its scene back; throws when it cannot. onSurface hears whether a tap would
 * put the model on a surface. */
export async function enterRoom(room: Room, session: XRSession, sign: Sign, onSurface: (found: boolean) => void) {
  const { three, renderer, scene, sun, model, plane } = room
  const what = subject(room)
  const height = (what.box.max.y - what.box.min.y) * roomScale(what.box)
  const cut = plane.clone()
  const camera = new three.PerspectiveCamera(70, 1, 0.05, 50)
  const stand = new three.Group()
  stand.matrixAutoUpdate = false
  stand.visible = false
  const ring = new three.Mesh(new three.RingGeometry(0.07, 0.09, 40).rotateX(-Math.PI / 2), new three.MeshBasicMaterial({ color: 0xffffff, toneMapped: false }))
  ring.matrixAutoUpdate = false
  ring.visible = false
  const picture = signTexture(three, sign)
  const board = picture && new three.Mesh(new three.PlaneGeometry(SIGN_WIDTH, picture.height), new three.MeshBasicMaterial({ map: picture.texture, toneMapped: false }))

  const at = new three.Vector3()
  const eye = new three.Vector3()
  const look = new three.Quaternion()
  const put = (spot: Three.Vector3) => {
    at.copy(spot)
    stand.matrix.copy(placement(three, what, at, Math.atan2(eye.x - at.x, eye.z - at.z)))
    plane.copy(cut).applyMatrix4(stand.matrix)
    board?.position.set(at.x, at.y + height + SIGN_GAP + picture!.height / 2, at.z)
    stand.visible = true
    if (board) board.visible = true
  }
  let hits: XRHitTestSource | undefined
  let surface = false
  const select = () => {
    if (stand.visible) put(surface ? new three.Vector3().setFromMatrixPosition(ring.matrix) : ahead(three, what, eye, look))
  }
  const frame = (_: number, now: XRFrame) => {
    const space = renderer.xr.getReferenceSpace()
    const pose = space && now.getViewerPose(space)
    if (pose) {
      eye.copy(pose.transform.position)
      look.copy(pose.transform.orientation)
      if (!stand.visible) put(ahead(three, what, eye, look))
      const hit = hits && now.getHitTestResults(hits)[0]?.getPose(space)
      const found = !!hit && hit.transform.matrix[5] > LEVEL
      if (found) ring.matrix.fromArray(hit.transform.matrix)
      ring.visible = found
      if (found !== surface) onSurface(found)
      surface = found
      board?.rotation.set(0, Math.atan2(eye.x - at.x, eye.z - at.z), 0)
      sun.position.copy(eye).sub(at)
    }
    renderer.render(scene, camera)
  }

  // the renderer's own event: it comes once three.js has given the canvas back its size
  let left = () => {}
  const ended = new Promise<void>((resolve) => (left = resolve))
  renderer.xr.addEventListener('sessionend', left)
  const extras = [stand, ring, ...(board ? [board] : [])]
  if (board) board.visible = false
  try {
    renderer.xr.enabled = true
    renderer.xr.setReferenceSpaceType('local')
    await renderer.xr.setSession(session)
    stand.add(model)
    scene.add(...extras)
    if (session.environmentBlendMode === 'opaque') scene.background = new three.Color(SURROUND)
    session.addEventListener('select', select)
    if (session.enabledFeatures?.includes('hit-test') && session.requestHitTestSource) {
      const viewer = await session.requestReferenceSpace('viewer')
      // a device may grant the feature and still refuse; the model then stays in front of the viewer
      hits = await session.requestHitTestSource({ space: viewer })?.catch(() => undefined)
    }
    // on the session's loop alone: the renderer's own setter would start the window's beside it
    renderer.xr.setAnimationLoop(frame)
    await ended
  } catch (e) {
    // only a session that still runs can be ended: one that is over broke off its own setup, which is no failure
    const running = await session.end().then(() => true, () => false)
    await ended
    if (running) throw e
  } finally {
    renderer.xr.removeEventListener('sessionend', left)
    // three.js starts the window's loop when a session ends; the page draws on demand and has none
    renderer.setAnimationLoop(null)
    renderer.xr.enabled = false
    // three.js sets it late when the session ends during its setup, and the page draws nothing while it is set
    renderer.xr.isPresenting = false
    plane.copy(cut)
    scene.add(model)
    scene.remove(...extras)
    scene.background = null
    ring.geometry.dispose()
    ring.material.dispose()
    board?.geometry.dispose()
    board?.material.dispose()
    picture?.texture.dispose()
    room.redraw()
  }
}
